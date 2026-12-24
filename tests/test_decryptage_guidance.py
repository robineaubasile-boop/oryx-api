"""J3-D1 — raccordement de l'adaptation pédagogique J3-C à Décrypter F2.

VRAI PostgreSQL, VRAI runner et registre de production, sessions F2 réelles,
états pédagogiques écrits par les vrais services (T3 à T6) ; fournisseurs,
générateur, horloge et classificateurs SIMULÉS. Couvre :

- inactif par défaut : prompt de Décrypter identique, aucune lecture, aucun
  classificateur, aucune composition de production ne l'active ;
- transmission au générateur ; prompts identiques hors consignes ; règles et
  données financières conservées ; la différence suit les acquis, jamais la
  personne ; demande explicite prioritaire ;
- sans profil, profil périmé, corrompu, classificateur en panne, trop lent ou
  budget absent : la réponse est rendue sans consignes ;
- session révoquée pendant l'accompagnement : refus, le générateur n'est pas
  appelé ; aucune transaction ouverte pendant un classificateur ;
- rien d'interne dans le candidat, la livraison, la base ni les journaux ;
  réservation, finalisation, rejeu et ACK inchangés ; lecture sans écriture.
"""
import ast
import inspect
import json
import logging
import os
import pathlib

import pytest

from core import decryptage_engine as engine_module
from core.authz_f2 import _adapters
from core.authz_f2 import _decryptage_orm_bridge as bridge
from core.authz_f2 import commands as c
from core.authz_f2 import decryptage_generation as dg
from core.authz_f2 import decryptage_guidance as dguid
from core.authz_f2 import pedagogical_context as pc
from core.authz_f2.runner import AUTHORIZED, SESSION_INVALID
from core.f2_runtime import resources
from core.pedagogical_guidance import GuidanceBackends
from tests.authz_f2_pr9b1_support import legacy_route  # noqa: F401 — fixture
from tests.authz_f2_pr9b2_support import MODEL, FakeClaude, FakeClock, FakeEodhd, FakeFmp
from tests.authz_f2_pr9c1b_support import next_turn, schema  # noqa: F401 — fixture
from tests.authz_f2_pr9c2_support import CanonicalEnv
from tests.authz_f2_support import BOB, USER_A, USER_B
from tests.demo_f2.guidance_classifiers import (HORIZON, SHOCK, SHOCK_RESERVED, THANKS, SimulatedFocus, SimulatedSupport,
                                                SimulatedTask)
from tests.demo_f2.simulators import simulated_reply
from tests.test_longitudinal_service import _invalidate
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_guidance import COSTS, REVENUE, _costs, _dump, _learn, _revenue
from tests.test_pedagogical_orchestrator import taxonomy  # noqa: F401 — fixture

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
MARK = "CONSIGNES D'ACCOMPAGNEMENT PÉDAGOGIQUE"


class Classifier:
    """Classificateur simulé derrière la signature du raccordement."""

    def __init__(self, name, simulated, probe):
        self.name, self.simulated, self.probe = name, simulated, probe

    def complete(self, *, system_prompt, user_message, timeout_s):
        self.probe.calls.append((self.name, timeout_s))
        self.probe.inputs.append(user_message)
        self.probe.on_call(self.name)
        return json.dumps(self.simulated.answer(json.loads(user_message)), ensure_ascii=False)


class Probe:
    """Appels reçus par les classificateurs et effet programmé pendant un appel."""

    def __init__(self, on_call=lambda name: None):
        self.calls, self.inputs, self.on_call = [], [], on_call

    def guidance(self):
        return dguid.DecryptageGuidance(GuidanceBackends(
            task=Classifier("task", SimulatedTask(), self), focus=Classifier("focus", SimulatedFocus(), self),
            support=Classifier("support", SimulatedSupport(), self)))


class GuidedEnv(CanonicalEnv):
    def answer(self, issued, question=SHOCK, *, probe=None, clock=None, claude=None, eodhd=None, command=None):
        """Réservation puis génération réelles : (issue, prompt système reçu ou None)."""
        command, reserved = self.reserve(issued, command or next_turn(f"conv-{os.urandom(4).hex()}", question=question))
        self.clock = clock or FakeClock()
        self.claude = claude or FakeClaude(self.clock)
        orchestrator = dg.DecryptageGenerationOrchestrator(
            self.b1_runner(), eodhd=eodhd or FakeEodhd(self.clock), fmp=FakeFmp(self.clock), claude=self.claude,
            model=MODEL, clock=self.clock, guidance=probe.guidance() if probe else None)
        outcome = orchestrator.generate(issued.credential(), command, reserved)
        return outcome, self.claude.requests[0]["system"] if self.claude.requests else None


