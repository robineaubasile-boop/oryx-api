"""J3-E — Coach raccordé au profil commun, et attribution entre les trois surfaces.

Mêmes moyens que tests/test_education_capture.py : VRAI PostgreSQL, VRAIES
routes, VRAI pipeline d'évaluation ; générateur, classificateurs et évaluateur
SIMULÉS. Ce qui est commun à Éducation et à Coach y est déjà couvert ; ici :

- Coach absent par défaut, routes exactes, capture commune aux deux surfaces ;
- prompt historique conservé, même profil, doctrine de décision ;
- provenance propre : aucun événement, tâche ou ACK ne passe d'une surface à l'autre ;
- aides de Coach vers Éducation et Décrypter, et inversement ;
- rejeu, isolation, affichage non confirmé, ordre des messages ;
- contrat d'évaluation Coach : une compétence principale, une secondaire au plus.
"""
import ast
import inspect
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core import cross_surface_support as css
from core import education_cognitive_runtime as ecr
from core import evaluation_input as ei
from core import evaluation_runtime as rt
from core import local_evaluator as le
from core.authz_f2 import coach_generation as coach_gen
from core.authz_f2 import commands as c
from core.authz_f2 import education_capture as ecap
from core.authz_f2 import education_generation as edu
from core.authz_f2_http.education import EducationHttpConfig
from core.authz_f2_http.isolated import PersonalHttpConfigError, build_isolated_personal_app
from core.adaptation_state import load_adaptation_state
from core.coach_engine import build_system_prompt
from core.f2_runtime import resources
from core.pedagogie_library import lookup_method
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
from core.route_policy import registry
from tests.authz_f2_pr9b1_support import legacy_route  # noqa: F401 — fixture
from tests.authz_f2_pr9b2_support import MODEL, FakeClock
from tests.authz_f2_pr9c1b_support import REPLY_MOAT
from tests.authz_f2_pr9c1b_support import schema  # noqa: F401 — fixture
from tests.authz_f2_support import USER_A, USER_B
from tests.demo_f2 import pedagogy_evaluator as judge
from tests.demo_f2.guidance_classifiers import OPERATING, VELUNOR_THESIS
from tests.demo_f2.pedagogy import evaluate
from tests.demo_f2.pedagogy_evaluator import SimulatedEvaluator
from tests.f2_http_support import ORIGIN, csrf_keyring
from tests.test_decryptage_guidance import MARK, Probe
from tests.test_education_capture import (
    CONV,
    DONE,
    EXPLANATION,
    NEW,
    OWN,
    PLAIN,
    TASK,
    Script,
    build,
    conversation,
    decrypter,
    discovered,
    events,
    metadata_of,
    patch_metadata,
    said,
    solve,
    traces,
)
from tests.test_education_guidance import alice, bruno, engine, env, refused, Sessions  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_guidance import _ask, _costs, _dump, _learn, _revenue
from tests.test_pedagogical_orchestrator import _refresh
from tests.test_pedagogical_orchestrator import taxonomy  # noqa: F401 — fixture

TURNS, ACK = "/api/v2/me/coach/turns", "/api/v2/me/coach/ack"
COACH_CONV = "conv-coach-1"


def composed(env, script, *, probe=None, capture=True, **surfaces):  # noqa: F811
    config = EducationHttpConfig(claude=script, model=MODEL, monotonic=script.clock, capture=capture,
                                 guidance=probe.guidance() if probe else None)
    return build_isolated_personal_app(
        engine=env.engine, keyring=env.keyring, allowed_origins=[ORIGIN], csrf_keyring=csrf_keyring(),
        fault_hook=env.hook, **(surfaces or {"education": config, "coach": config}))


@pytest.fixture
def surfaces(env):  # noqa: F811
    """(Éducation, Coach) : les deux surfaces d'une même application."""
    script = Script(FakeClock())
    app = composed(env, script)
    return conversation(app, script), conversation(app, script, TURNS, ACK)


@pytest.fixture
def education(surfaces):
    return surfaces[0]


@pytest.fixture
def coach(surfaces):
    return surfaces[1]


def coached(Sessions):  # noqa: N803, F811
    return events(Sessions, ecr.COACH.event_origin)


# --------------------------------------------------------------------------
# Sans base : inactif par défaut, périmètre fermé, doctrine
# --------------------------------------------------------------------------

