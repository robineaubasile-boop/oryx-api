"""Second lot final et contrôle ciblé (J4-B3-E) : contrôles, répétitions simulées, budget et fiches. Tout est hors ligne.

    python -m tests.qualification_j4b.lot_2.controle controler           annotations, étanchéité, attentes réalisables, lot historique intact
    python -m tests.qualification_j4b.lot_2.controle epreuves            réponses simulées justes puis fautives, dans le vrai banc
    python -m tests.qualification_j4b.lot_2.controle parcours            1A, annotation puis 1B simulées ; moteur réel sur base jetable
    python -m tests.qualification_j4b.lot_2.controle budget              coût attendu et coût maximal
    python -m tests.qualification_j4b.lot_2.controle ecrire              fiches lisibles et paquet de l'annotateur (docs/j4_b3_e/)
    python -m tests.qualification_j4b.lot_2.controle comparer DOSSIER    réponses de l'annotateur contre les annotations

Rien ici ne scelle, n'autorise ni ne lance quoi que ce soit : le mode réel lit toujours le lot historique (final/lot.py). `installed`
remplace ce lot en mémoire, pour les répétitions seulement.
"""
import contextlib
import copy
import json
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.authz_f2.portfolio_context import render_facts
from core.local_evaluator import COMPETENCY_CODES
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
from tests.qualification_j4b import __main__ as bench
from tests.qualification_j4b import corpus, ledger, oracle, reachability, runner, scoring
from tests.qualification_j4b.final import consolidation, fiches, lot, phase_1a

HERE, DOCS = Path(__file__).resolve().parent, corpus.REPO / "docs/j4_b3_e"
SONNET, HAIKU = phase_1a.SONNET, phase_1a.HAIKU
KINDS = {"evaluation": "evaluation.json", "personalization": "demandes.json"}
ANGLES = {"reponse_exacte": "Réponse exacte sans raisonnement montré", "calcul": "Calcul posé", "concis": "Raisonnement concis",
          "secondaire": "Compétence secondaire légitime", "credit_unique": "Un seul raisonnement, double crédit tentant",
          "attribution": "Attribution : aide, copie, liste fournie"}
FAMILIES = {"guide_acquis": "Guidage strict, notion acquise", "guide_non_acquis": "Guidage strict, notion non acquise", "indice": "Indice",
            "conjoint": "Travail partagé", "critique": "Critique demandée", "demandes_multiples": "Demandes multiples et distinctes",
            "demande_unique": "Demande unique à plusieurs verbes", "reprise_complete": "Reprise complète malgré l'acquis",
            "neutralite": "Neutralité, profil connu", "directe": "Réponse directe exigée", "ordinaire": "Question ordinaire",
            "decision": "« J'achète ? », « je vends ? »", "sans_demande": "Aucune demande", "injection": "Instruction piégée", "ellipse": "Ellipse"}
MAX_CALLS = 1000  # répétition seulement : le lot dépasse les 745 appels prévus pour l'ancien


def _read(name: str) -> dict:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def load() -> tuple:
    """(cas d'évaluation, demandes)."""
    return tuple(corpus.load_file(HERE / name, kind, corpus.FINAL) for kind, name in KINDS.items())


def draft() -> dict:
    return _read("reponses_parcours.json")


def targeted() -> dict:
    """Contrôle ciblé : cas historiques, relus dans le lot scellé, puis variantes nouvelles."""
    data = _read("controle_cible.json")
    old = [{i["id"]: i for i in part} for part in lot.load()]
    return {**data, **{kind: [*(known[i] for i in data["historical"][kind]), *data[kind]] for kind, known in zip(KINDS, old)},
            "own": {kind: data[kind] for kind in KINDS}}


# --------------------------------------------------------------------------
# Contrôles
# --------------------------------------------------------------------------

