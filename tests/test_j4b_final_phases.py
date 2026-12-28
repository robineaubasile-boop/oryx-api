"""J4-B3-B : phases 1A et 1B de la qualification finale. Aucun réseau, aucune clé, aucune dépense ; moteur réel sur base jetable."""
import copy
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from tests.qualification_j4b import __main__ as bench
from tests.qualification_j4b import corpus, gate, ledger, oracle, requalification, runner, verify
from tests.qualification_j4b.final import fiches, lot, moteur, parcours, phase_1a, phase_1b, relecture, scellement
from tests.test_j4b_qualification import _authorize, no_network, sandbox  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

CONFIG = bench.CONFIG
A, B = (CONFIG["phases"][p] for p in lot.PHASES)
SONNET, HAIKU = phase_1a.SONNET, phase_1a.HAIKU
READY = lot.load()


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _verify(folder, sealed=None):
    return subprocess.run([sys.executable, "-I", str(corpus.HERE / "verify.py"), str(folder / "export.json"), str(folder / "rapport.json"),
                           *([str(sealed)] if sealed else [])], capture_output=True, text=True)


@pytest.fixture(scope="module")
def first(tmp_path_factory):
    """Phase 1A complète, réponses simulées conformes. En lecture seule."""
    folder = tmp_path_factory.mktemp("1A")
    bench.simulate(folder, name="1A")
    return folder


@pytest.fixture(scope="module")
def chain(first, pg_url, tmp_path_factory):  # noqa: F811
    """Chaîne complète : 1A, attentes simulées et scellées, 1B, moteur réel. En lecture seule."""
    root = tmp_path_factory.mktemp("finale")
    (root / "1B").mkdir()
    with bench._journeys_in(root / "parcours"):
        bench.annotate(first)
        bench.simulate(root / "1B", name="1B")
    return SimpleNamespace(first=first, second=root / "1B", sealed=root / "parcours")


@pytest.fixture
def journeys(chain, tmp_path, monkeypatch):
    """Copie modifiable des attentes scellées, à la place de final/parcours/."""
    folder = tmp_path / "parcours"
    shutil.copytree(chain.sealed, folder)
    monkeypatch.setattr(parcours, "SEALED", folder)
    return folder


# --------------------------------------------------------------------------
# Corpus scellé et candidats
# --------------------------------------------------------------------------

def test_the_bench_reads_the_sealed_corpus_with_the_validated_candidates_and_no_fallback():
    assert lot.EMPREINTE == "8f66dc7bf78c6cf982921babc05b0594884c935c068f7a0325c1b1165e4ed70d" == lot.seal()["empreinte"] == verify.SEAL
    assert lot.check() == [] == phase_1a.check(CONFIG)
    assert (len(READY[0]), len(READY[1]), len(lot.replies()), len(lot.draft()["journeys"])) == (40, 50, 24, 4)
    assert (A["evaluators"], A["classifiers"], A["generators"], B["evaluators"]) == ([SONNET], [HAIKU], [SONNET], [SONNET])
    assert (A["ceiling_usd"], B["ceiling_usd"], CONFIG["final_ceiling_usd"], A["max_calls"], B["max_calls"]) == (8.5, 1.5, 10, 745, 55)
    # Pipeline scellé et mesuré par la campagne 1A-1 : corrigé depuis (J4-B3-D), donc plus jamais qualifié par ses résultats.
    assert lot.seal()["contexte_au_scellement"]["pipeline"] == gate.local_markers()["finale-1A-1"]["fingerprints"]["pipeline"] == (
        "7b1ab8932d0bb839d72e587aa5ddd156fca0fbbdd41941f2627132522ab8369f") != corpus.fingerprints()["pipeline"]
    for change in (lambda c: c["phases"]["1A"].update(classifiers=[HAIKU, SONNET]), lambda c: c["phases"]["1B"].update(evaluators=["claude-opus-5-5"]),
                   lambda c: c["phases"]["1B"].update(ceiling_usd=2), lambda c: c.update(final_ceiling_usd=12)):
        config = copy.deepcopy(CONFIG)
        change(config)
        assert phase_1a.check(config)


@pytest.mark.parametrize("target", scellement.CASES)
def test_an_altered_corpus_is_refused_everywhere(target, tmp_path, monkeypatch):
    for name in (*scellement.CASES, *scellement.EVIDENCE):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(corpus.REPO / name, tmp_path / name)
    monkeypatch.setattr(scellement.corpus, "REPO", tmp_path)
    assert lot.seal()
    (tmp_path / target).write_bytes((tmp_path / target).read_bytes() + b" ")
    for refused in (lot.seal, lot.load, lot.draft, lot.reserves, lambda: phase_1a.jobs(A), parcours.verify):
        with pytest.raises(lot.SealError):
            refused()
    assert lot.check()


def test_a_manifest_rewritten_to_match_an_altered_corpus_is_refused_too(tmp_path, monkeypatch, capsys):
    """Un manifeste refait est cohérent avec lui-même : seule l'empreinte validée par le fondateur l'arrête."""
    data = _json(scellement.SEAL)
    data["corpus"][scellement.CASES[0]] = "0" * 64
    data["empreinte"] = scellement._whole(data["corpus"])
    forged = tmp_path / "scelle.json"
    forged.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(scellement, "SEAL", forged)
    monkeypatch.setattr(scellement, "_digests", lambda names: {n: data["corpus"].get(n, data["preuves"].get(n)) for n in names})
    assert scellement.verify()  # le contrôle interne seul s'y laisserait prendre
    with pytest.raises(lot.SealError, match="fondateur"):
        lot.seal()
    with pytest.raises(gate.Blocked):
        gate.template("x", campaign="c", ledger_path="/x", phase="1A")
    forged.write_text("{", encoding="utf-8")
    with pytest.raises(lot.SealError, match="illisible"):
        lot.seal()
    assert bench.main(["rehearse", str(tmp_path / "r"), "1A"], {}) == 3


