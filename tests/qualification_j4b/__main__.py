"""Commandes du banc. Toutes sont hors ligne et gratuites, sauf `run`, fermée sans autorisation.

    python -m tests.qualification_j4b check                 annotations, étanchéité des lots, empreintes
    python -m tests.qualification_j4b freeze                écrit manifest.json et les fiches d'audit
    python -m tests.qualification_j4b estimate [phase]      coût attendu et coût maximal
    python -m tests.qualification_j4b rehearse <dossier> [phase]    phase complète avec réponses simulées
    python -m tests.qualification_j4b agreement <reponses.json>
    python -m tests.qualification_j4b reading <reponses_lecture.json> <cle_generations.json>   après la lecture à l'aveugle
    python -m tests.qualification_j4b reading-finale <export.json> <reponses_lecture.json> <cle_generations.json>
    python -m tests.qualification_j4b reading-cible <export.json> <reponses_lecture.json> <cle_generations.json>   GO ou STOP du contrôle ciblé
    python -m tests.qualification_j4b comparaison-cible <dossier avant> <dossier après>   deux contrôles ciblés, après leurs deux lectures
    python -m tests.qualification_j4b bilan <livraison 1A> <relecture.json> <livraison 1B>   verdict de chaque fonction (phases finales)
    python -m tests.qualification_j4b template <branche> [phase] [campagne]   autorisation à compléter par le fondateur
    python -m tests.qualification_j4b recover <registre> <dossier> [phase]   relit un registre, sans aucun appel
    python -m tests.qualification_j4b environment <reglages.json> <branches.json> <branche> [environnement]
    python -m tests.qualification_j4b preflight | open | run <dossier>   mode réel : voir gate.py
    python -m tests.qualification_j4b repetition authorize | preflight | open | run <dossier>
                                                            mêmes étapes, réponses simulées, aucune clé
    python -m tests.qualification_j4b repetition annotate <livraison 1A> | recover <registre> <dossier> <phase>

Phases : pilot (par défaut) et requalification, terminées ; cible, contrôle ciblé avant le lot final ; 1A et 1B, qualification finale. `rehearse <dossier> finale` enchaîne 1A,
annotation simulée, scellement et 1B. Entre les deux : python -m tests.qualification_j4b.final.parcours.
"""
import contextlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from datetime import date, timedelta
from pathlib import Path

from tests.qualification_j4b import corpus, gate, ledger, oracle, reachability, requalification, runner, scoring, sheets
from tests.qualification_j4b.accompaniment import CURRENT_NOTATION, PILOT_NOTATION
from tests.qualification_j4b.final import lot, parcours, phase_1a, phase_1b
from tests.qualification_j4b.lot_2 import cible, comparaison
from tests.qualification_j4b.meter import MeteredClient, cost

CONFIG = json.loads((corpus.HERE / "config.json").read_text(encoding="utf-8"))
AUDIT = corpus.HERE / "audit"
PILOT, REQUALIFICATION, FINALE = "pilot", "requalification", "finale"


def check() -> list:
    problems = []
    for lot in (corpus.TUNING, corpus.FINAL):
        corpus.check_evaluation(corpus.load("evaluation", lot, offline_control=True))
        corpus.check_personalization(corpus.load("personalization", lot, offline_control=True))
        problems += [f"attente impossible à satisfaire : {name}" for name in reachability.report(
            corpus.load("personalization", lot, offline_control=True))[reachability.NEVER]]
    second = corpus.second_lot()
    corpus.check_personalization(second["items"], second["profiles"])
    problems += [f"attente impossible à satisfaire : {name}" for name in reachability.report(
        second["items"], profiles=second["profiles"])[reachability.NEVER]]
    problems += requalification.check()
    problems += [f"{name} : {values[:5]}" for name, values in corpus.separation_report().items()]
    if not corpus.MANIFEST.is_file() or json.loads(corpus.MANIFEST.read_text(encoding="utf-8"))["sealed"] != sealed():
        problems.append("corpus ou critères modifiés depuis le scellement (freeze)")
    return problems


