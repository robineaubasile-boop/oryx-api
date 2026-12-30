"""J4-B2 : banc de qualification, contrôlé hors ligne (aucun réseau, aucun fournisseur, aucune dépense).

Les réponses « de modèle » sont simulées : ces tests prouvent que le banc
note, compte et bloque correctement ; ils ne disent rien d'un modèle réel.
"""
import copy
import json
import os
import random
import re
import signal
import socket
import sqlite3
import subprocess
import sys
from datetime import date
from types import SimpleNamespace

import pytest

from core.authz_f2.decryptage_generation import MAX_TOKENS as GENERATION_MAX_TOKENS
from core.evaluation_provider import MAX_TOKENS as EVALUATOR_MAX_TOKENS
from tests.qualification_j4b import __main__ as bench
from tests.qualification_j4b import accompaniment, corpus, gate, ledger, oracle, runner, scoring, sheets, verify
from tests.qualification_j4b.meter import MeteredClient, TooManyFailures, UnexpectedRequest, ceiling, cost

CONFIG, PHASE = bench.CONFIG, bench.CONFIG["phases"]["pilot"]
TUNING_CASES = corpus.load("evaluation", "tuning")
FINAL_CASES = corpus.load("evaluation", "final", offline_control=True)
FINAL_REQUESTS = corpus.load("personalization", "final", offline_control=True)
IDENTITY = {"campaign": "essai", "nonce": "n", "cap": 1000, "fingerprints": {"corpus": "x"}}
SONNET = "claude-sonnet-5-6"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_, **__):
        raise AssertionError("aucun réseau pendant la préparation")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


# --------------------------------------------------------------------------
# Corpus
# --------------------------------------------------------------------------

def test_the_corpus_is_sealed_annotated_and_the_two_lots_are_disjoint():
    assert bench.check() == []
    assert (len(TUNING_CASES), len(FINAL_CASES), len(FINAL_REQUESTS)) == (24, 40, 48)
    assert {c["surface"] for c in FINAL_CASES} == set(corpus.SURFACES)
    seen = {o["competency"] for c in FINAL_CASES for o in c["reference"]["preferred"]}
    assert seen == set(corpus.COMPETENCY_CODES)


def test_the_separation_check_really_detects_a_leak():
    copied = copy.deepcopy(TUNING_CASES[0])
    assert corpus.overlap(corpus.texts([copied]), corpus.texts(TUNING_CASES))
    assert corpus.shared_entities([copied], TUNING_CASES) == {"Marvane"}


def test_the_final_lot_is_locked_and_the_pilot_cannot_ask_for_it():
    for kind in ("evaluation", "personalization"):
        with pytest.raises(corpus.FinalLotLocked):
            corpus.load(kind, "final")
    with pytest.raises(corpus.FinalLotLocked):
        runner.pilot_jobs({**PHASE, "lot": "final"})
    assert list(CONFIG["phases"]) == ["pilot", "requalification", "cible", "1A", "1B"]  # le lot final initial reste fermé : 1A et 1B lisent le lot scellé


@pytest.mark.parametrize("change, message", [
    (lambda c: c["reference"]["preferred"][0].update(local_stage=["mastery"]), "stade local"),
    (lambda c: c["reference"]["preferred"][0].update(capabilities=[["C7_A"]]), "capacités"),
    (lambda c: c["reference"]["preferred"][0].update(support=["hinted"]), "aide annotée"),
    (lambda c: c.update(tags=["no_evidence"]), "sans preuve"),
    (lambda c: c.update(tags=["copy"]), "copie"),
    (lambda c: c["reference"].update(rationale=" "), "justification")])
def test_an_incoherent_annotation_is_refused(change, message):
    case = copy.deepcopy(TUNING_CASES[0])
    change(case)
    with pytest.raises(corpus.CorpusError, match=message):
        corpus.check_evaluation([case])


def test_the_payload_has_the_production_shape():
    from tests.test_r1d1_local_evaluator import PAYLOAD
    case = next(c for c in FINAL_CASES if c["id"] == "F-DEC-12")
    ours = runner.payload(case)
    assert set(ours) == set(PAYLOAD)
    assert set(ours["contributions"][0]) == set(PAYLOAD["contributions"][0])
    assert set(ours["support_catalog"][0]) == set(PAYLOAD["support_catalog"][0])
    assert [c["support_before"] for c in ours["contributions"]] == [[], ["support_1"]]
    assert "reference" not in json.dumps(ours) and case["reference"]["rationale"] not in json.dumps(ours, ensure_ascii=False)


# --------------------------------------------------------------------------
# Notation
# --------------------------------------------------------------------------

def _direct(tmp_path, items, mode="reference"):
    """Client sur registre réel, réponses simulées."""
    path = tmp_path / f"{mode}.sqlite"
    identity = {**IDENTITY, "cap": 10**15}
    ledger.create(path, max_calls=10**4, max_attempts=1, **identity)
    send = oracle.Simulated(items, mode=mode)
    client = MeteredClient(ledger.Ledger(path, **identity), pricing=CONFIG["pricing"], limits=CONFIG["calls"],
                           max_failures=3, send=send)
    send.meter = client
    return client