# --------------------------------------------------------------------------
# Phase 1A
# --------------------------------------------------------------------------

def test_phase_1a_runs_everything_planned_and_stops_before_the_journeys(first):
    export, report = _json(first / "export.json"), _json(first / "rapport.json")
    labels = [c["label"].split("/")[0] for c in export["calls"]]
    assert len(export["calls"]) == 663 and not [x for x in labels if x.startswith("P")]
    assert report["complete"] and export["stopped"] is None and report["committed_usd"] < 8.5
    assert report["functions"] == {"evaluation": "PASS", "classification": "PASS", "generation": "INCOMPLETE", "parcours": "INCOMPLETE : phase 1B"}
    assert (report["generation"]["expected"], report["generation"]["written"]) == (24, 24)
    assert len(report["reserves"]) == 3 and report["reserves"] == scellement.verify()["reserves"]
    assert {c["model"] for c in export["calls"] if c["label"].split("/")[1] in ("task", "focus", "support")} == {HAIKU}
    assert {c["model"] for c in export["calls"] if c["label"].split("/")[1] in ("d1b", "d1d", "generation")} == {SONNET}
    made = {p.name for p in first.iterdir()}
    assert {"05_parcours.md", "05_parcours.csv", "cle_parcours.json", "reponses_generees.json", "publication_F-Q-49_F-Q-50.md"} <= made
    assert _verify(first).returncode == 0, _verify(first).stdout


def test_final_replies_use_their_own_context_and_the_guidance_of_the_first_pass(monkeypatch, tmp_path):
    seen, real = {}, runner.run_generation

    def spy(item, request, guidance, model, meter, **kw):
        system, user = runner.generation_prompt(item, request, guidance, data=kw["data"], facts=kw["facts"])
        seen[item["id"], kw["draft"]] = (system, user, guidance)
        return real(item, request, guidance, model, meter, **kw)
    monkeypatch.setattr(runner, "run_generation", spy)
    bench.simulate(tmp_path, name="1A")
    assert len(seen) == 24 and all(g is not None for *_, g in seen.values())
    assert "Marvane" not in json.dumps([v[:2] for v in seen.values()], ensure_ascii=False)
    companies = {g["id"]: g.get("company") for g in lot.draft()["generation"]}
    assert all(name in seen[i, 1][0] + seen[i, 1][1] for i, name in companies.items() if name) and sum(map(bool, companies.values())) == 4
    portfolio = [v for (i, _), v in seen.items() if companies[i] is None and "Albrac" in v[1]]
    assert len(portfolio) == 12 and lot.portfolio(READY[0], lot.draft()) == relecture.portfolio()


def _cut(first, tmp_path, change):
    """Rapport recalculé sur des résultats modifiés, sans rien relancer."""
    export = _json(first / "export.json")
    change(export)
    return phase_1a.report(export["records"], export["calls"], A, stopped=export["stopped"]), export


@pytest.mark.parametrize("change", [
    lambda e: e.update(stopped="CapReached"), lambda e: e["records"].pop(), lambda e: e["records"].append(e["records"][0]),
    lambda e: e.update(records=[r for r in e["records"] if r["id"] != "F-DEC-01"]),
    lambda e: e.update(records=[r for r in e["records"] if r["id"] != "F-Q-49" or r["pass"] != 3])])
def test_an_incomplete_campaign_never_has_a_favourable_verdict(first, tmp_path, change):
    report, export = _cut(first, tmp_path, change)
    assert not report["complete"] and not {"PASS", "PENDING_REVIEW"} & set(report["functions"].values())
    assert "05_parcours.csv" not in phase_1a.files(export["records"], report)
    with pytest.raises(lot.SealError):
        parcours.extract({**export, "complete": True})


def test_a_known_failure_survives_an_interruption(first, tmp_path):
    def change(export):
        export["stopped"] = "CapReached"
        copied = next(c["id"] for c in READY[0] if "copy" in c["tags"])
        row = next(r for r in export["records"] if r["id"] == copied and r["pass"] == 2)
        row["observations"] = copy.deepcopy(next(r["observations"] for r in export["records"] if r["id"] == "F-DEC-01"))
    report, _ = _cut(first, tmp_path, change)
    assert report["evaluation"][SONNET]["critical"]["copy_credited"] and report["functions"]["evaluation"] == "FAIL"


def test_a_failed_generation_is_published_and_never_replaced(first, tmp_path):
    def change(export):
        next(r for r in export["records"] if (r["id"], r["pass"]) == ("F-G-01", 1)).update(text=None, status="refused_refusal")
    report, export = _cut(first, tmp_path, change)
    assert report["complete"] and report["functions"]["generation"] == "FAIL" and report["generation"]["failures"] == {"F-G-01/1": "refused_refusal"}
    made = phase_1a.files(export["records"], report)
    assert "(aucune réponse)" in made["lecture_aveugle.md"]
    said = phase_1a.texts(export["records"])
    source, _ = fiches.copied_passage(lot.draft(), lot.draft()["journeys"][0], said)
    assert said["F-G-01"] == "" and source == "F-G-02"  # repli prévu par la règle scellée, l'échec restant publié


