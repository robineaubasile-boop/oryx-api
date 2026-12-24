"""J3-G — GET /api/v2/me/progression : la progression réelle, en lecture seule.

VRAI PostgreSQL, VRAIE composition personnelle F2, VRAIE chaîne T3 -> T5 -> T6 ;
seules les observations sont écrites par le moteur de test (aucun modèle). Les
projections 6.4A et 6.4D ont leurs propres tests ; ici :

- lecture absente par défaut, jamais demandée par la production ;
- douze cartes dans l'ordre, libellés canoniques, aucun champ de plus ;
- compétence jamais observée != compétence évaluée sans acquis ;
- profil périmé ou incohérent : refus, jamais des cartes vides ;
- identité de session seulement, isolation, aucune écriture pédagogique.
"""
import inspect
import json
import logging
import uuid

import pytest
import sqlalchemy as sa

from core.authz_f2_http import progression as module
from core.authz_f2_http.isolated import PersonalHttpConfigError, build_isolated_personal_app
from core.f2_runtime import resources
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
from core.route_policy import registry
from tests.authz_f2_pr9c1b_support import schema  # noqa: F401 — fixture
from tests.authz_f2_support import USER_A, USER_B, active_cookie, level_body, me_headers, me_request, put_level
from tests.f2_http_support import ORIGIN, csrf_keyring
from tests.test_authz_f2_http import PROVENANCE_REFUSALS, assert_error, assert_private
from tests.test_decryptage_guidance import alice, bruno, engine, env, Sessions  # noqa: F401 — fixtures
from tests.test_longitudinal_service import _invalidate, _t3, app as in_situation, contra, only, sup
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_guidance import _costs, _dump, _learn, _revenue
from tests.test_pedagogical_orchestrator import _refresh, taxonomy  # noqa: F401 — fixture

PATH = "/api/v2/me/progression"
SPEC, _ = load_taxonomy_v1()
COMPETENCIES = [c["label"] for c in SPEC["competencies"]]
CAPABILITIES = {c["capability_code"]: c["label"] for c in SPEC["capabilities"]}
C4, C6, C7 = 3, 5, 6
UNOBSERVED = {"status": "not_observed", "stage_label": "Pas encore observé par Oryx", "coverage": "none",
              "capabilities": []}


def composed(env, **kwargs):  # noqa: F811
    return build_isolated_personal_app(engine=env.engine, keyring=env.keyring, allowed_origins=[ORIGIN],
                                       csrf_keyring=csrf_keyring(), fault_hook=env.hook, **kwargs)


@pytest.fixture
def app(env):  # noqa: F811
    return composed(env, progression=True)


def read(app, issued, path=PATH, **kwargs):
    headers = kwargs.pop("headers", None) or me_headers(issued.generation_id, active_cookie(issued))
    return me_request(app, path=path, headers=headers, **kwargs)


def cards(app, issued) -> list:
    response = read(app, issued)
    assert response.status_code == 200, response.text
    assert_private(response)
    body = response.json()
    assert list(body) == ["competencies"]
    assert [c["label"] for c in body["competencies"]] == COMPETENCIES
    for card in body["competencies"]:
        assert sorted(card) == ["capabilities", "coverage", "label", "stage_label", "status"]
    return body["competencies"]


def observed(found) -> dict:
    return {i: card for i, card in enumerate(found) if card["status"] != "not_observed"}


# --------------------------------------------------------------------------
# Sans base : inactive par défaut, périmètre fermé
# --------------------------------------------------------------------------

def test_the_progression_is_off_unless_explicitly_requested():
    assert inspect.signature(build_isolated_personal_app).parameters["progression"].default is False
    assert "progression" not in inspect.getsource(resources.build_f2_resources)
    fields = dict.fromkeys(("engine", "supabase", "mailer", "eodhd", "fmp", "claude"))
    built = [resources.F2Resources(resources.ResourceOwner(), **fields, **k).progression
             for k in ({}, {"coach": True}, {"progression": True})]
    assert built == [False, False, True]


def test_the_route_is_one_registered_read_only_pair():
    assert registry.pairs_of(registry.F2_PERSONAL_PROGRESSION) == {("GET", PATH)}
    assert [r.template for r in registry.RULES if "progression" in r.template] == [PATH]


def test_the_route_holds_no_rule_and_no_vocabulary_of_its_own():
    """Aucun stade, seuil ni libellé recopié : tout vient de 6.4A."""
    source = inspect.getsource(module).split('"""', 2)[2]
    for word in ("discovery", "comprehension", "application\"", "mastery", "Pas encore", "Encore peu", "tension",
                 "confidence", "academy", "rallye", "level"):
        assert word not in source, word


