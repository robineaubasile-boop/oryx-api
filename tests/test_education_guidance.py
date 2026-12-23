"""J3-D2 — raccordement d'Éducation F2 au moteur pédagogique commun.

VRAI PostgreSQL, VRAIE application personnelle isolée (runner, admission HTTP
et registre de production), sessions F2 réelles, états pédagogiques écrits par
les vrais services ; générateur, horloge et classificateurs SIMULÉS. Couvre :

- route facultative : absente par défaut, jamais activée par la production ;
- contrôle d'accès et contrat fermé de la route ;
- même profil et même moteur que Décrypter ; la différence suit les acquis,
  jamais la personne ni le niveau déclaré ; demande explicite prioritaire ;
- profil absent, périmé ou incohérent, classificateurs en panne ou trop lents :
  réponse normale ; le profil n'est jamais transmis au générateur ;
- session révoquée pendant le tour : rien n'est remis ;
- aucune écriture, aucune transaction ouverte pendant un appel externe.
"""
import ast
import inspect
import json
import logging
import threading
import uuid

import pytest

from core.authz_f2 import decryptage_generation as dg
from core.authz_f2 import decryptage_guidance as dguid
from core.authz_f2 import education_generation as edu
from core.authz_f2_http.education import EducationHttpConfig
from core.authz_f2_http.isolated import PersonalHttpConfigError, build_isolated_personal_app
from core.education_engine import build_system_prompt, build_user_message
from core.f2_runtime import entrypoint as ep
from core.f2_runtime import resources
from core.pedagogie_library import lookup_method
from core.route_policy import registry
from tests.authz_f2_pr9b1_support import legacy_route  # noqa: F401 — fixture
from tests.authz_f2_pr9b2_support import MODEL, FakeClaude, FakeClock, reply
from tests.authz_f2_pr9c1b_support import schema  # noqa: F401 — fixture
from tests.authz_f2_pr9c3_support import Gate, HttpEnv, c3_headers, post
from tests.authz_f2_support import BOB, USER_A, USER_B
from tests.demo_f2.guidance_classifiers import HORIZON, OPERATING, OPERATING_RESERVED, SHOCK, THANKS
from tests.f2_http_support import ORIGIN, csrf_keyring
from tests.test_decryptage_guidance import MARK, GuidedEnv, Probe
from tests.test_longitudinal_service import _invalidate
from tests.test_migration_0002_analysis_sessions import REPO_ROOT, pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_guidance import COSTS, REVENUE, _costs, _dump, _learn, _revenue
from tests.test_pedagogical_orchestrator import taxonomy  # noqa: F401 — fixture

TURNS = "/api/v2/me/education/turns"
PAIR = ("POST", TURNS)
PAIRS = {PAIR, ("POST", "/api/v2/me/education/ack")}  # J3-D3 : + ACK, sans effet si rien n'est enregistré
ANSWER = "Le résultat dépend aussi des coûts qui restent."


def turn_body(question=OPERATING, context="", **extra) -> bytes:
    return json.dumps({"question": question, "context": context, **extra}).encode()


class EducationEnv(HttpEnv, GuidedEnv):
    def app(self, *, probe=None, clock=None, claude=None, engine=None):
        self.clock = clock or FakeClock()
        self.claude = claude or FakeClaude(self.clock, ANSWER)
        return build_isolated_personal_app(
            engine=engine or self.engine, keyring=self.keyring, allowed_origins=[ORIGIN], csrf_keyring=csrf_keyring(),
            fault_hook=self.hook, education=EducationHttpConfig(
                claude=self.claude, model=MODEL, monotonic=self.clock, guidance=probe.guidance() if probe else None))

    def ask(self, issued, question=OPERATING, *, context="", **kwargs):
        """(réponse HTTP, prompt système reçu par le générateur ou None)."""
        response = post(self.app(**kwargs), TURNS, turn_body(question, context), c3_headers(issued))
        return response, self.claude.requests[0]["system"] if self.claude.requests else None


@pytest.fixture
def env(pg_url, schema):  # noqa: F811
    environment = EducationEnv(pg_url)
    yield environment
    environment.dispose()


@pytest.fixture
def engine(env):
    return env.legacy_engine


