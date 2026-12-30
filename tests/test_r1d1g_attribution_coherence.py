"""R1-D1G : cohérence d'attribution entre l'aide d'Oryx et le stade local
(core/local_evaluator.validate_local_evaluation_result_v3, bundle V4).

Contradiction refusée : l'évaluateur déclare À LA FOIS que l'aide a fourni le
raisonnement (support_level answer_given), qu'aucune opération n'est restée à
l'utilisateur (operations_left_to_user vide) ET que l'utilisateur a démontré
un fonctionnement cognitif (local_stage dérivé différent de none).

support_level seul n'est jamais un plafond : dès qu'un travail propre est
déclaré, le stade dérivé est conservé.

1. Sans base : table de décision du validateur, bundles V4 et V3 legacy.
2. PostgreSQL : VRAI parcours Décrypter (aide réellement rendue avant la
   contribution), worker.run_once, puis T5 / T6 (core/pedagogical_orchestrator)
   et lecture validée. Seule la réponse du fournisseur est simulée.
"""
import copy
import json
import threading
from datetime import datetime, timezone

import pytest
import sqlalchemy as sa

from core import capability_mapper as cm
from core import evaluation_runtime as rt
from core import evaluation_worker as worker
from core import local_evaluator as le
from core import pedagogical_orchestrator as orchestrator
from core.adaptation_state import load_adaptation_state
from tests.test_assistant_delivery import Sessions, engine, ext  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture
from tests.test_r1d1_evaluation_input import finalized_event, r1d1  # noqa: F401 — fixture r1d1
from tests.test_r1d1_runtime import (
    D1D_COMPETENCY_ONLY,
    D1D_TWO,
    LEASE,
    MODEL,
    Crash,
    FakeProvider,
    _expire,
    _observations,
    _process,
    _recover,
    _runs,
)
from tests.test_r1d1e_local_evaluator_v2 import (
    DISCRIMINATION,
    FULL_APPLICATION,
    GENERAL_MECHANISM,
    PAYLOAD,
    RESTITUTION,
    contradictory_v2,
    obs_v2,
)
from tests.test_r1d1f_runtime_bundles import V3_VERSIONS

AID = [{"support_token": "support_1", "contribution_token": "contribution_2"}]


def aided(level, operations, stage_basis, **overrides):
    """Observation brute : aide support_1 matériellement utilisée."""
    return obs_v2(stage_basis=stage_basis, support_level=level, evidence_strength="strong",
                  residual_cognitive_work={"operations_left_to_user": list(operations),
                                           "materially_used_support_refs": copy.deepcopy(AID),
                                           "summary": "Travail restant après l'aide."}, **overrides)


@pytest.fixture
def chain(engine, Sessions, ext, r1d1):  # noqa: F811
    """Un événement Décrypter finalized et la suite de la chaîne : run(raw)
    évalue par le vrai worker, met à jour T5 / T6 et relit le profil."""
    event_id = finalized_event(Sessions, ext, engine)
    with engine.connect() as conn:
        user_id = conn.execute(sa.text("SELECT user_id FROM cognitive_events WHERE id = :e"),
                               {"e": event_id}).scalar_one()

    def evaluate(*observations, d1d=D1D_TWO):
        provider = FakeProvider({"observations": list(observations)}, d1d)
        config = worker.WorkerConfig(cutoff=datetime(2000, 1, 1, tzinfo=timezone.utc), poll_seconds=1,
                                     lease_seconds=LEASE, llm_timeout_seconds=60, model_id=MODEL)
        worker.run_once(Sessions, config, provider, worker.WorkerState(set(), set()), threading.Event())
        orchestrator.refresh_user_competencies(Sessions, user_id=user_id)
        [run] = _runs(engine, event_id)
        with Sessions() as session:
            profile = {c.competency_code: c.current_stage
                       for c in load_adaptation_state(session, user_id=user_id).competencies}
        return run, _observations(engine, run["id"]), profile, provider

    yield evaluate
    with engine.begin() as conn:
        for table in ("competency_inference_basis_refs", "competency_inference_tension_capabilities",
                      "competency_inference_tensions", "competency_stage_claims", "user_competency_states",
                      "competency_inference_runs", "longitudinal_assessment_inputs", "longitudinal_assessment_runs"):
            conn.execute(sa.text(f"DELETE FROM {table}"))


