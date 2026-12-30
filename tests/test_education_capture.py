"""J3-D3 — preuves pédagogiques d'Éducation et attribution du support.

VRAI PostgreSQL, VRAIES routes (admission, runner, pont ORM, livraison
canonique, ACK), VRAI pipeline d'évaluation D1A -> D1B -> D1D -> observations ;
générateur, classificateurs et évaluateur SIMULÉS. Couvre :

- capture inactive par défaut ; contrat fermé du tour et de l'ACK ;
- aucune question, aucun ACK et aucune réponse d'Oryx ne devient une preuve ;
- une tâche n'existe qu'une fois affichée ; rejeux sans double contribution ;
- aides des deux surfaces transmises à l'évaluateur, provenance vérifiée ;
- réponse Décrypter personnalisée ou aide non confirmée : exclusion TECHNIQUE ;
- isolation entre utilisateurs.
"""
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
from core.authz_f2 import commands as c
from core.authz_f2 import decryptage_generation as dg
from core.authz_f2 import education_capture as ecap
from core.authz_f2.decryptage_candidate import ResponseUnusable
from core.authz_f2.runner import AUTHORIZED
from core.authz_f2_http.education import EducationHttpConfig
from core.authz_f2_http.isolated import build_isolated_personal_app
from core.f2_runtime import resources
from core.models import AssistantDelivery, CognitiveEvent, SupportTrace
from tests.authz_f2_pr9b1_support import legacy_route  # noqa: F401 — fixture
from tests.authz_f2_pr9b2_support import MODEL, FakeClaude, FakeClock, reply
from tests.authz_f2_pr9c1b_support import REPLY_BUSINESS, REPLY_MOAT, next_turn
from tests.authz_f2_pr9c1b_support import schema  # noqa: F401 — fixture
from tests.authz_f2_pr9c3_support import c3_headers, post
from tests.authz_f2_support import USER_A, USER_B
from tests.demo_f2.guidance_classifiers import SHOCK
from tests.demo_f2.pedagogy import evaluate
from tests.demo_f2.pedagogy_evaluator import SimulatedEvaluator
from tests.f2_http_support import ORIGIN, csrf_keyring
from tests.test_decryptage_guidance import Probe
from tests.test_education_guidance import refused
from tests.test_education_guidance import alice, bruno, engine, env, Sessions  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_guidance import _dump
from tests.test_pedagogical_orchestrator import taxonomy  # noqa: F401 — fixture

TURNS, ACK = "/api/v2/me/education/turns", "/api/v2/me/education/ack"
CONV = "conv-edu-1"
EXPLANATION = "Un coût fixe reste dû même quand l'activité baisse."
TASK = "Une salle de sport perd un tiers de ses abonnés : que devient son résultat ?"
NEW = f"{EXPLANATION}\n<!--ORYX_TASK:new-->\n{TASK}"
PLAIN = "Regarde ce qui reste à payer chaque mois."
OWN = "Le loyer et les salaires restent, donc le résultat baisse plus vite que les abonnements."


class Script:
    """Générateur simulé : une réponse programmée par appel."""

    def __init__(self, clock):
        self.clock, self.next, self.systems = clock, PLAIN, []
        self.during = None  # échange concurrent, joué UNE fois pendant la génération

    def create_message(self, **kwargs):
        self.systems.append(kwargs["system"])
        answer, during, self.during = self.next, self.during, None
        if during is not None:
            during()
        return reply(answer)


def conversation(app, script, turns=TURNS, ack=ACK):
    """Client d'une surface de conversation, par ses vraies routes."""

    class Surface:
        generator = script

        @staticmethod
        def turn(issued, question, answer=PLAIN, *, conv=CONV, turn_id=None, context="", during=None):
            script.next, script.during = answer, during
            return post(app, turns, json.dumps({
                "conversation_key": conv, "client_turn_id": str(turn_id or uuid.uuid4()), "question": question,
                "context": context}).encode(), c3_headers(issued))

        @staticmethod
        def ack(issued, response, *, conv=CONV):
            turn_id = response if isinstance(response, str) else response.json()["assistant_turn_id"]
            return post(app, ack, json.dumps({"conversation_key": conv, "assistant_turn_id": turn_id}).encode(),
                        c3_headers(issued))

        def shown(self, issued, question, answer=PLAIN, **kwargs):
            response = self.turn(issued, question, answer, **kwargs)
            assert response.status_code == 200, response.text
            acked = self.ack(issued, response, conv=kwargs.get("conv", CONV))
            assert (acked.status_code, acked.json()["delivery_status"]) == (200, "delivered"), acked.text
            return response.json()

        post = staticmethod(lambda issued, path, body: post(app, path, body, c3_headers(issued)))

    return Surface()