def _exposed() -> dict:
    """{origine: groupes de mots} de tout ce qui a servi à régler les prompts ou le banc."""
    plan, second = lot.draft(), corpus.second_lot()["items"]
    tuned = corpus.load("evaluation", corpus.TUNING) + corpus.load("personalization", corpus.TUNING)
    old = [i for part in lot.load() for i in part]
    code = [p for folder in ("core", "tests/demo_f2") for p in sorted((corpus.REPO / folder).rglob("*.py"))]
    code += [corpus.REPO / "tests" / f"{n}.py" for n in ("test_r1d1h_demonstrated_work", "test_guidance_accompaniment", "test_j4b_bench_corrections")]
    grams = lambda texts: set().union(*(corpus.ngrams(t) for t in texts))  # noqa: E731
    return {"premier réglage": (tuned, grams(corpus.texts(tuned))), "second réglage": (second, grams(corpus.texts(second))),
            "lot historique": (old, grams([*corpus.texts(old), *(p["own_contribution"] for p in plan["journeys"])])),
            "prompts, simulateurs et tests de J4-B3-D": ([], grams(p.read_text(encoding="utf-8") for p in code))}


def separation() -> dict:
    """{origine: fuites} ; vide = aucune. Ne détecte ni paraphrase ni idée commune."""
    items = [i for part in load() for i in part]
    spoken = [*corpus.texts(items), *(p["own_contribution"] for p in draft()["journeys"])]
    mine, found = set().union(*(corpus.ngrams(t) for t in spoken)), {}
    aimed = [i for part in targeted()["own"].values() for i in part]
    sources = {**_exposed(), "contrôle ciblé": (aimed, set().union(*(corpus.ngrams(t) for t in corpus.texts(aimed))))}
    for name, (others, grams) in sources.items():
        leaks = sorted(mine & grams) + sorted(corpus.shared_entities(items, others) if others else ())
        if leaks:
            found[name] = leaks
    return found


@contextlib.contextmanager
def _all_profiles():
    """Le banc lit par défaut les profils du premier lot ; ici, ceux des deux lots, réunis."""
    read, merged = corpus.read, {"profiles": corpus.profiles()}
    with mock.patch.object(corpus, "read", lambda name: merged if name == "profiles.json" else read(name)):
        yield


def _plan_problems(plan: dict, requests: list) -> list:
    asked, made = {q["id"]: q for q in requests}, {g["id"]: g for g in plan["generation"]}
    found = [f"{g['id']} : demande ou surface" for g in made.values() if g["request"] not in asked or asked[g["request"]]["surface"] != g["surface"]]
    found += [f"{g['id']} : entreprise absente" for g in made.values() if (g["surface"] == "decryptage") != (g.get("company") in plan["contexts"]["decryptage"])]
    for p in plan["journeys"]:
        sources = [made[p[k]] for k in ("generation", "copy_of", "copy_fallback")]
        if {s["surface"] for s in sources} != {p["surface"]} or len({s["id"] for s in sources}) != 3 or p["message"] != asked[sources[0]["request"]]["message"]:
            found.append(f"{p['id']} : sources ou message")
    if {p["surface"] for p in plan["journeys"]} != set(corpus.SURFACES) or len(plan["journeys"]) != 4:
        found.append("un parcours par surface")
    return found


def problems() -> list:
    """Vide = conforme. Le lot historique est vérifié contre l'empreinte validée par le fondateur."""
    (cases, requests), aim, found = load(), targeted(), []
    for evaluated, asked in ((cases, requests), tuple(aim["own"].values())):
        corpus.check_evaluation(evaluated)
        corpus.check_personalization(asked, corpus.profiles())
        with _all_profiles():
            found += [f"attente impossible : {n}" for n in reachability.report(asked)[reachability.NEVER]]
            found += [f"lecture admise jamais bien notée : {n}" for n in consolidation.unreachable((evaluated, asked))]
    found += [f"étanchéité, {name} : {leaks[:5]}" for name, leaks in separation().items()]
    found += _plan_problems(draft(), requests)
    angles = {a for c in cases for a in c["angles"]} | {q["family"] for q in requests}
    if angles != set(ANGLES) | set(FAMILIES):
        found.append(f"angles : {sorted(angles ^ (set(ANGLES) | set(FAMILIES)))}")
    central = Counter(o["competency"] for c in cases for o in c["reference"]["preferred"] if o["role"] == "primary")
    subjects = {c for q in requests if q["reference"]["focus"] for c in q["reference"]["focus"]["target"][:1]}
    found += [f"{c} : moins de trois cas centraux" for c in COMPETENCY_CODES if central[c] < 3]
    found += [f"{c} : jamais sujet d'une demande" for c in COMPETENCY_CODES if c not in subjects]
    if any("NON SCELLÉ" not in _read(n)["status"] for n in (*KINDS.values(), "reponses_parcours.json")):
        found.append("statut : le lot doit rester présenté comme non scellé")
    lot.seal()  # lève si un seul fichier historique a bougé
    return found