# --------------------------------------------------------------------------
# 1. Sans base
# --------------------------------------------------------------------------

OWN_WORK = ["Relier lui-même la hausse des créances au cash de cette entreprise."]
CREDITED = [(DISCRIMINATION, "discovery"), (GENERAL_MECHANISM, "comprehension"), (FULL_APPLICATION, "application")]


def _validate(*observations):
    return le.validate_local_evaluation_result_v3({"observations": list(observations)}, PAYLOAD)


@pytest.mark.parametrize("stage_basis, stage", CREDITED)
def test_a_stage_without_any_own_work_after_a_given_answer_is_refused(stage_basis, stage):
    raw = aided("answer_given", [], stage_basis)
    with pytest.raises(le.EvaluationOutputInvalid, match=r"observations\[0\].*aucune opération"):
        _validate(raw)
    # V2, contrat des runs V3 et antérieurs : inchangé.
    [legacy] = le.validate_local_evaluation_result_v2({"observations": [raw]}, PAYLOAD)
    assert legacy["local_stage"] == stage


@pytest.mark.parametrize("stage_basis, stage", CREDITED)
@pytest.mark.parametrize("level", ["hinted", "guided", "answer_given"])
def test_own_work_after_an_aid_keeps_its_stage_whatever_the_support_level(level, stage_basis, stage):
    [candidate] = _validate(aided(level, OWN_WORK, stage_basis))
    assert (candidate["support_level"], candidate["local_stage"]) == (level, stage)


@pytest.mark.parametrize("level", ["hinted", "guided"])
def test_the_rule_is_limited_to_the_declared_given_answer(level):
    """Hors du constat visé : hinted / guided sans opération déclarée restent
    régis par le contrat V2 (aucune extension implicite)."""
    [candidate] = _validate(aided(level, [], FULL_APPLICATION))
    assert candidate["local_stage"] == "application"


def test_an_empty_operation_list_without_any_aid_is_not_a_contradiction():
    residual = {"operations_left_to_user": [], "materially_used_support_refs": [], "summary": "Aucune aide."}
    [candidate] = _validate(obs_v2(stage_basis=FULL_APPLICATION, support_level="none",
                                   residual_cognitive_work=residual))
    assert candidate["local_stage"] == "application"


def test_an_honest_copy_and_an_observed_error_stay_valid():
    [copy_] = _validate(aided("answer_given", [], RESTITUTION))
    assert copy_["local_stage"] == "none"
    residual = {"operations_left_to_user": [], "materially_used_support_refs": copy.deepcopy(AID), "summary": "s"}
    [error] = _validate(contradictory_v2(support_level="answer_given", source_contribution_tokens=["contribution_2"],
                                         primary_user_action={"action": "connect",
                                                              "contribution_token": "contribution_2"},
                                         residual_cognitive_work=residual))
    assert (error["polarity"], error["local_stage"]) == ("contradictory", None)


def test_one_incoherent_observation_refuses_the_whole_output():
    with pytest.raises(le.EvaluationOutputInvalid, match=r"observations\[1\]"):
        _validate(aided("guided", OWN_WORK, FULL_APPLICATION),
                  aided("answer_given", [], FULL_APPLICATION, observation_token="observation_2", competency_code="C6"))