@pytest.fixture
def Sessions(env):  # noqa: N802
    return env.Sessions


@pytest.fixture
def alice(env):
    return env.confirmed()


@pytest.fixture
def bruno(env):
    return env.confirmed(BOB, USER_B)


def education_prompt(question=OPERATING, level="debutant") -> str:
    """Prompt d'Éducation historique, sans accompagnement."""
    return build_system_prompt(lookup_method(question, context="", allow_these_lock=False, log=False), level)


def answered(result) -> str:
    response, prompt = result
    assert (response.status_code, response.json()) == (200, {"response": ANSWER}), response.text
    return prompt


def refused(response, status, code):
    assert (response.status_code, response.json()) == (status, {"error": code})
    assert response.headers["cache-control"] == "no-store" and "set-cookie" not in response.headers


# --------------------------------------------------------------------------
# Sans base : inactif par défaut, périmètre fermé
# --------------------------------------------------------------------------

def test_no_production_code_enables_education():
    for text in ("education", "guidance"):
        assert text not in inspect.signature(resources.build_f2_resources).parameters
        assert text not in inspect.getsource(resources.build_f2_resources)
    assert inspect.signature(build_isolated_personal_app).parameters["education"].default is None
    building = {path.relative_to(REPO_ROOT).as_posix() for path in (REPO_ROOT / "core").rglob("*.py")
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "EducationHttpConfig"}
    assert building == {"core/f2_runtime/entrypoint.py"}  # seulement si resources.education vaut True
    fields = dict.fromkeys(("engine", "supabase", "mailer", "eodhd", "fmp", "claude"))
    assert resources.F2Resources(resources.ResourceOwner(), **fields).education is False
    assert resources.F2Resources(resources.ResourceOwner(), education="1", **fields).education is False
    assert resources.F2Resources(resources.ResourceOwner(), education=True, **fields).education is True


def test_the_optional_routes_are_exactly_two_registered_pairs():
    assert registry.pairs_of(registry.F2_PERSONAL_OPTIONAL) == PAIRS
    assert not PAIRS & registry.pairs_of(registry.F2_PERSONAL)


def test_the_orchestrator_has_no_command_of_its_own():
    """Deux lectures existantes seulement ; aucune mutation, aucun SQL."""
    source = (REPO_ROOT / "core/authz_f2/education_generation.py").read_text(encoding="utf-8")
    used = {node.attr for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name) and node.value.id == "c"}
    assert used == {"ReadProfile", "ProfileView"}
    for forbidden in ("sqlalchemy", "Session(", "INSERT", "record_", "CognitiveEvent", "Finalize", "Acknowledge"):
        assert forbidden not in source, forbidden


def test_the_configuration_is_closed():
    clock = FakeClock()
    claude = FakeClaude(clock)
    for fields in ({"claude": object()}, {"model": ""}, {"model": None}, {"monotonic": None}, {"guidance": object()}):
        with pytest.raises((TypeError, ValueError)):
            EducationHttpConfig(**{"claude": claude, "model": MODEL, "monotonic": clock, **fields})
    assert repr(EducationHttpConfig(claude=claude, model=MODEL)) == "EducationHttpConfig(<private>)"


def test_the_articulation_keeps_the_role_of_education():
    assert dguid.guided_prompt("prompt", None, edu.ARTICULATION) == "prompt"
    assert edu.ARTICULATION != dguid.ARTICULATION
    for rule in ("INTERDICTIONS ABSOLUES", "La demande explicite de l'utilisateur passe avant", "modèle mental",
                 "N'impose ni quiz, ni évaluation", "Le niveau déclaré règle le vocabulaire et le rythme"):
        assert rule in edu.ARTICULATION, rule


# --------------------------------------------------------------------------
# Route : composition et contrôle d'accès
# --------------------------------------------------------------------------