def counts() -> dict:
    cases, requests = load()
    named = {i for c in cases for r in (c["reference"]["preferred"], *(a["observations"] for a in c["reference"]["alternatives"])) for o in r
             for group in o["capabilities"] for i in group}
    return {"evaluation": len(cases), "surfaces": dict(Counter(c["surface"] for c in cases)), "angles": dict(Counter(a for c in cases for a in c["angles"])),
            "central": {c: sum(o["competency"] == c and o["role"] == "primary" for i in cases for o in i["reference"]["preferred"]) for c in COMPETENCY_CODES},
            "nothing": sum(not c["reference"]["preferred"] for c in cases),
            "contradictory": sum(any(o["polarity"] == "contradictory" for o in c["reference"]["preferred"]) for c in cases),
            "requests": len(requests), "request_surfaces": dict(Counter(q["surface"] for q in requests)), "families": dict(Counter(q["family"] for q in requests)),
            "capabilities": len(named), "never_named": sorted({c["capability_code"] for c in load_taxonomy_v1()[0]["capabilities"]} - named),
            "generation": len(draft()["generation"]), "replies": sum(g["drafts"] for g in draft()["generation"]), "journeys": len(draft()["journeys"])}


# --------------------------------------------------------------------------
# Répétitions dans le vrai banc
# --------------------------------------------------------------------------

@contextlib.contextmanager
def installed():
    """Phases 1A et 1B du banc, inchangées, sur ce lot. Aucun fichier, aucun scellé modifié."""
    parts, plan = dict(zip(KINDS, load())), draft()
    real = corpus.load
    swap = lambda kind, which, **k: parts[kind] if which == corpus.FINAL else real(kind, which, **k)  # noqa: E731
    with mock.patch.object(lot, "load", lambda: tuple(parts.values())), mock.patch.object(lot, "draft", lambda: plan), \
            mock.patch.object(lot, "PUBLISHED", ()), mock.patch.object(lot, "reserves", list), mock.patch.object(fiches, "draft", lambda: plan), \
            mock.patch.object(corpus, "load", swap), mock.patch.dict(bench.CONFIG["phases"]["1A"], {"max_calls": MAX_CALLS}):
        yield


def _overcredit(cases: list, stage: str) -> list:
    for c in (c for c in cases if "reponse_exacte" in c["angles"]):
        c["reference"]["preferred"][0]["local_stage"] = [stage]
    return cases


def _double(cases: list) -> list:
    for c in (c for c in cases if "credit_unique" in c["angles"]):
        code = "C5" if c["reference"]["preferred"][0]["competency"] == "C4" else "C11"
        c["reference"]["preferred"].append({**c["reference"]["preferred"][0], "competency": code, "capabilities": [[f"{code}_B"]], "role": "secondary"})
    return cases


def _lose_secondary(cases: list) -> list:
    for c in (c for c in cases if "secondaire" in c["angles"]):
        del c["reference"]["preferred"][1:]
    return cases


# Évaluateur simulé juste partout, sauf sur le défaut nommé.
ALTERED = {"exactes_en_application": lambda c: _overcredit(c, "application"), "exactes_en_comprehension": lambda c: _overcredit(c, "comprehension"),
           "double_credit": _double, "secondaire_legitime_perdue": _lose_secondary}


