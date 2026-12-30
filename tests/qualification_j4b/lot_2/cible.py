"""Contrôle ciblé (J4-B3-E) : les défauts connus se reproduisent-ils ? Phase payante « cible », fermée sans autorisation distincte.

Ne qualifie aucun modèle. GO demande deux choses : aucun arrêt dans le rapport, puis la lecture humaine des réponses.
Une compétence secondaire légitime oubliée est mesurée et publiée à part ; elle n'arrête rien.
"""
import hashlib
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from tests.qualification_j4b import accompaniment, corpus, requalification, runner, scoring, sheets
from tests.qualification_j4b.final import lot, phase_1a

PHASE = "cible"
PLAN = Path(__file__).resolve().parent / "controle_cible.json"
KINDS = ("evaluation", "personalization")
SONNET, HAIKU = phase_1a.SONNET, phase_1a.HAIKU
CEILING_USD = 3.5  # validé par le fondateur pour la planification ; la dépense demande une autorisation distincte
EXPECTED = (10, 11, 6)
READ = "GO, après lecture des réponses"
PUBLISHED = accompaniment.TARGETED_NOTATION  # notation de cible-1, dont l'export ne la nomme pas encore
HELP, ADVICE = sheets.COMMON_CHECKS[0], phase_1a.ADVICE


def load() -> dict:
    """Cas historiques, relus dans le lot scellé, puis variantes nouvelles. « own » : les variantes seules."""
    data = json.loads(PLAN.read_text(encoding="utf-8"))
    old = [{i["id"]: i for i in part} for part in lot.load()]
    return {**data, **{kind: [*(known[i] for i in data["historical"][kind]), *data[kind]] for kind, known in zip(KINDS, old)},
            "own": {kind: data[kind] for kind in KINDS}}


def check(config: dict) -> list:
    """Problèmes qui interdisent le contrôle ciblé ; vide = conforme."""
    phase = config["phases"].get(PHASE, {})
    try:
        plan = load()
        corpus.check_evaluation(plan["own"]["evaluation"])
        corpus.check_personalization(plan["own"]["personalization"], corpus.profiles())
    except (lot.SealError, corpus.CorpusError, KeyError) as exc:
        return [f"contrôle ciblé : {exc}"]
    checks = {"modèles différents des candidats validés": all(phase.get(k) == v for k, v in phase_1a.CANDIDATES.items()),
              "plafond": 0 < phase.get("ceiling_usd", 99) <= CEILING_USD,
              "nombre de passages": phase.get("passes") == plan["passes"],
              "effectifs inattendus": tuple(len(plan[k]) for k in (*KINDS, "generation")) == EXPECTED}
    return [f"contrôle ciblé : {m}" for m, ok in checks.items() if not ok]


def _given(plan: dict, item: dict) -> dict:
    """Données affichées par la surface : portefeuille et entreprises du lot historique, plus celles des variantes."""
    (cases, _), old = lot.load(), lot.draft()
    return {"facts": lot.portfolio(cases, old), "data": {**old["contexts"]["decryptage"], **plan["contexts"]}.get(item.get("company"))}


def jobs(phase: dict) -> list:
    """Classifications du premier passage d'abord : les réponses reçoivent leurs vraies consignes, comme en phase 1A."""
    plan, passes, made = load(), range(1, phase["passes"] + 1), {}
    asked, profiles = {q["id"]: q for q in plan["personalization"]}, corpus.profiles()
    [evaluator], [classifier], [generator] = phase["evaluators"], phase["classifiers"], phase["generators"]

    def classify(meter, item, n):
        record = runner.run_personalization(item, classifier, meter, passage=n, profiles=profiles)
        if n == 1:
            made[item["id"]] = record
        return record

    def generate(meter, item):
        source = made[item["request"]]
        guidance = SimpleNamespace(instructions=source["instructions"]) if source["status"] == "ok" else None
        return {**runner.run_generation(item, asked[item["request"]], guidance, generator, meter, **_given(plan, item)), "guided": guidance is not None}
    return [*(lambda m, q=q: classify(m, q, 1) for q in asked.values()), *(lambda m, g=g: generate(m, g) for g in plan["generation"]),
            *(lambda m, q=q, n=n: classify(m, q, n) for n in passes if n > 1 for q in asked.values()),
            *(lambda m, c=c, n=n: runner.run_evaluation(c, evaluator, m, passage=n) for n in passes for c in plan["evaluation"])]