def test_coach_is_off_unless_explicitly_requested():
    assert inspect.signature(build_isolated_personal_app).parameters["coach"].default is None
    assert "coach" not in inspect.getsource(resources.build_f2_resources)
    fields = dict.fromkeys(("engine", "supabase", "mailer", "eodhd", "fmp", "claude"))
    build_resources = lambda **k: resources.F2Resources(resources.ResourceOwner(), **fields, **k)  # noqa: E731
    assert [build_resources(**k).coach for k in ({}, {"coach": 1}, {"coach": True}, {"education": True})] == [
        False, False, True, False]


def test_the_coach_routes_are_exactly_two_registered_pairs():
    pairs = registry.pairs_of(registry.F2_PERSONAL_COACH)
    assert pairs == {("POST", TURNS), ("POST", ACK)}
    assert not pairs & registry.pairs_of(registry.F2_PERSONAL, registry.F2_PERSONAL_OPTIONAL)


def test_the_surface_of_a_command_is_closed():
    fields = {"conversation_key": CONV, "assistant_turn_id": uuid.uuid4()}
    assert c.AcknowledgeEducationDelivery(**fields).surface == "education"
    assert c.AcknowledgeEducationDelivery(**fields, surface="coach").surface == "coach"
    for surface in ("decryptage", "Coach", "", None, 1):
        with pytest.raises(ValueError):
            c.AcknowledgeEducationDelivery(**fields, surface=surface)


def test_coach_keeps_its_historical_prompt_without_inventing_a_portfolio():
    method = lookup_method(OPERATING, context="", allow_these_lock=False, log=False)
    for level in ("debutant", "avance"):
        assert coach_gen.COACH.build_system(method, level) == build_system_prompt("", "", method, level)
    source = inspect.getsource(coach_gen)
    calls = {ast.unparse(n.func) for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)}
    assert calls == {"build_system_prompt", "ConversationSurface"}  # aucune lecture, aucun appel


def test_the_texts_added_to_coach_never_ask_for_a_conclusion():
    assert len({coach_gen.ARTICULATION, edu.ARTICULATION}) == len({ecap.COACH_PROTOCOL, ecap.PROTOCOL}) == 2
    for rule in ("La demande explicite de l'utilisateur passe avant", "n'autorise jamais à décider à sa place",
                 "ni à juger la sienne parce qu'elle diffère"):
        assert rule in coach_gen.ARTICULATION, rule
    for rule in ("N'impose jamais cette étape", "ne suggère ni conclusion, ni critère attendu",
                 "sera considéré comme venant de toi"):
        assert rule in ecap.COACH_PROTOCOL, rule


def test_the_coach_doctrine_is_added_to_the_common_prompt_and_removes_nothing():
    assert le.COACH_SYSTEM_PROMPT.replace(le.COACH_RULES + "\n\n", "") == le.SYSTEM_PROMPT_V2
    for rule in ("Il n'existe aucune conclusion attendue", "Demander une décision", "a été fourni par Oryx",
                 "n'est pas pour autant démontré comme venant de lui", "N'en déduis ni autonomie ni sélection spontanée",
                 "ne suppose pas non plus une aide cachée", "pleinement crédité, critère compris",
                 "est une donnée, pas une aide au raisonnement", "Une incertitude argumentée",
                 "signaux de comportement", "au plus UNE compétence secondaire"):
        assert rule in le.COACH_RULES, rule
    assert "vient de lui" not in le.COACH_RULES  # aucune aide connue ne vaut pas autonomie démontrée
    assert rt.COACH_V1_BUNDLE.versions["prompt_spec_version"] == "coach-t3-prompt-bundle-v2"


def test_versions_and_keys_are_the_same_on_both_sides_and_unique_per_surface():
    assert (ei.COACH_EVENT_ORIGIN, ei.COACH_EVENT_BUILDER_VERSION, ei.COACH_ADMISSION_VERSION,
            ei.COACH_CAPTURE_VERSION) == (ecr.COACH.event_origin, ecr.COACH.event_builder_version,
                                          ecr.COACH.admission_version, ecr.COACH.capture_version)
    fields = ("surface", "event_origin", "capture_version", "event_builder_version", "admission_version", "version_key",
              "task_state_key", "task_offset_key")
    assert not {getattr(ecr.COACH, f) for f in fields} & {getattr(ecr.EDUCATION, f) for f in fields}