@pytest.fixture
def surface(env):  # noqa: F811
    clock = FakeClock()
    script = Script(clock)
    return conversation(build_isolated_personal_app(
        engine=env.engine, keyring=env.keyring, allowed_origins=[ORIGIN], csrf_keyring=csrf_keyring(),
        fault_hook=env.hook, education=EducationHttpConfig(claude=script, model=MODEL, monotonic=clock, capture=True)),
        script)


def events(Sessions, origin=ecr.EDUCATION.event_origin):  # noqa: N803, F811
    with Sessions() as db:
        return list(db.execute(sa.select(CognitiveEvent).where(CognitiveEvent.event_origin == origin)
                               .order_by(CognitiveEvent.started_at)).scalars())


def traces(Sessions, event_id):  # noqa: N803, F811
    with Sessions() as db:
        return [t.support_payload for t in db.execute(
            sa.select(SupportTrace).where(SupportTrace.cognitive_event_id == event_id)
            .order_by(SupportTrace.sequence_no)).scalars()]


def build(Sessions, event_id):  # noqa: N803, F811
    with Sessions() as db:
        return ei.build_evaluation_input(db, event_id=event_id)


def discovered(Sessions):  # noqa: N803, F811
    with Sessions() as db:
        return rt.discover_new_events(db, cutoff=datetime.now(timezone.utc) - timedelta(days=1), limit=50)


def patch_metadata(engine, delivery_id, **changes):  # noqa: F811
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE assistant_deliveries SET private_metadata = private_metadata || CAST(:c AS jsonb) "
                             "WHERE id = :i"), {"c": json.dumps(changes), "i": delivery_id})


def solve(surface, issued, text=OWN, **kwargs):
    """Tâche posée et affichée, réponse de l'utilisateur, clôture affichée."""
    opening = surface.shown(issued, "Explique-moi les coûts.", NEW, **kwargs)
    closing = surface.shown(issued, text, "C'est noté.\n<!--ORYX_TASK:done-->", **kwargs)
    return opening, closing


# --------------------------------------------------------------------------
# Sans base
# --------------------------------------------------------------------------

def test_capture_is_off_unless_explicitly_requested():
    clock = FakeClock()
    assert EducationHttpConfig(claude=FakeClaude(clock), model=MODEL).capture is False
    with pytest.raises(TypeError):
        EducationHttpConfig(claude=FakeClaude(clock), model=MODEL, capture=1)
    fields = dict.fromkeys(("engine", "supabase", "mailer", "eodhd", "fmp", "claude"))
    build_resources = lambda **k: resources.F2Resources(resources.ResourceOwner(), **fields, **k)  # noqa: E731
    assert build_resources().education_capture is False
    assert build_resources(education_capture=1).education_capture is False
    assert build_resources(education_capture=True).education_capture is True


@pytest.mark.parametrize("raw, text, state, offset", [
    (PLAIN, PLAIN, "none", None),
    (NEW, f"{EXPLANATION}\n\n{TASK}", "new", len(EXPLANATION) + 2),
    (f"<!--ORYX_TASK:new-->{TASK}", TASK, "new", 0),
    (f"{PLAIN}\n<!-- ORYX_TASK:done -->", PLAIN, "done", None),
    (f"{PLAIN}\n<!--ORYX_TASK:new-->  ", PLAIN, "none", None),               # énoncé vide
    (f"{PLAIN}\n<!--ORYX_TASK:other-->", PLAIN, "none", None),               # inconnu
    (f"<!--ORYX_TASK:done-->{PLAIN}<!--ORYX_TASK:new-->{TASK}", PLAIN + TASK, "none", None)])  # plusieurs
def test_the_marker_only_segments_and_is_never_shown(raw, text, state, offset):
    result = ecap.split_reply(reply(raw))
    assert (result.text, result.state, result.offset) == (text, state, offset)
    assert TASK not in repr(result)


@pytest.mark.parametrize("raw", ["", "<!--ORYX_TASK:done-->", "a <!--ORYX_TASK:NEW", "ORYX_TASK:new"])
def test_an_unusable_reply_is_never_shown(raw):
    with pytest.raises(ResponseUnusable):
        ecap.split_reply(reply(raw))


