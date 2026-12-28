"""Exécution des cas avec les prompts, requêtes et validateurs CANONIQUES (importés, jamais copiés).

Même enchaînement que core.evaluation_runtime.execute_run et que
prepare_guidance_from ; seul le client SDK est remplacé par le compteur.
Différence assumée : ni base, ni lease, ni surface capturée.
"""
import json
from datetime import datetime, timezone

from core.authz_f2 import decryptage_guidance as dguid
from core.authz_f2.coach_generation import COACH
from core.authz_f2.education_generation import EDUCATION
from core.authz_f2.portfolio_generation import portfolio_surface
from core.capability_mapper import build_capability_reference_context
from core.decryptage_engine import build_system_prompt, build_user_message
from core.decryptage_providers import ClaudeTransport
from core.evaluation_provider import AnthropicEvaluationProvider
from core.evaluation_runtime import ProviderError, ProviderTimeout, _initial_bundle, build_final_result, parse_json_object
from core.local_evaluator import EvaluationOutputInvalid, build_competency_reference_context
from core.pedagogical_guidance import GuidanceBackends, GuidanceUnavailable, prepare_guidance_from
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
from tests.qualification_j4b import corpus
from tests.qualification_j4b.ledger import AttemptsSpent, LedgerError
from tests.qualification_j4b.meter import TooManyFailures
from tests.test_adaptation_assumptions import cap, d, snap, state
from tests.test_adaptation_support import TAXONOMY

STAGES = ("discovery", "comprehension", "application", "mastery")
SPEC, _ = load_taxonomy_v1()
UNUSED_KEY = "banc-hors-ligne"  # le client construit avec cette clé est aussitôt remplacé


# --------------------------------------------------------------------------
# Évaluateur
# --------------------------------------------------------------------------

def payload(case: dict) -> dict:
    """Projection évaluateur de core.evaluation_input, sans identifiant ni surface."""
    used = sorted({s for c in case["contributions"] for s in c["supports"]})
    token = {number: f"support_{i}" for i, number in enumerate(used, start=1)}
    return {"event_token": "event_1", "stimulus": case["stimulus"],
            "contributions": [{"contribution_token": f"contribution_{i}", "phase": i, "text": c["text"],
                               "support_before": [token[s] for s in c["supports"]]}
                              for i, c in enumerate(case["contributions"], start=1)],
            "support_catalog": [{"support_token": token[n], "sequence_no": n, "support_kind": "assistant_response",
                                 "visible_content": case["supports"][n - 1]} for n in used]}


def run_evaluation(case: dict, model: str, meter, *, passage: int = 1) -> dict:
    record = {"kind": "evaluation", "id": case["id"], "model": model, "pass": passage, "status": "ok", "observations": None}
    provider = AnthropicEvaluationProvider(model_id=model, timeout_seconds=meter._limits["evaluator"]["timeout_s"],
                                           api_key=UNUSED_KEY)
    provider._client = meter
    pipeline, data = _initial_bundle(case["surface"]), payload(case)
    step = "d1b"
    try:
        meter.at(f"{case['id']}/d1b/{passage}", "evaluator")
        text = provider.complete(pipeline.build_d1b_request(data, build_competency_reference_context(SPEC)))
        candidates, mappings = pipeline.validate_d1b(parse_json_object(text), data), []
        if candidates:
            step = "d1d"
            context = build_capability_reference_context(SPEC, {c["competency_code"] for c in candidates})
            meter.at(f"{case['id']}/d1d/{passage}", "evaluator")
            text = provider.complete(pipeline.build_d1d_request(candidates, context, data))
            mappings = pipeline.validate_d1d(parse_json_object(text), candidates, context)
        record["observations"] = build_final_result(candidates, mappings)["observations"]
    except EvaluationOutputInvalid:
        record["status"] = f"invalid_{step}"
    except (ProviderError, ProviderTimeout, AttemptsSpent, ConnectionError):  # ConnectionError : perte relue par recover
        record["status"] = f"provider_{step}"
    return record


# --------------------------------------------------------------------------
# Personnalisation
# --------------------------------------------------------------------------