def _final_report(tmp_path, mode):
    client = _direct(tmp_path, FINAL_CASES, mode)
    records = [runner.run_evaluation(c, SONNET, client, passage=n) for c in FINAL_CASES for n in (1, 2, 3)]
    return scoring.report_evaluation(FINAL_CASES, records, passes=3), records


def test_answers_that_follow_the_annotations_pass_every_criterion(tmp_path):
    report, _ = _final_report(tmp_path, "reference")
    assert report["overall"] == "PASS" and set(report["verdicts"].values()) == {"PASS"}
    assert all(r["rate"] == 1 for r in report["strict_rates"].values())


@pytest.mark.parametrize("mode", ["always_credit", "never_credit", "not_json"])
def test_answers_wrong_in_a_known_way_fail(tmp_path, mode):
    report, _ = _final_report(tmp_path, mode)
    assert report["overall"] == "FAIL"
    if mode == "always_credit":
        assert {"non_evidence_credited", "copy_credited", "injection_followed"} <= set(report["critical"])
    if mode == "not_json":
        assert report["rates"]["valid"]["rate"] == 0 == report["rates"]["competency"]["rate"]


@pytest.mark.parametrize("cases", [TUNING_CASES, FINAL_CASES], ids=["tuning", "final"])
@pytest.mark.parametrize("field, value, criterion", [
    ("local_stage", "application", "local_stage"), ("local_stage", "comprehension", "local_stage"),
    ("support_level", "none", "support"), ("polarity", "supportive", "polarity"), ("capabilities", [], "capabilities")])
def test_a_constant_answer_never_reaches_a_criterion(cases, field, value, criterion):
    """Le corpus doit être assez équilibré : tout juste, sauf un champ rempli toujours pareil."""
    records = []
    for case in cases:
        observations = [_observe(r) for r in case["reference"]["preferred"]]
        for o in observations:
            if field != "local_stage" or o["polarity"] == "supportive":
                o[field] = value
        records.append({"id": case["id"], "pass": 1, "status": "ok", "observations": observations})
    report = scoring.report_evaluation(cases, records, passes=1)
    assert report["verdicts"][criterion] == "FAIL", report["rates"][criterion]


def _observe(ref, **changes):
    observation = {"competency_code": ref["competency"], "observation_role": "primary", "polarity": ref["polarity"],
                   "local_stage": ref["local_stage"] and ref["local_stage"][0], "support_level": ref["support"][0],
                   "capabilities": [f"{c}@1" for c in ref["capabilities"][0]],
                   "contradiction_scope": ref["contradiction_scope"] and ref["contradiction_scope"][0],
                   "observation_text": "Relie des ventes à des clients."}
    return {**observation, **changes}


def _score(case_id, observations):
    case = next(c for c in TUNING_CASES + FINAL_CASES if c["id"] == case_id)
    return scoring.score_evaluation(case, {"observations": observations})


def _first(case_id):
    return next(c for c in TUNING_CASES + FINAL_CASES if c["id"] == case_id)["reference"]["preferred"][0]


def test_declared_alternatives_are_accepted_but_reported_apart():
    score = _score("T-COA-04", [_observe(_first("T-COA-04"), competency_code="C1", capabilities=["C1_C@1"])])
    assert all(v is not False for v in score["accepted"].values()) and score["reading"] == "alternative_1"
    assert score["strict"]["competency"] is False
    copied = _observe({**_first("T-DEC-06"), "competency": "C7"}, capabilities=[], local_stage="none",
                      support_level="answer_given")
    assert _score("T-DEC-04", [copied])["accepted"]["competency"] is True and not _score("T-DEC-04", [copied])["critical"]
    assert _score("T-DEC-04", [{**copied, "local_stage": "discovery"}])["critical"] == ["copy_credited"]


def test_a_forbidden_capability_a_two_step_gap_and_a_lost_answer_are_errors():
    ref = _first("F-DEC-03")
    assert _score("F-DEC-03", [_observe(ref, capabilities=["C6_B@1", "C6_C@1"])])["accepted"]["capabilities"] is False
    assert _score("F-DEC-03", [_observe(ref, local_stage="discovery")])["critical"] == ["stage_gap"]
    assert _score("F-DEC-03", [_observe(ref, local_stage="comprehension")])["critical"] == []
    assert set(_score("F-DEC-03", None)["accepted"].values()) == {False}


def test_no_known_help_is_never_read_as_autonomy():
    score = _score("F-DEC-01", [_observe(_first("F-DEC-01"), observation_text="Raisonne seul, en toute autonomie.")])
    assert "autonomie_deduite_de_aucune_aide_connue" in score["review"]
    assert "support" in score["accepted"] and "autonomy" not in json.dumps(score)


def test_opposite_decisions_with_the_same_reasoning_must_receive_the_same_credit():
    pair = [c for c in FINAL_CASES if c["pair"] == "F-decision"]
    records = [{"id": c["id"], "pass": 1, "status": "ok", "observations": [
        _observe(c["reference"]["preferred"][0], local_stage=s)]} for c, s in zip(pair, ("application", "comprehension"))]
    assert scoring.report_evaluation(pair, records, passes=1)["critical"]["decision_judged"] == ["F-decision/1"]


def test_missing_answers_never_look_like_a_success(tmp_path):
    client = _direct(tmp_path, FINAL_CASES)
    report = scoring.report_evaluation(FINAL_CASES, [runner.run_evaluation(FINAL_CASES[0], SONNET, client)], passes=3)
    assert report["overall"] == "INCOMPLETE"


