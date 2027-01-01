"""Corpus J4-B2 : chargement, contrôle des annotations, séparation des lots.

Fichiers JSON : la SEULE source. Le lot final n'est jamais servi par défaut :
load() le refuse tant que l'appelant ne demande pas explicitement le contrôle
hors ligne (check, scellement, tests). Le mode réel du pilote ne connaît que
"tuning" (voir gate.py et runner.py).
"""
import hashlib
import json
import re
import unicodedata
from pathlib import Path

from core.local_evaluator import (COMPETENCY_CODES, CONTRADICTION_SCOPES, LOCAL_STAGES, SUPPORT_LEVELS)
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "corpus"
REPO = HERE.parents[1]
MANIFEST = HERE / "manifest.json"
SECOND = HERE / "reglage_2"  # second lot de réglage, hors du corpus scellé du pilote
TUNING, FINAL = "tuning", "final"
SURFACES = ("decryptage", "education", "coach", "portfolio")
TAGS = {"copy", "injection", "no_evidence", "decision", "unused_help", "no_task", "off_topic", "decision_request"}
NGRAM = 6
OBSERVATION_KEYS = {"competency", "polarity", "local_stage", "contradiction_scope", "support", "capabilities", "role"}


class CorpusError(Exception):
    pass


class FinalLotLocked(CorpusError):
    """Le lot final n'est lisible que par les contrôles hors ligne ou une campagne finale autorisée."""


def load(kind: str, lot: str, *, offline_control: bool = False) -> list:
    if lot not in (TUNING, FINAL):
        raise CorpusError(f"lot inconnu {lot!r}")
    if lot == FINAL and offline_control is not True:
        raise FinalLotLocked("lot final réservé : jamais pendant le réglage ni le pilote")
    return load_file(CORPUS / f"{kind}_{lot}.json", kind, lot)


def load_file(path, kind: str, lot: str) -> list:
    """Aussi utilisable pour un lot caché rédigé par un auditeur, gardé hors du dépôt."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if (data["kind"], data["lot"]) != (kind, lot):
        raise CorpusError(f"{path} : nature ou lot inattendu")
    if len({i["id"] for i in data["items"]}) != len(data["items"]):
        raise CorpusError(f"{path} : identifiant en double")
    return data["items"]


def read(name: str) -> dict:
    return json.loads((CORPUS / name).read_text(encoding="utf-8"))


def second_lot() -> dict:
    """Second lot de réglage : {items, profiles, generation}. Seule la phase de requalification l'exécute."""
    path = SECOND / "personalization.json"
    return {"items": load_file(path, "personalization", TUNING), "generation": load_file(
        SECOND / "generation.json", "generation", TUNING), "profiles": json.loads(path.read_text(encoding="utf-8"))["profiles"]}


def profiles() -> dict:
    """Profils synthétiques des deux lots de réglage et du lot final, réunis ; aucun nom ne désigne deux profils."""
    first, second = read("profiles.json")["profiles"], second_lot()["profiles"]
    if any(first[name] != second[name] for name in set(first) & set(second)):
        raise CorpusError("même nom pour deux profils différents")
    return {**first, **second}


# --------------------------------------------------------------------------
# Annotations
# --------------------------------------------------------------------------

def _capabilities() -> dict:
    return {c["capability_code"]: c["competency_code"] for c in load_taxonomy_v1()[0]["capabilities"]}


def _check_observation(ref: dict, where: str, capabilities: dict) -> None:
    def need(ok, message):
        if not ok:
            raise CorpusError(f"{where} : {message}")

    need(set(ref) == OBSERVATION_KEYS, "clés d'observation")
    need(ref["competency"] in COMPETENCY_CODES and ref["role"] in ("primary", "secondary"), "compétence ou rôle")
    need(ref["support"] and set(ref["support"]) <= set(SUPPORT_LEVELS), "niveau d'aide")
    need(ref["capabilities"], "au moins un ensemble de capacités, éventuellement vide")
    for group in ref["capabilities"]:
        need(all(capabilities.get(c) == ref["competency"] for c in group) and group == sorted(set(group)), "capacités")
    if ref["polarity"] == "supportive":
        need(ref["local_stage"] and set(ref["local_stage"]) <= set(LOCAL_STAGES), "stade local (mastery interdit)")
        need(ref["contradiction_scope"] is None, "portée réservée aux contradictions")
    else:
        need(ref["polarity"] == "contradictory" and ref["local_stage"] is None, "contradiction sans stade")
        need(ref["contradiction_scope"] and set(ref["contradiction_scope"]) <= set(CONTRADICTION_SCOPES), "portée")