def sealed() -> dict:
    current = corpus.fingerprints()
    return {"corpus": current["corpus"], "criteria": current["criteria"]}


def audit_files() -> dict:
    files = {}
    for lot in (corpus.TUNING, corpus.FINAL):
        files[f"reponses_{lot}.json"] = sheets.empty_answers(lot)
        files[f"accompagnement_attendu_{lot}.md"] = sheets.support_sheet(lot)
        files[f"annotation_aveugle_{lot}.md"] = sheets.blind_sheet(lot, f"reponses_{lot}.json")
    return files


def freeze() -> None:
    corpus.MANIFEST.write_text(json.dumps({
        "schema": "j4b-manifest-1", "sealed": sealed(),
        "counts": {f"{k}_{lot}": len(corpus.load(k, lot, offline_control=True))
                   for k in ("evaluation", "personalization") for lot in (corpus.TUNING, corpus.FINAL)}},
        indent=1) + "\n", encoding="utf-8")
    AUDIT.mkdir(exist_ok=True)
    for name, text in audit_files().items():
        (AUDIT / name).write_text(text, encoding="utf-8")


def simulate(folder: Path, *, mode: str = "reference", cap_usd: float | None = None, tokens: dict | None = None,
             name: str = PILOT) -> dict:
    """Phase complète sur un vrai registre SQLite, avec réponses simulées. Aucun réseau."""
    phase = CONFIG["phases"][name]
    identity = {"campaign": "simulation", "nonce": uuid.uuid4().hex, "cap": gate.nano(cap_usd or phase["ceiling_usd"]),
                "fingerprints": corpus.fingerprints(name)}
    path = folder / "registre.sqlite"
    ledger.create(path, max_calls=phase["max_calls"], max_attempts=phase["max_attempts_per_call"], **identity)
    send = _simulated(mode=mode, tokens=tokens, name=name)
    with ledger.Ledger(path, **identity) as book:
        return finish(folder, book, _client(book, send, phase), phase)


def _client(book, send, phase: dict = CONFIG["phases"][PILOT]):
    client = MeteredClient(book, pricing=CONFIG["pricing"], limits=CONFIG["calls"],
                           max_failures=phase["max_consecutive_failures"], send=send)
    if isinstance(send, oracle.Simulated):
        send.meter = client
    return client


def finish(folder: Path, book, client, phase: dict) -> dict:
    if phase is CONFIG["phases"][REQUALIFICATION]:
        return _finish_requalification(folder, book, client, phase)
    if phase is CONFIG["phases"][cible.PHASE]:
        return _finish_targeted(folder, book, client, phase)
    if phase.get("final"):
        return _finish_final(folder, book, client, phase)
    records, stopped = runner.run_all(runner.pilot_jobs(phase), client)
    tuning, requests = corpus.load("evaluation", corpus.TUNING), corpus.load("personalization", corpus.TUNING)
    of = lambda kind, model: [r for r in records if (r["kind"], r["model"]) == (kind, model)]  # noqa: E731
    report = {"notice": "Lot de réglage : résultats indicatifs, aucun modèle n'est qualifié.", "stopped": stopped,
              "committed_usd": book.committed() / ledger.NANO, "cap_usd": book.cap / ledger.NANO,
              "evaluation": {m: scoring.report_evaluation(tuning, of("evaluation", m), passes=phase["passes"])
                             for m in phase["evaluators"]},
              "personalization": {m: scoring.report_personalization(requests, of("personalization", m), notation=PILOT_NOTATION)
                                  for m in phase["classifiers"]}}
    for part in ("evaluation", "personalization"):
        for line in report[part].values():
            line["overall"] = f"INDICATIF ({line['overall']})"
    export = {"lot": phase["lot"], "cap": book.cap, "committed": book.committed(), "calls": book.export(), "records": records}
    sheet, key = sheets.generation_sheet(records, corpus.read("generation_pilot.json")["items"], requests)
    for name, data in (("rapport.json", report), ("export.json", export), ("cle_generations.json", key)):
        (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "lecture_aveugle.md").write_text(sheet, encoding="utf-8")
    return {"report": report, "export": export}