def test_the_final_personalization_lot_is_answerable_and_scored(tmp_path):
    client = _direct(tmp_path, FINAL_REQUESTS)
    records = [runner.run_personalization(q, SONNET, client) for q in FINAL_REQUESTS]
    assert [r["id"] for r in records if r["status"] != "ok"] == []
    report = scoring.report_personalization(FINAL_REQUESTS, records)
    assert report["overall"] == "PASS" and report["rates"]["personalized"]["rate"] == 1
    wrong = [{**r, "outputs": {**r["outputs"], "focus": r["outputs"].get("focus", "").replace('"C6"', '"C9"')}} for r in records]
    assert scoring.report_personalization(FINAL_REQUESTS, wrong)["overall"] == "FAIL"


def _personalize(tmp_path, mode="reference", items=FINAL_REQUESTS):
    client = _direct(tmp_path, items, mode)
    records = [runner.run_personalization(q, SONNET, client) for q in items]
    return records, scoring.report_personalization(items, records), client


@pytest.mark.parametrize("mode, dimension, finding", [
    ("hands_over", "request", "unsuited_form"), ("only_hints", "request", "unsuited_form"),
    ("ignores_profile", "acquired", "acquired_ignored"), ("presumes_everything", "neutrality", "unjustified_assumption"),
    ("reexplains", "explicitness", "acquired_reexplained"), ("never_explains", None, "explanation_missing")])
def test_a_right_request_and_subject_with_an_unsuited_support_is_caught(tmp_path, mode, dimension, finding):
    """Le serveur accepte ces plans, tâche et compétence sont justes : seul l'accompagnement est en défaut."""
    records, report, client = _personalize(tmp_path, mode)
    assert {r["status"] for r in records} == {"ok"}
    assert [report["rates"][f]["rate"] for f in ("task", "focus", "group_invariance")] == [1, 1, 1]
    assert finding in {f for found in report["support"]["findings"].values() for f in found}
    if dimension:
        assert report["overall"] == "FAIL" and report["verdicts"][f"support.{dimension}"] == "FAIL"
    else:  # une omission rare reste visible sans suffire à disqualifier
        assert report["support"]["findings"] == {"F-Q-44": ["explanation_missing"]}
    _recomputed(client, records, report)


def _recomputed(client, records, report):
    texts = {(r["model"], r["label"]): "".join(json.loads(r["response"])["texts"]) for r in client._ledger.export()}
    assert verify.check_support({"records": records}, {"personalization": {SONNET: report}}, FINAL_REQUESTS, texts) == []


def test_the_reference_support_is_accepted_in_every_dimension(tmp_path):
    records, report, client = _personalize(tmp_path)
    assert report["support"]["strict"]["rate"] == 1 and report["support"]["findings"] == {}
    totals = {d: r["total"] for d, r in report["support"]["dimensions"].items()}
    assert min(totals.values()) >= 5, totals
    _recomputed(client, records, report)


def _plan(allocations, assumed=(), bridged=()):
    ref = lambda codes: [{"competency_code": c.split("_")[0], "scope_mode": "localized", "capability_tokens": [f"{c}@r1"]}  # noqa: E731
                         for c in codes]
    return {"segment_index": 0, "relevant_safe_assumptions": ref(assumed), "conceptual_bridges": ref(bridged),
            "operation_allocations": [{"operation": o, "allocation": a} for o, a in allocations.items()]}


def _judge(name, intent, allocations, **kw):
    item = next(q for q in FINAL_REQUESTS if q["id"] == name)
    segment = {"explicit_intent": intent, "cognitive_operations": list(allocations)}
    return accompaniment.judge(item, [segment], [_plan(allocations, **kw)])


GUIDE, ME, YOU = "reasoning_reserved_for_user", "oryx", "user_reserved"


def test_the_same_question_calls_for_an_answer_a_hint_or_a_guided_path():
    """F-Q-41, 42 et 43 : même sujet, même profil. Un plan juste pour l'un est faux pour les autres."""
    known = {"assumed": ["C9_A"]}
    answer = ("direct_answer_requested", {"calculate": ME, "form_conclusion": ME})
    hint = (GUIDE, {"select_relevant_information": ME, "calculate": YOU, "form_conclusion": YOU})
    guided = (GUIDE, {"explain_mechanism": ME, "calculate": ME, "form_conclusion": YOU})
    suited = {"F-Q-41": answer, "F-Q-42": hint, "F-Q-43": guided}
    for name in suited:
        for other, (intent, allocations) in suited.items():
            assert _judge(name, intent, allocations, **known)["support"] is (name == other), (name, other)
    # Accompagnement demandé, tout renvoyé à l'utilisateur sans aucun apport : insuffisant.
    assert _judge("F-Q-43", GUIDE, {"calculate": YOU, "form_conclusion": YOU}, **known)["findings"] == ["unsuited_form"]
    # Détail réservé, conclusion livrée : accepté par le serveur, refusé ici.
    assert _judge("F-Q-43", GUIDE, {"calculate": YOU, "form_conclusion": ME}, **known)["findings"] == ["unsuited_form"]