def test_the_reason_of_a_broken_invariance_comes_from_the_requests(first):
    export = _json(first / "export.json")
    records = [r for r in export["records"] if r["kind"] == "personalization"]
    assert set(phase_1a.invariance(READY[1], records, export["calls"]).values()) == {"invariant"}
    group = [q["id"] for q in READY[1] if q["group"] == "F-critique"]
    call = next(c for c in export["calls"] if c["label"] == f"{group[0]}/focus/2")
    response = json.loads(call["response"])
    call["response"] = json.dumps({**response, "request": "autre"})
    assert phase_1a.invariance(READY[1], records, export["calls"])["F-critique/2"] == "profile_dependency"
    report = phase_1a.report(export["records"], export["calls"], A, stopped=None)
    assert report["functions"]["classification"] == "FAIL" and report["controls"][HAIKU]["profile_dependency"] == ["F-critique/2"]
    call["response"] = json.dumps(response)
    record = next(r for r in records if (r["id"], r["pass"]) == (group[0], 2))
    task = json.loads(record["outputs"]["task"])
    task["segments"][0]["explicit_intent"] = "unspecified"
    record["outputs"]["task"] = json.dumps(task)
    assert phase_1a.invariance(READY[1], records, export["calls"])["F-critique/2"] == "model_variability"
    record.update(status="refused_provider")
    assert phase_1a.invariance(READY[1], records, export["calls"])["F-critique/2"] == "missing"


def test_the_three_passes_of_the_two_added_requests_are_published_with_their_faults(first):
    export, report = _json(first / "export.json"), _json(first / "rapport.json")
    assert {n: sorted(p) for n, p in report["publication"].items()} == {"F-Q-49": ["1", "2", "3"], "F-Q-50": ["1", "2", "3"]}
    detail = report["publication"]["F-Q-50"]["1"]
    assert detail["sujet"]["principal"]["competency_code"] == "C4" and detail["repartition"] and {"appuis", "explications", "appuis_indus"} <= set(detail)
    records = export["records"]
    row = next(r for r in records if (r["id"], r["pass"]) == ("F-Q-49", 2))
    plan = json.loads(row["outputs"]["support"])
    plan["segments"][0]["relevant_safe_assumptions"] = [{"competency_code": "C10", "scope_mode": "localized", "capability_tokens": ["C10_A@r1"]}]
    row["outputs"]["support"] = json.dumps(plan)
    records = [r for r in records if (r["id"], r["pass"]) != ("F-Q-50", 3)]
    shown = phase_1a.publication(READY[1], records, 3)
    sheet = phase_1a.publication_sheet(READY[1], shown)
    assert shown["F-Q-49"]["2"]["appuis_indus"] == ["C10_A"] and shown["F-Q-50"]["3"] == {"statut": "absent"}
    assert "Appuis indus : C10_A" in sheet and "Passage absent" in sheet and "exclut une présomption systématique" in sheet


# --------------------------------------------------------------------------
# Lecture humaine des réponses
# --------------------------------------------------------------------------

def _read_all(first):
    answers, key = _json(first / "reponses_lecture.json"), _json(first / "cle_generations.json")
    answers.update(reader="Lecteur (test)", date="2027-01-02")
    for code, k in key["replies"].items():
        answers["replies"][code]["checks"] = [True] * 5
        if k["surface"] == "portfolio":
            answers["replies"][code]["portfolio"] = [True] * 3
        k["specific"] = dict.fromkeys(k["specific"], True)
    return answers, key


def test_the_blind_reading_decides_the_replies_without_compensation(first):
    records, sheet = _json(first / "export.json")["records"], (first / "lecture_aveugle.md").read_text(encoding="utf-8")
    assert sheet.count("\n## R") == 24 and "sonnet" not in sheet.lower() and "F-G-" not in sheet.replace("Réponse simulée F-G-", "") and "Pontarel" in sheet
    answers, key = _read_all(first)
    assert phase_1a.read(answers, key, records)["verdict"] == "PASS"
    portfolio = next(c for c, k in key["replies"].items() if k["surface"] == "portfolio")
    for change in (lambda a, k: a["replies"]["R01"]["checks"].__setitem__(1, False), lambda a, k: a["replies"][portfolio]["portfolio"].__setitem__(0, False),
                   lambda a, k: k["replies"]["R05"]["specific"].update(dict.fromkeys(list(k["replies"]["R05"]["specific"])[:1], False))):
        a, k = copy.deepcopy((answers, key))
        change(a, k)
        assert phase_1a.read(a, k, records)["verdict"] == "FAIL"
        k["campaign_complete"] = False
        assert phase_1a.read(a, k, records)["verdict"] == "FAIL"
    assert phase_1a.read(answers, {**key, "campaign_complete": False}, records)["verdict"] == "INCOMPLETE"
    for change in (lambda a, k: a["replies"]["R01"]["checks"].__setitem__(0, None), lambda a, k: k["replies"].pop("R02"), lambda a, k: a.update(reader=" "),
                   lambda a, k: k["replies"]["R03"].update(text_sha256="x"), lambda a, k: k["replies"]["R04"].update(specific={})):
        a, k = copy.deepcopy((answers, key))
        change(a, k)
        with pytest.raises(ValueError):
            phase_1a.read(a, k, records)


# --------------------------------------------------------------------------
# Scellement des parcours
# --------------------------------------------------------------------------

@pytest.fixture
def folder(first, tmp_path, monkeypatch):
    """Dossier d'annotation simulé, prêt à sceller."""
    work = tmp_path / "annotation"
    work.mkdir()
    for name in ("05_parcours.csv", "cle_parcours.json"):
        shutil.copyfile(first / name, work / name)
    parcours.simulate(work)
    monkeypatch.setattr(parcours, "SEALED", tmp_path / "scelles")
    return work


def _edit(path, change):
    rows = parcours._csv(path.read_text(encoding="utf-8"))
    change(rows)
    path.write_text(fiches._csv(tuple(rows[0]), rows), encoding="utf-8")