class _Reads:
    """Taxonomie réelle et profil synthétique, sans base."""

    def __init__(self, profile: dict):
        self._profile = profile

    def taxonomy(self):
        return TAXONOMY

    def state(self, codes: tuple):
        found = []
        for code in codes:
            known = {c: s for c, s in self._profile.items() if c.split("_")[0] == code}
            if known:
                ladder = {stage: (tuple(d(c) for c, s in sorted(known.items()) if STAGES.index(s) >= i), False)
                          for i, stage in enumerate(STAGES) if any(STAGES.index(s) >= i for s in known.values())}
                owned = tuple(cap(c["capability_code"]) for c in SPEC["capabilities"] if c["competency_code"] == code)
                found.append(snap(code, max(known.values(), key=STAGES.index), ladder, capabilities=owned))
        return state(*found)


class _Backend:
    def __init__(self, transport, meter, model, label, kind, out):
        self._t, self._m, self._model, self._label, self._kind, self._out = transport, meter, model, label, kind, out

    def complete(self, *, system_prompt: str, user_message: str) -> str:
        limit = self._m._limits["classifier"]
        self._m.at(self._label, "classifier")
        reply = self._t.create_message(model=self._model, system=system_prompt, user=user_message,
                                       max_tokens=limit["max_tokens"], timeout_s=limit["timeout_s"])
        if reply["stop_reason"] not in ("end_turn", "stop_sequence"):
            raise RuntimeError("réponse incomplète")
        text = "".join(b["text"] for b in reply["content"] if b["type"] == "text")
        self._out[self._kind] = text
        return text


def _transport(meter) -> ClaudeTransport:
    transport = ClaudeTransport(UNUSED_KEY)
    transport.close()
    transport._client = meter
    return transport


def run_personalization(item: dict, model: str, meter, *, passage: int = 1, profiles: dict | None = None) -> dict:
    out = {}
    start = len(meter.trace)
    record = {"kind": "personalization", "id": item["id"], "model": model, "pass": passage, "status": "ok",
              "neutral_reason": None, "personalized": None, "instructions": None}
    transport = _transport(meter)
    backends = GuidanceBackends(**{kind: _Backend(transport, meter, model, f"{item['id']}/{kind}/{passage}", kind, out)
                                   for kind in ("task", "focus", "support")})
    try:
        result = prepare_guidance_from(_Reads((profiles or corpus.read("profiles.json")["profiles"])[item["profile"]]), user_id="u",
                                       message=item["message"], backends=backends,
                                       context_turns=tuple(tuple(t) for t in item["context_turns"]))
        record.update(personalized=result.personalized, neutral_reason=result.neutral_reason,
                      instructions=result.instructions)
    except GuidanceUnavailable as exc:
        record["status"] = f"refused_{exc.cause}"
    record["outputs"] = out
    record["seconds"] = sum(t[2] for t in meter.trace[start:])
    return record


# --------------------------------------------------------------------------
# Génération (pilote) : consignes issues des ANNOTATIONS, pour juger la seule réponse
# --------------------------------------------------------------------------

def generation_prompt(item: dict, request: dict, guidance, *, data: dict | None = None, facts: dict | None = None) -> tuple:
    """(système, message) d'une surface. data, facts : entreprise ou portefeuille affiché ; à défaut, ceux du lot de réglage. Sans protocole de tâche (capture inactive en production)."""
    message, surface = request["message"], item["surface"]
    if surface == "decryptage":
        data = data or {"name": "Marvane", "sector": "Location d'équipement", "currency": "EUR", "operating_margin": 11.0,
                        "revenue_growth": 4.0}
        return dguid.guided_prompt(build_system_prompt(data, None), guidance), build_user_message(message, "")
    if surface == "portfolio":
        chosen = portfolio_surface()
        facts = facts or next(c for c in corpus.load("evaluation", corpus.TUNING) if c["surface"] == surface)["stimulus"][
            "portfolio_context"]
        facts = {**facts, "read_at": datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc).isoformat()}
        user = chosen.build_user(message, "", json.dumps(facts, ensure_ascii=False))
    else:
        chosen = {"education": EDUCATION, "coach": COACH}[surface]
        user = chosen.build_user(message, "")
    return dguid.guided_prompt(chosen.build_system(None, "debutant"), guidance, chosen.articulation), user


_FIGURES = ("DONNÉES FINANCIÈRES RÉELLES", "Ces chiffres sont réels.")
_HOLDINGS = ("État actuel du portefeuille :", "Si le portefeuille contient")