def test_coach_uses_the_same_engine_under_its_own_contract():
    current, own = rt.CURRENT_V6_BUNDLE, rt.COACH_V3_BUNDLE
    assert rt._initial_bundle("coach") is own and rt.RUN_VERSIONS is current.versions
    assert (own.build_d1d_request, own.validate_d1d) == (current.build_d1d_request, current.validate_d1d)
    changed = {k for k in current.versions if current.versions[k] != own.versions[k]}
    # Stades, taxonomie et localisation : ceux du moteur commun.
    assert changed == {"normalization_version", "evaluation_schema_version", "evaluator_version", "prompt_spec_version"}


def _observation(index, competency, role):
    token = "contribution_1"
    return {"observation_token": f"observation_{index}", "observation_role": role, "competency_code": competency,
            "primary_user_action": {"action": ("explain", "hypothesize", "connect")[index - 1], "contribution_token": token}, "contributive_user_actions": [],
            "elicitation_mode": "prompted", "task_kind": None, "support_level": "none", "polarity": "supportive",
            "evidence_strength": "medium", "contradiction_scope": None, "error_type": None,
            "observation_text": f"Raisonnement {index}.", "source_contribution_tokens": [token],
            "residual_cognitive_work": {"operations_left_to_user": ["Tout."], "materially_used_support_refs": [],
                                        "summary": "Travail propre."},
            "stage_basis": {"contextualized_use": True, "substantive_selection_adaptation_interpretation": True,
                            "semantic_mechanism_explained": True, "cognitive_discrimination": True}}


@pytest.mark.parametrize("found, accepted", [
    ([], True),                                                          # rien démontré : ni preuve, ni contradiction
    ([("C11", "primary")], True),
    ([("C11", "primary"), ("C6", "secondary")], True),
    ([("C11", "primary"), ("C11", "primary")], True),
    ([("C11", "primary"), ("C6", "primary")], False),
    ([("C11", "primary"), ("C6", "secondary"), ("C4", "secondary")], False),
    ([("C11", "primary"), ("C11", "secondary")], False)])
def test_one_primary_competency_and_at_most_one_secondary(found, accepted):
    payload = {"event": {}, "stimulus": {"visible_content": TASK}, "support_catalog": [],
               "contributions": [{"contribution_token": "contribution_1", "text": OWN, "support_before": []}]}
    raw = {"observations": [_observation(i, *item) for i, item in enumerate(found, 1)]}
    common = le.validate_local_evaluation_result_v3(raw, payload)
    assert len(common) == len(found)  # contrat commun : inchangé, toujours plus large
    if accepted:
        assert le.validate_single_primary_evaluation_result(raw, payload) == common
    else:
        with pytest.raises(le.EvaluationOutputInvalid):
            le.validate_single_primary_evaluation_result(raw, payload)


def test_the_coach_request_carries_its_doctrine_and_the_common_data():
    reference = load_taxonomy_v1()[0]["competencies"]
    payload = {"stimulus": {"visible_content": TASK}}
    own, common = (f(payload, reference) for f in (le.build_coach_evaluator_request, le.build_evaluator_request_v2))
    assert own.user == common.user and own.system == le.COACH_SYSTEM_PROMPT != common.system


# --------------------------------------------------------------------------
# Composition, accès, personnalisation
# --------------------------------------------------------------------------

def test_pg_each_surface_exists_only_when_provided_and_captures_agree(env, alice):  # noqa: F811
    script = Script(FakeClock())
    config = {on: EducationHttpConfig(claude=script, model=MODEL, monotonic=script.clock, capture=on) for on in (True, False)}
    only_education = composed(env, script, education=config[True])
    only_coach = composed(env, script, coach=config[True])
    for absent in (conversation(only_education, script, TURNS, ACK), conversation(only_coach, script)):
        assert absent.turn(alice, "Bonjour.").status_code == 404  # route jamais montée
    assert conversation(only_coach, script, TURNS, ACK).turn(alice, "Bonjour.").status_code == 200
    with pytest.raises(PersonalHttpConfigError):  # aides de l'une inconnues des productions de l'autre
        composed(env, script, education=config[True], coach=config[False])
    with pytest.raises(PersonalHttpConfigError):
        composed(env, script, coach=object())