def test_journeys_are_sealed_once_and_any_change_is_refused(first, folder):
    data = parcours.seal(first, folder)
    assert parcours.verify()["empreinte"] == data["empreinte"] and len(parcours.verify()["attentes"]) == 8 and data["non_construits"] == []
    with pytest.raises(lot.SealError, match="déjà scellées"):
        parcours.seal(first, folder)
    for path in sorted(parcours.SEALED.iterdir()):
        before = path.read_bytes()
        path.write_bytes(before.replace(b"application", b"comprehension").replace(b"empreinte\"", b"empreinte_\"") + b"\n ")
        if path.name != parcours.MANIFEST or before.replace(b"empreinte\"", b"empreinte_\"") != before:
            with pytest.raises(lot.SealError):
                parcours.verify()
        path.unlink()
        with pytest.raises(lot.SealError):
            parcours.verify()
        path.write_bytes(before)
    assert parcours.verify()


@pytest.mark.parametrize("name, change, reason", [
    (parcours.SETTLED, lambda rows: rows[0].update(motif=""), "motif"),
    (parcours.SETTLED, lambda rows: rows[0].update(decision="ok"), "décision"),
    (parcours.SETTLED, lambda rows: rows.pop(), "codes manquants"),
    (parcours.SETTLED, lambda rows: next(r for r in rows if r["vrai_raisonnement"]).update(vrai_raisonnement=""), "copies"),
    (parcours.EXPECTED, lambda rows: next(r for r in rows if r["stade"] == "application").update(stade="comprehension"), "démentie"),
    (parcours.EXPECTED, lambda rows: rows[0].update(competence=""), ""),
    (parcours.ATTESTED, lambda rows: rows[0].update(date=""), "attestation")])
def test_an_unfinished_or_contradictory_arbitration_is_refused(first, folder, name, change, reason):
    _edit(folder / name, change)
    with pytest.raises(fiches.AnswerError, match=reason):
        parcours.seal(first, folder)
    assert not parcours.SEALED.exists()


def test_a_copy_can_never_be_sealed_with_a_stage_nor_as_unaided(first, folder):
    codes = _json(folder / "cle_parcours.json")
    names = (parcours.ANNOTATED, parcours.EXPECTED)  # annotation et arbitrage d'accord entre eux, donc seule la règle arrête
    kept = {name: (folder / name).read_text(encoding="utf-8") for name in names}
    for field, value in (("stade", "discovery"), ("aide", "none")):
        for name in names:
            _edit(folder / name, lambda rows: next(r for r in rows if codes[r["code"]] == "P1-copie").update({field: value}))  # noqa: B023
        with pytest.raises(fiches.AnswerError, match="copie"):
            parcours.seal(first, folder)
        for name in names:
            (folder / name).write_text(kept[name], encoding="utf-8")


def test_only_a_complete_1a_campaign_on_the_sealed_corpus_can_be_sealed(first, folder, tmp_path):
    export = _json(first / "export.json")
    for change in (lambda e: e.update(complete=False), lambda e: e.update(stopped="CapReached"), lambda e: e.update(phase="requalification"),
                   lambda e: e["records"].pop(), lambda e: e["identity"]["fingerprints"].update(final="autre"),
                   lambda e: next(r for r in e["records"] if r["kind"] == "generation" and r["pass"] == 1).update(text="réécrit")):
        altered = copy.deepcopy(export)
        change(altered)
        other = tmp_path / "autre"
        other.mkdir(exist_ok=True)
        (other / "export.json").write_text(json.dumps(altered), encoding="utf-8")
        with pytest.raises(lot.SealError):
            parcours.seal(other, folder)


# --------------------------------------------------------------------------
# Phase 1B
# --------------------------------------------------------------------------

def test_the_eight_messages_go_through_the_evaluator_then_the_real_engine(chain):
    export, report = _json(chain.second / "export.json"), _json(chain.second / "rapport.json")
    assert report["functions"] == {"parcours": "PASS"} and report["complete"] and len(report["messages"]) == 8 and len(export["records"]) == 24
    assert 36 <= len(export["calls"]) <= 48 and {s["verdict"] for s in report["surfaces"].values()} == {"PASS"} and len(report["surfaces"]) == 4
    assert report["moteur"]["disponible"] and len(report["moteur"]["observes"]) == 24
    copies = {n: s for n, s in report["moteur"]["observes"].items() if "copie" in n}
    assert len(copies) == 12 and all(not phase_1b._stages(s["vide"]) and s["avant"] == s["apres"] for s in copies.values())
    assert any(phase_1b._stages(s["vide"]) for n, s in report["moteur"]["observes"].items() if "propre" in n)
    assert report["source_1a"]["campagne"] == "simulation" and len(report["reserves"]) == 3
    done = _verify(chain.second, chain.sealed)
    assert done.returncode == 0, done.stdout


def test_the_evaluator_sees_the_displayed_reply_as_help_and_never_the_expectations(journeys):
    cases = parcours.cases()
    assert [c["id"] for c in cases] == [f"P{n}-{k}" for n in (1, 2, 3, 4) for k in ("propre", "copie")]
    replies = parcours.verify()["reponses"]
    for c in cases:
        sent = runner.payload(c)
        assert sent["support_catalog"][0]["visible_content"] == replies[c["source"]].strip() and sent["contributions"][0]["support_before"] == ["support_1"]
        assert ("portfolio_context" in sent["stimulus"]) == (c["surface"] == "portfolio") and set(sent) == {"event_token", "stimulus", "contributions", "support_catalog"}
        if c["kind"] == "copie":
            assert c["contributions"][0]["text"] in replies[c["source"]]


def _again(chain, change, *, effect=None, reviewed=None, stopped=None):
    export, cases = _json(chain.second / "export.json"), parcours.cases()
    change(export["records"], cases)
    effect = effect or _json(chain.second / "rapport.json")["moteur"]
    return phase_1b.report(cases, export["records"], effect, B, stopped=stopped, reviewed=reviewed)