def test_pg_the_route_exists_only_when_the_composition_provides_it(env, alice):
    keys = dict(engine=env.engine, keyring=env.keyring, allowed_origins=[ORIGIN], csrf_keyring=csrf_keyring())
    default = build_isolated_personal_app(**keys)
    assert PAIR not in ep.exposed_pairs(default)
    assert post(default, TURNS, turn_body(), c3_headers(alice)).status_code == 404
    app = env.app()
    assert ep.exposed_pairs(app) - ep.exposed_pairs(default) == PAIRS
    with pytest.raises(ep.F2CompositionError):  # la composition de production reste exacte
        ep.verify_composition(app, registry.F2_PERSONAL, None, "personnel")
    with pytest.raises(PersonalHttpConfigError):
        build_isolated_personal_app(**keys, education=object())


@pytest.mark.parametrize("name, change, status, code", [
    ("origine", {"origin": "https://evil.test"}, 403, "origin_refused"),
    ("site", {"fetch_site": "cross-site"}, 403, "origin_refused"),
    ("csrf", {"csrf": None}, 403, "csrf_invalid"),
    ("type", {"content_type": "text/plain"}, None, None),
    ("generation_inconnue", {"generation_id": uuid.uuid4()}, 401, "session_invalid"),
    ("sans_session", {"cookie": lambda binding: binding}, 401, "session_invalid")])
def test_pg_access_is_the_one_of_personal_mutations(env, alice, name, change, status, code):
    response = post(env.app(), TURNS, turn_body(), c3_headers(alice, **change))
    if status is None:
        assert response.status_code in (400, 415)
    else:
        refused(response, status, code)
    assert env.claude.requests == []


def test_pg_only_the_exact_body_is_accepted(env, alice):
    app = env.app()
    for body in (b"", b"[]", b"{", b'{"question":"a"}', turn_body(user_id=USER_B), turn_body(level="avance"),
                 turn_body(question=""), turn_body(question="  "), turn_body(question=None), turn_body(context=None),
                 turn_body(question="a\x00"), turn_body(question="é" * 8193), turn_body(context="a" * 32769),
                 b'{"question":"a","question":"b","context":""}'):
        refused(post(app, TURNS, body, c3_headers(alice)), 400, "invalid_request")
    refused(post(app, TURNS + "?user_id=" + USER_B, turn_body(), c3_headers(alice)), 400, "invalid_request")
    assert env.claude.requests == []


def test_pg_a_session_never_serves_another_user(env, alice, bruno):
    headers = c3_headers(alice, generation_id=bruno.generation_id)
    refused(post(env.app(), TURNS, turn_body(), headers), 401, "session_invalid")
    assert env.service.revoke_session(alice.session_id, "logout") is True
    refused(env.ask(alice)[0], 401, "session_invalid")
    assert env.claude.requests == []
    answered(env.ask(bruno))


def test_pg_an_unlinked_identity_is_refused(env):
    refused(env.ask(env.invited())[0], 403, "identity_link_required")
    assert env.claude.requests == []


def test_pg_the_capacity_is_bounded_and_given_back(env, alice):
    gate = Gate()
    claude = FakeClaude(FakeClock(), ANSWER)
    real = claude.create_message
    claude.create_message = lambda **kwargs: gate() or real(**kwargs)
    app = env.app(claude=claude)
    done = []
    threads = [threading.Thread(target=lambda: done.append(post(app, TURNS, turn_body(), c3_headers(alice)).status_code))
               for _ in range(2)]
    for thread in threads:
        thread.start()
    for _ in range(3000):
        if gate.count == 2:
            break
        threading.Event().wait(0.01)
    assert gate.count == 2
    refused(post(app, TURNS, turn_body(), c3_headers(alice)), 503, "capacity_unavailable")
    gate.release.set()
    for thread in threads:
        thread.join(30)
    assert done == [200, 200]
    assert post(app, TURNS, turn_body(), c3_headers(alice)).status_code == 200


# --------------------------------------------------------------------------
# Accompagnement
# --------------------------------------------------------------------------