def test_pg_the_shared_profile_shapes_coach(env, alice, bruno, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _learn(Sessions, release_id, _costs(m), user_id=USER_B)
    script = Script(FakeClock())
    client = conversation(composed(env, script, probe=Probe()), script, TURNS, ACK)
    client.shown(alice, OPERATING, conv="conv-a")
    client.shown(bruno, OPERATING, conv="conv-b")
    first, second = script.systems
    base = ecap.with_protocol(build_system_prompt("", "", lookup_method(
        OPERATING, context="", allow_these_lock=False, log=False), "debutant"), ecap.COACH_PROTOCOL)
    assert first != second and first.split(MARK)[0] == second.split(MARK)[0]
    assert coach_gen.ARTICULATION in first and edu.ARTICULATION not in first
    assert ecap.COACH_PROTOCOL in first and ecap.PROTOCOL not in first
    assert build_system_prompt("", "", None, "debutant") in base and USER_A not in first


# --------------------------------------------------------------------------
# Production : provenance propre à chaque surface
# --------------------------------------------------------------------------

def test_pg_a_reasoning_built_in_coach_is_one_coach_event(coach, alice, Sessions):  # noqa: F811
    opening, _ = solve(coach, alice)
    (event,) = coached(Sessions)
    assert events(Sessions) == [] and discovered(Sessions) == [event.id]
    assert (event.status, said(event), event.event_builder_version) == ("finalized", [OWN], "coach-event-builder-v1")
    assert event.stimulus_snapshot == {"visible_content": TASK, "assistant_turn_id": opening["assistant_turn_id"]}
    assert [t["surface"] for t in traces(Sessions, event.id)] == ["coach"]
    sent = json.dumps(build(Sessions, event.id).evaluator_payload, ensure_ascii=False)
    for hidden in ("coach", "assistant_turn_id", USER_A, "ORYX_TASK"):
        assert hidden not in sent, hidden


def test_pg_a_decision_request_without_a_question_from_coach_is_never_evidence(coach, alice, Sessions):  # noqa: F811
    for message in ("Je vends ou pas ?", "D'accord.", "On passe à la suite.", OWN):
        coach.shown(alice, message)
    assert coached(Sessions) == [] and discovered(Sessions) == []


def test_pg_a_task_of_one_surface_is_untouched_by_the_other(surfaces, alice, Sessions):  # noqa: F811
    education, coach = surfaces  # noqa: F811
    education.shown(alice, "Explique-moi les coûts.", NEW)
    coach.shown(alice, "Aide-moi à décider.", NEW, conv=COACH_CONV)
    coach.shown(alice, OWN, DONE, conv=COACH_CONV)
    (lesson,), (decision,) = events(Sessions), coached(Sessions)
    assert (lesson.status, said(lesson)) == ("open", [])
    assert (decision.status, said(decision)) == ("finalized", [OWN])


def test_pg_a_conversation_and_an_ack_belong_to_one_surface(surfaces, alice, bruno, Sessions, engine):  # noqa: F811
    education, coach = surfaces  # noqa: F811
    pending = coach.turn(alice, "Aide-moi à décider.", NEW)
    before = _dump(engine)
    refused(education.ack(alice, pending), 404, "not_found")   # bon utilisateur, mauvaise surface
    refused(coach.ack(bruno, pending), 404, "not_found")
    refused(coach.turn(bruno, OWN), 404, "not_found")          # conversation d'Alice
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"} and coached(Sessions) == []
    assert coach.ack(alice, pending).status_code == 200 and len(coached(Sessions)) == 1


def test_pg_a_replayed_coach_turn_is_credited_once_even_if_sent_to_education(surfaces, alice, Sessions, engine):  # noqa: F811
    education, coach = surfaces  # noqa: F811
    coach.shown(alice, "Aide-moi à décider.", NEW)
    turn_id = uuid.uuid4()
    first = coach.turn(alice, OWN, "Première réponse.", turn_id=turn_id)
    before = _dump(engine)
    assert coach.turn(alice, OWN, "Autre.", turn_id=turn_id).json() == first.json()
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"}
    # L'identité d'un tour inclut sa surface (contrainte unique existante) : envoyé à
    # Éducation, c'est un autre tour. Sans tâche affichée là-bas, il ne crédite rien.
    other = education.turn(alice, OWN, "Autre.", turn_id=turn_id)
    assert other.status_code == 200 and other.json()["assistant_turn_id"] != first.json()["assistant_turn_id"]
    assert said(coached(Sessions)[0]) == [OWN] and events(Sessions) == []


@pytest.mark.parametrize("late", ["question", "message"])
def test_pg_only_what_was_displayed_at_reception_counts(coach, alice, Sessions, late):  # noqa: F811
    opening = coach.turn(alice, "Aide-moi à décider.", NEW)
    if late == "question":       # question confirmée pendant la génération : le message la précédait
        coach.turn(alice, OWN, during=lambda: coach.ack(alice, opening))
        (event,) = coached(Sessions)
        assert (event.status, said(event)) == ("open", [])
        return
    coach.ack(alice, opening)    # un message plus récent, enregistré le premier : ordre incertain
    coach.turn(alice, OWN, during=lambda: coach.shown(alice, "Et le loyer ?", "Le loyer ne baisse pas."))
    coach.shown(alice, "Merci.", DONE)
    (event,) = coached(Sessions)
    assert event.status == "finalized" and discovered(Sessions) == []
    with pytest.raises(ei.ExcludedFromEvaluation):
        build(Sessions, event.id)


# --------------------------------------------------------------------------
# Aides entre les trois surfaces
# --------------------------------------------------------------------------

@pytest.mark.parametrize("origin", ["education", "coach"])
def test_pg_help_shown_in_one_conversation_reaches_the_other(surfaces, alice, Sessions, origin):  # noqa: F811
    education, coach = surfaces  # noqa: F811
    source, target = (education, coach) if origin == "education" else (coach, education)
    shown = source.shown(alice, "Explique.", "Le loyer ne baisse pas.")
    solve(target, alice, conv="conv-cible")
    (event,) = coached(Sessions) if origin == "education" else events(Sessions)
    found = {t["surface"]: t["assistant_turn_id"] for t in traces(Sessions, event.id)}
    assert set(found) == {"education", "coach"} and found[origin] == shown["assistant_turn_id"]
    payload = build(Sessions, event.id).evaluator_payload
    (token,) = [s["support_token"] for s in payload["support_catalog"] if s["visible_content"] == "Le loyer ne baisse pas."]
    assert token in payload["contributions"][0]["support_before"]


@pytest.mark.parametrize("origin", ["education", "coach"])
def test_pg_an_unconfirmed_reply_elsewhere_excludes_the_reasoning(surfaces, alice, Sessions, origin):  # noqa: F811
    education, coach = surfaces  # noqa: F811
    source, target = (education, coach) if origin == "education" else (coach, education)
    source.turn(alice, "Explique.", "Le loyer ne baisse pas.")  # jamais confirmée
    solve(target, alice, conv="conv-cible")
    (event,) = coached(Sessions) if origin == "education" else events(Sessions)
    assert event.status == "finalized" and discovered(Sessions) == []


def test_pg_decrypter_help_reaches_coach(coach, env, alice, Sessions):  # noqa: F811
    shown = decrypter(env, alice, "conv-dec")
    solve(coach, alice)
    (event,) = coached(Sessions)
    assert str(shown) in [t["assistant_turn_id"] for t in traces(Sessions, event.id) if t["surface"] == "decryptage"]
    build(Sessions, event.id)


def test_pg_coach_help_reaches_decrypter_or_excludes_it(coach, env, alice, Sessions):  # noqa: F811
    decrypter(env, alice, "conv-dec")
    coach.shown(alice, "Aide-moi à décider.", EXPLANATION)
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT)
    first = events(Sessions, "decryptage")[0]
    assert metadata_of(env, turn)["external_support"]["version"] == css.SUPPORT_ATTRIBUTION_VERSION
    assert EXPLANATION in [s["visible_content"] for s in build(Sessions, first.id).evaluator_payload["support_catalog"]]
    coach.turn(alice, "Encore.", "Autre aide.")  # jamais confirmée
    later = decrypter(env, alice, "conv-dec", OWN + " Bis.", text=REPLY_MOAT.replace(":moat", ":chiffres"))
    assert metadata_of(env, later)[css.EXCLUSION_KEY] == [css.UNCONFIRMED_HELP]