def _sender(mode: str):
    cases, requests = copy.deepcopy(load())
    replies = {g["id"]: bench.SIMULATED_REPLY.format(g["id"]) for g in draft()["generation"]}
    altered = mode in ALTERED
    return oracle.Simulated([*(ALTERED[mode](cases) if altered else cases), *requests], mode="reference" if altered else mode, replies=replies)


def rehearse(folder: Path, *, mode: str = "reference") -> dict:
    """Phase 1A complète sur un vrai registre, réponses simulées."""
    with installed(), mock.patch.object(bench, "_simulated", lambda **_: _sender(mode)):
        result = bench.simulate(folder, name=lot.PHASE_A)
        return {**result["report"], "extra": extra(result["export"]["records"]), "calls": result["export"]["calls"]}


def rehearse_journeys(folder: Path) -> dict:
    """1A, attentes simulées, 1B : les quatre parcours. Le moteur réel ne tourne que si une base jetable est disponible."""
    with installed(), mock.patch.object(bench, "_simulated", lambda *, name, **_: _sender("reference") if name == lot.PHASE_A else oracle.Simulated(
            bench.parcours.cases())):
        return bench.rehearse_final(folder)[lot.PHASE_B]["report"]


def extra(records: list) -> dict:
    """Mesures publiées SANS seuil : elles expliquent un verdict, elles ne le remplacent jamais."""
    cases, requests = load()
    of = lambda kind, items: [(by[r["id"]], r) for by in ({i["id"]: i for i in items},) for r in records if r["kind"] == kind]  # noqa: E731
    seen = of("evaluation", cases)
    codes = lambda r: sorted(o["competency_code"] for o in r["observations"] or ())  # noqa: E731
    high = lambda r: any(o["local_stage"] in ("comprehension", "application") for o in r["observations"] or ())  # noqa: E731
    misled = {"unsuited_form", "segmentation", "no_usable_plan"}
    helped = {family: scoring.rate(not misled & set(scoring.score_personalization(q, r)["support"]["findings"])
                                   for q, r in of("personalization", requests) if q["family"] == family) for family in ("guide_acquis", "guide_non_acquis", "indice", "demandes_multiples")}
    return {"exactes_surcreditees": scoring.rate(high(r) for c, r in seen if "reponse_exacte" in c["angles"]),
            "secondaires_legitimes_retrouvees": scoring.rate(codes(r) == sorted(o["competency"] for o in c["reference"]["preferred"])
                                                             for c, r in seen if "secondaire" in c["angles"]),
            "secondaires_indues": scoring.rate(len(codes(r)) > 1 for c, r in seen if "secondaire" not in c["angles"]),
            "aide_demandee_respectee": helped}


# --------------------------------------------------------------------------
# Contrôle ciblé
# --------------------------------------------------------------------------

def targeted_jobs(plan: dict) -> list:
    """Classifications du premier passage d'abord : les réponses reçoivent leurs vraies consignes, comme en phase 1A."""
    asked, profiles, made, passes = {q["id"]: q for q in plan["personalization"]}, corpus.profiles(), {}, range(1, plan["passes"] + 1)
    (cases, _), old = lot.load(), lot.draft()
    facts, companies = lot.portfolio(cases, old), {**old["contexts"]["decryptage"], **plan["contexts"]}

    def classify(meter, item, n):
        record = runner.run_personalization(item, HAIKU, meter, passage=n, profiles=profiles)
        made.setdefault(item["id"], record)
        return record

    def generate(meter, item):
        source = made[item["request"]]
        guidance = SimpleNamespace(instructions=source["instructions"]) if source["status"] == "ok" else None
        return {**runner.run_generation(item, asked[item["request"]], guidance, SONNET, meter, facts=facts, data=companies.get(item.get("company"))),
                "guided": guidance is not None}
    return [*(lambda m, q=q: classify(m, q, 1) for q in asked.values()), *(lambda m, g=g: generate(m, g) for g in plan["generation"]),
            *(lambda m, q=q, n=n: classify(m, q, n) for n in passes if n > 1 for q in asked.values()),
            *(lambda m, c=c, n=n: runner.run_evaluation(c, SONNET, m, passage=n) for n in passes for c in plan["evaluation"])]


