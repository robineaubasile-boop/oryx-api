"""Commandes du banc. Toutes sont hors ligne et gratuites, sauf `run`, fermée sans autorisation.

    python -m tests.qualification_j4b check                 annotations, étanchéité des lots, empreintes
    python -m tests.qualification_j4b freeze                écrit manifest.json et les fiches d'audit
    python -m tests.qualification_j4b estimate              coût attendu et coût maximal du pilote
    python -m tests.qualification_j4b rehearse <dossier>    pilote complet avec réponses simulées
    python -m tests.qualification_j4b agreement <reponses.json>
    python -m tests.qualification_j4b open | run <dossier>  mode réel : voir gate.py
"""
import json
import os
import sys
import uuid
from datetime import date
from pathlib import Path

from tests.qualification_j4b import corpus, gate, ledger, oracle, runner, scoring, sheets
from tests.qualification_j4b.meter import MeteredClient, cost

CONFIG = json.loads((corpus.HERE / "config.json").read_text(encoding="utf-8"))
AUDIT = corpus.HERE / "audit"


def check() -> list:
    problems = []
    for lot in (corpus.TUNING, corpus.FINAL):
        corpus.check_evaluation(corpus.load("evaluation", lot, offline_control=True))
        corpus.check_personalization(corpus.load("personalization", lot, offline_control=True))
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


def simulate(folder: Path, *, mode: str = "reference", cap_usd: float | None = None, tokens: dict | None = None) -> dict:
    """Pilote complet sur un vrai registre SQLite, avec réponses simulées. Aucun réseau."""
    phase = CONFIG["phases"]["pilot"]
    identity = {"campaign": "simulation", "nonce": uuid.uuid4().hex, "cap": gate.nano(cap_usd or phase["ceiling_usd"]),
                "fingerprints": corpus.fingerprints()}
    path = folder / "registre.sqlite"
    ledger.create(path, max_calls=phase["max_calls"], max_attempts=phase["max_attempts_per_call"], **identity)
    items = corpus.load("evaluation", corpus.TUNING) + corpus.load("personalization", corpus.TUNING)
    send = oracle.Simulated(items, mode=mode, tokens=tokens or CONFIG["estimate_tokens"])
    with ledger.Ledger(path, **identity) as book:
        return finish(folder, book, _client(book, send), phase)


def _client(book, send):
    client = MeteredClient(book, pricing=CONFIG["pricing"], limits=CONFIG["calls"],
                           max_failures=CONFIG["phases"]["pilot"]["max_consecutive_failures"], send=send)
    if isinstance(send, oracle.Simulated):
        send.meter = client
    return client


def finish(folder: Path, book, client, phase: dict) -> dict:
    records, stopped = runner.run_all(runner.pilot_jobs(phase), client)
    tuning, requests = corpus.load("evaluation", corpus.TUNING), corpus.load("personalization", corpus.TUNING)
    of = lambda kind, model: [r for r in records if (r["kind"], r["model"]) == (kind, model)]  # noqa: E731
    report = {"notice": "Lot de réglage : résultats indicatifs, aucun modèle n'est qualifié.", "stopped": stopped,
              "committed_usd": book.committed() / ledger.NANO, "cap_usd": book.cap / ledger.NANO,
              "evaluation": {m: scoring.report_evaluation(tuning, of("evaluation", m), passes=phase["passes"])
                             for m in phase["evaluators"]},
              "personalization": {m: scoring.report_personalization(requests, of("personalization", m))
                                  for m in phase["classifiers"]}}
    for part in ("evaluation", "personalization"):
        for line in report[part].values():
            line["overall"] = f"INDICATIF ({line['overall']})"
    export = {"lot": phase["lot"], "cap": book.cap, "committed": book.committed(), "calls": book.export(), "records": records}
    sheet, key = sheets.generation_sheet(records, corpus.read("generation_pilot.json")["items"])
    for name, data in (("rapport.json", report), ("export.json", export), ("cle_generations.json", key)):
        (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "lecture_aveugle.md").write_text(sheet, encoding="utf-8")
    return {"report": report, "export": export}


def estimate(folder: Path) -> dict:
    """Coût attendu (hypothèses de tokens) et somme des réservations maximales, sur les vrais prompts."""
    calls = simulate(folder, cap_usd=10**5)["export"]["calls"]
    steps, table = CONFIG["estimate_tokens"], {}
    for row in calls:
        step = row["label"].split("/")[1]
        line = table.setdefault((step, row["model"]), [0, 0, 0])
        line[0] += 1
        line[1] += cost(CONFIG["pricing"], row["model"], *steps[step], regional=False)
        line[2] += row["reserved"]
    return {"lines": [{"step": s, "model": m, "calls": n, "expected_usd": round(e / ledger.NANO, 4),
                       "maximum_usd": round(x / ledger.NANO, 4)} for (s, m), (n, e, x) in sorted(table.items())],
            "calls": len(calls), "expected_usd": round(sum(v[1] for v in table.values()) / ledger.NANO, 2),
            "maximum_usd": round(sum(v[2] for v in table.values()) / ledger.NANO, 2)}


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
            result = simulate(Path(rest[0]))["report"]
            print("SIMULATION :", {f"{part}/{m}": r["overall"] for part in ("evaluation", "personalization")
                                   for m, r in result[part].items()}, f"{result['committed_usd']:.2f} $ fictifs")
        elif command == "estimate":
            import tempfile
            with tempfile.TemporaryDirectory() as folder:
                print(json.dumps(estimate(Path(folder)), indent=1))
        elif command == "agreement":
            answers = json.loads(Path(rest[0]).read_text(encoding="utf-8"))
            print(json.dumps(sheets.agreement(answers["lot"], answers), ensure_ascii=False, indent=1))
        elif command in ("open", "run"):
            auth = gate.authorize(env, CONFIG, today=date.today())
            problems = check()
            if problems:
                raise gate.Blocked(problems)
            remote = gate.Remote(auth["branch"])
            if command == "open":
                print("Marqueur à commiter et pousser :", gate.open_campaign(auth, CONFIG, remote))
            else:
                folder = Path(rest[0])
                folder.mkdir(parents=True, exist_ok=True)
                with gate.resume(auth, remote) as book:
                    result = finish(folder, book, _client(book, gate.real_sender(env)), CONFIG["phases"][auth["phase"]])
                print(f"Dépense retenue : {result['report']['committed_usd']:.4f} $ ; arrêt : {result['report']['stopped']}")
        else:
            print(__doc__)
            return 2
    except gate.Blocked as exc:
        print(exc)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], dict(os.environ)))