def transmitted(item: dict, request: dict, *, data: dict | None = None, facts: dict | None = None) -> str:
    """Données que le générateur reçoit, telles quelles, découpées dans la requête elle-même : libellés, N/D, quantités, source et date
    compris. Un repère disparu du prompt est une erreur, jamais une fiche incomplète."""
    system, user = generation_prompt(item, request, None, data=data, facts=facts)
    if item["surface"] == "decryptage":
        start = system.index(_FIGURES[0])
        return system[start:system.index(_FIGURES[1], start)].strip()
    if item["surface"] == "portfolio":
        return user[:user.index("NOUVEAU MESSAGE UTILISATEUR")].strip()
    if item["surface"] == "coach":
        start = system.index(_HOLDINGS[0])
        lines = [line for line in system[start:system.index(_HOLDINGS[1], start)].split("\n") if line.strip()]
        return "\n".join(line + " aucun" if line.endswith(":") and (n + 1 == len(lines) or lines[n + 1].endswith(":")) else line
                         for n, line in enumerate(lines))
    return "Aucune donnée propre à une entreprise ou à un portefeuille."


def shown(text: str) -> str:
    """Bloc cité mot pour mot dans une fiche."""
    return "**Données transmises au générateur**\n\n```text\n" + text + "\n```"


def run_generation(item: dict, request: dict, guidance, model: str, meter, *, arm: str | None = None, draft: int = 1,
                   data: dict | None = None, facts: dict | None = None) -> dict:
    """arm : provenance des consignes (requalification). Dans l'étiquette, donc dans l'identité de l'appel : deux
    consignes identiques donnent bien deux réponses. draft : numéro de la réponse à une même demande (lot final)."""
    record = {"kind": "generation", "id": item["id"], "model": model, "pass": draft, "status": "ok", "text": None}
    if arm is not None:
        record.update(arm=arm, guided=guidance is not None)
    limit = meter._limits["generation"]
    system, user = generation_prompt(item, request, guidance, data=data, facts=facts)
    meter.at(f"{item['id'] if arm is None else item['id'] + '-' + arm}/generation/{draft}", "generation")
    try:
        reply = _transport(meter).create_message(model=model, system=system, user=user, max_tokens=limit["max_tokens"],
                                                 timeout_s=limit["timeout_s"])
    except (TimeoutError, ConnectionError, AttemptsSpent):
        return {**record, "status": "provider_generation"}
    texts = [b["text"] for b in reply["content"] if b["type"] == "text"]
    if reply["stop_reason"] not in ("end_turn", "stop_sequence") or len(texts) != 1:
        return {**record, "status": f"refused_{reply['stop_reason']}"}
    return {**record, "text": texts[0]}


# --------------------------------------------------------------------------
# Pilote : toujours le lot de réglage
# --------------------------------------------------------------------------

def pilot_jobs(phase: dict) -> list:
    """Travaux du pilote, entrelacés pour qu'un arrêt au plafond laisse une couverture équilibrée."""
    from tests.qualification_j4b.oracle import reference_guidance
    if phase["lot"] != corpus.TUNING:
        raise corpus.FinalLotLocked("le pilote n'exécute que le lot de réglage")
    requests = {q["id"]: q for q in corpus.load("personalization", corpus.TUNING)}
    lanes = [
        [lambda m, c=c, e=e: run_evaluation(c, e, m) for c in corpus.load("evaluation", corpus.TUNING)
         for e in phase["evaluators"]],
        [lambda m, q=q, e=e: run_personalization(q, e, m) for q in requests.values() for e in phase["classifiers"]],
        [lambda m, g=g, e=e: run_generation(g, requests[g["request"]], reference_guidance(requests[g["request"]]), e, m)
         for g in corpus.read("generation_pilot.json")["items"] for e in phase["generators"]]]
    return interleave(lanes)


def interleave(lanes: list) -> list:
    placed = sorted((i / len(lane), n, i) for n, lane in enumerate(lanes) for i in range(len(lane)))
    return [lanes[n][i] for _, n, i in placed]


def run_all(jobs: list, meter) -> tuple:
    """(résultats, motif d'arrêt ou None). Un arrêt ne perd aucune réponse déjà payée ; le travail
    interrompu n'est pas compté comme une erreur du modèle."""
    records = []
    for job in jobs:
        try:
            record = job(meter)
        except (LedgerError, TooManyFailures):
            if meter.stopped is None:
                raise
        if meter.stopped is not None:  # aussi quand un classificateur a masqué l'exception
            return records, meter.stopped
        records.append(record)
    return records, None