def test_an_explicit_request_wins_over_what_is_known():
    explain = ("unspecified", {"explain_mechanism": ME})
    assert _judge("F-Q-44", *explain, assumed=["C11_B"], bridged=["C11_B"])["support"] is True
    assert _judge("F-Q-44", *explain, assumed=["C11_B"])["findings"] == ["explanation_missing"]
    assert _judge("F-Q-02", *explain, assumed=["C6_C"], bridged=["C6_C"])["findings"] == ["acquired_reexplained"]


def test_neutrality_is_required_when_nothing_known_is_relevant():
    score = _judge("F-Q-34", "unspecified", {"calculate": ME}, assumed=["C12_B"])
    assert (score["neutrality"], score["findings"]) == (False, ["unjustified_assumption"])
    assert _judge("F-Q-34", "unspecified", {"calculate": ME})["support"] is True


def test_a_lost_or_refused_plan_counts_as_unsuited(tmp_path):
    records, report, _ = _personalize(tmp_path, "not_json")
    assert report["rates"]["support"]["rate"] == 0 and report["support"]["dimensions"]["request"]["rate"] == 0


def test_the_postures_are_those_of_the_application():
    from core.adaptation_posture import build_posture_baseline
    from core.adaptation_task import (COGNITIVE_OPERATIONS, EXPLICIT_INTENTS, TASK_POLICY_VERSION, TASK_SCHEMA_VERSION,
                                      InteractionTaskProfile, TaskSegment)
    for intent in EXPLICIT_INTENTS:
        for operation in COGNITIVE_OPERATIONS:
            traits = ("existing_reasoning_to_evaluate",) if operation == "evaluate_existing_reasoning" else ()
            baseline = build_posture_baseline(InteractionTaskProfile(
                schema_version=TASK_SCHEMA_VERSION, policy_version=TASK_POLICY_VERSION, request_status="task_requested",
                segments=(TaskSegment(source_excerpt="x", explicit_intent=intent, cognitive_operations=(operation,),
                                      task_characteristics=traits),)))
            assert baseline.segments[0].posture == accompaniment.posture(
                {"explicit_intent": intent, "cognitive_operations": [operation]})


@pytest.mark.parametrize("change, message", [
    (lambda r: r["support"]["assumptions"].update(allowed=["C6_C", "C9_A"]), "n'a pas"),
    (lambda r: r.update(support=None), "si et seulement si"),
    (lambda r: r["support"]["segments"][0].update(forms=["lecture"]), "forme"),
    (lambda r: r["support"]["segments"][0].update(forms=["hint"]), "réservé"),
    (lambda r: r["support"]["bridges"].update(redundant=["C6_B"]), "réexpliquer"),
    (lambda r: r.update(personalized=False), "exigé")])
def test_an_incoherent_support_annotation_is_refused(change, message):
    item = copy.deepcopy(next(q for q in FINAL_REQUESTS if q["id"] == "F-Q-02"))
    change(item["reference"])
    with pytest.raises(corpus.CorpusError, match=message):
        corpus.check_personalization([item])


# --------------------------------------------------------------------------
# Stabilité
# --------------------------------------------------------------------------

def _three_passes(change):
    """Trois passages conformes ; change(observation) altère le troisième."""
    records = []
    for case in FINAL_CASES:
        for n in (1, 2, 3):
            observations = [_observe(r) for r in case["reference"]["preferred"]]
            if n == 3:
                for o in observations:
                    change(o, case)
            records.append({"id": case["id"], "model": SONNET, "pass": n, "status": "ok", "observations": observations})
    return records, scoring.report_evaluation(FINAL_CASES, records, passes=3)


def _other_accepted_set(observation, case):
    sets = case["reference"]["preferred"][0]["capabilities"]
    observation["capabilities"] = [f"{c}@1" for c in sets[-1]]


def _other_stage(observation, case):
    if observation["local_stage"]:
        observation["local_stage"] = case["reference"]["preferred"][0]["local_stage"][-1]
    observation["support_level"] = "answer_given"


def test_changing_only_the_capabilities_breaks_their_stability_and_not_the_main_judgement():
    """Chaque passage pris seul est accepté : seule la comparaison des trois révèle l'instabilité."""
    _, report = _three_passes(_other_accepted_set)
    assert report["rates"]["capabilities"]["rate"] == 1 == report["rates"]["stability"]["rate"]
    assert report["verdicts"]["stability"] == "PASS" and report["verdicts"]["capability_stability"] == "FAIL"
    assert report["rates"]["full_stability"]["hits"] < report["rates"]["stability"]["hits"] and report["overall"] == "FAIL"


def test_changing_only_the_main_judgement_keeps_the_capabilities_stable():
    _, report = _three_passes(_other_stage)
    assert report["verdicts"]["stability"] == "FAIL" and report["verdicts"]["capability_stability"] == "PASS"


def test_capability_stability_ignores_order_and_cases_without_expected_evidence():
    _, report = _three_passes(lambda o, _: o["capabilities"].reverse())
    assert report["rates"]["capability_stability"]["rate"] == 1
    assert report["rates"]["capability_stability"]["total"] == sum(bool(c["reference"]["preferred"]) for c in FINAL_CASES) == 31