# --------------------------------------------------------------------------
# Contenu
# --------------------------------------------------------------------------

def test_pg_the_route_exists_only_when_provided(env, alice):  # noqa: F811
    assert read(composed(env), alice).status_code == 404
    assert read(composed(env, progression=True), alice).status_code == 200
    for value in (1, "oui", None):
        with pytest.raises(PersonalHttpConfigError):
            composed(env, progression=value)


def test_pg_a_new_user_has_twelve_unobserved_cards_and_nothing_else(env, alice, app):  # noqa: F811
    assert cards(app, alice) == [{"label": label, **UNOBSERVED} for label in COMPETENCIES]


def test_pg_two_profiles_show_their_own_demonstrations_only(env, alice, bruno, app, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _learn(Sessions, release_id, _costs(m), user_id=USER_B)
    applied = {"status": "stage", "stage_label": "Utilisé en situation", "coverage": "localized"}
    assert observed(cards(app, alice)) == {C4: {
        "label": COMPETENCIES[C4], **applied, "capabilities": [CAPABILITIES["C4_A"], CAPABILITIES["C4_B"]]}}
    assert observed(cards(app, bruno)) == {C6: {
        "label": COMPETENCIES[C6], **applied, "capabilities": [CAPABILITIES["C6_B"], CAPABILITIES["C6_C"]]}}


def test_pg_evaluated_without_acquisition_is_not_unobserved(env, alice, app, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, contra(m["C7_A"]), user_id=USER_A)
    assert observed(cards(app, alice)) == {C7: {
        "label": COMPETENCIES[C7], "status": "without_stage", "stage_label": "Encore peu observé par Oryx",
        "coverage": "none", "capabilities": []}}


def test_pg_a_demonstration_without_precise_scope_names_no_capability(env, alice, app, taxonomy, Sessions):  # noqa: F811
    release_id, _ = taxonomy
    _learn(Sessions, release_id, only(in_situation(evidence_strength="strong")), user_id=USER_A)
    (card,) = observed(cards(app, alice)).values()
    assert (card["status"], card["coverage"], card["capabilities"]) == ("stage", "competency_only", [])


def test_pg_the_profile_follows_the_engine(env, alice, app, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, sup(m["C4_A"], competency_code="C4"), user_id=USER_A)
    first = cards(app, alice)[C4]
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    second = cards(app, alice)[C4]
    assert (first["stage_label"], second["stage_label"]) == ("Notion reconnue", "Utilisé en situation")


# --------------------------------------------------------------------------
# Profil inexploitable : jamais un profil vide
# --------------------------------------------------------------------------

def test_pg_a_stale_profile_is_refused_until_the_engine_recomputes_it(
        env, alice, app, taxonomy, Sessions, caplog):  # noqa: F811
    release_id, m = taxonomy
    observation = _learn(Sessions, release_id, _revenue(m), user_id=USER_A).id
    _invalidate(Sessions, observation)
    with caplog.at_level(logging.INFO, logger="oryx.authz_f2.http"):
        assert_error(read(app, alice), 503, "temporarily_unavailable")
    assert "progression refused reason=StaleAdaptationState" in caplog.text and USER_A not in caplog.text
    _refresh(Sessions, USER_A)
    assert read(app, alice).status_code == 200


def test_pg_a_new_observation_waits_for_its_inference(env, alice, app, taxonomy, Sessions):  # noqa: F811
    """Entre l'évaluation et l'inférence : dernier profil validé, inchangé."""
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    before = read(app, alice).content
    _t3(Sessions, release_id, _costs(m), user_id=USER_A)
    assert read(app, alice).content == before
    _refresh(Sessions, USER_A)
    assert sorted(observed(cards(app, alice))) == [C4, C6]


def test_pg_an_incoherent_profile_is_refused_and_never_repaired(
        env, alice, bruno, app, taxonomy, Sessions, engine, caplog):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    env.execute("UPDATE user_competency_states SET current_stage = 'mastery' WHERE user_id = :u", u=USER_A)
    before = _dump(engine)["user_competency_states"]
    with caplog.at_level(logging.INFO, logger="oryx.authz_f2.http"):
        assert_error(read(app, alice), 503, "temporarily_unavailable")
    assert "progression refused reason=" in caplog.text
    assert "mastery" not in caplog.text and USER_A not in caplog.text
    assert _dump(engine)["user_competency_states"] == before
    assert observed(cards(app, bruno)) == {}  # le refus d'un compte n'atteint pas l'autre


def test_pg_an_unavailable_store_is_a_refusal(env, alice, app, taxonomy, monkeypatch):  # noqa: F811
    def broken(*args, **kwargs):
        raise RuntimeError("lecture interrompue")

    monkeypatch.setattr("core.adaptation_state.load_adaptation_state", broken)
    monkeypatch.setattr("core.authz_f2._decryptage_orm_bridge.load_adaptation_state", broken, raising=False)
    assert_error(read(app, alice), 503, "temporarily_unavailable")


# --------------------------------------------------------------------------
# Lecture seule
# --------------------------------------------------------------------------

def test_pg_repeated_reads_change_nothing(env, alice, bruno, app, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    before = _dump(engine)
    first = read(app, alice).content
    for _ in range(5):
        assert read(app, alice).content == first
        read(app, bruno)
    after = _dump(engine)
    assert {t for t in before if before[t] != after[t]} <= {"oryx_sessions"}  # activité de session


def test_pg_the_declared_level_and_the_progression_ignore_each_other(
        env, alice, app, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    content, states = read(app, alice).content, _dump(engine)["user_competency_states"]
    for revision, level in enumerate(("avance", "debutant")):
        assert put_level(app, alice, body=level_body(level, str(revision))).status_code == 200
        assert read(app, alice).content == content
    assert _dump(engine)["user_competency_states"] == states


# --------------------------------------------------------------------------
# Identité et transport
# --------------------------------------------------------------------------

def test_pg_no_internal_data_leaves(env, alice, app, taxonomy, Sessions, engine, caplog):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    with caplog.at_level(logging.DEBUG, logger="oryx.authz_f2.http"):
        text = read(app, alice).text
    with engine.connect() as conn:
        observations = conn.execute(sa.text("SELECT id::text, observation_text FROM pedagogical_observations")).all()
        runs = conn.execute(sa.text("SELECT id::text FROM competency_inference_runs")).scalars().all()
    for secret in (*(v for row in observations for v in row), *runs, USER_A, "C4", "@r1", "application", "confiden",
                   "tension", "release", str(release_id)):
        assert secret not in text, secret
    assert "%" not in text and not any(isinstance(v, (int, float)) for c in json.loads(text)["competencies"]
                                       for v in c.values())
    assert USER_A not in caplog.text and COMPETENCIES[C4] not in caplog.text


@pytest.mark.parametrize("path", ["?user_id=user-b", "?competency=C4", "?x", "?limit=1"])
def test_pg_no_parameter_is_accepted(env, alice, app, path):  # noqa: F811
    assert_error(read(app, alice, PATH + path), 400, "invalid_request")


def test_pg_no_client_identity_is_honoured(env, alice, bruno, app, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    headers = me_headers(bruno.generation_id, active_cookie(bruno),
                         extra={"x-oryx-user-id": USER_A, "x-user-id": USER_A})
    assert observed(read(app, bruno, headers=headers).json()["competencies"]) == {}
    crossed = me_headers(alice.generation_id, active_cookie(bruno))  # génération d'Alice, cookie de Bruno
    assert_error(read(app, bruno, headers=crossed), 401, "session_invalid")


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_pg_the_route_is_read_only(env, alice, app, method):  # noqa: F811
    assert read(app, alice, method=method).status_code == 405


def test_pg_a_body_is_refused(env, alice, app):  # noqa: F811
    assert_error(read(app, alice, content=b'{"user_id":"user-b"}'), 400, "invalid_request")


def test_pg_inadmissible_sessions_share_one_401(env, app):  # noqa: F811
    revoked = env.confirmed("alice2@example.com", USER_A)
    env.service.revoke_session(revoked.session_id, "logout")
    expired = env.confirmed("alice3@example.com", USER_A)
    env.expire_at(expired.session_id, "clock_timestamp()")
    absent = me_headers(str(uuid.uuid4()))
    answers = [read(app, revoked), read(app, expired), read(app, revoked, headers=absent)]
    for answer in answers:
        assert_error(answer, 401, "session_invalid")


def test_pg_an_unlinked_identity_is_refused(env, app):  # noqa: F811
    assert_error(read(app, env.invited()), 403, "identity_link_required")


@pytest.mark.parametrize("case", sorted(PROVENANCE_REFUSALS))
def test_pg_provenance_is_checked_first(env, alice, app, case):  # noqa: F811
    headers = me_headers(alice.generation_id, active_cookie(alice), **PROVENANCE_REFUSALS[case])
    assert_error(read(app, alice, headers=headers), 403, "origin_refused")