@pytest.fixture
def env(pg_url, schema):  # noqa: F811
    environment = GuidedEnv(pg_url)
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


def added(prompt, base):
    """Texte ajouté au prompt de Décrypter, qui doit être conservé à l'identique."""
    assert prompt.startswith(base)
    return prompt[len(base):]


# --------------------------------------------------------------------------
# Sans base : inactif par défaut, périmètre fermé
# --------------------------------------------------------------------------

def test_no_production_composition_provides_a_guidance():
    assert "guidance" not in inspect.signature(resources.build_f2_resources).parameters
    assert "guidance" not in inspect.getsource(resources.build_f2_resources)
    assert inspect.signature(dg.DecryptageGenerationOrchestrator.__init__).parameters["guidance"].default is None
    activating = [path.relative_to(REPO_ROOT).as_posix() for root in ("core", "scripts", "ci", "api.py")
                  for path in ([REPO_ROOT / root] if root.endswith(".py") else (REPO_ROOT / root).rglob("*.py"))
                  for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                  if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "DecryptageGuidance"]
    assert activating == []


def test_only_the_guidance_and_progression_modules_build_the_read_command():
    building = {path.relative_to(REPO_ROOT).as_posix() for path in (REPO_ROOT / "core").rglob("*.py")
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("ReadPedagogicalGuidanceContext")}
    # Le pont la construit seulement pour revalider ses codes (même contrat fermé).
    # J3-G : la lecture de la progression, facultative, demande la même vue.
    assert building == {"core/authz_f2/decryptage_guidance.py", "core/authz_f2/_decryptage_orm_bridge.py",
                        "core/authz_f2_http/progression.py"}
    assert "ReadPedagogicalGuidanceContext" not in (REPO_ROOT / "core/authz_f2_http/decryptage.py").read_text("utf-8")


def test_the_command_carries_no_identity_and_only_known_codes():
    assert list(c.ReadPedagogicalGuidanceContext.__dataclass_fields__) == ["competency_codes"]
    assert c.ReadPedagogicalGuidanceContext(("C4", "C6")).competency_codes == ("C4", "C6")
    for value in (["C4"], ("C13",), ("C4", "C4"), ("c4",), (4,), "C4", None):
        with pytest.raises(ValueError):
            c.ReadPedagogicalGuidanceContext(value)


def test_only_an_exact_guidance_is_accepted():
    for value in (object(), {}, True):
        with pytest.raises(TypeError):
            dg.DecryptageGenerationOrchestrator(object(), eodhd=None, fmp=None, claude=None, model=MODEL, guidance=value)
    with pytest.raises(TypeError):
        dguid.DecryptageGuidance(GuidanceBackends(task=object(), focus=object(), support=object()))
    assert repr(Probe().guidance()) == "DecryptageGuidance(<private>)"


def test_the_guidance_step_never_takes_time_from_the_mandatory_steps():
    clock = FakeClock()
    budget = dg.GenerationBudget(clock)
    spent = dg.TOTAL_BUDGET_SECONDS - dg.MARGIN_SECONDS - sum(
        dg.STEP_CAPS[s] for s in (dg.F2, dg.GENERATION, dg.VALIDATION))
    assert spent >= 0
    clock.advance(spent)
    called = []
    with pytest.raises(dg.BudgetExhausted):
        budget.call(dg.GUIDANCE, called.append)
    assert called == []
    # La génération garde son plafond entier.
    assert budget.call(dg.GENERATION, lambda allowance: allowance) == dg.STEP_CAPS[dg.GENERATION]


# --------------------------------------------------------------------------
# Contre un vrai PostgreSQL
# --------------------------------------------------------------------------

def test_pg_without_guidance_nothing_changes(env, alice, taxonomy, Sessions, engine, monkeypatch):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    composed = []  # (prompt de Décrypter complet, consignes) à l'unique point de raccordement
    real = dguid.guided_prompt
    monkeypatch.setattr(dguid, "guided_prompt", lambda *a: composed.append(a) or real(*a))
    ran = []
    monkeypatch.setattr(bridge, "_read_pedagogical_context", lambda *a: ran.append(a))
    outcome, prompt = env.answer(alice)
    assert outcome.status == dg.GENERATED and composed == [(prompt, None)] and MARK not in prompt and not ran