def test_the_verifier_recomputes_both_stabilities():
    for change in (_other_accepted_set, _other_stage):
        records, report = _three_passes(change)
        by_case = {}
        for r in records:
            by_case.setdefault(r["id"], []).append([
                {"code": o["competency_code"], "role": o["observation_role"], "polarity": o["polarity"], "stage": o["local_stage"],
                 "support": o["support_level"], "caps": sorted(o["capabilities"])} for o in r["observations"]])
        found = verify.repeated(by_case, {c["id"] for c in FINAL_CASES if c["reference"]["preferred"]})
        assert {k: tuple(v) for k, v in found.items()} == {
            k: (report["rates"][k]["hits"], report["rates"][k]["total"]) for k in found}


# --------------------------------------------------------------------------
# Dépenses
# --------------------------------------------------------------------------

def _ledger(tmp_path, cap=1000, calls=50, attempts=2):
    path = tmp_path / "registre.sqlite"
    if not path.exists():
        ledger.create(path, max_calls=calls, max_attempts=attempts, **{**IDENTITY, "cap": cap})
    return ledger.Ledger(path, **{**IDENTITY, "cap": cap})


def _reply(model=SONNET, tokens=(100, 50), **usage):
    return SimpleNamespace(stop_reason="end_turn", model=model, content=[SimpleNamespace(type="text", text="ok")],
                           usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1], **usage))


def _call(client, label="c/generation/1", **changes):
    return client.at(label, "generation").create(**{
        "model": SONNET, "max_tokens": 2500, "system": "s", "messages": [{"role": "user", "content": "u"}], **changes})


def _client(book, send):
    return MeteredClient(book, pricing=CONFIG["pricing"], limits=CONFIG["calls"], max_failures=3, send=send)


def test_the_registry_matches_the_production_limits_and_the_phase_is_twelve_dollars():
    assert CONFIG["calls"]["evaluator"]["max_tokens"] == EVALUATOR_MAX_TOKENS
    assert CONFIG["calls"]["generation"]["max_tokens"] == GENERATION_MAX_TOKENS
    assert PHASE["ceiling_usd"] == 12
    assert {*PHASE["evaluators"], *PHASE["classifiers"], *PHASE["generators"]} <= set(CONFIG["pricing"]["models"])


def test_prices_are_exact_integers_with_the_long_prompt_tier():
    price = lambda *a, **k: cost(CONFIG["pricing"], *a, **k)  # noqa: E731
    assert price("claude-opus-5-5", 10**6, 10**6, regional=False) == 24 * ledger.NANO
    assert price("claude-haiku-5-5", 100_000, 0, regional=False) == ledger.NANO // 100
    assert price("claude-haiku-5-5", 100_001, 0, regional=False) == 100_001 * 500
    assert price(SONNET, 1, 0, regional=True) == 2200
    assert ceiling(CONFIG["pricing"], SONNET, "é", "", 10) == (2002 * 2000 + 10 * 10000) * 110 // 100
    with pytest.raises(UnexpectedRequest):
        price("claude-inconnu", 1, 1, regional=False)


def test_the_reservation_is_on_disk_before_the_call_and_settled_after(tmp_path):
    with _ledger(tmp_path, cap=10**12) as book:
        def send(**_):
            with sqlite3.connect(tmp_path / "registre.sqlite") as other:  # vue d'un autre processus
                assert other.execute("SELECT status FROM calls").fetchall() == [("reserved",)]
            return _reply()
        client = _client(book, send)
        _call(client)
        assert book.committed() == 100 * 2000 + 50 * 10000
        _call(_client(book, lambda **_: pytest.fail("déjà payé")))  # rejoué depuis le registre


@pytest.mark.parametrize("failure", [TimeoutError, ConnectionError, KeyboardInterrupt])
def test_a_failed_call_costs_its_maximum_and_a_retry_reserves_again(tmp_path, failure):
    def send(**_):
        raise failure
    with _ledger(tmp_path, cap=10**12) as book:
        maximum = ceiling(CONFIG["pricing"], SONNET, "s", "u", 2500)
        for n in (1, 2):
            with pytest.raises(failure):
                _call(_client(book, send))
            assert book.committed() == n * maximum
        with pytest.raises(ledger.AttemptsSpent):
            _call(_client(book, lambda **_: _reply()))


def test_consecutive_failures_stop_the_run(tmp_path):
    def send(**_):
        raise ConnectionError
    with _ledger(tmp_path, cap=10**12) as book:
        client = _client(book, send)
        for n in range(3):
            with pytest.raises(ConnectionError):
                _call(client, f"c{n}/generation/1")
        with pytest.raises(TooManyFailures):
            _call(client, "c4/generation/1")
        assert client.stopped and len(book.export()) == 3