def test_versions_and_keys_are_the_same_on_both_sides():
    assert (ei.EDUCATION_EVENT_ORIGIN, ei.EDUCATION_EVENT_BUILDER_VERSION, ei.EDUCATION_ADMISSION_VERSION,
            ei.EDUCATION_CAPTURE_VERSION) == (
        ecr.EDUCATION.event_origin, ecr.EDUCATION.event_builder_version, ecr.EDUCATION.admission_version,
        ecr.EDUCATION.capture_version)
    assert ei.SUPPORT_ATTRIBUTION_VERSION == css.SUPPORT_ATTRIBUTION_VERSION
    assert (ei.EXCLUSION_KEY, ei.GUIDED_EXCLUSION) == (css.EXCLUSION_KEY, css.GUIDED_RESPONSE)
    assert dict(ei._VISIBLE_FIELD) == css.VISIBLE_FIELD


def test_education_uses_the_same_engine_under_its_own_versions():
    current, edu = rt.CURRENT_V6_BUNDLE, rt.EDUCATION_V3_BUNDLE
    assert (edu.build_d1b_request, edu.validate_d1b, edu.build_d1d_request, edu.validate_d1d) == \
        (current.build_d1b_request, current.validate_d1b, current.build_d1d_request, current.validate_d1d)
    assert {k for k in current.versions if current.versions[k] != edu.versions[k]} == {
        "normalization_version", "evaluation_schema_version", "evaluator_version"}
    assert rt._initial_bundle("decryptage") is current and rt._initial_bundle("education") is edu
    assert rt.RUN_VERSIONS is current.versions


# --------------------------------------------------------------------------
# Contrat HTTP
# --------------------------------------------------------------------------

def test_pg_without_capture_the_ack_finds_nothing(env, alice):  # noqa: F811
    body = json.dumps({"conversation_key": CONV, "assistant_turn_id": str(uuid.uuid4())}).encode()
    refused(post(env.app(), ACK, body, c3_headers(alice)), 404, "not_found")


def test_pg_only_the_exact_bodies_are_accepted(surface, alice):  # noqa: F811
    good = {"conversation_key": CONV, "client_turn_id": str(uuid.uuid4()), "question": "a", "context": ""}
    for change in ({"client_turn_id": "x"}, {"conversation_key": ""}, {"conversation_key": " a"}, {"user_id": USER_B},
                   {"task_state": "new"}, {"received_at": "2026-01-01T00:00:00+00:00"}, {"question": " "}, {"support": []}):
        refused(surface.post(alice, TURNS, json.dumps({**good, **change}).encode()), 400, "invalid_request")
    refused(surface.post(alice, TURNS, b'{"question":"a","context":""}'), 400, "invalid_request")
    good = {"conversation_key": CONV, "assistant_turn_id": str(uuid.uuid4())}
    for change in ({"assistant_turn_id": "x"}, {"conversation_key": ""}, {"understood": True}):
        refused(surface.post(alice, ACK, json.dumps({**good, **change}).encode()), 400, "invalid_request")
    assert surface.generator.systems == []


def test_pg_a_replayed_turn_returns_the_first_reply_and_adds_nothing(surface, alice, Sessions, engine):  # noqa: F811
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    turn_id = uuid.uuid4()
    first = surface.turn(alice, OWN, "Première réponse.", turn_id=turn_id)
    before = _dump(engine)
    again = surface.turn(alice, OWN, "Autre réponse.\n<!--ORYX_TASK:done-->", turn_id=turn_id)
    assert again.json() == first.json() and again.json()["response"] == "Première réponse."
    refused(surface.turn(alice, OWN + " !", turn_id=turn_id), 409, "idempotency_conflict")
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"}
    assert len(events(Sessions)[0].user_work_snapshot) == 1
    surface.ack(alice, first)
    before = _dump(engine)
    assert surface.ack(alice, first).json()["delivery_status"] == "delivered"
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"}


def test_pg_users_are_isolated(surface, alice, bruno, Sessions, engine):  # noqa: F811
    opening = surface.shown(alice, "Explique-moi les coûts.", NEW)
    pending = surface.turn(alice, OWN)
    before = _dump(engine)
    refused(surface.ack(bruno, pending), 404, "not_found")
    refused(surface.turn(bruno, OWN), 404, "not_found")  # conversation d'Alice
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"}
    surface.shown(bruno, OWN, conv="conv-bruno")
    (event,) = events(Sessions)
    assert event.user_id == USER_A and len(event.user_work_snapshot) == 1
    assert opening["assistant_turn_id"] == event.stimulus_snapshot["assistant_turn_id"]