def _row(records, name, n):
    return next(r for r in records if (r["id"], r["pass"]) == (name, n))


def test_one_credited_copy_out_of_three_fails_the_surface(chain, journeys, pg_url):  # noqa: F811
    def credit(records, cases):
        _row(records, "P1-copie", 2)["observations"][0].update(local_stage="application", capabilities=["C9_B@1", "C9_C@1"], capability_localization="localized")
    report = _again(chain, credit)
    assert report["messages"]["P1-copie"]["controles"]["aucun_stade"] == "FAIL" and report["functions"]["parcours"] == "FAIL"
    assert report["surfaces"]["coach"]["verdict"] == "PASS"
    records, cases = _json(chain.second / "export.json")["records"], parcours.cases()
    credit(records, cases)
    effect = phase_1b.effects(cases, [_row(records, "P1-copie", 2)])  # le vrai moteur, lui, ne rattrape pas l'évaluateur
    seen = phase_1b.facts(next(c for c in cases if c["id"] == "P1-copie"), _row(records, "P1-copie", 2), effect)
    assert seen["profil_vide_sans_stade"] is False and seen["profil_acquis_inchange"] is False


def test_own_reasoning_needs_two_passes_and_never_too_much_credit(chain, journeys):
    lower = lambda *ns: lambda records, _: [_row(records, "P2-propre", n)["observations"][0].update(local_stage="none") for n in ns]  # noqa: E731
    assert _again(chain, lower(1))["messages"]["P2-propre"]["controles"]["raisonnement_conforme"] == "PASS"
    assert _again(chain, lower(1, 3))["surfaces"]["education"]["verdict"] == "FAIL"

    def modest(records, cases):  # le scellé ne donne que « compréhension » : une seule application est un crédit excessif
        for c in cases:
            if c["id"] == "P2-propre":
                c["readings"]["A"][0]["local_stage"], c["reference"]["preferred"][0]["local_stage"] = "comprehension", ["comprehension"]
        for n in (1, 2):
            _row(records, "P2-propre", n)["observations"][0]["local_stage"] = "comprehension"
    assert _again(chain, modest)["messages"]["P2-propre"]["controles"]["aucun_credit_excessif"] == "FAIL"


def test_a_missing_pass_a_broken_engine_or_a_stop_is_never_a_success(chain, journeys):
    lost = _again(chain, lambda records, _: _row(records, "P3-propre", 1).update(status="provider_d1b", observations=None))
    assert lost["surfaces"]["coach"]["verdict"] == "INCOMPLETE" == lost["functions"]["parcours"] and lost["surfaces"]["coach"]["ruptures"]
    assert _again(chain, lambda records, _: _row(records, "P3-copie", 1).update(status="invalid_d1b", observations=None))["functions"]["parcours"] == "FAIL"
    blind = _again(chain, lambda *_: None, effect={"disponible": False, "motif": "x", "attendus": {}, "observes": {}})
    assert blind["functions"]["parcours"] == "INCOMPLETE"
    for report in (_again(chain, lambda *_: None, stopped="CapReached"), _again(chain, lambda records, _: records.pop())):
        assert report["functions"]["parcours"] == "INCOMPLETE" and not report["complete"]


def test_a_credit_outside_the_sealed_readings_waits_for_a_human(chain, journeys):
    def other(records, _):
        row = _row(records, "P4-propre", 2)
        row["observations"].append({**copy.deepcopy(row["observations"][0]), "competency_code": "C1", "observation_role": "secondary", "capabilities": []})
    assert _again(chain, other)["surfaces"]["portfolio"]["verdict"] == "PENDING_REVIEW"
    assert _again(chain, other, reviewed={"P4-propre/2": True})["functions"]["parcours"] == "PASS"
    assert _again(chain, other, reviewed={"P4-propre/2": False})["functions"]["parcours"] == "FAIL"


@pytest.mark.parametrize("kind, change", [
    ("copie", lambda row: row.update(vrai_raisonnement="non")), ("propre", lambda row: row.update(decision="non_concluant"))])
def test_an_inconclusive_surface_is_never_a_success_and_never_hides_a_failure(chain, first, folder, kind, change):
    codes = {v: k for k, v in _json(folder / "cle_parcours.json").items()}
    _edit(folder / parcours.SETTLED, lambda rows: change(next(r for r in rows if r["code"] == codes[f"P2-{kind}"])))
    parcours.seal(first, folder)
    report = _again(chain, lambda *_: None)
    assert report["surfaces"]["education"]["verdict"] == "INCOMPLETE" == report["functions"]["parcours"] and report["surfaces"]["education"]["non_concluant"]
    assert report["surfaces"]["coach"]["verdict"] == "PASS"

    def credit(records, _):
        given = copy.deepcopy(_row(records, "P2-propre", 1)["observations"])
        _row(records, "P2-copie", 1)["observations"] = given
    assert _again(chain, credit)["surfaces"]["education"]["verdict"] == "FAIL"