def test_pg_help_never_crosses_users(surfaces, alice, bruno, Sessions):  # noqa: F811
    education, coach = surfaces  # noqa: F811
    education.shown(bruno, "Explique.", "Aide montrée à Bruno.", conv="conv-bruno")
    coach.turn(bruno, "Explique.", "Aide jamais confirmée.", conv="conv-bruno-2")
    solve(coach, alice)
    (event,) = coached(Sessions)
    assert [t["visible_content"] for t in traces(Sessions, event.id)] == [EXPLANATION]
    assert discovered(Sessions) == [event.id]


def test_pg_an_attribution_recorded_before_coach_stays_readable(surfaces, env, alice, Sessions, engine):  # noqa: F811
    """Un tour J3-D3 (version 2) ne connaissait pas Coach : relu avec SES
    surfaces ; une aide de Coach n'y est jamais acceptée."""
    education, coach = surfaces  # noqa: F811
    decrypter(env, alice, "conv-dec")
    lesson = education.shown(alice, "Explique.", EXPLANATION)
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT)
    support = metadata_of(env, turn)["external_support"]
    first = events(Sessions, "decryptage")[0]
    assert support["assistant_turn_ids"] == [lesson["assistant_turn_id"]]
    patch_metadata(engine, turn, external_support={**support, "version": "cross-surface-support-v2"})
    build(Sessions, first.id)
    advice = coach.shown(alice, "Aide-moi.", "Aide de Coach.")
    turn = decrypter(env, alice, "conv-dec", OWN + " Bis.", text=REPLY_MOAT.replace(":moat", ":chiffres"))
    support = metadata_of(env, turn)["external_support"]
    assert advice["assistant_turn_id"] in support["assistant_turn_ids"]
    second = events(Sessions, "decryptage")[1]
    build(Sessions, second.id)
    patch_metadata(engine, turn, external_support={**support, "version": "cross-surface-support-v2"})
    with pytest.raises(ei.EvaluationInputError):
        build(Sessions, second.id)