def test_pg_the_guidance_reaches_the_generator_and_nothing_else_changes(
        env, alice, bruno, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _learn(Sessions, release_id, _costs(m), user_id=USER_B)
    _, base = env.answer(alice)
    first, second = Probe(), Probe()
    (one, for_alice), (two, for_bruno) = env.answer(alice, probe=first), env.answer(bruno, probe=second)
    assert one.status == two.status == dg.GENERATED
    a, b = added(for_alice, base), added(for_bruno, base)  # prompt de Décrypter conservé, le même pour les deux
    assert a != b
    for text in (a, b):
        assert text.strip().startswith(dguid.ARTICULATION) and MARK in text
    relied, explained = "Points d'appui", "Points à expliciter"
    assert a.index(relied) < a.index(REVENUE) < a.index(explained) < a.index(COSTS)
    assert b.index(relied) < b.index(COSTS) < b.index(explained) < b.index(REVENUE)
    # Données et règles toujours là ; le générateur reçoit la demande intacte.
    for kept in ("DONNÉES FINANCIÈRES RÉELLES", "Marge opérationnelle : 26", "RÈGLE ABSOLUE DE SORTIE"):
        assert kept in base
    assert SHOCK in env.claude.requests[0]["user"] and USER_A not in for_alice and USER_B not in for_bruno
    # Classificateurs : trois appels, demande identique, aucune identité.
    assert [n for n, _ in first.calls] == [n for n, _ in second.calls] == ["task", "focus", "support"]
    assert first.inputs[:2] == second.inputs[:2] and first.inputs[2] != second.inputs[2]
    assert not any(u in i for u in (USER_A, USER_B) for i in first.inputs + second.inputs)
    # Le générateur simulé ne dépend que des consignes : profils échangés, réponses échangées.
    before = simulated_reply(for_alice), simulated_reply(for_bruno)
    assert before[0] != before[1]
    _learn(Sessions, release_id, _costs(m), user_id=USER_A)
    _learn(Sessions, release_id, _revenue(m), user_id=USER_B)
    assert env.answer(alice, probe=Probe())[1] == env.answer(bruno, probe=Probe())[1]


def test_pg_the_explicit_request_wins_over_the_profile(env, alice, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), _costs(m), user_id=USER_A)
    _, direct = env.answer(alice, probe=Probe())
    _, reserved = env.answer(alice, SHOCK_RESERVED, probe=Probe())
    assert "Réponds directement et complètement" in direct and "sans livrer la conclusion" not in direct
    assert "sans livrer la conclusion" in reserved
    assert "La demande explicite de l'utilisateur passe avant le déroulé" in direct