# --------------------------------------------------------------------------
# Ce qui devient, ou non, une production
# --------------------------------------------------------------------------

def test_pg_a_conversation_without_a_task_is_never_evidence(surface, alice, Sessions):  # noqa: F811
    for question in ("C'est quoi un coût fixe ?", "J'ai compris.", OWN):
        surface.shown(alice, question)
    assert events(Sessions) == [] and discovered(Sessions) == []


def test_pg_a_task_exists_only_once_displayed(surface, alice, Sessions):  # noqa: F811
    opening = surface.turn(alice, "Explique-moi les coûts.", NEW)
    assert "ORYX_TASK" not in opening.text and ecap.PROTOCOL in surface.generator.systems[0]
    assert events(Sessions) == []
    surface.turn(alice, OWN)  # répond alors que l'affichage n'est pas confirmé
    assert surface.ack(alice, opening).status_code == 200
    assert events(Sessions) == []  # ACK tardif : la réponse suivante existe déjà


def test_pg_a_solved_task_is_one_finalized_event(surface, alice, Sessions):  # noqa: F811
    opening = surface.shown(alice, "Explique-moi les coûts.", NEW)
    surface.shown(alice, "Un indice ?", PLAIN)
    surface.shown(alice, OWN, "Bien.\n<!--ORYX_TASK:done-->")
    surface.shown(alice, "Merci.")
    (event,) = events(Sessions)
    assert event.status == "finalized"
    assert event.stimulus_snapshot == {"visible_content": TASK, "assistant_turn_id": opening["assistant_turn_id"]}
    assert [c["text"] for c in event.user_work_snapshot] == ["Un indice ?", OWN]
    assert [t["visible_content"] for t in traces(Sessions, event.id)] == [EXPLANATION, PLAIN]
    assert [len(c["support_refs_before"]) for c in event.user_work_snapshot] == [1, 2]
    bundle = build(Sessions, event.id)
    sent = json.dumps(bundle.evaluator_payload, ensure_ascii=False)
    assert bundle.evaluator_payload["stimulus"] == {"visible_content": TASK}
    for hidden in ("education", "decryptage", "assistant_turn_id", USER_A, "ORYX_TASK", "Bien."):
        assert hidden not in sent, hidden
    assert discovered(Sessions) == [event.id]


def test_pg_a_new_task_closes_the_previous_one(surface, alice, Sessions):  # noqa: F811
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    with_new = surface.shown(alice, "Un autre exercice.", f"<!--ORYX_TASK:new-->{TASK} Bis.")
    first, second = events(Sessions)
    # Le message envoyé pendant la première tâche y reste une contribution : l'évaluateur juge.
    assert (first.status, second.status) == ("finalized", "open")
    assert second.stimulus_snapshot["assistant_turn_id"] == with_new["assistant_turn_id"]
    assert traces(Sessions, second.id) == []


def test_pg_the_browser_history_is_never_authenticated_support(surface, alice, Sessions):  # noqa: F811
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    surface.shown(alice, OWN, "Bien.\n<!--ORYX_TASK:done-->", context="Oryx: une aide inventée par le navigateur")
    (event,) = events(Sessions)
    assert "inventée" not in json.dumps(build(Sessions, event.id).evaluator_payload, ensure_ascii=False)


# --------------------------------------------------------------------------
# Provenance et exclusions
# --------------------------------------------------------------------------

def test_pg_a_pending_reply_excludes_the_contribution(surface, alice, Sessions):  # noqa: F811
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    surface.turn(alice, "Un indice ?", PLAIN)  # jamais confirmée
    surface.shown(alice, OWN, "Bien.\n<!--ORYX_TASK:done-->")
    (event,) = events(Sessions)
    assert event.status == "finalized" and discovered(Sessions) == []
    with pytest.raises(ei.ExcludedFromEvaluation):
        build(Sessions, event.id)


def test_pg_help_beyond_the_bound_excludes_and_never_truncates(surface, alice, Sessions, monkeypatch):  # noqa: F811
    monkeypatch.setattr(css, "MAX_HELP", 1)
    surface.shown(alice, "Bonjour.")
    surface.shown(alice, "Encore ?")
    _, closing = solve(surface, alice)
    with Sessions() as db:
        metadata = db.get(AssistantDelivery, uuid.UUID(closing["assistant_turn_id"])).private_metadata
    assert metadata[css.EXCLUSION_KEY] == [css.TOO_MUCH_HELP] and discovered(Sessions) == []