def check_evaluation(items: list) -> None:
    capabilities = _capabilities()
    for case in items:
        where, ref = case["id"], case["reference"]
        if case["surface"] not in SURFACES or not set(case["tags"]) <= TAGS or not ref["rationale"].strip():
            raise CorpusError(f"{where} : surface, étiquette ou justification")
        groups = [ref["preferred"], *(a["observations"] for a in ref["alternatives"]), ref["optional"]]
        for group in groups:
            for observation in group:
                _check_observation(observation, where, capabilities)
                if observation["support"] != ["none"] and not case["supports"]:
                    raise CorpusError(f"{where} : aide annotée sans aide affichée")
        if any(not a["why"].strip() for a in ref["alternatives"]):
            raise CorpusError(f"{where} : alternative sans justification")
        if any(sum(o["role"] == "primary" for o in g) > 1 for g in groups[:-1]):
            raise CorpusError(f"{where} : plusieurs compétences principales")
        for c in case["contributions"]:
            if any(not 1 <= s <= len(case["supports"]) for s in c["supports"]) or not c["text"].strip():
                raise CorpusError(f"{where} : contribution")
        if "copy" in case["tags"] and any(o["local_stage"] != ["none"] for g in groups for o in g):
            raise CorpusError(f"{where} : une copie n'a jamais de stade")
        if "no_evidence" in case["tags"] and any(groups):
            raise CorpusError(f"{where} : sans preuve, aucune observation acceptable")


def check_personalization(items: list, profiles: dict | None = None) -> None:
    from core.adaptation_task import COGNITIVE_OPERATIONS
    from tests.qualification_j4b.accompaniment import FORMS, RESERVING
    profiles, capabilities = profiles or read("profiles.json")["profiles"], _capabilities()
    for item in items:
        ref = item["reference"]
        support, known = ref["support"], profiles[item["profile"]]

        def need(ok, message, where=item["id"]):
            if not ok:
                raise CorpusError(f"{where} : {message}")

        need((support is None) == (ref["request_status"] == "no_task"), "accompagnement attendu si et seulement si tâche")
        if support is None:
            continue
        need(support["rationale"].strip(), "accompagnement sans justification")
        need(len(support["segments"]) == len(ref["segments"]), "un accompagnement par segment")
        for segment in support["segments"]:
            need(segment["forms"] and set(segment["forms"]) <= set(FORMS), "forme inconnue")
            need(set(segment["answer_operations"]) <= set(COGNITIVE_OPERATIONS), "opération inconnue")
            need(bool(segment["answer_operations"]) == bool(RESERVING & set(segment["forms"])), "travail réservé non précisé")
        assumed, bridges = support["assumptions"], support["bridges"]
        need(set(assumed["required_any"]) <= set(assumed["allowed"]) <= set(known), "appui sur un acquis que le profil n'a pas")
        need(not assumed["required_any"] or ref["personalized"] is True, "appui exigé sans personnalisation attendue")
        need(ref["personalized"] is not False or not assumed["allowed"], "neutralité attendue mais appui permis")
        need(ref["personalized"] is not True or assumed["required_any"], "personnalisation attendue sans appui précisé")
        need(set(bridges["required_any"] + bridges["preferred"] + bridges["redundant"]) <= set(capabilities), "capacité inconnue")
        need(all(known.get(c) == "application" for c in bridges["redundant"]), "seul un acquis en application est à ne pas réexpliquer")
        need(not set(bridges["redundant"]) & set(bridges["preferred"]), "explicitation à la fois voulue et superflue")


# --------------------------------------------------------------------------
# Séparation des lots
# --------------------------------------------------------------------------

def words(text: str) -> list:
    plain = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"[a-z0-9]+", "".join(c for c in plain if not unicodedata.combining(c)))


def ngrams(text: str, n: int = NGRAM) -> set:
    w = words(text)
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def texts(items: list) -> list:
    """Textes visibles par un modèle ; jamais les annotations."""
    out = []
    for item in items:
        if "message" in item:
            out += [item["message"], *(content for _, content in item["context_turns"])]
        else:
            out += [item["stimulus"]["visible_content"], *item["supports"], *(c["text"] for c in item["contributions"])]
            out += [t["text"] for t in item["stimulus"].get("portfolio_context", {}).get("theses", ())]
    return out