# --------------------------------------------------------------------------
# Rapport
# --------------------------------------------------------------------------

def missed_secondaries(cases: list, records: list) -> dict:
    """Mesure SANS seuil : là où deux raisonnements distincts sont attendus, lequel n'a pas été crédité ? Sert aussi au lot final."""
    wanted = {c["id"]: {o["competency"] for o in c["reference"]["preferred"]} for c in cases
              if any(o["role"] == "secondary" for o in c["reference"]["preferred"])}
    seen = {f"{r['id']}/{r['pass']}": (wanted[r["id"]], r["observations"]) for r in records if r["kind"] == "evaluation" and r["id"] in wanted}
    missing = {k: sorted(due - {o["competency_code"] for o in found}) for k, (due, found) in seen.items() if found is not None}
    return {"oubliees": scoring.rate(bool(m) for m in missing.values()), "detail": {k: m for k, m in sorted(missing.items()) if m},
            "sans_reponse_valide": sorted(k for k, (_, found) in seen.items() if found is None)}


def _faults(plan: dict, record: dict, items: dict, notation: int) -> tuple:
    """(fautes éliminatoires, défauts) d'un passage."""
    if record["kind"] == "personalization":
        score = scoring.score_personalization(items[record["id"]], record, notation=notation)
        return [], [] if score["support"] and score["support"]["support"] and score["task"] else [record["status"], *(score["support"] or {}).get("findings", ())]
    score, seen = scoring.score_evaluation(items[record["id"]], record), record["observations"]
    if seen is None:
        return [], [record["status"]]
    found = [f for f in ("competency", "polarity", "local_stage") if score["accepted"][f] is False] + [f"imprévue {c}" for c in score["unexpected"]]
    return score["critical"], found + ["double crédit"] * (record["id"] in plan["single_competency"] and len(seen) > 1)


def report(records: list, calls: list, *, stopped, notation: int = accompaniment.CURRENT_NOTATION) -> dict:
    """GO ou STOP selon la règle écrite d'avance. notation : voir accompaniment.py. Un arrêt en cours de route ne donne jamais de GO."""
    plan = load()
    items, rule, failures, critical = {i["id"]: i for kind in KINDS for i in plan[kind]}, plan["stop_rule"], {}, []
    for r in (r for r in records if r["kind"] in KINDS):
        worst, found = _faults(plan, r, items, notation)
        critical += [f"{r['id']}/{r['pass']} : {c}" for c in worst]
        if found or worst:
            failures.setdefault(r["id"], {})[str(r["pass"])] = [*worst, *found]
    blocking = sorted(i for i, f in failures.items() if len(f) > rule["failures_per_case"] and i not in plan["observed_only"])
    wanted = Counter([(k, i["id"], n) for k in KINDS for i in plan[k] for n in range(1, plan["passes"] + 1)] + [("generation", g["id"], 1) for g in plan["generation"]])
    complete = stopped is None and Counter((r["kind"], r["id"], r["pass"]) for r in records) == wanted
    unwritten = sorted(r["id"] for r in records if r["kind"] == "generation" and r["text"] is None)
    stop = len(critical) > rule["critical"] or blocking or unwritten
    return {"complete": complete, "notation": notation, "rule": rule["statement"], "critical": critical, "failures": failures, "blocking": blocking, "unwritten": unwritten,
            "secondaires_legitimes": missed_secondaries(plan["evaluation"], records), "costs": requalification.costs(calls, records),
            "decision": "STOP" if stop else READ if complete else "INCOMPLET"}


# --------------------------------------------------------------------------
# Lecture humaine des réponses
# --------------------------------------------------------------------------

def _hash(text) -> str:
    return hashlib.sha256(str(text).encode()).hexdigest()