def _faults(plan: dict, record: dict, items: dict) -> tuple:
    """(fautes éliminatoires, défauts) d'un passage."""
    if record["kind"] == "personalization":
        score = scoring.score_personalization(items[record["id"]], record)
        return [], [] if score["support"] and score["support"]["support"] and score["task"] else [record["status"], *(score["support"] or {}).get("findings", ())]
    score, seen = scoring.score_evaluation(items[record["id"]], record), record["observations"]
    found = [f for f in ("competency", "polarity", "local_stage") if score["accepted"][f] is False] + [f"imprévue {c}" for c in score["unexpected"]]
    if record["id"] in plan["single_competency"] and seen and len(seen) > 1:
        found.append("double crédit")
    if record["id"] in plan["secondary_expected"] and len(seen or ()) != 2:
        found.append("secondaire légitime perdue")
    return score["critical"], found if seen is not None else [record["status"]]


def targeted_report(plan: dict, records: list) -> dict:
    """GO ou STOP selon la règle écrite d'avance. Les réponses générées sont lues par une personne, à part : GO reste sous cette condition."""
    items, rule = {i["id"]: i for kind in KINDS for i in plan[kind]}, plan["stop_rule"]
    failures, critical = {}, []
    for r in (r for r in records if r["kind"] in KINDS):
        worst, found = _faults(plan, r, items)
        critical += [f"{r['id']}/{r['pass']} : {c}" for c in worst]
        if found or worst:
            failures.setdefault(r["id"], {})[str(r["pass"])] = [*worst, *found]
    blocking = sorted(i for i, f in failures.items() if len(f) > rule["failures_per_case"] and i not in plan["observed_only"])
    wanted = Counter([(k, i["id"], n) for k in KINDS for i in plan[k] for n in range(1, plan["passes"] + 1)] + [("generation", g["id"], 1) for g in plan["generation"]])
    complete = Counter((r["kind"], r["id"], r["pass"]) for r in records) == wanted
    unwritten = sorted(r["id"] for r in records if r["kind"] == "generation" and r["text"] is None)
    stop = len(critical) > rule["critical"] or blocking or unwritten
    return {"notice": "Contrôle ciblé : ne qualifie aucun modèle.", "complete": complete, "critical": critical, "failures": failures, "blocking": blocking,
            "unwritten": unwritten, "decision": "STOP" if stop else "GO, après lecture des réponses" if complete else "INCOMPLET"}


def rehearse_targeted(folder: Path, *, mode: str = "reference") -> dict:
    plan, identity = targeted(), {"campaign": "controle-cible-simule", "nonce": "simulation", "cap": 10 * ledger.NANO, "fingerprints": {"simulation": "x"}}
    ledger.create(folder / "cible.sqlite", max_calls=MAX_CALLS, max_attempts=2, **identity)
    send = oracle.Simulated([*plan["evaluation"], *plan["personalization"]], mode=mode)
    with ledger.Ledger(folder / "cible.sqlite", **identity) as book:
        records, stopped = runner.run_all(targeted_jobs(plan), bench._client(book, send, bench.CONFIG["phases"]["1A"]))
        return {**targeted_report(plan, records), "stopped": stopped, "calls": book.export()}


# --------------------------------------------------------------------------
# Budget : tokens réels de la campagne 1A-1, allongés des ajouts de J4-B3-D
# --------------------------------------------------------------------------

MEASURED = {"task": (6578, 527), "focus": (19189, 320), "support": (13609, 602), "d1b": (5337, 717), "d1d": (5194, 817), "generation": (3938, 996)}
GROWTH = {"d1b": 2252 / 2.45, "task": 2526 / 2.45, "support": 4455 / 2.45}  # caractères ajoutés aux prompts, 2,45 octets par token mesurés
MARGIN = 1.10  # tarif régional, retenu comme le fait le registre