def _finish_requalification(folder: Path, book, client, phase: dict) -> dict:
    records, stopped = runner.run_all(requalification.jobs(phase), client)
    report = {"notice": "Lots de réglage : résultats indicatifs, aucun modèle n'est qualifié.", "stopped": stopped,
              "committed_usd": book.committed() / ledger.NANO, "cap_usd": book.cap / ledger.NANO,
              "evaluation": {}, **requalification.report(records, book.export(), phase)}
    report["complete"] = stopped is None and all(m["complete"] for m in report["personalization"].values())
    export = {"lot": phase["lot"], "phase": REQUALIFICATION, "cap": book.cap, "committed": book.committed(),
              "calls": book.export(), "records": records}
    for name, data in (("rapport.json", report), ("export.json", export)):
        (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, text in requalification.reading(records, complete=report["complete"]).items():
        (folder / name).write_text(text, encoding="utf-8")
    return {"report": report, "export": export}


def _run(jobs, phase: dict, book, client) -> tuple:
    records, stopped = runner.run_all(jobs(phase), client)
    if stopped is None and book.unanswered():
        # Un seul nouvel essai, à la fin, des seuls appels PERDUS : tout le reste est relu dans le registre, même une réponse
        # invalide, jamais redemandée. S'il ne peut pas aboutir (plafond, essais), les pertes du premier tour restent des échecs.
        again, blocked = runner.run_all(jobs(phase), client)
        records = again if blocked is None else records
    return records, stopped or book.halted()


def _finish_targeted(folder: Path, book, client, phase: dict) -> dict:
    """Contrôle ciblé : résultats bruts d'abord, rapport ensuite, puis la fiche de lecture."""
    records, stopped = _run(cible.jobs, phase, book, client)
    calls = book.export()
    export = {"lot": phase["lot"], "phase": cible.PHASE, "cap": book.cap, "committed": book.committed(), "stopped": stopped, "complete": False,
              "notation": CURRENT_NOTATION, "identity": book.identity, "calls": calls, "records": records}
    write = lambda file, data: (folder / file).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")  # noqa: E731
    write("export.json", export)  # avant tout calcul : une erreur du rapport ne perd rien
    report = {"notice": "Contrôle ciblé : ne qualifie aucun modèle.", "phase": cible.PHASE, "stopped": stopped, "committed_usd": book.committed() / ledger.NANO,
              "cap_usd": book.cap / ledger.NANO, **cible.report(records, calls, stopped=stopped)}
    export["complete"] = report["complete"]
    write("export.json", export)
    write("rapport.json", report)
    for file, text in cible.reading(records, complete=report["complete"]).items():
        (folder / file).write_text(text, encoding="utf-8")
    return {"report": report, "export": export}


def _finish_final(folder: Path, book, client, phase: dict) -> dict:
    """1A ou 1B : résultats bruts d'abord, rapport ensuite. Un arrêt laisse des résultats partiels, jamais un verdict favorable."""
    name = lot.PHASE_A if phase is CONFIG["phases"][lot.PHASE_A] else lot.PHASE_B
    cases = [] if name == lot.PHASE_A else parcours.cases()
    jobs = (phase_1a if name == lot.PHASE_A else phase_1b).jobs
    records, stopped = _run(jobs, phase, book, client)
    calls = book.export()
    export = {"lot": phase["lot"], "phase": name, "cap": book.cap, "committed": book.committed(), "stopped": stopped, "complete": False,
              "identity": book.identity, "calls": calls, "records": records}
    write = lambda file, data: (folder / file).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")  # noqa: E731
    write("export.json", export)  # avant tout calcul : une erreur du rapport ne perd rien
    if name == lot.PHASE_A:
        result = phase_1a.report(records, calls, phase, stopped=stopped)
        extra = phase_1a.files(records, result)
    else:
        result = phase_1b.report(cases, records, phase_1b.effects(cases, records), phase, stopped=stopped)
        result["costs"] = requalification.costs(calls, records)
        extra = {"parcours.md": phase_1b.sheet(cases, records, result)}
    report = {"notice": "Qualification finale. Chaque fonction a son verdict ; aucune moyenne ne compense un échec.", "phase": name, "stopped": stopped,
              "committed_usd": book.committed() / ledger.NANO, "cap_usd": book.cap / ledger.NANO, **result}
    export["complete"] = report["complete"]
    write("export.json", export)
    write("rapport.json", report)
    for file, text in extra.items():
        (folder / file).write_text(text, encoding="utf-8")
    return {"report": report, "export": export}


@contextlib.contextmanager
def _journeys_in(folder: Path):
    """Répétitions : attentes simulées, rangées hors du dépôt. Le mode réel ne lit que final/parcours/."""
    real, parcours.SEALED = parcours.SEALED, Path(folder)
    try:
        yield
    finally:
        parcours.SEALED = real


def annotate(delivery: Path) -> dict:
    """Annotation, arbitrage et scellement SIMULÉS d'une campagne 1A simulée."""
    with tempfile.TemporaryDirectory() as scratch:
        for name in ("05_parcours.csv", "cle_parcours.json"):
            shutil.copyfile(delivery / name, Path(scratch) / name)
        parcours.simulate(Path(scratch))
        return parcours.seal(delivery, Path(scratch))


def rehearse_final(folder: Path) -> dict:
    """1A, annotation, scellement, 1B : toute la chaîne, sans réseau. {phase: résultat}."""
    with _journeys_in(folder / "parcours"):
        for name in lot.PHASES:
            (folder / name).mkdir(parents=True)
        first = simulate(folder / lot.PHASE_A, name=lot.PHASE_A)
        annotate(folder / lot.PHASE_A)
        return {lot.PHASE_A: first, lot.PHASE_B: simulate(folder / lot.PHASE_B, name=lot.PHASE_B)}


def balance(first: Path, reviewed: dict, second: Path) -> dict:
    """Verdict de chaque fonction, recalculé depuis les exports. reviewed : {"evaluation": {...}, "parcours": {...}, "reponses": fiche, "cle": clé}."""
    raw = (first / "export.json").read_bytes()
    a, b = json.loads(raw), json.loads((second / "export.json").read_text(encoding="utf-8"))
    if (a["phase"], b["phase"]) != lot.PHASES:
        raise ValueError("livraisons des phases 1A puis 1B attendues")
    source = parcours.verify()
    if source["source"]["export_sha256"] != parcours._sha(raw) or b["identity"]["fingerprints"].get("parcours") != source["empreinte"]:
        raise ValueError("phase 1B menée sur d'autres parcours que ceux de cette phase 1A")
    one = phase_1a.report(a["records"], a["calls"], CONFIG["phases"][lot.PHASE_A], stopped=a["stopped"], reviewed=reviewed.get("evaluation"))
    cases = parcours.cases()
    two = phase_1b.report(cases, b["records"], phase_1b.effects(cases, b["records"]), CONFIG["phases"][lot.PHASE_B], stopped=b["stopped"],
                          reviewed=reviewed.get("parcours"))
    said = phase_1a.read(reviewed["reponses"], reviewed["cle"], a["records"])
    functions = {**one["functions"], "generation": said["verdict"], **two["functions"]}
    return {"functions": functions, "reserves": lot.reserves(), "non_concluant": {k: s["non_concluant"] for k, s in two["surfaces"].items() if s["non_concluant"]},
            "generations_echouees": one["generation"]["failures"], "publication": one["publication"], "lecture": said,
            "committed_usd": (a["committed"] + b["committed"]) / ledger.NANO}


def recover(path: Path, folder: Path, name: str = PILOT) -> dict:
    """Résultats de tout ce qui a été payé, même après un arrêt brutal. Le registre archivé n'est pas modifié."""
    folder.mkdir(parents=True, exist_ok=True)
    archived = folder / "registre.sqlite"
    ledger.copy(path, archived)
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch) / "relecture.sqlite"
        shutil.copyfile(archived, work)
        with ledger.Ledger(work, **ledger.identity(work)) as book:
            return finish(folder, book, _client(book, None, CONFIG["phases"][name]), CONFIG["phases"][name])