def test_pg_any_provenance_gap_is_refused(surfaces, alice, Sessions, engine):  # noqa: F811
    education, coach = surfaces  # noqa: F811
    opening, closing = solve(coach, alice)
    (event,) = coached(Sessions)
    build(Sessions, event.id)

    def broken(statement, **params):
        with engine.connect() as conn:
            transaction = conn.begin()
            conn.execute(sa.text(statement), params)
            with Session(bind=conn) as db, pytest.raises(ei.EvaluationInputError):
                ei.build_evaluation_input(db, event_id=event.id)
            transaction.rollback()

    for origin in ("education", "decryptage", "autre"):
        broken("UPDATE cognitive_events SET event_origin = :o WHERE id = :i", o=origin, i=event.id)
    broken("UPDATE support_traces SET support_payload = support_payload || '{\"surface\": \"education\"}'")
    set_metadata = "UPDATE assistant_deliveries SET private_metadata = private_metadata || CAST(:p AS jsonb) WHERE id = :i"
    for key, value in (("coach_capture_version", "education-cognitive-runtime-v2"), ("coach_capture_version", None),
                       ("received_at", None), ("input_event_id", None)):
        broken(set_metadata, p=json.dumps({key: value}), i=closing["assistant_turn_id"])
    broken(set_metadata, p=json.dumps({"coach_task_state": "none"}), i=opening["assistant_turn_id"])


# --------------------------------------------------------------------------
# Évaluation réelle, évaluateur simulé
# --------------------------------------------------------------------------

def test_pg_the_worker_evaluates_a_coach_event_once_under_the_coach_contract(coach, env, alice, taxonomy,  # noqa: F811
                                                                              Sessions):  # noqa: F811
    solve(coach, alice, EXPLANATION[:30])  # copie d'une partie de l'explication d'Oryx
    coach.shown(alice, "Aide-moi encore.", NEW)
    coach.shown(alice, "Je vends ou pas ?", DONE)
    provider, cutoff = SimulatedEvaluator(), datetime.now(timezone.utc) - timedelta(days=1)
    assert evaluate(Sessions, cutoff, provider) == 2
    runs = env.rows("SELECT execution_status, evaluation_schema_version, normalization_version FROM observation_evaluation_runs")
    assert [tuple(run.values()) for run in map(dict, runs)] == [
        ("completed", "coach-evaluation-schema-v3", "coach-normalization-v1")] * 2
    # Une copie sans crédit ; la demande de décision ne laisse aucune observation, ni pour ni contre.
    (seen,) = env.rows("SELECT support_level, local_stage FROM pedagogical_observations")
    assert (seen["support_level"], seen["local_stage"]) == ("answer_given", "none")
    assert evaluate(Sessions, cutoff, provider) == 0