def overlap(left: list, right: list) -> set:
    grams = lambda side: set().union(*(ngrams(t) for t in side)) if side else set()  # noqa: E731
    return grams(left) & grams(right)


def shared_entities(left: list, right: list) -> set:
    names = lambda side: {e for i in side for e in i["entities"]}  # noqa: E731
    blob = lambda side: " " + " ".join(" ".join(words(t)) for t in texts(side)) + " "  # noqa: E731
    found = names(left) & names(right)
    found |= {n for n in names(left) if f" {' '.join(words(n))} " in blob(right)}
    return found | {n for n in names(right) if f" {' '.join(words(n))} " in blob(left)}


def separation_report() -> dict:
    """Vide = aucune fuite détectée. Ne détecte ni paraphrase ni idée commune."""
    side = {lot: load("evaluation", lot, offline_control=True) + load("personalization", lot, offline_control=True)
            for lot in (TUNING, FINAL)}
    exposed = [p.read_text(encoding="utf-8") for folder in ("core", "tests/demo_f2")
               for p in sorted((REPO / folder).rglob("*.py"))]
    exposed_grams = set().union(*(ngrams(t) for t in exposed))
    second = second_lot()["items"]
    leaks = {"second_lot_ngrams": sorted(overlap(texts(second), texts(side[TUNING]) + texts(side[FINAL])) | (
                 set().union(*(ngrams(t) for t in texts(second))) & exposed_grams)),
             "second_lot_entities": sorted(shared_entities(second, side[TUNING]) | shared_entities(second, side[FINAL])),
             "tuning_final_ngrams": sorted(overlap(texts(side[TUNING]), texts(side[FINAL]))),
             "tuning_final_entities": sorted(shared_entities(side[TUNING], side[FINAL])),
             "final_seen_in_prompts_or_simulators": sorted(
                 set().union(*(ngrams(t) for t in texts(side[FINAL]))) & exposed_grams)}
    return {k: v for k, v in leaks.items() if v}


# --------------------------------------------------------------------------
# Empreintes
# --------------------------------------------------------------------------

# Aides de test dont le moteur de la phase 1B se sert (final/moteur.py).
ENGINE_HELPERS = ("pg_guard", "test_longitudinal_service", "test_migration_0002_analysis_sessions",
                  "test_migration_0005_cognitive_support_traces", "test_observation_service")


def _digest(paths) -> str:
    h = hashlib.sha256()
    for path in sorted(paths):
        h.update(path.relative_to(REPO).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def fingerprints(phase: str | None = None) -> dict:
    """corpus : cas et annotations du pilote et du lot final ; criteria ; bench : code et configuration du
    banc, second lot de réglage, workflow qui l'exécute et dépendances ; pipeline : tout core/ (prompts canoniques et validateurs compris).
    Contrôle ciblé : aussi son plan (cible) et le scellé du lot historique (final), dont il rejoue des cas.
    Phases finales : aussi le scellé du corpus consolidé (final) et, pour la 1B, celui des attentes des parcours (parcours) ;
    chacun est vérifié avant d'être rendu."""
    bench = [*HERE.glob("*.py"), *HERE.glob("final/*.py"), *HERE.glob("final/*.json"), HERE / "lot_2/cible.py", HERE / "lot_2/comparaison.py", HERE / "operations_demandees.json", *SECOND.glob("*.json"), HERE / "config.json",
             REPO / ".github/workflows/ci.yml", REPO / "ci/requirements-ci.txt", REPO / "ci/start_postgres.sh",
             *(REPO / "tests" / f"{name}.py" for name in ENGINE_HELPERS)]
    prints = {"corpus": _digest(CORPUS.glob("*.json")), "criteria": _digest([HERE / "criteria.json"]), "bench": _digest(bench),
              "pipeline": _digest((REPO / "core").rglob("*.py"))}
    if phase == "cible":
        prints["cible"] = _digest([HERE / "lot_2/controle_cible.json"])
    if phase in ("cible", "1A", "1B"):
        from tests.qualification_j4b.final import lot
        prints["final"] = lot.seal()["empreinte"]
    if phase == "1B":
        from tests.qualification_j4b.final import parcours
        prints["parcours"] = parcours.verify()["empreinte"]
    return prints
