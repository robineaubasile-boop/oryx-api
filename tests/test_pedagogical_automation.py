"""J4-A : automatisation de la chaîne pédagogique (core/pedagogical_automation.py).

- Sans base : module non branché, sans écriture propre.
- Avec la base jetable (ORYX_TEST_DATABASE_URL) : taxonomie oryx-v1, services
  T3 / T5 / T6 et orchestrateur réels. Les arrêts brutaux de processus et le
  parcours HTTPS complet sont joués par tests/test_demo_f2.py (automatic).
"""
import inspect
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from core import evaluation_worker as worker
from core import pedagogical_automation as automation
from core import pedagogical_orchestrator as orchestrator
from core.adaptation_state import StaleAdaptationState
from tests.test_inference_service import T6A_TABLES, Sessions  # noqa: F401 — fixture
from tests.test_longitudinal_service import (  # noqa: F401 — fixture engine
    _code_tokens,
    _invalidate,
    _t3,
    contra,
    engine,
    sup,
)
from tests.test_migration_0002_analysis_sessions import REPO_ROOT, pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_orchestrator import _dump, _refresh, _stages, _strong, taxonomy  # noqa: F401 — fixture

MODULE = "core/pedagogical_automation.py"
LONG_AGO = datetime(2000, 1, 1, tzinfo=timezone.utc)
CONFIG = worker.WorkerConfig(cutoff=LONG_AGO, poll_seconds=1, lease_seconds=60, llm_timeout_seconds=10, model_id="m")


def _now():
    return datetime.now(timezone.utc)


def _pending(Sessions, cutoff=LONG_AGO, limit=100, exclude=frozenset()):  # noqa: N803, F811
    with Sessions() as db:
        return automation.discover_pending_competencies(db, cutoff=cutoff, limit=limit, exclude=exclude)


def _work(Sessions, state=None, cutoff=LONG_AGO):  # noqa: N803, F811
    return automation.refresh_pending(Sessions, cutoff, state or automation.AutomationState(), threading.Event())


# --------------------------------------------------------------------------
# Sans base
# --------------------------------------------------------------------------

def test_the_automation_is_not_wired_to_production():
    """Ni route, ni worker, ni script, ni déploiement, ni variable d'environnement."""
    scanned = 0
    for path in REPO_ROOT.rglob("*"):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if (not path.is_file() or rel in (MODULE, "core/pedagogical_orchestrator.py")
                or rel.startswith(("tests/", ".git/", "docs/")) or "node_modules" in path.parts
                or not (path.suffix in (".py", ".js", ".html", ".sh", ".toml", ".json", ".yml", ".yaml")
                        or path.name in ("Procfile", "Dockerfile"))):
            continue
        scanned += 1
        assert "pedagogical_automation" not in path.read_text(encoding="utf-8", errors="replace"), rel
    assert scanned > 50
    assert "pedagogical" not in inspect.getsource(worker)  # le worker de production ne connaît ni T5 ni T6


def test_the_automation_only_decides_when():
    tokens = _code_tokens((REPO_ROOT / MODULE).read_text(encoding="utf-8")).split()
    for forbidden in ("commit", "flush", "add", "insert", "update", "delete", "environ", "getenv", "text",
                      "current_stage", "local_stage", "anthropic", "level"):
        assert forbidden not in tokens, forbidden


# --------------------------------------------------------------------------
# Contre un vrai PostgreSQL
# --------------------------------------------------------------------------

def test_pg_new_evidence_is_inferred_once_then_nothing_is_done(Sessions, engine, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    assert _pending(Sessions) == [] and _work(Sessions) == 0
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    assert _pending(Sessions) == [("u", "C7")]
    assert _work(Sessions) == 1 and _stages(Sessions) == {"C7": "application"}
    before = _dump(engine)
    assert _pending(Sessions) == [] and _work(Sessions) == 0 and _dump(engine) == before


def test_pg_only_the_pending_competency_is_examined(Sessions, taxonomy, monkeypatch):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"),
        sup(m["C4_A"], competency_code="C4", evidence_strength="strong"))
    assert _work(Sessions) == 2
    examined, real = [], orchestrator.t5.start_longitudinal_assessment
    monkeypatch.setattr(orchestrator.t5, "start_longitudinal_assessment",
                        lambda db, **k: examined.append(k["competency_code"]) or real(db, **k))
    _t3(Sessions, release_id, contra(m["C7_A"], contradiction_scope="application"))
    assert _work(Sessions) == 1 and examined == ["C7"]