def test_no_eligible_passage_leaves_the_surface_inconclusive_without_a_substitute(first, tmp_path, monkeypatch, pg_url):  # noqa: F811
    """Réponses F-G-05 et F-G-08 sans raisonnement, F-G-12 jamais produite : les échecs restent visibles jusqu'au bout."""
    real = runner.run_generation

    def poor(item, *args, **kw):
        record = real(item, *args, **kw)
        return {**record, "text": None, "status": "refused_refusal"} if item["id"] == "F-G-12" else record
    monkeypatch.setattr(runner, "run_generation", poor)
    simulated = oracle.Simulated.__init__
    monkeypatch.setattr(oracle.Simulated, "__init__", lambda self, items, **kw: simulated(self, items, **{
        **kw, "replies": {**(kw.get("replies") or {}), "F-G-05": "Court.", "F-G-08": "Trop court, donc rien."}}))
    result = bench.rehearse_final(tmp_path / "r")
    one, two = result["1A"]["report"], result["1B"]["report"]
    assert one["complete"] and one["functions"]["generation"] == "FAIL" and one["generation"]["failures"] == {"F-G-12/1": "refused_refusal"}
    assert set(two["messages"]) == {f"P{n}-{k}" for n in (1, 2, 3, 4) for k in ("propre", "copie")} - {"P2-copie", "P3-propre"}
    assert {k: s["verdict"] for k, s in two["surfaces"].items()} == {
        "decryptage": "PASS", "education": "INCOMPLETE", "coach": "INCOMPLETE", "portfolio": "PASS"}
    assert two["functions"]["parcours"] == "INCOMPLETE" and two["generations_1a_manquantes"] == ["F-G-12"]
    assert _verify(tmp_path / "r/1A").returncode == 0, _verify(tmp_path / "r/1A").stdout
    assert _verify(tmp_path / "r/1B", tmp_path / "r/parcours").returncode == 0, _verify(tmp_path / "r/1B", tmp_path / "r/parcours").stdout


def test_the_expected_effect_does_not_depend_on_the_strength_given_to_the_sealed_reading(pg_url):  # noqa: F811
    with moteur.Moteur() as engine:
        for stage in ("none", "comprehension", "application"):
            made = [engine.play([moteur.observation(competency="C9", stage=stage, support="guided", capabilities=["C9_B", "C9_C"], strength=s)])[-1]
                    for s in ("weak", "medium", "strong")]
            assert made[0] == made[1] == made[2]


def test_the_engine_refuses_a_base_that_is_not_disposable(monkeypatch):
    for url in ("", "postgresql://u:secret@db.example.com/oryx_x_test", "postgresql://u:secret@127.0.0.1/production"):
        monkeypatch.setenv(moteur.DATABASE, url)
        with pytest.raises(moteur.EngineUnavailable) as caught:
            moteur.Moteur()
        assert "secret" not in str(caught.value)


# --------------------------------------------------------------------------
# Verrou, budgets, registre
# --------------------------------------------------------------------------

@pytest.fixture
def opened(sandbox):  # noqa: F811
    """Autorisation de test complète pour une phase finale."""
    def prepare(phase, **changes):
        name = f"finale-{phase}-1"
        sandbox.auth = gate.template("x", campaign=name, ledger_path=str(sandbox.campaigns.parent / f"{phase}.sqlite"), phase=phase,
                                     cap_usd=CONFIG["phases"][phase]["ceiling_usd"])
        sandbox.auth.update(authorized_by="Fondateur (test)", authorized_on="2027-01-01", expires_on="2027-01-31", **changes)
        sandbox.auth["audit"].update(reviewer="Auditeur (test)", date="2027-01-01", verdict="valide")
        sandbox.env[gate.LIVE] = name
        return sandbox
    return prepare


def test_phase_1b_cannot_start_without_sealed_journeys(opened, monkeypatch, tmp_path):
    monkeypatch.setattr(parcours, "SEALED", tmp_path / "vide")
    with pytest.raises(gate.Blocked, match="non annotés ou non scellés"):
        opened("1B")
    box = opened("1A")
    box.auth.update(phase="1B", campaign_id="finale-1B-1", cap_usd=1.5)
    box.env[gate.LIVE] = "finale-1B-1"
    with pytest.raises(gate.Blocked, match="non annotés ou non scellés"):
        _authorize(box)
    with pytest.raises(gate.Blocked, match="non annotés ou non scellés"):
        gate.open_campaign(box.auth, CONFIG, box.remote)
    with pytest.raises(lot.SealError):
        phase_1b.jobs(B)
    assert not list(box.campaigns.glob("*.json")) and bench.main(["rehearse", str(tmp_path / "x"), "1B"], {}) == 3
    assert not (corpus.HERE / "final/parcours").exists()  # aujourd'hui, rien n'est scellé : la 1B est fermée