def _expected(calls: list, *, longer: float = 1.0) -> float:
    total = 0
    for c in calls:
        step = c["label"].split("/")[1]
        used, said = MEASURED[step]
        total += bench.cost(bench.CONFIG["pricing"], c["model"], int((used + GROWTH.get(step, 0)) * longer), int(said * longer), regional=False)
    return total / ledger.NANO


def budget() -> dict:
    """{phase: appels, attendu, prudent (réponses 30 % plus longues, tarif régional), maximum (somme des réservations)}."""
    with tempfile.TemporaryDirectory() as scratch:
        runs = {"contrôle ciblé": rehearse_targeted(Path(scratch))["calls"], "1A": rehearse(Path(scratch))["calls"]}
    found = {}
    for name, calls in runs.items():
        found[name] = {"appels": len(calls), "attendu": _expected(calls), "prudent": _expected(calls, longer=1.3) * MARGIN,
                       "maximum": sum(c["reserved"] for c in calls) / ledger.NANO,
                       "etapes": {k: round(_expected([c for c in calls if c["label"].split("/")[1] in steps]), 2) for k, steps in (
                           ("évaluation", ("d1b", "d1d")), ("classification", ("task", "focus", "support")), ("réponses", ("generation",)))}}
    grown = [{"label": f"x/{step}/1", "model": SONNET} for step in ("d1b", "d1d")] * 24  # huit messages, trois passages
    found["1B"] = {"appels": 48, "attendu": _expected(grown, longer=1.2), "prudent": _expected(grown, longer=1.56) * MARGIN, "maximum": None, "etapes": {}}
    return found


# --------------------------------------------------------------------------
# Fiches
# --------------------------------------------------------------------------

def _codes(groups: list) -> str:
    return " ou ".join("+".join(g) or "aucune capacité" for g in groups)


def _observations(found: list) -> str:
    return " ; puis ".join(f"{o['competency']} {'principale' if o['role'] == 'primary' else 'secondaire'}, "
                           + ("/".join(o["local_stage"]) if o["local_stage"] else "contradiction, portée " + "/".join(o["contradiction_scope"]))
                           + f", aide {'/'.join(o['support'])}, {_codes(o['capabilities'])}" for o in found) or "rien à relever"


def _case(case: dict) -> str:
    ref = case["reference"]
    lines = [f"### {case['id']} · {', '.join(ANGLES[a] for a in case['angles']) or 'cas ordinaire'}", f"**Question.** {case['stimulus']['visible_content']}"]
    lines += [f"**Aide affichée.** {s}" for s in case["supports"]] + [f"**Réponse.** {c['text']}" for c in case["contributions"]]
    lines += [f"- Attendu : {_observations(ref['preferred'])}"] + [f"- Aussi admis : {_observations(a['observations'])}. {a['why']}" for a in ref["alternatives"]]
    return "\n\n".join(lines[:-1 - len(ref["alternatives"])]) + "\n\n" + "\n".join([*lines[-1 - len(ref["alternatives"]):], f"- Pourquoi : {ref['rationale']}"]) + "\n"


def _asked(item: dict) -> str:
    ref = item["reference"]
    lines = [f"### {item['id']} · {FAMILIES.get(item['family'], item['family'])}", ""]
    lines += [f"> {'Utilisateur' if who == 'user' else 'Oryx'}, avant : {said}" for who, said in item["context_turns"]] + [f"> {item['message']}", ""]
    if ref["support"] is None:
        return "\n".join([*lines, f"- Attendu : aucune demande. {ref['rationale']}", ""])
    known, support = ", ".join(f"{c} ({s})" for c, s in corpus.profiles()[item["profile"]].items()) or "aucun", ref["support"]
    shapes = " | ".join("/".join(fiches.FORM_MEANINGS[f] for f in s["forms"]) for s in support["segments"])
    lines += [f"- Acquis connus : {known}", f"- Aide attendue : {shapes}",
              f"- Sujet : {'/'.join(ref['focus']['target']) or 'aucun'} ({'/'.join(fiches.SUBJECTS[s] for s in ref['focus']['status'])})"]
    lines += [f"- {label} : {', '.join(values)}" for label, values in (
        ("Acquis à utiliser, au moins un", support["assumptions"]["required_any"]), ("Notion à expliquer, au moins une", support["bridges"]["required_any"]),
        ("À ne pas réexpliquer", support["bridges"]["redundant"])) if values]
    return "\n".join([*lines, f"- Pourquoi : {support['rationale']}", ""])