SIMULATED_REPLY = ("Réponse simulée {0}.\n\nLe premier fait entraîne le second, donc le résultat dépend du délai qui les sépare ; ce lien simulé explique "
                   "pourquoi un même chiffre peut avoir deux effets différents selon le moment choisi.")


def _simulated(*, mode: str = "reference", tokens: dict | None = None, name: str = PILOT):
    if name in lot.PHASES:
        items = [i for part in lot.load() for i in part] if name == lot.PHASE_A else parcours.cases()
        replies = {g["id"]: SIMULATED_REPLY.format(g["id"]) for g in lot.draft()["generation"]}
        return oracle.Simulated(items, mode=mode, tokens=tokens or CONFIG["estimate_tokens_final"], replies=replies)
    if name == cible.PHASE:
        plan = cible.load()
        return oracle.Simulated([i for kind in cible.KINDS for i in plan[kind]], mode=mode, tokens=tokens or CONFIG["estimate_tokens_final"],
                                replies={g["id"]: SIMULATED_REPLY.format(g["id"]) for g in plan["generation"]})
    items = corpus.load("evaluation", corpus.TUNING) + requalification.requests()  # aussi les demandes du pilote
    return oracle.Simulated(items, mode=mode, tokens=tokens or CONFIG["estimate_tokens"])