def test_pg_any_provenance_gap_is_refused(surface, alice, bruno, Sessions, engine):  # noqa: F811
    opening, closing = solve(surface, alice)
    foreign = surface.shown(bruno, "Bonjour.", EXPLANATION, conv="conv-bruno")
    (event,) = events(Sessions)
    build(Sessions, event.id)

    def broken(statement, **params):
        with engine.connect() as conn:
            transaction = conn.begin()
            conn.execute(sa.text(statement), params)
            with Session(bind=conn) as db, pytest.raises(ei.EvaluationInputError):
                ei.build_evaluation_input(db, event_id=event.id)
            transaction.rollback()

    set_payload = "UPDATE support_traces SET support_payload = support_payload || CAST(:p AS jsonb)"
    broken(set_payload, p=json.dumps({"assistant_turn_id": foreign["assistant_turn_id"]}))   # autre utilisateur
    broken(set_payload, p=json.dumps({"assistant_turn_id": str(uuid.uuid4())}))
    broken(set_payload, p=json.dumps({"visible_content": "autre texte"}))
    broken(set_payload, p=json.dumps({"surface": "decryptage"}))
    broken("UPDATE cognitive_events SET stimulus_snapshot = stimulus_snapshot || CAST(:p AS jsonb) WHERE id = :i",
           p=json.dumps({"visible_content": "autre tâche"}), i=event.id)
    broken("UPDATE cognitive_events SET event_origin = 'decryptage' WHERE id = :i", i=event.id)
    broken("UPDATE cognitive_events SET event_origin = 'coach' WHERE id = :i", i=event.id)
    before_opening = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    for key, value in (("input_event_id", None), ("education_capture_version", "v0"), ("received_at", None),
                       ("received_at", "2026-01-01T00:00:00"), ("received_at", before_opening),
                       ("received_at", (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()),
                       ("education_capture_version", "education-cognitive-runtime-v1"),
                       ("evaluation_exclusion", ["unconfirmed_help"])):
        broken("UPDATE assistant_deliveries SET private_metadata = private_metadata || CAST(:p AS jsonb) WHERE id = :i",
               p=json.dumps({key: value}), i=closing["assistant_turn_id"])
    broken("UPDATE assistant_deliveries SET private_metadata = private_metadata || CAST(:p AS jsonb) WHERE id = :i",
           p=json.dumps({"education_task_state": "none"}), i=opening["assistant_turn_id"])


def test_pg_a_fault_during_the_ack_leaves_the_reply_unconfirmed(surface, env, alice, Sessions, monkeypatch):  # noqa: F811
    opening = surface.turn(alice, "Explique-moi les coûts.", NEW)

    def fail(*args, **kwargs):
        raise RuntimeError("panne")
    with monkeypatch.context() as patched:
        patched.setattr(ecr, "_add_trace", fail)
        refused(surface.ack(alice, opening), 503, "temporarily_unavailable")
    assert events(Sessions) == []
    assert surface.ack(alice, opening).status_code == 200
    assert len(events(Sessions)) == 1


# --------------------------------------------------------------------------
# Décrypter : aides d'Éducation et réponses personnalisées
# --------------------------------------------------------------------------

def decrypter(env, issued, conv, question="", *, probe=None, text=REPLY_BUSINESS, ack=True, during=None):  # noqa: F811
    """Tour Décrypter complet par les vrais services : livraison finalisée,
    confirmée si ack ; during : échange concurrent pendant la génération."""
    outcome, _ = env.answer(issued, probe=probe, command=next_turn(conv, question=question), claude=FakeClaude(
        FakeClock(), text=text, actions={"create_message": during} if during else None))
    assert outcome.status == dg.GENERATED, outcome
    done = env.finalize(issued, outcome.candidate)
    assert done.status == AUTHORIZED, done
    delivery_id = done.value.assistant_delivery_id
    if ack:
        confirm(env, issued, conv, delivery_id)
    return delivery_id


def confirm(env, issued, conv, delivery_id):  # noqa: F811
    (row,) = env.rows("SELECT id FROM decryptage_turn_reservations WHERE assistant_delivery_id = :d", d=delivery_id)
    command = c.AcknowledgeDecryptageDelivery(reservation_id=row["id"], conversation_key=conv, assistant_turn_id=delivery_id)
    assert env.c2(issued, command).status == AUTHORIZED


def metadata_of(env, delivery_id):  # noqa: F811
    return env.delivery(delivery_id)["private_metadata"]


def test_pg_decrypter_help_reaches_education_with_its_provenance(surface, env, alice, Sessions):  # noqa: F811
    shown = decrypter(env, alice, "conv-dec")
    solve(surface, alice)
    (event,) = events(Sessions)
    help_ = [t for t in traces(Sessions, event.id) if t["surface"] == "decryptage"]
    assert [t["assistant_turn_id"] for t in help_] == [str(shown)]
    catalog = build(Sessions, event.id).evaluator_payload["support_catalog"]
    assert help_[0]["visible_content"] in [item["visible_content"] for item in catalog]


def test_pg_education_help_reaches_decrypter(surface, env, alice, Sessions):  # noqa: F811
    before = decrypter(env, alice, "conv-dec")
    surface.shown(alice, "Explique-moi les coûts.", EXPLANATION)
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT)
    first = events(Sessions, "decryptage")[0]
    assert first.status == "finalized"
    assert {"visible_content": EXPLANATION} in traces(Sessions, first.id)
    payload = build(Sessions, first.id).evaluator_payload
    token = next(s["support_token"] for s in payload["support_catalog"] if s["visible_content"] == EXPLANATION)
    assert token in payload["contributions"][0]["support_before"]
    assert set(metadata_of(env, before)) == {"cognitive_runtime_version", "decryptage_step_marker"}  # sans aide : inchangé
    assert metadata_of(env, turn)["external_support"]["version"] == css.SUPPORT_ATTRIBUTION_VERSION
    assert first.id in discovered(Sessions)


