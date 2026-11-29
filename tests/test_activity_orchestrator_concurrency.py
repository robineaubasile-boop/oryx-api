"""V0-T08 Lot 2C PR 5 — coordination exclusive et concurrence de
l'orchestrateur, PostgreSQL RÉEL (16 et 18 en CI) : possession physique du
verrou consultatif de session, vérification non réentrante, pool à une
place, pertes réelles de backend (pg_terminate_backend), acquisition et
libération incertaines, deux orchestrateurs, et contre-épreuve L19
(chevauchement résiduel mesuré, jamais présenté comme résolu).

Aucun mock n'y tient lieu de preuve de possession : chaque constat est lu
dans pg_locks / pg_stat_activity par une connexion d'administration
distincte.
"""
import threading
import time
import uuid

import pytest
import sqlalchemy as sa

from core import _activity_orchestrator as O
from core import _activity_orchestrator_lock as coordination
from core import _activity_proof_lifecycle as pb
from tests.activity_orchestrator_support import USERS, cleanup, forge_lifecycle_dataset, sql
from tests.test_activity_event_finalization import clock, db, engine  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

APP = "v0-p5-coordination"
NS, KEY = coordination.ORCHESTRATOR_LOCK_NAMESPACE, coordination.ORCHESTRATOR_LOCK_KEY


@pytest.fixture
def coord_engine(pg_url, db):  # noqa: F811
    """Moteur à UNE place, sans overflow : la coordination ne doit jamais la
    monopoliser."""
    engine = sa.create_engine(pg_url, pool_size=1, max_overflow=0, pool_timeout=2,
                              connect_args={"application_name": APP})
    yield engine
    engine.dispose()
    _wait_until(lambda: _holders() == 0 or _terminate_all(), timeout=10)


@pytest.fixture
def admin(pg_url):  # noqa: F811
    engine = sa.create_engine(pg_url, poolclass=sa.pool.NullPool)
    yield engine
    engine.dispose()


_ADMIN = {}


def _query(admin_engine, statement, **params):
    with admin_engine.connect() as conn:
        return conn.execute(sa.text(statement), params).all()


def _lock_rows(admin_engine):
    return _query(admin_engine, """
        SELECT pid, mode, granted, objsubid FROM pg_locks
         WHERE locktype = 'advisory' AND classid = CAST(:n AS oid) AND objid = CAST(:k AS oid)
           AND database = (SELECT oid FROM pg_database WHERE datname = current_database())""", n=NS, k=KEY)


def _backends(admin_engine):
    return _query(admin_engine, "SELECT pid, state FROM pg_stat_activity WHERE application_name = :a", a=APP)