def _rehearsal_authorization(env: dict) -> None:
    """Répétition : autorisation factice, valable seulement pour les marqueurs de répétition."""
    today = date.today()
    auth = gate.template(env["GITHUB_REF_NAME"], campaign=env[gate.LIVE], ledger_path=env["J4B_LEDGER"], phase=env[gate.PHASE],
                         cap_usd=CONFIG["phases"][env[gate.PHASE]]["ceiling_usd"])
    auth.update(authorized_by="Répétition sans clé", authorized_on=str(today), expires_on=str(today + timedelta(days=1)))
    auth["audit"].update(reviewer="Répétition sans clé", date=str(today), verdict="valide")
    Path(env[gate.AUTHORIZATION]).write_text(json.dumps(auth, ensure_ascii=False), encoding="utf-8")


def _rehearsal_markers(env: dict) -> Path:
    """Contrôle ciblé et phases finales : une seule répétition par version du banc. Un banc corrigé après audit se répète donc à nouveau."""
    if env.get(gate.PHASE) == cible.PHASE:
        prints = corpus.fingerprints(cible.PHASE)
        return gate.REHEARSALS / f"cible-{prints['bench'][:12]}-{prints['cible'][:12]}"
    return gate.REHEARSALS / f"finale-{corpus.fingerprints()['bench'][:12]}" if env.get(gate.PHASE) in lot.PHASES else gate.REHEARSALS


def _campaign(command: str, rest: list, env: dict, *, rehearsal: bool) -> None:
    if rehearsal and command == "authorize":
        return _rehearsal_authorization(env)
    if rehearsal and env.get(gate.KEY) != "repetition-sans-cle":
        raise gate.Blocked(["une répétition ne reçoit jamais de vraie clé"])
    if rehearsal and command == "annotate":
        print("Attentes simulées scellées :", annotate(Path(rest[0]))["empreinte"])
        return None
    if rehearsal and command == "recover":
        report = recover(Path(rest[0]), Path(rest[1]), _phase(rest[2:]))["report"]
        print(f"Relu sans appel : {report['committed_usd']:.4f} $ fictifs ; arrêt : {report['stopped']}")
        return None
    auth = gate.authorize(env, CONFIG, today=date.today())
    problems = check() + gate.final_reasons(CONFIG, auth["phase"])
    if problems:
        raise gate.Blocked(problems)
    if command == "preflight":
        found = ["répétition : aucun contact avec le fournisseur"] if rehearsal else gate.preflight(env, CONFIG, phase=auth["phase"])
        print("Autorisation valide.", *found)
        return None
    remote = gate.Remote(auth["branch"])
    if command == "open":
        print("Marqueur à commiter et pousser :", gate.open_campaign(auth, CONFIG, remote))
        return None
    folder = Path(rest[0])
    with gate.resume(auth, remote) as book:
        folder.mkdir(parents=True, exist_ok=True)
        send = _simulated(name=auth["phase"]) if rehearsal else gate.real_sender(env)
        phase = CONFIG["phases"][auth["phase"]]
        result = finish(folder, book, _client(book, send, phase), phase)
    print(f"Dépense retenue : {result['report']['committed_usd']:.4f} $ ; arrêt : {result['report']['stopped']}")
    return None