def test_pg_inadmissible_evidence_never_triggers_anything(Sessions, engine, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), end="fail")
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), end="running")
    _t3(Sessions, release_id)  # évaluation réussie, rien observé
    _invalidate(Sessions, _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B")).id)
    assert _pending(Sessions) == [] and _work(Sessions) == 0 and not any(_dump(engine).values())


@pytest.mark.parametrize("module, name", [("t5", "start_longitudinal_assessment"),
                                          ("t5", "complete_longitudinal_assessment"),
                                          ("t6", "start_competency_inference"),
                                          ("t6", "complete_competency_inference")])
@pytest.mark.parametrize("first", [True, False])
def test_pg_an_interruption_at_any_point_is_found_again_after_a_restart(Sessions, engine, taxonomy,  # noqa: F811
                                                                        monkeypatch, module, name, first):
    """BaseException : le processus s'arrête, aucun traitement d'erreur ne s'exécute."""
    class Killed(BaseException):
        pass

    release_id, m = taxonomy
    if not first:
        _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
        _work(Sessions)
    _t3(Sessions, release_id, contra(m["C7_A"], contradiction_scope="application"))
    service = getattr(orchestrator, module)
    real = getattr(service, name)

    def dying(db, **kwargs):
        real(db, **kwargs)
        db.flush()
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(service, name, dying)
        with pytest.raises(Killed):
            _work(Sessions)
    if module == "t6" and not first:
        with pytest.raises(StaleAdaptationState):  # périmé : refusé, jamais présenté comme vide
            _stages(Sessions)
    assert _pending(Sessions) == [("u", "C7")]
    assert _work(Sessions, automation.AutomationState()) == 1  # nouveau processus, mémoire vide
    assert _stages(Sessions) == {"C7": "non_etabli" if first else "application"}
    assert _pending(Sessions) == []
    generations = 1 if first else 2
    with engine.connect() as conn:
        for table in ("longitudinal_assessment_runs", "competency_inference_runs"):
            states = conn.execute(sa.text(f"SELECT interpretation_status FROM {table}")).scalars().all()
            assert sorted(states) == ["active"] + ["superseded"] * (generations - 1), table


def test_pg_withdrawn_evidence_makes_the_profile_pending_again(Sessions, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    observation = _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B")).id
    _work(Sessions)
    _invalidate(Sessions, observation)
    assert _pending(Sessions) == [("u", "C7")]
    assert _work(Sessions) == 1 and _stages(Sessions) == {"C7": "non_etabli"} and _pending(Sessions) == []


def test_pg_the_past_is_never_recomputed(Sessions, engine, taxonomy, monkeypatch):  # noqa: F811
    """Événements et dossiers antérieurs au cutoff, versions changées : aucun rattrapage."""
    release_id, m = taxonomy
    old = _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B")).id
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), user_id="u2")
    _refresh(Sessions)
    _invalidate(Sessions, old)
    cutoff = _now()
    before = _dump(engine)
    assert _pending(Sessions, cutoff) == [] and _work(Sessions, cutoff=cutoff) == 0 and _dump(engine) == before
    # Nouvelle preuve de u2 : seul ce couple, avec tout son dossier admissible.
    _t3(Sessions, release_id, contra(m["C7_A"], contradiction_scope="application"), user_id="u2")
    assert _pending(Sessions, cutoff) == [("u2", "C7")] and _work(Sessions, cutoff=cutoff) == 1
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM longitudinal_assessment_inputs i "
                                    "JOIN longitudinal_assessment_runs r ON r.id = i.run_id "
                                    "WHERE r.user_id = 'u2'")).scalar_one() == 2
    monkeypatch.setitem(orchestrator.INFERENCE_VERSIONS, "evaluator_version", "autre")
    monkeypatch.setitem(orchestrator.RELATION_VERSIONS, "dependency_version", "autre")
    assert _pending(Sessions, cutoff) == []