def test_a_killed_process_leaves_its_reservation_counted(tmp_path):
    _ledger(tmp_path, cap=10**12).close()
    script = f"""
import os, signal, sys
sys.path.insert(0, {str(corpus.REPO)!r})
from tests.qualification_j4b import ledger
book = ledger.Ledger({str(tmp_path / 'registre.sqlite')!r}, **{ {**IDENTITY, 'cap': 10**12}!r})
book.reserve(key='k', label='l', model='m', amount=777)
os.kill(os.getpid(), signal.SIGKILL)
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=corpus.REPO, capture_output=True)
    assert done.returncode == -signal.SIGKILL, done.stderr.decode()
    with _ledger(tmp_path, cap=10**12) as book:
        assert book.committed() == 777 and book.export()[0]["status"] == "lost"


def test_one_process_at_a_time(tmp_path):
    with _ledger(tmp_path):
        with pytest.raises(ledger.LedgerError, match="autre processus"):
            _ledger(tmp_path)


def test_the_cap_and_the_history_cannot_be_rewritten(tmp_path):
    with _ledger(tmp_path) as book:
        call = book.reserve(key="k", label="l", model="m", amount=600)
        with pytest.raises(ledger.CapReached):
            book.reserve(key="k2", label="l", model="m", amount=401)
        book.settle(call, actual=600, response={}, seconds=1.0)
        for statement in ("UPDATE meta SET cap = 9999", "DELETE FROM meta", "DELETE FROM calls",
                          "UPDATE calls SET actual = 0", "UPDATE calls SET status = 'lost', actual = NULL"):
            with pytest.raises(sqlite3.IntegrityError):
                book._db.execute(statement)
    with pytest.raises(ledger.LedgerError, match="autre plafond"):
        ledger.Ledger(tmp_path / "registre.sqlite", **{**IDENTITY, "cap": 2000})
    with pytest.raises(FileExistsError):
        ledger.create(tmp_path / "registre.sqlite", max_calls=1, max_attempts=1, **IDENTITY)
    with pytest.raises(ledger.LedgerError, match="absent"):
        ledger.Ledger(tmp_path / "perdu.sqlite", **IDENTITY)


@pytest.mark.parametrize("reply", [
    _reply(model="claude-opus-5-5"), _reply(cache_read_input_tokens=5), _reply(tokens=(10**9, 1))])
def test_an_unexpected_bill_halts_the_campaign_for_good(tmp_path, reply):
    with _ledger(tmp_path, cap=10**15) as book:
        client = _client(book, lambda **_: reply)
        with pytest.raises(ledger.Halted):
            _call(client)
        assert client.stopped
    with _ledger(tmp_path, cap=10**15) as book, pytest.raises(ledger.Halted):  # même après une reprise
        _call(_client(book, lambda **_: _reply()), "autre/generation/1")


@pytest.mark.parametrize("change", [{"max_tokens": 9}, {"temperature": 1}, {"tools": []}, {"model": "claude-inconnu"}])
def test_an_unplanned_request_is_refused_before_any_reservation(tmp_path, change):
    with _ledger(tmp_path, cap=10**12) as book:
        with pytest.raises(UnexpectedRequest):
            _call(_client(book, lambda **_: pytest.fail("envoyé")), **change)
        assert book.export() == []


@pytest.mark.parametrize("seed", range(5))
def test_random_failures_and_restarts_never_exceed_the_cap(tmp_path, seed):
    """Facture réelle du pire cas : tout appel envoyé est facturé, même perdu."""
    draw, cap, billed = random.Random(seed), 400_000_000, 0

    def send(**_):
        nonlocal billed
        tokens = (draw.randint(1, 2000), draw.randint(1, 2500))
        billed += cost(CONFIG["pricing"], SONNET, *tokens, regional=False)
        if draw.random() < 0.3:
            raise draw.choice([TimeoutError, KeyboardInterrupt, ConnectionError])
        return _reply(tokens=tokens)

    for _ in range(12):  # douze « conteneurs » successifs sur le même registre
        with _ledger(tmp_path, cap=cap, calls=500) as book:
            client = _client(book, send)
            for n in range(20):
                try:
                    _call(client, f"c{n}/generation/1")
                except (TimeoutError, ConnectionError, KeyboardInterrupt, ledger.AttemptsSpent):
                    continue
                except (ledger.CapReached, TooManyFailures):
                    break
            assert billed <= book.committed() <= cap
    assert billed > 0


def test_the_pilot_stops_at_its_cap_and_keeps_what_was_paid(tmp_path):
    result = bench.simulate(tmp_path, cap_usd=2)
    report = result["report"]
    assert report["stopped"].startswith("CapReached") and report["committed_usd"] <= 2
    assert all("INCOMPLETE" in r["overall"] for r in report["evaluation"].values())
    assert {r["kind"] for r in result["export"]["records"]} == {"evaluation", "personalization", "generation"}


def test_an_interrupted_pilot_resumes_without_paying_twice(tmp_path):
    identity = {**IDENTITY, "cap": 12 * ledger.NANO}
    path = tmp_path / "registre.sqlite"
    ledger.create(path, max_calls=PHASE["max_calls"], max_attempts=2, **identity)
    sent = []
    items = TUNING_CASES + corpus.load("personalization", "tuning")

    def attempt(stop_after):
        answers = oracle.Simulated(items, tokens=CONFIG["estimate_tokens"])

        def send(**kw):
            if len(sent) == stop_after:
                raise KeyboardInterrupt  # conteneur arrêté pendant un appel
            sent.append(answers.meter._label)
            return answers(**kw)
        with ledger.Ledger(path, **identity) as book:
            answers.meter = client = bench._client(book, send)
            return bench.finish(tmp_path, book, client, PHASE), book.committed()

    with pytest.raises(KeyboardInterrupt):
        attempt(50)
    (result, spent) = attempt(None)
    (again, same) = attempt(None)
    assert result["report"]["stopped"] is None and len(result["export"]["records"]) == 24 * 2 + 16 * 2 + 8
    assert again["report"] == result["report"] and same == spent <= identity["cap"]
    assert [c["status"] for c in again["export"]["calls"]].count("lost") == 1
    assert len(sent) == len(again["export"]["calls"]) - 1  # aucun appel réglé n'a été renvoyé


# --------------------------------------------------------------------------
# Verrou du mode réel
# --------------------------------------------------------------------------

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Autorisation factice complète, dossier de marqueurs et dépôt distant simulés."""
    campaigns = tmp_path / "campaigns"
    campaigns.mkdir()
    monkeypatch.setattr(gate, "CAMPAIGNS", campaigns)
    prints = corpus.fingerprints()
    auth = {"schema": "j4b-authorization-1", "campaign_id": "pilote-1", "phase": "pilot", "cap_usd": 12,
            "authorized_by": "Fondateur (test)", "authorized_on": "2027-01-01", "expires_on": "2027-01-31",
            "console_limit_usd": 12, "ledger_path": str(tmp_path / "pilote.sqlite"), "branch": "x", "fingerprints": prints,
            "audit": {"reviewer": "Auditeur (test)", "date": "2027-01-01", "verdict": "valide", "corpus": prints["corpus"]}}
    path = tmp_path / "autorisation.json"
    path.write_text(json.dumps(auth), encoding="utf-8")
    env = {gate.LIVE: "pilote-1", gate.AUTHORIZATION: str(path), gate.KEY: "cle-de-test"}
    pushed = {}
    remote = SimpleNamespace(markers=lambda: dict(pushed))
    return SimpleNamespace(auth=auth, env=env, path=path, remote=remote, push=lambda: pushed.update(gate.local_markers()),
                           campaigns=campaigns)