def test_pg_without_guidance_education_answers_with_its_own_prompt(env, alice, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    context = "[ASSISTANT] Une marge.\n[USER] C'est quoi ?"
    assert answered(env.ask(alice, context=context)) == education_prompt()
    [request] = env.claude.requests
    assert request["user"] == build_user_message(OPERATING, context) and request["max_tokens"] == 2500
    # Méthode canonique historique : sélectionnée comme dans /education.
    question = "Comment lire un bilan ?"
    assert answered(env.ask(alice, question)) == education_prompt(question)
    assert "bilan_financier" in education_prompt(question)


def test_pg_the_shared_profile_shapes_the_answer(env, alice, bruno, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _learn(Sessions, release_id, _costs(m), user_id=USER_B)
    first, second = Probe(), Probe()
    for_alice, for_bruno = answered(env.ask(alice, probe=first)), answered(env.ask(bruno, probe=second))
    base = education_prompt()
    added = [prompt[len(base):] for prompt in (for_alice, for_bruno)]
    assert for_alice.startswith(base) and for_bruno.startswith(base) and added[0] != added[1]
    assert all(text.strip().startswith(edu.ARTICULATION) and MARK in text for text in added)
    relied, explained = "Points d'appui", "Points à expliciter"
    a, b = added
    assert a.index(relied) < a.index(REVENUE) < a.index(explained) < a.index(COSTS)
    assert b.index(relied) < b.index(COSTS) < b.index(explained) < b.index(REVENUE)
    assert [n for n, _ in first.calls] == [n for n, _ in second.calls] == ["task", "focus", "support"]
    assert first.inputs[:2] == second.inputs[:2] and first.inputs[2] != second.inputs[2]
    # Même demande dans Décrypter : exactement les mêmes consignes (un seul moteur, un seul profil).
    decrypter = env.answer(alice, SHOCK, probe=Probe())[1]
    education = answered(env.ask(alice, SHOCK, probe=Probe()))
    assert education[education.index(MARK):] == decrypter[decrypter.index(MARK):]
    # Profils devenus égaux : prompts identiques, au caractère près.
    _learn(Sessions, release_id, _costs(m), user_id=USER_A)
    _learn(Sessions, release_id, _revenue(m), user_id=USER_B)
    assert answered(env.ask(alice, probe=Probe())) == answered(env.ask(bruno, probe=Probe()))


def test_pg_the_declared_level_changes_the_presentation_only(env, alice, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    beginner = answered(env.ask(alice, probe=Probe()))
    env.set_profile("avance", 1)
    advanced = answered(env.ask(alice, probe=Probe()))
    assert beginner.startswith(education_prompt()) and advanced.startswith(education_prompt(level="avance"))
    assert beginner != advanced and beginner[beginner.index(MARK):] == advanced[advanced.index(MARK):]


def test_pg_the_explicit_request_wins_over_the_profile(env, alice, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), _costs(m), user_id=USER_A)
    direct = answered(env.ask(alice, probe=Probe()))
    reserved = answered(env.ask(alice, OPERATING_RESERVED, probe=Probe()))
    assert "Réponds directement et complètement" in direct and "sans livrer la conclusion" not in direct
    assert "sans livrer la conclusion" in reserved


def test_pg_the_generator_never_receives_the_profile(env, alice, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _learn(Sessions, release_id, _costs(m), user_id=USER_A)
    prompt = answered(env.ask(alice, HORIZON, probe=Probe()))  # question sans rapport avec ces acquis
    assert REVENUE not in prompt and COSTS not in prompt
    prompt = answered(env.ask(alice, probe=Probe()))
    [request] = env.claude.requests
    sent = json.dumps(request, ensure_ascii=False)
    with engine.connect() as conn:
        runs = [str(v) for v in conn.exec_driver_sql("SELECT id FROM competency_inference_runs").scalars()]
        texts = list(conn.exec_driver_sql("SELECT observation_text FROM pedagogical_observations").scalars())
    assert runs and texts and prompt.count(MARK) == 1
    for private in (USER_A, str(alice.session_id), str(alice.generation_id), "safe_stages", "current_stage", "@r1",
                    "C4_", "C6_", *runs, *texts):
        assert private not in sent, private


def test_pg_unknown_and_stale_profiles_give_neutral_instructions(env, alice, bruno, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    unknown = answered(env.ask(bruno, probe=Probe()))
    assert "Points d'appui" not in unknown and "Points à expliciter" in unknown
    observation = _learn(Sessions, release_id, _revenue(m), user_id=USER_A).id
    assert "Points d'appui" in answered(env.ask(alice, probe=Probe()))
    _invalidate(Sessions, observation)  # preuve retirée, état non recalculé
    assert answered(env.ask(alice, probe=Probe())) == unknown
    thanks = Probe()
    assert answered(env.ask(alice, THANKS, probe=thanks)) == education_prompt(THANKS)
    assert [n for n, _ in thanks.calls] == ["task"]


def test_pg_an_incoherent_profile_is_never_used(env, alice, taxonomy, Sessions, caplog):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    env.execute("UPDATE user_competency_states SET current_stage = 'mastery' WHERE user_id = :u", u=USER_A)
    probe = Probe()
    with caplog.at_level(logging.INFO, logger="oryx.education_f2"):
        assert answered(env.ask(alice, probe=probe)) == education_prompt()
    assert [n for n, _ in probe.calls] == ["task", "focus"]
    assert "guidance status=unavailable" in caplog.text and "mastery" not in caplog.text


@pytest.mark.parametrize("broken", ["task", "focus", "support"])
def test_pg_a_failing_classifier_never_fails_the_turn(env, alice, taxonomy, broken, caplog):  # noqa: F811
    def fail(name):
        if name == broken:
            raise RuntimeError("panne secrète")

    probe = Probe(fail)
    with caplog.at_level(logging.INFO):
        assert answered(env.ask(alice, probe=probe)) == education_prompt()
    assert probe.calls[-1][0] == broken and f"classifier_calls={len(probe.calls)}" in caplog.text
    assert "panne secrète" not in caplog.text and OPERATING not in caplog.text and USER_A not in "".join(
        r.getMessage() for r in caplog.records if r.name == "oryx.education_f2")


def test_pg_a_slow_classifier_costs_only_the_optional_budget(env, alice, taxonomy):  # noqa: F811
    clock = FakeClock()
    probe = Probe(lambda name: clock.advance(29.5))
    assert answered(env.ask(alice, probe=probe, clock=clock)) == education_prompt()
    assert probe.calls == [("task", dg.GUIDANCE_CAP_SECONDS)]
    assert env.claude.calls[0][2] == dg.STEP_CAPS[dg.GENERATION]  # temps de génération intact


# --------------------------------------------------------------------------
# Session, générateur, absence d'écriture
# --------------------------------------------------------------------------

@pytest.mark.parametrize("during", ["task", "support", "claude"])
def test_pg_a_session_revoked_during_the_turn_gets_nothing(env, alice, taxonomy, during):  # noqa: F811
    def revoke(name="claude"):
        if name == during:
            assert env.service.revoke_session(alice.session_id, "logout") is True

    clock = FakeClock()
    claude = FakeClaude(clock, ANSWER)
    real = claude.create_message
    claude.create_message = lambda **kwargs: revoke() or real(**kwargs)
    response, _ = env.ask(alice, probe=Probe(revoke), clock=clock, claude=claude)
    refused(response, 401, "session_invalid")
    assert len(env.claude.requests) == (1 if during == "claude" else 0)


@pytest.mark.parametrize("raw", [RuntimeError("panne secrète"), reply(""), {"stop_reason": "end_turn"}])
def test_pg_a_failing_generator_is_a_closed_error(env, alice, raw, caplog):
    claude = FakeClaude(FakeClock())

    def create_message(**kwargs):
        if isinstance(raw, Exception):
            raise raw
        return raw

    claude.create_message = create_message
    with caplog.at_level(logging.INFO):
        refused(env.ask(alice, claude=claude)[0], 503, "provider_unavailable")
    assert "panne secrète" not in caplog.text


def test_pg_a_turn_writes_nothing_and_opens_no_transaction_during_a_call(
        env, alice, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    opened = []
    clock = FakeClock()
    claude = FakeClaude(clock, ANSWER)
    real = claude.create_message
    claude.create_message = lambda **kwargs: opened.append(env.open_f2_transactions()) or real(**kwargs)
    before = _dump(engine)
    answered(env.ask(alice, probe=Probe(lambda name: opened.append(env.open_f2_transactions())), clock=clock,
                     claude=claude))
    after = _dump(engine)
    assert opened == [0, 0, 0, 0]
    # Ni conversation, ni événement cognitif, ni preuve, ni état : rien à évaluer.
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"}