def test_pg_a_failing_competency_waits_without_blocking_the_others(Sessions, taxonomy, monkeypatch):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, sup(m["C4_A"], competency_code="C4", evidence_strength="strong"))
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), user_id="u2")
    clock = [1000.0]
    monkeypatch.setattr(automation.time, "monotonic", lambda: clock[0])
    real, calls = orchestrator.infer_competency, []

    def refusing(context):
        calls.append(context.competency_code)
        if context.competency_code == "C4":
            raise ValueError("refus")
        return real(context)

    state = automation.AutomationState()
    with monkeypatch.context() as patch:
        patch.setattr(orchestrator, "infer_competency", refusing)
        assert _work(Sessions, state) == 2 and _stages(Sessions, "u2") == {"C7": "application"}
        delays = []
        for _ in range(9):
            assert _work(Sessions, state) == 0  # en retrait : aucune boucle active
            due = state.retries["u", "C4"][1]
            delays.append(due - clock[0])
            clock[0] = due
            assert _work(Sessions, state) == 1
    assert delays == [5, 10, 20, 40, 80, 160, 300, 300, 300] and calls.count("C4") == 10
    assert _work(Sessions, automation.AutomationState()) == 1  # redémarrage : aucun retrait hérité
    assert _stages(Sessions) == {"C4": "discovery"}
    clock[0] += automation.RETRY_MAX_SECONDS
    assert _work(Sessions, state) == 0 and state.retries == {}  # réglé par un autre processus : oublié


@pytest.mark.parametrize("error", [sa.exc.OperationalError("x", {}, Exception("panne")), None])
def test_pg_an_error_or_an_unsolvable_gap_is_retried_later(Sessions, taxonomy, monkeypatch, error):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))

    def refresh(sessions, *, user_id, competency_codes):
        if error is not None:
            raise error
        return (orchestrator.CompetencyRefresh("C7", orchestrator.NO_EVIDENCE),)

    state = automation.AutomationState()
    with monkeypatch.context() as patch:
        patch.setattr(orchestrator, "refresh_user_competencies", refresh)
        assert _work(Sessions, state) == 1 and _work(Sessions, state) == 0
    assert _pending(Sessions) == [("u", "C7")] and _pending(Sessions, exclude={("u", "C7")}) == []


def test_pg_without_an_active_referential_nothing_is_attempted(Sessions, engine, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE core_capability_definitions SET label = 'altéré' WHERE capability_code = 'C1_A'"))
    state = automation.AutomationState()
    assert _work(Sessions, state) == 0 and state.retries == {} and not any(_dump(engine).values())


def test_pg_a_full_batch_is_drained_oldest_first(Sessions, taxonomy, monkeypatch):  # noqa: F811
    release_id, m = taxonomy
    monkeypatch.setattr(automation, "BATCH_SIZE", 1)
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), user_id="u2")
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    assert _pending(Sessions, limit=1) == [("u2", "C7")]
    state = automation.AutomationState()
    assert [_work(Sessions, state) for _ in range(3)] == [1, 1, 0]


def test_pg_concurrent_automations_never_duplicate(Sessions, engine, taxonomy):  # noqa: F811
    """Quatre processus, deux utilisateurs, plusieurs observations par personne."""
    release_id, m = taxonomy
    rounds = 3
    for _ in range(rounds):
        for user in ("u", "u2"):
            _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"),
                sup(m["C4_A"], competency_code="C4", evidence_strength="strong"), user_id=user)
        barrier, errors = threading.Barrier(4), []

        def run():
            try:
                state = automation.AutomationState()
                barrier.wait(timeout=30)
                deadline = time.monotonic() + 60
                while _pending(Sessions) and time.monotonic() < deadline:
                    if not _work(Sessions, state):
                        time.sleep(0.05)
            except BaseException as exc:  # noqa: BLE001 — rapporté par l'assertion
                errors.append(exc)

        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=90)
        assert not errors and not any(t.is_alive() for t in threads) and _pending(Sessions) == []
    for user in ("u", "u2"):
        assert _stages(Sessions, user) == {"C4": "discovery", "C7": "application"}
    with engine.connect() as conn:
        for table in ("longitudinal_assessment_runs", "competency_inference_runs"):
            counts = conn.execute(sa.text(
                f"SELECT count(*), count(*) FILTER (WHERE interpretation_status = 'active'), "
                f"count(*) FILTER (WHERE interpretation_status = 'candidate') FROM {table} "
                f"GROUP BY user_id, competency_code")).all()
            assert [tuple(c) for c in counts] == [(rounds, 1, 0)] * 4, table
        assert set(conn.execute(sa.text("SELECT state_generation FROM user_competency_states")).scalars()) == {rounds}