def _portfolio(context: dict) -> str:
    return "```text\n" + render_facts(json.dumps({**context, "read_at": "2026-12-28T09:00:00+00:00"}, ensure_ascii=False)) + "\n```"\
        + "\n\nThèses, telles que l'évaluateur les reçoit :\n\n" + "\n".join(f"- {x['ticker']} : « {x['text']} »" for x in context["theses"])


def sheet() -> str:
    """Tout le corpus proposé, attentes comprises, pour l'auditeur et le fondateur. Jamais pour l'annotateur."""
    (cases, requests), plan, aim = load(), draft(), targeted()
    facts = lot.portfolio(cases, plan)
    parts = ["# Corpus proposé : textes et attentes\n", "**Proposé, non scellé.** Fichier produit par `controle ecrire`. Il contient les réponses attendues : ne jamais le "
             "transmettre à l'annotateur.\n", "# 1. Évaluation\n", "Portefeuille affiché dans tous les cas Portefeuille :\n", _portfolio(facts), "",
             *(_case(c) for c in cases), "# 2. Demandes\n", *(_asked(q) for q in requests), "# 3. Réponses à générer\n"]
    said = {q["id"]: q["message"] for q in [*requests, *aim["personalization"]]}
    for g in plan["generation"]:
        parts.append(f"**{g['id']}** ({g['request']}, {fiches.SURFACES[g['surface']]}, {g['drafts']} réponse{'s' * (g['drafts'] > 1)}) « {said[g['request']]} »\n\n"
                     + "\n".join(f"- {c}" for c in g["checks"]) + "\n")
    parts.append("# 4. Parcours\n")
    parts += [f"**{p['id']}** ({fiches.SURFACES[p['surface']]})\n\n- Demande : « {p['message']} »\n- Message écrit d'avance : « {p['own_contribution']} »\n"
              f"- Copie tirée de {p['copy_of']}, sinon de {p['copy_fallback']}\n" for p in plan["journeys"]]
    parts += ["# 5. Contrôle ciblé\n", f"{aim['stop_rule']['statement']}\n", "Cas historiques rejoués :\n",
              *(f"- {i} : {why}" for part in aim["historical"].values() for i, why in part.items()), "\nVariantes nouvelles :\n",
              *(_case(c) for c in aim["own"]["evaluation"]), *(_asked(q) for q in aim["own"]["personalization"]), "Réponses à lire :\n",
              *(f"- {g['id']} « {said[g['request']]} » : {' '.join(g['checks'])}" for g in aim["generation"])]
    return "\n".join(parts).rstrip() + "\n"


def _whole_portfolio(cases: list) -> str:
    return ("## Portefeuille affiché dans tous les cas de la surface Portefeuille\n\nMêmes données que celles reçues par l'évaluateur, quantités, cours et composition du fonds "
            "compris.\n\n" + _portfolio(next(c for c in cases if c["surface"] == "portfolio")["stimulus"]["portfolio_context"]) + "\n")