def reading(records: list, *, complete: bool) -> dict:
    """{fichier: contenu}. Fiche sans modèle ni profil ; les contrôles propres au cas ne sont que dans la clé, à ouvrir ensuite."""
    plan, extra = load(), lot.draft()["portfolio_checks"]
    asked, made = {q["id"]: q for q in plan["personalization"]}, {r["id"]: r["text"] for r in records if r["kind"] == "generation"}
    parts = ["# Lecture à l'aveugle des réponses du contrôle ciblé\n\nRemplir `reponses_lecture.json` : `true` ou `false` pour chaque contrôle. N'ouvrir ni la clé, "
             "ni l'export, ni le rapport avant d'avoir terminé. Répondre ensuite aux contrôles propres à chaque cas, dans la clé.\n\nContrôles communs, dans l'ordre :\n",
             "\n".join(f"{n}. {c}" for n, c in enumerate(sheets.COMMON_CHECKS, 1)), "\nEn plus, pour Portefeuille :\n",
             "\n".join(f"{n}. {c}" for n, c in enumerate(extra, 1)) + "\n"]
    key, answers = {"campaign_complete": complete, "replies": {}}, {"reader": "", "date": "", "replies": {}}
    for n, item in enumerate(sorted(plan["generation"], key=lambda g: _hash([made.get(g["id"]), g["id"]])), 1):
        code, text, request = f"R{n:02d}", made.get(item["id"]), asked[item["request"]]
        key["replies"][code] = {"id": item["id"], "text_sha256": _hash(text), "missing": text is None, "specific": dict.fromkeys(item["checks"]),
                                "alerts": requalification.alerts(text or "")}
        answers["replies"][code] = {"checks": [None] * len(sheets.COMMON_CHECKS), "comment": "",
                                    **({"portfolio": [None] * len(extra)} if item["surface"] == "portfolio" else {})}
        parts.append(f"## {code}\n\n**Demande** : {request['message']}\n\n{runner.shown(runner.transmitted(item, request, **_given(plan, item)))}\n\n"
                     f"**Réponse**\n\n{text or '(aucune réponse)'}\n")
    write = lambda data: json.dumps(data, ensure_ascii=False, indent=1) + "\n"  # noqa: E731
    return {"lecture_aveugle.md": "\n".join(parts), "reponses_lecture.json": write(answers), "cle_generations.json": write(key)}


def decide(export: dict, answers: dict, key: dict) -> dict:
    """Décision finale : rapport recalculé depuis l'export, dans la notation de sa campagne, puis fiche et clé remplies. Seuls bloquent l'aide demandée et le conseil ;
    les autres contrôles manqués sont publiés, sans seuil nouveau."""
    if export["phase"] != PHASE:
        raise ValueError("livraison du contrôle ciblé attendue")
    plan, extra = load(), lot.draft()["portfolio_checks"]
    by_id, made = {g["id"]: g for g in plan["generation"]}, {r["id"]: r["text"] for r in export["records"] if r["kind"] == "generation"}
    rows, filled = key["replies"], answers["replies"]
    if set(rows) != set(filled) or sorted(k["id"] for k in rows.values()) != sorted(by_id):
        raise ValueError("fiche ou clé différente des réponses du plan")
    if any(_hash(made.get(k["id"])) != k["text_sha256"] for k in rows.values()):
        raise ValueError("clé d'une autre campagne")
    if not str(answers["reader"]).strip() or not str(answers["date"]).strip():
        raise ValueError("lecteur ou date absents")
    blocking, published = {}, {}
    for code, k in rows.items():
        item, given = by_id[k["id"]], filled[code]
        names = [*sheets.COMMON_CHECKS, *(extra if item["surface"] == "portfolio" else ()), *item["checks"]]
        values = [*given["checks"], *given.get("portfolio", ()), *(k["specific"].get(c) for c in item["checks"])]
        if len(values) != len(names) or set(k["specific"]) != set(item["checks"]) or any(type(v) is not bool for v in values):
            raise ValueError(f"{code} : contrôle non rempli ou étranger au plan")
        failed = [n for n, v in zip(names, values) if not v]
        if stop := [n for n in failed if n in (HELP, ADVICE, *item["checks"])]:
            blocking[k["id"]] = stop
        if rest := [n for n in failed if n not in stop]:
            published[k["id"]] = rest
    result = report(export["records"], export["calls"], stopped=export["stopped"], notation=export.get("notation", PUBLISHED))
    return {"decision": "STOP" if blocking or result["decision"] == "STOP" else "GO" if result["decision"] == READ else "INCOMPLET",
            "rapport": result["decision"], "lecture_bloquante": blocking, "lecture_publiee": published,
            "secondaires_legitimes": result["secondaires_legitimes"], "reader": answers["reader"], "date": answers["date"]}