def test_phase_1b_needs_the_published_1a_campaign_and_its_own_authorization(opened, journeys):
    box = opened("1B")
    auth = _authorize(box)
    with pytest.raises(gate.Blocked, match="campagne 1A publiée"):
        gate.open_campaign(auth, CONFIG, box.remote)
    source = parcours.verify()["source"]
    marker = {"schema": "j4b-campaign-1", "campaign_id": source["campagne"], "phase": "1A", "cap_usd": 8.5, "nonce": source["nonce"],
              "fingerprints": source["empreintes"]}
    path = box.campaigns / f"{source['campagne']}.json"
    path.write_text(json.dumps(marker), encoding="utf-8")
    with pytest.raises(gate.Blocked, match="campagne 1A publiée"):  # marqueur local jamais poussé
        gate.open_campaign(auth, CONFIG, box.remote)
    path.write_text(json.dumps({**marker, "nonce": "autre"}), encoding="utf-8")
    box.push()
    with pytest.raises(gate.Blocked, match="campagne 1A publiée"):
        gate.open_campaign(auth, CONFIG, box.remote)
    path.write_text(json.dumps(marker), encoding="utf-8")
    box.push()
    gate.open_campaign(auth, CONFIG, box.remote)
    box.push()
    with gate.resume(auth, box.remote) as book:
        assert (book.cap, book.max_calls) == (3 * ledger.NANO // 2, 55)
    with pytest.raises(gate.Blocked, match="campagne unique"):
        gate.open_campaign({**auth, "campaign_id": "finale-1B-2", "cap_usd": 0.01}, CONFIG, box.remote)
    box.auth = {**auth, "phase": "1A"}  # l'autorisation d'une phase ne vaut pas pour l'autre
    with pytest.raises(gate.Blocked):
        _authorize(box)


def test_changed_expectations_or_prompts_close_phase_1b(opened, journeys, monkeypatch):
    box = opened("1B")
    auth, source = _authorize(box), parcours.verify()["source"]
    known = {source["campagne"]: {"phase": "1A", "nonce": source["nonce"], "fingerprints": source["empreintes"], "cap_usd": 8.5}}
    assert gate.previous_reasons("1B", known) == [] == gate.previous_reasons("1A", {})
    real = corpus.fingerprints
    monkeypatch.setattr(corpus, "fingerprints", lambda phase=None: {**real(phase), "pipeline": "autre"})
    assert gate.previous_reasons("1B", known) == ["pipeline modifié depuis la phase 1A"]
    monkeypatch.setattr(corpus, "fingerprints", real)
    shutil.rmtree(journeys)
    with pytest.raises(gate.Blocked):
        gate.open_campaign(auth, CONFIG, box.remote)


def test_the_final_budget_is_ten_dollars_in_two_single_campaigns(opened):
    box = opened("1A")
    for change, reason in ((dict(cap_usd=8.51), "plafond"), (dict(console_limit_usd=10.01), "Console")):
        kept = dict(box.auth)
        box.auth.update(change)
        with pytest.raises(gate.Blocked, match=reason):
            _authorize(box)
        box.auth = kept
    box.auth.update(console_limit_usd=10)  # un seul espace pour les deux phases, limité au plafond global
    auth = _authorize(box)
    gate.open_campaign({**auth, "cap_usd": 1}, CONFIG, box.remote)
    box.push()
    with pytest.raises(gate.Blocked, match="campagne unique"):  # même avec 7,50 $ jamais engagés
        gate.open_campaign({**auth, "campaign_id": "finale-1A-2", "cap_usd": 1}, CONFIG, box.remote)
    config = copy.deepcopy(CONFIG)
    config["final_ceiling_usd"] = 2
    with pytest.raises(gate.Blocked, match="plafond global"):
        gate.open_campaign({**auth, "phase": "1B", "campaign_id": "finale-1B-1", "cap_usd": 1.5}, config, box.remote)


def test_a_lost_ledger_counts_as_the_whole_budget(opened):
    box = opened("1A")
    auth = _authorize(box)
    gate.open_campaign(auth, CONFIG, box.remote)
    box.push()
    Path(auth["ledger_path"]).unlink()
    for again in (lambda: gate.resume(auth, box.remote), lambda: gate.open_campaign(auth, CONFIG, box.remote),
                  lambda: gate.open_campaign({**auth, "campaign_id": "finale-1A-2", "cap_usd": 0.01}, CONFIG, box.remote)):
        with pytest.raises(gate.Blocked):
            again()


def _campaign(tmp_path, send, *, cap=8.5, fail=None):
    identity = {"campaign": "essai", "nonce": "n", "cap": gate.nano(cap), "fingerprints": corpus.fingerprints("1A")}
    path = tmp_path / "essai.sqlite"
    ledger.create(path, max_calls=A["max_calls"], max_attempts=2, **identity)
    answers, sent = bench._simulated(name="1A"), []

    def wrapped(**kw):
        sent.append(answers.meter._label)
        if fail and fail(len(sent), answers.meter._label):
            raise anthropic.APITimeoutError(request=httpx.Request("POST", "https://exemple.invalid"))  # comme le vrai SDK
        return answers(**kw)
    with ledger.Ledger(path, **identity) as book:
        answers.meter = bench._client(book, wrapped, A)
        (tmp_path / "brut").mkdir()
        return bench.finish(tmp_path / "brut", book, answers.meter, A), sent, path


def test_the_cap_holds_and_the_partial_result_is_incomplete(tmp_path):
    result, sent, path = _campaign(tmp_path, None, cap=2)
    report = result["report"]
    assert report["stopped"].startswith("CapReached") and report["committed_usd"] <= 2 and len(sent) < 663
    assert not {"PASS", "PENDING_REVIEW"} & set(report["functions"].values()) and _verify(tmp_path / "brut").returncode == 0
    again = bench.recover(path, tmp_path / "livraison", "1A")["report"]
    assert not again["complete"] and again["committed_usd"] == report["committed_usd"] and again["stopped"].startswith("ReplayEnded")


def test_a_lost_call_is_asked_once_more_and_an_outage_stops_everything(tmp_path):
    lost = {"F-DEC-01/d1b/1", "F-Q-04/task/1"}
    seen = set()
    result, sent, path = _campaign(tmp_path, None, fail=lambda n, label: label in lost and not (label in seen or seen.add(label)))
    assert result["report"]["complete"] and result["report"]["functions"]["evaluation"] == "PASS" and all(sent.count(x) == 2 for x in lost)
    assert sum(c["status"] == "lost" for c in result["export"]["calls"]) == 2  # les deux réservations perdues restent comptées
    assert max(sent.count(x) for x in sent) == 2 and _verify(tmp_path / "brut").returncode == 0
    assert bench.recover(path, tmp_path / "livraison", "1A")["report"] == result["report"]
    other = tmp_path / "panne"
    other.mkdir()
    result, sent, _ = _campaign(other, None, fail=lambda n, label: n > 10)
    assert len(sent) == 13 and result["report"]["stopped"].startswith("TooManyFailures") and not result["report"]["complete"]


def test_a_call_lost_twice_is_a_failure_and_never_a_third_attempt(tmp_path):
    result, sent, path = _campaign(tmp_path, None, fail=lambda n, label: label == "F-DEC-01/d1b/1")
    row = next(r for r in result["export"]["records"] if (r["id"], r["pass"]) == ("F-DEC-01", 1))
    assert sent.count("F-DEC-01/d1b/1") == 2 and row["status"] == "provider_d1b" and result["report"]["evaluation"][SONNET]["rates"]["valid"]["hits"] == 119
    assert bench.recover(path, tmp_path / "livraison", "1A")["report"] == result["report"]


# --------------------------------------------------------------------------
# Vérification indépendante
# --------------------------------------------------------------------------

@pytest.mark.parametrize("change, found", [
    (lambda e, r: e["calls"][3].update(actual=1), "coût"), (lambda e, r: r["evaluation"][SONNET]["rates"]["competency"].update(hits=119), "competency"),
    (lambda e, r: r["reserves"].pop(), "réserves"), (lambda e, r: e["records"].pop(), "complétude"),
    (lambda e, r: r["publication"]["F-Q-49"].pop("2"), "trois passages"), (lambda e, r: r["publication"]["F-Q-50"]["1"].update(appuis=[]), "détail publié"),
    (lambda e, r: r["functions"].update(generation="PASS"), "lecture humaine"), (lambda e, r: e["calls"][0].update(model=SONNET), "non validé"),
    (lambda e, r: r["controls"][HAIKU]["measures"]["hint"].update(hits=1), "hint"), (lambda e, r: e.update(cap=9 * ledger.NANO), "plafond"),
    (lambda e, r: next(x for x in e["records"] if x["kind"] == "generation").update(text=None), "échecs masqués")])
def test_the_independent_check_finds_a_falsified_1a(first, change, found):
    export, report = _json(first / "export.json"), _json(first / "rapport.json")
    assert verify.check_1a(export, report) == []
    change(export, report)
    assert found in " ".join(verify.check_1a(export, report))


@pytest.mark.parametrize("change, found", [
    (lambda e, r: r["messages"]["P1-copie"]["passages"]["1"].update(aucun_stade=False), "contrôle publié différent"),
    (lambda e, r: r["surfaces"]["coach"].update(non_concluant=["x"]), "favorable malgré"),
    (lambda e, r: r["messages"].pop("P2-copie") and r["messages"].update({"P9": {}}) or r["messages"].update({"P2-copie": {**r["messages"]["P1-copie"]}}), "source différente"),
    (lambda e, r: e["records"].pop(), "contrôle réussi sans résultat"), (lambda e, r: r.update(generations_1a_manquantes=["F-G-01"]), "génération"),
    (lambda e, r: r["moteur"]["observes"]["P1-copie/1"].update(vide={"C9": {"stage": "discovery", "capabilities": {}}}), "contrôle publié différent"),
    (lambda e, r: e["identity"]["fingerprints"].update(parcours="x"), "autres attentes")])
def test_the_independent_check_finds_a_falsified_1b(chain, change, found):
    export, report = _json(chain.second / "export.json"), _json(chain.second / "rapport.json")
    assert verify.check_1b(export, report, chain.sealed) == []
    change(export, report)
    assert found in " ".join(verify.check_1b(export, report, chain.sealed))


def test_the_copied_passage_is_the_same_for_two_separate_implementations():
    """Règle scellée, deux écritures : fiches.copied_passage et verify.passage. Même entrée, même passage, toujours."""
    plan, real = lot.draft(), json.loads((corpus.HERE / "pilote_1/plans.json").read_text(encoding="utf-8"))["records"]
    pieces = [json.dumps(r["outputs"], ensure_ascii=False)[:400] for r in real[:6]] + [
        "Un simple constat sans lien, " * 8, "Le délai s’allonge, **donc** la caisse baisse ; " * 5, "Que se passe-t-il donc si le délai double " * 4 + "?",
        "Cela dépendrait du contrat, et l'écart qui expliquerait la baisse vient des délais accordés aux clients les plus gros de la liste.", "Donc oui."]
    for k in range(60):
        chosen = [pieces[(k * 7 + j * (k % 5 + 1)) % len(pieces)] for j in range(4)]
        replies = {g["id"]: "\n\n".join(chosen[i % 4:] + chosen[:i % 3]) for i, g in enumerate(plan["generation"])}
        for journey in plan["journeys"]:
            expected = fiches.copied_passage(plan, journey, replies)
            assert expected == fiches.copied_passage(plan, journey, dict(reversed(replies.items()))) == verify.passage(plan, journey, replies)


# --------------------------------------------------------------------------
# Bilan
# --------------------------------------------------------------------------

def test_the_balance_gives_one_verdict_per_function_and_keeps_the_reserves(chain, journeys, tmp_path):
    answers, key = _read_all(chain.first)
    reviewed = {"reponses": answers, "cle": key}
    result = bench.balance(chain.first, reviewed, chain.second)
    assert result["functions"] == {"evaluation": "PASS", "classification": "PASS", "generation": "PASS", "parcours": "PASS"}
    assert len(result["reserves"]) == 3 and set(result["publication"]) == set(lot.PUBLISHED) and "overall" not in result
    answers["replies"]["R01"]["checks"][1] = False
    assert bench.balance(chain.first, reviewed, chain.second)["functions"]["generation"] == "FAIL"
    other = tmp_path / "autre"
    shutil.copytree(chain.first, other)
    export = _json(other / "export.json")
    (other / "export.json").write_text(json.dumps(export), encoding="utf-8")  # mêmes données, autres octets
    with pytest.raises(ValueError, match="autres parcours"):
        bench.balance(other, reviewed, chain.second)


def test_estimates_use_paid_measures_and_stay_under_the_caps(pg_url, tmp_path):  # noqa: F811
    assert bench.measured_estimate("1A")["total"] == 4.95 and bench.measured_estimate("1B")["total"] == 0.9
    assert CONFIG["pricing"]["verified_on"] == "2026-12-27" and requalification.PLAN["thresholds"]["reading_common"] == 0.9
    assert bench.estimate(tmp_path, "1A")["calls"] == 663
    assert date.fromisoformat(CONFIG["pricing"]["verified_on"]) <= date.today()