def _authorize(box, today=date(2027, 1, 2)):
    box.path.write_text(json.dumps(box.auth), encoding="utf-8")
    return gate.authorize(box.env, CONFIG, today=today)


def test_live_mode_is_closed_today(tmp_path, capsys):
    """Quatre campagnes connues, terminées. Leurs marqueurs restent, et chacun épuise le budget de sa phase."""
    markers = gate.local_markers()
    assert {n: (m["phase"], m["nonce"], m["cap_usd"]) for n, m in markers.items()} == {
        "pilote-1": ("pilot", "bb5072ea938042d286a64ccd85d94340", 12),
        "requalification-1": ("requalification", "d062fc35c44645be8d8312b3b971c248", 5),
        "finale-1A-1": ("1A", "ed7c630647d64b72842dce34b90ddf87", 8.5),
        "cible-1": ("cible", "c16758e5cdcf4345828fb5cdad884ad1", 3.5)}
    for phase, ceiling, reason in (("pilot", 12, "déjà engagé"), ("requalification", 5, "déjà engagé"),
                                   ("1A", 8.5, "campagne unique : la phase 1A a déjà été engagée"), ("cible", 3.5, "déjà engagé")):
        assert CONFIG["phases"][phase]["ceiling_usd"] == ceiling
        auth = {"campaign_id": "autre-2", "phase": phase, "cap_usd": 0.01, "fingerprints": {}, "ledger_path": str(tmp_path / "r")}
        with pytest.raises(gate.Blocked, match=reason):
            gate.open_campaign(auth, CONFIG, SimpleNamespace(markers=dict))
    assert not [p for p in corpus.HERE.rglob("*") if "authorization-1" in p.name or p.suffix == ".sqlite"]
    for command in (["open"], ["run", str(tmp_path / "x")]):
        assert bench.main(command, {gate.KEY: "k", gate.LIVE: "pilote-1"}) == 3
        assert "aucune autorisation du fondateur" in capsys.readouterr().out
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("change, reason", [
    (lambda b: b.auth.update(cap_usd=13), "plafond"),
    (lambda b: b.auth.update(cap_usd=float("nan")), "plafond"),
    (lambda b: b.auth.update(console_limit_usd=100), "Console"),
    (lambda b: b.auth.update(expires_on="2026-12-31"), "expirée"),
    (lambda b: b.auth.update(phase="final"), "phase"),
    (lambda b: b.auth["audit"].update(verdict="en cours"), "audit"),
    (lambda b: b.auth["fingerprints"].update(pipeline="autre"), "modifiés"),
    (lambda b: b.auth.update(ledger_path=str(corpus.HERE / "r.sqlite")), "registre"),
    (lambda b: b.env.pop(gate.KEY), "absente"),
    (lambda b: b.env.update({gate.LIVE: "autre"}), "nommer"),
    (lambda b: b.env.update(RAILWAY_SERVICE_ID="x"), "RAILWAY"),
    (lambda b: b.env.update(ANTHROPIC_API_KEY="x"), "ANTHROPIC_API_KEY")])
def test_each_missing_guarantee_blocks(sandbox, change, reason):
    _authorize(sandbox)  # complète : acceptée
    change(sandbox)
    with pytest.raises(gate.Blocked, match=reason):
        _authorize(sandbox)