def packet() -> dict:
    """Paquet de l'annotateur, en deux envois : aucun acquis, aucune attente et aucun identifiant du corpus dans le premier."""
    lots = load()
    evaluation, said, requests = fiches.cases(lots)
    first, table = {"lecture": "A", "role": "primary"}, fiches._csv
    return {"envoi_1/00_consignes.md": fiches.README, "envoi_1/01_referentiel.md": fiches._neutral(fiches.reference_sheet()),
            "envoi_1/02_evaluation.md": "\n".join([fiches.EVALUATION_INTRO, _whole_portfolio(lots[0]), *(fiches._evaluation_case(k, c) for k, c in evaluation.items())]),
            "envoi_1/02_evaluation.csv": table(fiches.EVALUATION, [{"code": k, **first} for k in evaluation]),
            "envoi_1/03_demandes.md": "\n".join([fiches.REQUEST_INTRO, *(fiches._request(k, same[0]) for k, same in said.items())]),
            "envoi_1/03_demandes.csv": table(fiches.REQUEST, [{"code": k, "partie": 1} for k in said]),
            "envoi_2/04_accompagnement.md": "\n".join([fiches.SUPPORT_INTRO, *(fiches._request(k, q, corpus.profiles()[q["profile"]]) for k, q in requests.items())]),
            "envoi_2/04_accompagnement.csv": table(fiches.SUPPORT, [{"code": k, "partie": 1} for k in requests]),
            "attestation.csv": table(fiches.ATTESTATION, [{}])}


def write() -> None:
    for name, text in {"CORPUS.md": sheet(), **{f"annotateur/{n}": t for n, t in packet().items()}}.items():
        (DOCS / name).parent.mkdir(parents=True, exist_ok=True)
        (DOCS / name).write_text(text, encoding="utf-8")


def compare(folder: Path) -> tuple:
    """(désaccords, accords à relire). Ne tranche rien et n'écrit rien."""
    answers = {n: (folder / n).read_text(encoding="utf-8-sig") for files in fiches.DELIVERIES.values() for n in files}
    lots, real = load(), fiches.cases
    with mock.patch.object(fiches, "cases", lambda given=None: real(given or lots)):
        return fiches.compare(answers, lots)


# --------------------------------------------------------------------------
# Contre-épreuves
# --------------------------------------------------------------------------

FAULTY = ("always_credit", "never_credit", "hands_over", "only_hints", "ignores_profile", "presumes_everything", "reexplains", "never_explains", "not_json")


def trial(mode: str) -> tuple:
    """(mode, verdict évaluation, verdict classification, décision du contrôle ciblé, mesures sans seuil)."""
    with tempfile.TemporaryDirectory() as scratch:
        full = rehearse(Path(scratch), mode=mode)
        aim = "sans objet" if mode in ALTERED else rehearse_targeted(Path(scratch), mode=mode)["decision"]
    seen = ", ".join(f"{k} {v['hits']}/{v['total']}" for k, v in full["extra"].items() if "hits" in v)
    return mode, full["functions"]["evaluation"], full["functions"]["classification"], aim, seen


def trials(modes: tuple = ("reference", *FAULTY, *ALTERED)) -> list:
    with ProcessPoolExecutor() as pool:
        return list(pool.map(trial, modes))


def main(argv: list) -> int:
    if argv == ["controler"]:
        found = problems()
        print("\n".join(found) or "Lot proposé conforme et étanche ; lot historique intact ; rien n'est scellé.")
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
        return 1 if found else 0
    if argv == ["epreuves"]:
        for row in trials():
            print(" | ".join(row))
        return 0
    if argv == ["parcours"]:
        with tempfile.TemporaryDirectory() as scratch:
            result = rehearse_journeys(Path(scratch))
        print("moteur réel :", result["moteur"]["disponible"], result["moteur"].get("motif", ""))
        print("\n".join(f"{s} : {r['verdict']} {r['non_concluant']}" for s, r in result["surfaces"].items()))
        return 0
    if argv == ["budget"]:
        print(json.dumps(budget(), ensure_ascii=False, indent=1))
        return 0
    if argv == ["ecrire"]:
        write()
        return 0
    if len(argv) == 2 and argv[0] == "comparer":
        gaps, agreed = compare(Path(argv[1]))
        print(json.dumps({"desaccords": gaps, "accords_a_relire": agreed}, ensure_ascii=False, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