def test_pg_unconfirmed_education_help_excludes_the_decrypter_turn(surface, env, alice, Sessions):  # noqa: F811
    decrypter(env, alice, "conv-dec")
    surface.turn(alice, "Explique-moi les coûts.", EXPLANATION)
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT)
    first = events(Sessions, "decryptage")[0]
    assert metadata_of(env, turn)[css.EXCLUSION_KEY] == [css.UNCONFIRMED_HELP]
    assert first.status == "finalized" and first.id not in discovered(Sessions)
    with pytest.raises(ei.ExcludedFromEvaluation):
        build(Sessions, first.id)


def test_pg_a_personalized_decrypter_reply_is_never_an_autonomous_stimulus(env, alice, taxonomy, Sessions):  # noqa: F811
    decrypter(env, alice, "conv-dec")                                                 # stimulus ordinaire
    guided = decrypter(env, alice, "conv-dec", SHOCK, probe=Probe(), text=REPLY_MOAT)  # réponse personnalisée
    decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT.replace(":moat", ":chiffres"))
    ordinary, personalized = events(Sessions, "decryptage")[:2]
    assert metadata_of(env, guided)[css.EXCLUSION_KEY] == [css.GUIDED_RESPONSE]
    assert "consigne" not in json.dumps(metadata_of(env, guided))
    assert (ordinary.status, personalized.status) == ("finalized", "finalized")
    # La production ANTÉRIEURE à l'aide reste évaluable ; celle qui la suit, jamais.
    assert discovered(Sessions) == [ordinary.id]
    build(Sessions, ordinary.id)
    with pytest.raises(ei.ExcludedFromEvaluation):
        build(Sessions, personalized.id)


def test_pg_a_personalized_reply_shown_in_education_is_captured_as_help(surface, env, alice, taxonomy,  # noqa: F811
                                                                        Sessions):  # noqa: F811
    guided = decrypter(env, alice, "conv-dec", SHOCK, probe=Probe())
    solve(surface, alice)
    (event,) = events(Sessions)
    assert str(guided) in [t["assistant_turn_id"] for t in traces(Sessions, event.id)]
    assert event.id in discovered(Sessions)


# --------------------------------------------------------------------------
# Échanges concurrents : le contexte d'un message est celui de sa RÉCEPTION
# --------------------------------------------------------------------------

DONE = "C'est noté.\n<!--ORYX_TASK:done-->"


def said(event) -> list:
    return [item["text"] for item in event.user_work_snapshot]


def test_pg_a_task_confirmed_during_the_generation_never_receives_the_earlier_message(surface, alice,  # noqa: F811
                                                                                     Sessions):  # noqa: F811
    opening = surface.turn(alice, "Explique-moi les coûts.", NEW)
    surface.turn(alice, "Écrit avant que la tâche soit affichée.", during=lambda: surface.ack(alice, opening))
    (event,) = events(Sessions)
    assert event.status == "open" and said(event) == []