def test_pg_each_step_survives_the_failure_of_the_other(Sessions, taxonomy, monkeypatch):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    state, stop, calls = automation.AutomationState(), threading.Event(), []

    def broken(*args):
        calls.append(args)
        raise sa.exc.OperationalError("x", {}, Exception("panne"))

    monkeypatch.setattr(worker, "run_once", broken)
    assert automation.run_cycle(Sessions, CONFIG, None, state, stop) == 1 and _stages(Sessions) == {"C7": "application"}
    monkeypatch.setattr(automation, "refresh_pending", broken)
    monkeypatch.setattr(worker, "run_once", lambda *a: 3)
    assert automation.run_cycle(Sessions, CONFIG, None, state, stop) == 3 and len(calls) == 2
    stop.set()
    assert automation.run_cycle(Sessions, CONFIG, None, state, stop) == 0


def test_the_loop_sleeps_without_work_and_continues_at_once_after_some(monkeypatch):
    outcomes, slept = [2, 1, 0, 0, 1, 0], []

    class Stop(threading.Event):
        def wait(self, timeout=None):
            slept.append((timeout, len(outcomes)))
            if not outcomes:
                self.set()

    monkeypatch.setattr(automation, "run_cycle", lambda *a: outcomes.pop(0))
    automation.run_forever(None, CONFIG, None, Stop())
    assert slept == [(1, 3), (1, 2), (1, 0)]


AT_REST = """
import sys
from datetime import datetime, timezone
from uuid import UUID
import sqlalchemy as sa
from core import observation_service as obs
from tests.demo_f2 import automatic
from tests.demo_f2.pedagogy import session_factory

url, run_id = sys.argv[1], UUID(sys.argv[2])
sessions = session_factory(sa.create_engine(url, poolclass=sa.pool.NullPool))
automatic.automation.cutoff = lambda: datetime(2000, 1, 1, tzinfo=timezone.utc)
real, seen = automatic.discover_pending_competencies, []

def then_the_run_completes(db, **kwargs):
    seen.append(real(db, **kwargs))
    if len(seen) == 1:
        with sessions() as other:
            obs.complete_evaluation_run(other, run_id=run_id, output_fingerprint="sha256:out")
            other.commit()
    return seen[-1]

automatic.discover_pending_competencies = then_the_run_completes
answers = [automatic.at_rest(sessions) for _ in range(2)]
print(answers, [len(s) for s in seen])
"""


def test_pg_the_demo_never_mistakes_a_run_completing_between_two_reads_for_rest(  # noqa: N803
        Sessions, engine, taxonomy, pg_url):  # noqa: F811
    """CI n°179 : la démonstration contrôlait le profil avant l'inférence. Le run
    se termine exactement entre la recherche d'inférences et celle des runs en
    cours. Processus séparé : la démonstration installe sa garde réseau."""
    release_id, m = taxonomy
    run = _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), end=None)
    script = subprocess.run([sys.executable, "-c", AT_REST, pg_url, str(run.run)], cwd=REPO_ROOT,
                            capture_output=True, text=True, timeout=60)
    assert script.returncode == 0, script.stderr[-3000:]
    assert script.stdout.split("\n")[0] == "[False, False] [0, 1]"  # jamais au repos avant l'inférence
    assert _work(Sessions) == 1 and _stages(Sessions) == {"C7": "application"}