def measured_estimate(name: str) -> dict | None:
    """Coût attendu d'après les dépenses réelles du pilote, prompt allongé compris."""
    if name in lot.PHASES:
        paid, passes = CONFIG["measured_final"], CONFIG["phases"][name]["passes"]
        (cases, asked), grown = lot.load(), 1 + paid["journey_percent"] / 100
        lines = {"evaluation": len(cases) * passes * paid["evaluation_per_case"], "classification": len(asked) * passes * paid["classification_per_request"],
                 "generation": len(lot.replies()) * paid["generation"]} if name == lot.PHASE_A else {
                     "parcours": 2 * len(lot.draft()["journeys"]) * passes * paid["evaluation_per_case"] * grown}
        return {**{k: round(v, 2) for k, v in lines.items()}, "total": round(sum(lines.values()), 2)}
    if name != REQUALIFICATION:
        return None
    phase, paid, asked = CONFIG["phases"][name], CONFIG["measured"], len(requalification.requests())
    grown = 1 + paid["growth_percent"] / 100
    lines = {m: round(asked * phase["passes"][m] * paid["classifiers_per_request"][m] * grown, 2) for m in phase["classifiers"]}
    lines["generation"] = round(len(requalification.generations()) * len(requalification.ARMS) * paid["generation"], 2)
    return {**lines, "total": round(sum(lines.values()), 2)}


def estimate(folder: Path, name: str = PILOT) -> dict:
    """Coût attendu (hypothèses de tokens) et somme des réservations maximales, sur les vrais prompts."""
    if name == lot.PHASE_B:  # sans parcours réels, sur des attentes simulées
        calls = rehearse_final(folder)[name]["export"]["calls"]
    else:
        calls = simulate(folder, cap_usd=10**5, name=name)["export"]["calls"]
    steps, table = CONFIG["estimate_tokens_final" if name in (cible.PHASE, *lot.PHASES) else "estimate_tokens"], {}
    for row in calls:
        step = row["label"].split("/")[1]
        line = table.setdefault((step, row["model"]), [0, 0, 0])
        line[0] += 1
        line[1] += cost(CONFIG["pricing"], row["model"], *steps[step], regional=False)
        line[2] += row["reserved"]
    return {"measured_usd": measured_estimate(name), "lines": [{"step": s, "model": m, "calls": n, "expected_usd": round(e / ledger.NANO, 4),
                       "maximum_usd": round(x / ledger.NANO, 4)} for (s, m), (n, e, x) in sorted(table.items())],
            "calls": len(calls), "expected_usd": round(sum(v[1] for v in table.values()) / ledger.NANO, 2),
            "maximum_usd": round(sum(v[2] for v in table.values()) / ledger.NANO, 2)}


def _phase(rest: list) -> str:
    name = rest[0] if rest else PILOT
    if name not in CONFIG["phases"]:
        raise gate.Blocked([f"phase inconnue {name!r}"])
    return name