def _wait_until(predicate, *, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _holders():
    engine = _ADMIN.get("engine")
    return 0 if engine is None else len([r for r in _lock_rows(engine) if r.granted and r.objsubid == 2])


def _terminate_all():
    engine = _ADMIN.get("engine")
    if engine is not None:
        _query(engine, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = :a", a=APP)
    return False


@pytest.fixture(autouse=True)
def _remember_admin(admin):
    _ADMIN["engine"] = admin
    yield
    _ADMIN.pop("engine", None)


def _pid(handle) -> int:
    return handle._identity[1]  # test seulement : PID privé, jamais rapporté publiquement


def _kill(admin_engine, pid):
    assert _query(admin_engine, "SELECT pg_terminate_backend(:p)", p=pid)[0][0] is True


# ==========================================================================
# Coordination physique
# ==========================================================================

def test_one_owner_a_refused_second_session_and_no_leaked_connection(coord_engine, admin):
    a, b = coordination.CoordinationHandle(coord_engine), coordination.CoordinationHandle(coord_engine)
    assert a.acquire() == coordination.ACQUIRED and a.held
    assert b.acquire() == coordination.BUSY and not b.held and b.destroyed
    rows = _lock_rows(admin)
    assert [(r.pid, r.mode, r.granted, r.objsubid) for r in rows] == [(_pid(a), "ExclusiveLock", True, 2)]
    assert _wait_until(lambda: [r.pid for r in _backends(admin)] == [_pid(a)])  # tentative refusée : fermée
    with pytest.raises(RuntimeError):
        a.acquire()  # une seule acquisition par instance
    assert a.release() == coordination.RELEASED and _lock_rows(admin) == []
    assert _wait_until(lambda: _backends(admin) == [])  # fermeture PHYSIQUE, jamais rendue au pool
    assert coord_engine.pool.checkedout() == 0


def test_verification_is_non_reentrant_and_never_accumulates_the_lock(coord_engine, admin):
    handle = coordination.CoordinationHandle(coord_engine)
    assert handle.acquire() == coordination.ACQUIRED
    for _ in range(25):
        assert handle.verify()
    cursor = handle._dbapi.cursor()  # session propriétaire elle-même (test seulement)
    cursor.execute("SELECT pg_advisory_unlock(%s, %s), pg_advisory_unlock(%s, %s)", (NS, KEY, NS, KEY))
    assert cursor.fetchone() == (True, False)  # compteur du verrou de session : exactement 1
    handle._dbapi.rollback()
    assert not handle.verify()  # verrou disparu : la vérification ne le réacquiert jamais
    assert _lock_rows(admin) == []
    assert handle.release() == coordination.NOT_HELD


def test_the_verification_checks_both_key_components_and_the_two_integer_space(coord_engine, admin):
    handle = coordination.CoordinationHandle(coord_engine)
    assert handle.acquire() == coordination.ACQUIRED
    cursor = handle._dbapi.cursor()
    cursor.execute("SELECT pg_advisory_unlock(%s, %s), pg_advisory_lock(%s, %s), pg_advisory_lock(%s)",
                   (NS, KEY, NS, KEY + 1, (NS << 32) | KEY))  # autre clé ; même nombres, espace bigint
    handle._dbapi.rollback()
    rows = {(r.objsubid, r.pid) for r in _query(admin, """
        SELECT objsubid, pid FROM pg_locks WHERE locktype = 'advisory' AND classid = CAST(:n AS oid)""", n=NS)}
    assert rows == {(2, _pid(handle)), (1, _pid(handle))}
    assert not handle.verify()  # ni (ns, 2) ni l'espace à un bigint ne satisfont la vérification
    other = coordination.CoordinationHandle(coord_engine)
    assert other.acquire() == coordination.ACQUIRED  # (ns, 1) libre : espaces et clés bien distincts
    assert other.release() == coordination.RELEASED
    handle.destroy()


def test_the_dedicated_session_leaves_the_single_pool_slot_to_the_boundaries(coord_engine, db, admin):  # noqa: F811
    handle = coordination.CoordinationHandle(coord_engine)
    assert handle.acquire() == coordination.ACQUIRED
    assert coord_engine.pool.checkedout() == 0  # détachée : place restituée au pool
    report = pb.recover_certified_page(coord_engine, limit=5)  # la frontière obtient sa propre connexion
    assert report.selected
    pids = {r.pid for r in _backends(admin)}
    assert _pid(handle) in pids and len(pids) == 2  # session de coordination + connexion du pool
    states = {r.pid: r.state for r in _backends(admin)}
    assert states[_pid(handle)] == "idle"  # aucune transaction inactive permanente
    assert handle.verify() and handle.release() == coordination.RELEASED


def test_a_real_backend_loss_is_detected_without_any_silent_reconnection(coord_engine, admin):
    handle = coordination.CoordinationHandle(coord_engine)
    assert handle.acquire() == coordination.ACQUIRED
    pid = _pid(handle)
    _kill(admin, pid)
    assert _wait_until(lambda: _lock_rows(admin) == [])
    assert not handle.verify() and not handle.verify()
    assert _backends(admin) == []  # aucune nouvelle connexion ouverte pour « réussir » la vérification
    assert handle.release() == coordination.UNCERTAIN and handle.destroyed and not handle.held
    assert coord_engine.pool.checkedout() == 0


def test_an_uncertain_acquisition_destroys_the_session_and_never_returns_it_to_the_pool(
        coord_engine, admin, monkeypatch):
    real = coordination.CoordinationHandle._short

    def lose_confirmation(self, statement, *, commit):
        rows = real(self, statement, commit=commit)
        if statement == coordination._ACQUIRE:
            raise coordination.CoordinationUnavailable("confirmation perdue")  # verrou peut-être détenu
        return rows
    monkeypatch.setattr(coordination.CoordinationHandle, "_short", lose_confirmation)
    handle = coordination.CoordinationHandle(coord_engine)
    assert handle.acquire() == coordination.FAILED and handle.destroyed and not handle.held
    assert _wait_until(lambda: _lock_rows(admin) == [] and _backends(admin) == [])
    assert coord_engine.pool.checkedout() == 0
    monkeypatch.undo()
    again = coordination.CoordinationHandle(coord_engine)
    assert again.acquire() == coordination.ACQUIRED and again.release() == coordination.RELEASED


def test_an_unreachable_database_fails_the_acquisition_without_possession(pg_url, admin):  # noqa: F811
    broken = sa.create_engine(sa.engine.make_url(pg_url).set(port=1), pool_size=1, max_overflow=0)
    handle = coordination.CoordinationHandle(broken)
    assert handle.acquire() == coordination.FAILED and not handle.held and handle.destroyed
    broken.dispose()


def test_the_coordination_refuses_non_psycopg2_or_non_transactional_engines(pg_url):  # noqa: F811
    for bad in (sa.create_engine(pg_url, isolation_level="AUTOCOMMIT"),
                sa.create_engine("sqlite://")):
        with pytest.raises(TypeError):
            coordination.CoordinationHandle(bad)
    with pytest.raises(TypeError):
        O.ActivityOrchestrator(sa.create_engine(pg_url).connect())


# ==========================================================================
# Orchestrateurs réels
# ==========================================================================

def _only(orc, *names, head=False, diagnostics=False):
    far = 10.0 ** 12
    for name, state in orc._routes.items():
        if name not in names:
            state.next_eligible_at = far
    if not head:
        orc._head.next_eligible_at = far
    if not diagnostics:
        orc._diagnostics.next_eligible_at = far


def test_two_real_orchestrators_one_running_one_in_standby(coord_engine, admin, db, clock):  # noqa: F811
    a, b = O.ActivityOrchestrator(coord_engine), O.ActivityOrchestrator(coord_engine)
    assert a.start() == O.RUNNING
    assert b.start() == O.STANDBY and b.start() == O.STANDBY
    with pytest.raises(O.OrchestratorStateError):
        b.run_cycle()
    assert len([r for r in _lock_rows(admin) if r.granted]) == 1
    assert a.run_cycle().outcome in (O.UNIT_BUDGET_REACHED, O.IDLE)
    assert a.close() == O.STOPPED and _wait_until(lambda: _lock_rows(admin) == [])
    assert b.start() == O.RUNNING  # nouvelle tentative après libération réelle
    assert b.close() == O.STOPPED


def test_a_real_coordination_loss_makes_the_instance_terminal(coord_engine, admin, db, clock):  # noqa: F811
    orc = O.ActivityOrchestrator(coord_engine)
    assert orc.start() == O.RUNNING
    _kill(admin, _pid(orc._handle))
    report = orc.run_cycle()
    assert report.outcome == O.CYCLE_COORDINATION_LOST and report.units == 0 and orc.state == O.COORDINATION_LOST
    assert orc.run_cycle().units == 0
    with pytest.raises(O.OrchestratorStateError):
        orc.start()
    assert _backends(admin) == [] and orc.close() == O.COORDINATION_LOST


def test_a_stop_requested_during_the_acquisition_releases_at_once(coord_engine, admin, monkeypatch, db):  # noqa: F811
    orc = O.ActivityOrchestrator(coord_engine)
    real = coordination.CoordinationHandle.acquire

    def acquire_while_stopping(self):
        orc.request_stop()
        return real(self)
    monkeypatch.setattr(coordination.CoordinationHandle, "acquire", acquire_while_stopping)
    assert orc.start() == O.STOPPED and orc._release_outcome == coordination.RELEASED
    assert _wait_until(lambda: _lock_rows(admin) == [] and _backends(admin) == [])


def test_concurrent_start_and_close_never_leave_a_held_lock(coord_engine, admin, db):  # noqa: F811
    for _ in range(5):
        orc = O.ActivityOrchestrator(coord_engine)
        threads = [threading.Thread(target=lambda: _swallow(orc.start)),
                   threading.Thread(target=lambda: _swallow(orc.close))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        orc.close()
        assert orc.state in O.TERMINAL_STATES
        assert _wait_until(lambda: _lock_rows(admin) == [] and _backends(admin) == [])


def _swallow(action):
    try:
        action()
    except O.OrchestratorStateError:
        pass


def test_a_stop_during_a_real_page_lets_it_finish_then_releases(coord_engine, admin, db, clock, monkeypatch):  # noqa: F811
    forge_lifecycle_dataset(db, clock.now)
    try:
        orc = O.ActivityOrchestrator(coord_engine)
        assert orc.start() == O.RUNNING
        coordination_pid = _pid(orc._handle)
        _only(orc, "pending")
        real = pb.expire_pending_proof
        seen = []

        def slow(engine_, *, proof_id):
            seen.append(proof_id)
            if len(seen) == 2:
                orc.request_stop()  # pendant l'unité : non bloquant
            return real(engine_, proof_id=proof_id)
        monkeypatch.setattr(pb, "expire_pending_proof", slow)
        report = orc.run_cycle()
        assert report.outcome == O.STOP_REQUESTED and orc.state == O.STOPPED
        assert len(seen) == 10 and report.examined == 10  # la page lancée rend son résultat complet
        assert report.units == 2  # borne haute, puis la page : aucune unité ensuite
        # Session de coordination fermée physiquement ; la connexion métier du pool reste au pool.
        assert _wait_until(lambda: _lock_rows(admin) == [] and coordination_pid not in {
            r.pid for r in _backends(admin)})
    finally:
        cleanup(db)


# ==========================================================================
# Contre-épreuve L19 : perte réelle de la session pendant une page
# ==========================================================================

def test_l19_counterproof_residual_overlap_is_bounded_by_the_running_page_and_primitives_stay_safe(
        pg_url, admin, db, clock, monkeypatch):  # noqa: F811
    ids = forge_lifecycle_dataset(db, clock.now)
    engine_a = sa.create_engine(pg_url, pool_size=2, max_overflow=0, connect_args={"application_name": APP})
    engine_b = sa.create_engine(pg_url, pool_size=2, max_overflow=0, connect_args={"application_name": APP})
    pending = len(USERS) * 2
    try:
        a, b = O.ActivityOrchestrator(engine_a), O.ActivityOrchestrator(engine_b)
        assert a.start() == O.RUNNING and b.start() == O.STANDBY
        _only(a, "pending")
        real = pb.expire_pending_proof
        timeline, a_thread = {}, threading.current_thread()
        outcomes = []

        def instrumented(engine_, *, proof_id):
            mine = threading.current_thread() is a_thread
            if mine and len([o for o in outcomes if o[0] == "a"]) == 2 and "killed" not in timeline:
                _kill(admin, _pid(a._handle))  # interruption RÉELLE du backend de coordination
                timeline["killed"] = time.monotonic()
                assert _wait_until(lambda: b_acquired.is_set(), timeout=15)
            outcome = real(engine_, proof_id=proof_id)
            outcomes.append(("a" if mine else "b", outcome.outcome, time.monotonic()))
            time.sleep(0.05)
            return outcome
        monkeypatch.setattr(pb, "expire_pending_proof", instrumented)
        b_acquired, stop_b = threading.Event(), threading.Event()

        def second_instance():
            while not stop_b.is_set():
                if b.start() == O.RUNNING:
                    timeline["b_acquired"] = time.monotonic()
                    _only(b, "pending")
                    b_acquired.set()
                    break
                time.sleep(0.05)
            for _ in range(10):
                if stop_b.is_set():
                    break
                b.run_cycle()
        runner = threading.Thread(target=second_instance)
        runner.start()
        first = a.run_cycle()  # borne, puis UNE page de dix candidats ; perte détectée APRÈS la page
        timeline["a_detected"] = time.monotonic()
        a_calls_after = len([o for o in outcomes if o[0] == "a"])
        runner.join(60)
        stop_b.set()
        assert first.outcome == O.CYCLE_COORDINATION_LOST and a.state == O.COORDINATION_LOST
        assert first.units == 2  # aucune nouvelle unité après la détection
        assert a.run_cycle().units == 0 and len([o for o in outcomes if o[0] == "a"]) == a_calls_after
        with pytest.raises(O.OrchestratorStateError):
            a.start()  # aucune reconnexion automatique
        assert b_acquired.is_set() and timeline["b_acquired"] >= timeline["killed"]
        a_after_kill = [o for o in outcomes if o[0] == "a" and o[2] >= timeline["b_acquired"]]
        b_during = [o for o in outcomes if o[0] == "b" and o[2] <= max(x[2] for x in outcomes if x[0] == "a")]
        overlap = max(0.0, max(o[2] for o in outcomes if o[0] == "a") - timeline["b_acquired"])
        print(f"l19 overlap_seconds={overlap:.3f} a_candidates_after_b_acquired={len(a_after_kill)} "
              f"b_candidates_during_overlap={len(b_during)}")
        assert len(a_after_kill) >= 1  # chevauchement réel : la page lancée poursuit ses transactions
        # Sûreté des primitives : chaque preuve résolue EXACTEMENT une fois (l'autre instance la constate
        # terminale sous verrou), aucune écriture double, aucun interblocage (fixture db).
        resolved = [o for o in outcomes if o[1] == pb.RESOLVED]
        [(still_pending,)] = sql(db, "SELECT count(*) FROM product_activity_proof_registry p "
                                     "WHERE p.status = 'pending' AND p.campaign_id = :c", c=ids["open"]).all()
        [(written,)] = sql(db, "SELECT count(*) FROM product_activity_proof_registry WHERE status = 'indeterminate' "
                               "AND resolved_at = :t AND campaign_id = :c", t=clock.now, c=ids["open"]).all()
        assert len(resolved) == written == pending and still_pending == 0
        assert b.close() == O.STOPPED
    finally:
        engine_a.dispose()
        engine_b.dispose()
        cleanup(db)