def test_pg_without_a_relevant_profile_the_guidance_stays_neutral(env, alice, bruno, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _, unknown = env.answer(bruno, probe=Probe())
    assert "Points d'appui" not in unknown and "Points à expliciter" in unknown
    # Acquis sans rapport avec la demande : même texte pour les deux.
    assert env.answer(alice, HORIZON, probe=Probe())[1] == env.answer(bruno, HORIZON, probe=Probe())[1]
    # Aucune tâche : prompt inchangé, un seul appel.
    thanks = Probe()
    assert env.answer(bruno, THANKS, probe=thanks)[1] == env.answer(bruno, THANKS)[1]
    assert [n for n, _ in thanks.calls] == ["task"]


def test_pg_a_stale_profile_is_dropped_whole(env, alice, bruno, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    observation = _learn(Sessions, release_id, _revenue(m), user_id=USER_A).id
    _learn(Sessions, release_id, _costs(m), user_id=USER_A)
    assert "Points d'appui" in env.answer(alice, probe=Probe())[1]
    _invalidate(Sessions, observation)  # preuve retirée, état non recalculé
    outcome, prompt = env.answer(alice, probe=Probe())
    assert outcome.status == dg.GENERATED and "Points d'appui" not in prompt
    assert prompt == env.answer(bruno, probe=Probe())[1]  # exactement les consignes d'un inconnu


def test_pg_an_invalid_profile_is_never_used(env, alice, taxonomy, Sessions, engine, caplog):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _, base = env.answer(alice)

    # État réellement incohérent en base : stade sans preuve correspondante.
    env.execute("UPDATE user_competency_states SET current_stage = 'mastery' WHERE user_id = :u", u=USER_A)
    probe = Probe()
    with caplog.at_level(logging.INFO, logger="oryx.decryptage_f2"):
        outcome, prompt = env.answer(alice, probe=probe)
    assert outcome.status == dg.GENERATED and prompt == base
    assert "support" not in [n for n, _ in probe.calls]
    assert "guidance status=unavailable" in caplog.text and "mastery" not in caplog.text


@pytest.mark.parametrize("broken", ["task", "focus", "support"])
def test_pg_a_failing_classifier_never_fails_the_turn(env, alice, taxonomy, broken, caplog):  # noqa: F811
    _, base = env.answer(alice)

    def fail(name):
        if name == broken:
            raise RuntimeError("panne secrète")

    probe = Probe(fail)
    with caplog.at_level(logging.INFO, logger="oryx.decryptage_f2"):
        outcome, prompt = env.answer(alice, probe=probe)
    assert outcome.status == dg.GENERATED and prompt == base and probe.calls[-1][0] == broken
    assert "guidance status=unavailable" in caplog.text and "panne secrète" not in caplog.text


def test_pg_a_slow_classifier_costs_only_the_optional_budget(env, alice, taxonomy):  # noqa: F811
    _, base = env.answer(alice)
    reference = env.claude.calls[0][2]
    clock = FakeClock()
    probe = Probe(lambda name: clock.advance(29.5))
    outcome, prompt = env.answer(alice, probe=probe, clock=clock)
    assert outcome.status == dg.GENERATED and prompt == base
    assert probe.calls == [("task", dg.GUIDANCE_CAP_SECONDS)]  # reste 0,5 s : aucun autre appel
    assert env.claude.calls[0][2] == reference  # temps de génération intact


def test_pg_no_transaction_is_open_during_a_classifier(env, alice, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    opened = []
    probe = Probe(lambda name: opened.append(env.open_f2_transactions()))
    outcome, _ = env.answer(alice, probe=probe)
    assert outcome.status == dg.GENERATED and opened == [0, 0, 0]


@pytest.mark.parametrize("during", ["task", "support"])
def test_pg_a_session_revoked_during_the_guidance_is_a_refusal(env, alice, taxonomy, during):  # noqa: F811
    def revoke(name):
        if name == during:
            assert env.service.revoke_session(alice.session_id, "logout") is True

    outcome, prompt = env.answer(alice, probe=Probe(revoke))
    assert prompt is None and outcome.status != dg.GENERATED and outcome.reason == SESSION_INVALID, outcome


def test_pg_the_read_is_scoped_to_the_principal_and_never_writes(env, alice, bruno, taxonomy, Sessions, engine):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    before = _dump(engine)
    mine = env.run(alice, c.ReadPedagogicalGuidanceContext(("C4",)))
    theirs = env.run(bruno, c.ReadPedagogicalGuidanceContext(("C4",)))
    referential = env.run(alice, c.ReadPedagogicalGuidanceContext())
    assert mine.status == theirs.status == referential.status == AUTHORIZED
    assert type(mine.value) is pc.PedagogicalContextView and mine.value.owner_user_id == USER_A
    assert theirs.value.owner_user_id == USER_B
    assert mine.value.state.user_id == USER_A and theirs.value.state.user_id == USER_B
    assert mine.value.state.competencies and not any(
        getattr(comp, "active_inference_run_id", None) for comp in theirs.value.state.competencies)
    assert referential.value.taxonomy is not None and referential.value.state is None
    assert "C4" not in repr(mine.value) and USER_A not in repr(mine.value)
    after = _dump(engine)
    assert {t for t in before if before[t] != after[t]} <= {"oryx_sessions"}  # activité de session, comme toute lecture


def test_pg_the_canonical_delivery_never_carries_the_guidance(env, alice, taxonomy, Sessions, engine, caplog):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    evidence = ("observation_evaluation_runs", "pedagogical_observations", "competency_inference_runs",
                "user_competency_states")
    before = {t: rows for t, rows in _dump(engine).items() if t in evidence}
    with caplog.at_level(logging.DEBUG):
        command = next_turn("conv-j3d1", question=SHOCK)
        outcome, prompt = env.answer(alice, probe=Probe(), command=command)
        assert MARK in prompt
        finalized = env.finalize(alice, outcome.candidate)
        assert finalized.status == AUTHORIZED
        delivery = finalized.value.assistant_delivery_id
        reservation = finalized.value.reservation_id
        identity = dict(reservation_id=reservation, conversation_key="conv-j3d1", assistant_turn_id=delivery)
        replay = env.c2(alice, c.ReadCanonicalDecryptageDelivery(**identity))
        acked = env.c2(alice, c.AcknowledgeDecryptageDelivery(**identity))
        again = env.c2(alice, c.ReadCanonicalDecryptageDelivery(**identity))
    assert replay.status == acked.status == again.status == AUTHORIZED
    assert replay.value.payload_json == again.value.payload_json
    internal = (MARK, "ARTICULATION AVEC", "Points à expliciter", "safe_stages")
    stored = _dump(engine)
    assert not any(text in row for rows in stored.values() for row in rows for text in internal)
    assert not any(text in caplog.text for text in (*internal, SHOCK, REVENUE, COSTS))
    assert {t: stored[t] for t in evidence} == before  # aucune preuve tirée des consignes


def test_the_historical_prompt_builder_is_untouched():
    assert dg.build_system_prompt is engine_module.build_system_prompt
    assert dguid.guided_prompt("prompt", None) == "prompt"
    assert _adapters.REGISTRY[c.ReadPedagogicalGuidanceContext].plan is c.READ