def main(arguments: list, env: dict) -> int:
    command, *rest = arguments or [""]
    try:
        if command == "check":
            problems = check()
            print("\n".join(problems) or "Corpus conforme, lots étanches, scellement intact.")
            return 1 if problems else 0
        if command == "freeze":
            freeze()
        elif command == "rehearse":
            Path(rest[0]).mkdir(parents=True, exist_ok=False)
            if rest[1:] == [FINALE]:
                for phase, done in rehearse_final(Path(rest[0])).items():
                    print("SIMULATION", phase, done["report"]["functions"], f"{done['report']['committed_usd']:.2f} $ fictifs")
                return 0
            result = simulate(Path(rest[0]), name=_phase(rest[1:]))["report"]
            print("SIMULATION :", {f"{part}/{m}": r["overall"] for part in ("evaluation", "personalization")
                                   for m, r in result[part].items()}, f"{result['committed_usd']:.2f} $ fictifs")
        elif command == "estimate":
            with tempfile.TemporaryDirectory() as folder:
                print(json.dumps(estimate(Path(folder), _phase(rest)), indent=1))
        elif command == "reading":
            answers, key = (json.loads(Path(p).read_text(encoding="utf-8")) for p in rest)
            print(json.dumps(requalification.read(answers, key), ensure_ascii=False, indent=1))
        elif command == "reading-finale":
            export, answers, key = (json.loads(Path(p).read_text(encoding="utf-8")) for p in rest)
            print(json.dumps(phase_1a.read(answers, key, export["records"]), ensure_ascii=False, indent=1))
        elif command == "reading-cible":
            export, answers, key = (json.loads(Path(p).read_text(encoding="utf-8")) for p in rest)
            print(json.dumps(cible.decide(export, answers, key), ensure_ascii=False, indent=1))
        elif command == "comparaison-cible":
            print(json.dumps(comparaison.compare(*map(comparaison.delivery, rest)), ensure_ascii=False, indent=1))
        elif command == "bilan":
            print(json.dumps(balance(Path(rest[0]), json.loads(Path(rest[1]).read_text(encoding="utf-8")), Path(rest[2])), ensure_ascii=False, indent=1))
        elif command == "agreement":
            answers = json.loads(Path(rest[0]).read_text(encoding="utf-8"))
            print(json.dumps(sheets.agreement(answers["lot"], answers), ensure_ascii=False, indent=1))
        elif command == "template":
            name = _phase(rest[1:] or [REQUALIFICATION])
            campaign = rest[2] if rest[2:] else f"{'finale-' if name in lot.PHASES else ''}{name}-1"
            print(json.dumps(gate.template(
                rest[0], campaign=campaign, ledger_path="/home/runner/work/_temp/j4b2/registre.sqlite", phase=name, cap_usd=CONFIG["phases"][name]["ceiling_usd"],
                console_limit_usd=gate.console_limit(CONFIG["phases"][name], campaign, None)), ensure_ascii=False, indent=1))
        elif command == "recover":
            report = recover(Path(rest[0]), Path(rest[1]), _phase(rest[2:]))["report"]
            print(f"Relu sans appel : {report['committed_usd']:.4f} $ retenus ; arrêt : {report['stopped']}")
        elif command == "environment":
            settings, policies = (json.loads(Path(p).read_text(encoding="utf-8")) for p in rest[:2])
            reasons = gate.environment_reasons(settings, policies, *rest[2:4])
            if reasons:
                raise gate.Blocked(reasons)
            print("Environnement protégé : approbation manuelle et branche unique.")
        elif command in ("preflight", "open", "run"):
            _campaign(command, rest, env, rehearsal=False)
        elif command == "repetition" and rest and rest[0] in ("authorize", "preflight", "open", "run", "annotate", "recover"):
            real, gate.CAMPAIGNS = gate.CAMPAIGNS, _rehearsal_markers(env)
            try:
                with _journeys_in(Path(env.get("J4B_LEDGER", "absent")).parent / "parcours"):
                    _campaign(rest[0], rest[1:], env, rehearsal=True)
            finally:
                gate.CAMPAIGNS = real
        else:
            print(__doc__)
            return 2
    except (gate.Blocked, lot.SealError) as exc:
        print(exc)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], dict(os.environ)))