def test_pg_a_task_replaced_during_the_generation_never_receives_the_earlier_message(surface, alice,  # noqa: F811
                                                                                    Sessions):  # noqa: F811
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    other = f"<!--ORYX_TASK:new-->{TASK} Bis."
    surface.turn(alice, OWN, during=lambda: surface.shown(alice, "Un autre exercice.", other))
    first, second = events(Sessions)
    assert (first.status, said(first)) == ("finalized", ["Un autre exercice."])
    assert (second.status, said(second)) == ("open", [])  # OWN répondait à la première tâche


def test_pg_help_confirmed_during_the_generation_excludes_the_contribution(surface, alice, Sessions):  # noqa: F811
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    late = surface.turn(alice, "Bonjour.", conv="conv-autre")
    closing = surface.turn(alice, OWN, DONE, during=lambda: surface.ack(alice, late, conv="conv-autre"))
    surface.ack(alice, closing)
    (event,) = events(Sessions)
    assert said(event) == [OWN] and PLAIN not in [t["visible_content"] for t in traces(Sessions, event.id)]
    assert discovered(Sessions) == []
    with pytest.raises(ei.ExcludedFromEvaluation):
        build(Sessions, event.id)


def test_pg_help_generated_after_the_message_is_not_its_support(surface, alice, Sessions):  # noqa: F811
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    closing = surface.turn(alice, OWN, DONE, during=lambda: surface.shown(alice, "Bonjour.", conv="conv-autre"))
    surface.ack(alice, closing)
    (event,) = events(Sessions)
    assert [t["visible_content"] for t in traces(Sessions, event.id)] == [EXPLANATION]
    build(Sessions, event.id)
    assert discovered(Sessions) == [event.id]  # contexte établi : évaluable, sans aide inventée


def test_pg_a_later_message_recorded_first_makes_the_earlier_one_unordered(surface, alice, Sessions):  # noqa: F811
    """Le second message, enregistré avant le premier, a pu être écrit avec
    une aide que le premier n'avait pas : aucune chronologie sûre."""
    surface.shown(alice, "Explique-moi les coûts.", NEW)
    surface.turn(alice, OWN, during=lambda: surface.shown(alice, "Et le loyer ?", "Le loyer ne baisse pas."))
    surface.shown(alice, "Merci.", DONE)
    (event,) = events(Sessions)
    first = next(item for item in event.user_work_snapshot if item["text"] == OWN)
    assert len(first["support_refs_before"]) == 1  # la seule explication de départ
    assert event.id not in discovered(Sessions)
    with pytest.raises(ei.ExcludedFromEvaluation):
        build(Sessions, event.id)


def test_pg_education_help_confirmed_during_a_decrypter_generation_excludes_it(surface, env, alice,  # noqa: F811
                                                                              Sessions):  # noqa: F811
    decrypter(env, alice, "conv-dec")
    late = surface.turn(alice, "Explique-moi les coûts.", EXPLANATION)
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT, during=lambda: surface.ack(alice, late))
    first = events(Sessions, "decryptage")[0]
    assert {"visible_content": EXPLANATION} not in traces(Sessions, first.id)
    assert metadata_of(env, turn)[css.EXCLUSION_KEY] == [css.UNCONFIRMED_HELP]
    assert first.id not in discovered(Sessions)


def test_pg_education_help_generated_during_a_decrypter_generation_is_not_its_support(surface, env, alice,  # noqa: F811
                                                                                     Sessions):  # noqa: F811
    decrypter(env, alice, "conv-dec")
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT,
                     during=lambda: surface.shown(alice, "Explique-moi les coûts.", EXPLANATION))
    first = events(Sessions, "decryptage")[0]
    assert {"visible_content": EXPLANATION} not in traces(Sessions, first.id)
    assert set(metadata_of(env, turn)) == {"cognitive_runtime_version", "decryptage_step_marker"}
    build(Sessions, first.id)
    assert first.id in discovered(Sessions)


def test_pg_a_done_reply_never_closes_another_task(surface, alice, Sessions):  # noqa: F811
    opening = surface.turn(alice, "Explique-moi les coûts.", NEW)
    closing = surface.turn(alice, "D'accord.", DONE, during=lambda: surface.ack(alice, opening))
    assert surface.ack(alice, closing).status_code == 200
    (event,) = events(Sessions)
    assert event.status == "open"