def test_v4_changes_only_the_d1b_validation():
    v4, v3 = rt.LEGACY_V4_BUNDLE, rt.LEGACY_V3_BUNDLE
    assert v4.name == "legacy-v4" and dict(v4.versions) == {
        **V3_VERSIONS, "evaluation_schema_version": "decryptage-evaluation-schema-v4",
        "evaluator_version": "decryptage-local-evaluation-pipeline-v4"}
    assert (v4.build_d1b_request, v4.build_d1d_request, v4.validate_d1d, v4.evaluation_input_schema_version) == (
        v3.build_d1b_request, v3.build_d1d_request, v3.validate_d1d, v3.evaluation_input_schema_version)
    assert (v4.validate_d1b, v3.validate_d1b) == (le.validate_local_evaluation_result_v3,
                                                  le.validate_local_evaluation_result_v2)
    assert rt.bundle_for_versions(dict(v4.versions)) is v4 and rt.bundle_for_versions(dict(V3_VERSIONS)) is v3
    for name in ("evaluation_schema_version", "evaluator_version"):
        with pytest.raises(rt.UnsupportedEvaluationRunVersion):
            rt.bundle_for_versions({**v4.versions, name: V3_VERSIONS[name]})


# --------------------------------------------------------------------------
# 2. PostgreSQL : Décrypter -> worker -> T5 -> T6 -> lecture validée
# --------------------------------------------------------------------------

@pytest.mark.parametrize("stage_basis", [basis for basis, _ in CREDITED])
def test_pg_an_incoherent_output_is_refused_before_persistence(chain, stage_basis):
    run, observations, profile, provider = chain(aided("answer_given", [], stage_basis))
    assert (run["execution_status"], run["interpretation_status"], run["failure_code"]) == (
        "failed", "obsolete", "invalid_d1b_output")
    assert run["evaluator_version"] == "decryptage-local-evaluation-pipeline-v6"  # règle V4 conservée
    assert observations == [] and profile == {}
    assert len(provider.requests) == 1  # D1D jamais appelé


def test_pg_a_copy_without_own_work_is_kept_but_never_credited(chain):
    run, [observation], profile, _ = chain(aided("answer_given", [], RESTITUTION), d1d=D1D_COMPETENCY_ONLY)
    assert run["execution_status"] == "completed"
    assert (observation["support_level"], observation["local_stage"]) == ("answer_given", "none")
    assert profile == {"C7": "non_etabli"}


@pytest.mark.parametrize("level", ["guided", "answer_given"])
def test_pg_own_reasoning_after_an_aid_stays_admissible(chain, level):
    run, [observation], profile, _ = chain(aided(level, OWN_WORK, FULL_APPLICATION))
    assert run["execution_status"] == "completed"
    assert (observation["support_level"], observation["local_stage"]) == (level, "application")
    assert profile == {"C7": "application"}


def test_pg_a_crashed_v3_run_is_recovered_with_its_own_rules_and_a_v4_run_with_v4(engine, Sessions, ext,  # noqa: F811
                                                                                 r1d1, monkeypatch):  # noqa: F811
    """La règle V4 ne s'applique jamais rétroactivement à un run V3 déjà
    démarré (contrat de reprise) ; elle s'applique à la reprise d'un run V4."""
    incoherent = {"observations": [aided("answer_given", [], FULL_APPLICATION)]}
    for ticker, conv, pipeline, expected in (("MC.PA", "conv-v3", rt.LEGACY_V3_BUNDLE, rt.COMPLETED),
                                             ("NVDA", "conv-v4", rt.LEGACY_V4_BUNDLE, rt.FAILED)):
        event_id = finalized_event(Sessions, ext, engine, conv=conv, ticker=ticker)
        with monkeypatch.context() as patched, pytest.raises(Crash):
            patched.setattr(rt, "CURRENT_V6_BUNDLE", pipeline)
            _process(Sessions, event_id, FakeProvider(Crash()))
        [crashed] = _runs(engine, event_id)
        _expire(engine, crashed["id"])
        provider = FakeProvider(json.dumps(incoherent), D1D_TWO)
        assert _recover(Sessions, crashed["id"], provider) == expected
        [run] = _runs(engine, event_id)
        assert run["id"] == crashed["id"] and run["input_fingerprint"] == crashed["input_fingerprint"]
        assert {k: run[k] for k in rt.RUN_VERSIONS} == dict(pipeline.versions)
        assert [r.system for r in provider.requests] == [le.SYSTEM_PROMPT_V2, cm.SYSTEM_PROMPT_V3][
            :2 if expected == rt.COMPLETED else 1]
        assert len(_observations(engine, run["id"])) == (1 if expected == rt.COMPLETED else 0)