# --------------------------------------------------------------------------
# Même raisonnement répété, pour la même tâche, dans deux surfaces
# --------------------------------------------------------------------------

def _facts(claim) -> set:
    """Faits de confiance d'une claim : lecture descriptive, jamais un crédit."""
    if claim.confidence_profile is None:
        return set()
    return {fact["code"] for dimension in ("independence", "temporal_validation")
            for fact in claim.confidence_profile[dimension]["facts"]}


def _credit(competency) -> tuple:
    """Tout ce qui vaut acquis : stade, puis statut, base et périmètre de chaque stade."""
    return competency.current_stage, [(claim.stage, claim.status, claim.basis_mode, claim.mastery_assessment,
                                       set(claim.represented_capability_definition_ids)) for claim in competency.claims]


INDEPENDENCE_CREDITS = {"independence_evidence_present", "independent_remobilization_present", "durability_evidence_present"}


@pytest.mark.parametrize("first", ["education", "coach"])
@pytest.mark.parametrize("text, codes, stage", [
    (judge.ALICE_KEEPS, None, "application"),                     # déjà complet : pas de stade supérieur
    (judge.CHLOE_GIVEN, None, "discovery"),                       # partiel : deux fois la même moitié
    (judge.CHLOE_GIVEN, ("C11_A", "C11_B"), "discovery")])        # jugé différemment : deux moitiés d'un seul raisonnement
def test_pg_the_same_reasoning_repeated_on_two_surfaces_earns_nothing_more(  # noqa: F811
        surfaces, alice, env, taxonomy, Sessions, monkeypatch, first, text, codes, stage):  # noqa: F811
    order = list(zip(("education", "coach"), surfaces, strict=True))
    order = order if first == "education" else order[::-1]
    cutoff, provider, seen = datetime.now(timezone.utc) - timedelta(days=1), SimulatedEvaluator(), []
    task = f"Compare avec ta thèse.\n<!--ORYX_TASK:new-->\n{TASK}"
    for index, (name, surface) in enumerate(order):
        surface.shown(alice, "Pose-moi une question.", task, conv=f"conv-{name}")
        surface.shown(alice, text, DONE, conv=f"conv-{name}")
        if codes:
            described = judge.JUDGEMENTS[text]["observation_text"]
            monkeypatch.setitem(judge._CAPABILITIES, described, {codes[index]: [0]})
        assert evaluate(Sessions, cutoff, provider) == 1
        assert _refresh(Sessions, USER_A) == {"C11": "inferred"}
        with Sessions() as db:
            (state,) = load_adaptation_state(db, user_id=USER_A).competencies
        seen.append((state, _ask(Sessions, VELUNOR_THESIS, USER_A)))
    (once, before), (twice, after) = seen
    # Deux épisodes réellement évalués, dans leur propre provenance...
    rows = env.rows("SELECT e.event_origin, o.support_level FROM pedagogical_observations o "
                    "JOIN observation_evaluation_runs r ON r.id = o.evaluation_run_id JOIN cognitive_events e ON e.id = r.event_id")
    assert sorted(tuple(dict(row).values()) for row in rows) == [("coach", "none"), ("education", "none")]
    # ... mais ni stade, ni base, ni indépendance, ni consigne de plus.
    assert once.current_stage == twice.current_stage == stage
    if not codes:
        assert _credit(once) == _credit(twice)
    assert [(c.stage, c.status) for c in once.claims] == [(c.stage, c.status) for c in twice.claims]
    for claim in twice.claims:
        assert not _facts(claim) & INDEPENDENCE_CREDITS, claim.stage
    assert any("independence_not_established" in _facts(claim) for claim in twice.claims)
    assert after == before
    (need,) = twice.validation_needs  # une confirmation en contexte indépendant reste attendue
    assert (need.intent, need.target_stage, need.reason_codes) == (
        "confirmation", stage, ("independence_not_established_on_current_basis",))
    for table in ("observation_dependencies", "observation_transfers", "observation_revalidations"):
        assert env.rows(f"SELECT count(*) AS n FROM {table}")[0]["n"] == 0