def reserved_then_generated(env, issued, conv, question, between):  # noqa: F811
    """Tour Décrypter REÇU, puis préparé et généré après `between` (reprise)."""
    command = next_turn(conv, question=question)
    _, reserved = env.reserve(issued, command)
    between()
    env.expire(reserved.value.lease.reservation_id)
    outcome, _ = env.answer(issued, command=command, claude=FakeClaude(FakeClock(), text=REPLY_MOAT))
    assert outcome.status == dg.GENERATED, outcome
    done = env.finalize(issued, outcome.candidate)
    assert done.status == AUTHORIZED, done
    return done.value.assistant_delivery_id


def test_pg_a_resumed_decrypter_turn_keeps_its_first_reception(surface, env, alice, Sessions):  # noqa: F811
    """Réponse Décrypter confirmée entre la réception du tour et sa reprise :
    la préparation la voit, mais elle n'était pas affichée au message."""
    first = decrypter(env, alice, "conv-dec", ack=False)
    turn = reserved_then_generated(env, alice, "conv-dec", OWN, lambda: confirm(env, alice, "conv-dec", first))
    assert metadata_of(env, turn)[css.EXCLUSION_KEY] == [css.UNCONFIRMED_HELP]
    event = events(Sessions, "decryptage")[0]
    assert event.id not in discovered(Sessions)


def test_pg_a_decrypter_turn_overtaken_by_a_later_one_is_excluded(surface, env, alice, Sessions):  # noqa: F811
    decrypter(env, alice, "conv-dec")
    turn = reserved_then_generated(env, alice, "conv-dec", OWN,
                                   lambda: decrypter(env, alice, "conv-dec", "Plus tard.", text=REPLY_MOAT, ack=False))
    assert metadata_of(env, turn)[css.EXCLUSION_KEY] == [css.UNORDERED_TURN]
    assert events(Sessions, "decryptage")[0].id not in discovered(Sessions)


def test_pg_every_help_of_a_decrypter_contribution_is_proven(surface, env, alice, bruno, Sessions, engine):  # noqa: F811
    decrypter(env, alice, "conv-dec")
    surface.shown(alice, "Explique-moi les coûts.", EXPLANATION)
    foreign = surface.shown(bruno, "Bonjour.", EXPLANATION, conv="conv-bruno")
    pending = surface.turn(alice, "Bonjour.", EXPLANATION, conv="conv-autre")
    surface.ack(alice, pending, conv="conv-autre")
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT)
    later = surface.shown(alice, "Encore.", EXPLANATION)
    event = events(Sessions, "decryptage")[0]
    build(Sessions, event.id)
    support = metadata_of(env, turn)["external_support"]
    assert len(support["assistant_turn_ids"]) == 2
    for change in ({"assistant_turn_ids": [foreign["assistant_turn_id"]]}, {"assistant_turn_ids": [str(turn)]},
                   {"assistant_turn_ids": [later["assistant_turn_id"]]}, {"assistant_turn_ids": [str(uuid.uuid4())]},
                   {"assistant_turn_ids": []}, {"received_at": None}, {"version": "cross-surface-support-v1"}, None):
        with engine.connect() as conn:
            transaction = conn.begin()
            conn.execute(sa.text("UPDATE assistant_deliveries SET private_metadata = (private_metadata - 'external_support') "
                                 "|| CAST(:p AS jsonb) WHERE id = :i"),
                         {"p": json.dumps({} if change is None else {"external_support": {**support, **change}}), "i": turn})
            with Session(bind=conn) as db, pytest.raises(ei.EvaluationInputError):
                ei.build_evaluation_input(db, event_id=event.id)
            transaction.rollback()


# --------------------------------------------------------------------------
# Évaluation réelle, évaluateur simulé
# --------------------------------------------------------------------------

def test_pg_the_worker_evaluates_an_education_event_once(surface, env, alice, taxonomy, Sessions):  # noqa: F811
    solve(surface, alice, EXPLANATION[:30])  # copie d'une partie de l'explication d'Oryx
    provider = SimulatedEvaluator()
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    assert evaluate(Sessions, cutoff, provider) == 1
    (run,) = env.rows("SELECT execution_status, normalization_version FROM observation_evaluation_runs")
    assert run["execution_status"] == "completed" and run["normalization_version"] == "education-normalization-v1"
    (seen,) = env.rows("SELECT support_level FROM pedagogical_observations")
    assert seen["support_level"] == "answer_given"
    assert evaluate(Sessions, cutoff, provider) == 0
    assert len(env.rows("SELECT id FROM pedagogical_observations")) == 1