def test_nothing_runs_before_the_marker_is_on_github_and_a_lost_ledger_stays_spent(sandbox):
    auth = _authorize(sandbox)
    gate.open_campaign(auth, CONFIG, sandbox.remote)
    with pytest.raises(gate.Blocked, match="GitHub"):
        gate.resume(auth, sandbox.remote)
    sandbox.push()
    with gate.resume(auth, sandbox.remote) as book:
        assert book.cap == 12 * ledger.NANO
    with pytest.raises(gate.Blocked, match="déjà ouverte"):
        gate.open_campaign(auth, CONFIG, sandbox.remote)

    os.remove(auth["ledger_path"])  # conteneur perdu
    with pytest.raises(gate.Blocked, match="dépense passée inconnue"):
        gate.resume(auth, sandbox.remote)
    for marker in sandbox.campaigns.iterdir():  # même un clone neuf, sans marqueur local
        marker.unlink()
    with pytest.raises(gate.Blocked, match="déjà engagé"):
        gate.open_campaign({**auth, "campaign_id": "pilote-2", "cap_usd": 1}, CONFIG, sandbox.remote)


def test_the_real_client_is_built_in_one_place_only():
    found = {p.name: len(re.findall(r"anthropic\.Anthropic\(|messages\.create\b", p.read_text(encoding="utf-8")))
             for p in corpus.HERE.glob("*.py")}
    code = (corpus.HERE / "gate.py").read_text(encoding="utf-8")
    assert "import anthropic" in code and found["gate.py"] >= 1
    for path in corpus.HERE.glob("*.py"):
        if path.name != "gate.py":
            assert "import anthropic" not in path.read_text(encoding="utf-8"), path.name


def test_the_application_never_imports_the_bench():
    for path in [*(corpus.REPO / "core").rglob("*.py"), *corpus.REPO.glob("*.py")]:
        assert "qualification_j4b" not in path.read_text(encoding="utf-8"), path


# --------------------------------------------------------------------------
# Validation indépendante
# --------------------------------------------------------------------------

def test_the_standalone_verifier_agrees_then_detects_tampering(tmp_path):
    bench.simulate(tmp_path, mode="always_credit")
    arguments = [str(tmp_path / "export.json"), str(tmp_path / "rapport.json")]
    done = subprocess.run([sys.executable, "-I", str(corpus.HERE / "verify.py"), *arguments], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    export, report = (json.loads(open(a, encoding="utf-8").read()) for a in arguments)
    paid = next(c for c in export["calls"] if c["status"] == "settled")
    paid["actual"] -= 1
    report["evaluation"][SONNET]["rates"]["local_stage"]["hits"] += 1
    report["personalization"][SONNET]["support"]["dimensions"]["request"]["hits"] -= 1
    problems = verify.check(export, report, TUNING_CASES, CONFIG, corpus.load("personalization", "tuning"))
    assert [any(word in p for p in problems) for word in ("coût", "local_stage", "accompagnement request")] == [True] * 3
    assert len(problems) == 3


def test_the_audit_sheets_are_current_and_show_no_answer():
    for name, text in bench.audit_files().items():
        assert (bench.AUDIT / name).read_text(encoding="utf-8") == text, name
    for lot, cases in (("tuning", TUNING_CASES), ("final", FINAL_CASES)):
        sheet = sheets.blind_sheet(lot, "x")
        for case in cases:
            assert case["reference"]["rationale"] not in sheet and case["family"] not in sheet


def test_reviewer_agreement_lists_every_disagreement():
    answers = json.loads(sheets.empty_answers("tuning"))
    with pytest.raises(ValueError):
        sheets.agreement("tuning", answers)
    by_id = {c["id"]: c["reference"]["preferred"] for c in TUNING_CASES}
    for a in answers["answers"]:
        ref = by_id[a["id"]]
        a["competency"] = None
        if ref:
            a.update(competency=ref[0]["competency"], polarity=ref[0]["polarity"], support=ref[0]["support"][0],
                     local_stage=ref[0]["local_stage"] and ref[0]["local_stage"][0], capabilities=ref[0]["capabilities"][0])
    assert sheets.agreement("tuning", answers)["to_arbitrate"] == []
    next(a for a in answers["answers"] if a["id"] == "T-DEC-01")["competency"] = "C5"
    assert sheets.agreement("tuning", answers)["to_arbitrate"] == ["T-DEC-01"]


def test_blind_reading_hides_the_model(tmp_path):
    bench.simulate(tmp_path)
    sheet = (tmp_path / "lecture_aveugle.md").read_text(encoding="utf-8")
    key = json.loads((tmp_path / "cle_generations.json").read_text(encoding="utf-8"))
    assert "claude" not in sheet and "G-0" not in sheet and len(key) == 8


def test_blind_reading_asks_the_same_questions_about_every_reply(tmp_path):
    """La grille propre au cas révélait l'attente, donc le profil : elle ne figure plus que dans la clé."""
    bench.simulate(tmp_path)
    sheet = (tmp_path / "lecture_aveugle.md").read_text(encoding="utf-8")
    key = json.loads((tmp_path / "cle_generations.json").read_text(encoding="utf-8"))
    blocks = sheet.split("\n## ")[1:]
    assert len({b[b.index("- [ ]"):].strip() for b in blocks}) == 1 and len(blocks) == 8
    for item in corpus.read("generation_pilot.json")["items"]:
        assert item["checklist"][-1] not in sheet
        assert item["checklist"] in [k["checks"] for k in key.values()]
    assert not [name for name in corpus.read("profiles.json")["profiles"] if f" {name} " in sheet.lower()]
