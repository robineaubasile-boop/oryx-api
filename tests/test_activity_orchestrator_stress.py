"""V0-T08 Lot 2C PR 5 — charges et caractérisation de l'orchestrateur
dormant, PostgreSQL réel (16 et 18 en CI).

Charges SYNTHÉTIQUES (écrivain hors service, contraintes en place),
explicitement distinctes des chaînes F2 réelles ; volumes de caractérisation,
jamais des limites ni des garanties de production. Mesures imprimées
(lignes « stress ») : durées des unités et des cycles (moyenne, p50, p95,
max), écarts entre opportunités par parcours, coûts des bornes hautes, des
comparaisons SQL et des diagnostics, instructions SQL, transactions et
candidats par minute, pic mémoire Python, connexions, temps d'arrêt.
Budgets jamais augmentés pour faire réussir un test ; aucune migration.
"""
import statistics
import threading
import time
import tracemalloc
import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa

from core import _activity_lifecycle_diagnostics as diagnostics
from core import _activity_lifecycle_sweeps as sweeps
from core import _activity_orchestrator as O
from tests.activity_orchestrator_support import FakeClock, cleanup, forge_users, sql
from tests.test_activity_event_finalization import clock, db, engine  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

R = sweeps.ROUTES_BY_NAME


def _percentiles(values):
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    pick = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]  # noqa: E731
    return {"n": len(values), "mean": round(statistics.fmean(values), 4), "p50": round(pick(0.5), 4),
            "p95": round(pick(0.95), 4), "max": round(ordered[-1], 4)}


def _report(label, **measures):
    print(f"stress {label} " + " ".join(f"{k}={v}" for k, v in measures.items()))


def _statements(engine):  # noqa: F811
    seen = []

    def count(conn, cursor, statement, parameters, context, executemany):
        seen.append(" ".join(statement.split()[:4]).upper())
    sa.event.listen(engine, "before_cursor_execute", count)
    return seen, lambda: sa.event.remove(engine, "before_cursor_execute", count)


def _due_campaigns(db, now, count, *, offset_days=1, created_days=60):  # noqa: F811
    """`count` campagnes planned échues (candidates de terminaison)."""
    sql(db, """INSERT INTO product_campaigns (id, code, name, purpose, status, created_at, close_by_at, retention_days,
                                             retention_policy_version, measurement_policy_version)
               SELECT gen_random_uuid(), 'p5s-' || md5(random()::text || g), 'Vague 0', 'Mesurer.', 'planned',
                      :c, :b - (g || ' seconds')::interval, 90, 'v0-retention-v1', 'v0-measurement-v1'
                 FROM generate_series(1, :n) g""", c=now - timedelta(days=created_days),
        b=now - timedelta(days=offset_days),
        n=count)
    sql(db, "ANALYZE product_campaigns")


def _events(db, now, count, *, expired_every=50):  # noqa: F811
    forge_users(db, ("v0-p5-stress",))
    sql(db, """INSERT INTO product_activity_events (id, user_id, visit_id, idempotency_key, event_type, surface, source,
                                                   outcome, delivery_status, occurred_at, recorded_at, updated_at,
                                                   retention_scopes, next_scope_expires_at, purge_after_at,
                                                   schema_version)
               SELECT gen_random_uuid(), 'v0-p5-stress', gen_random_uuid(), gen_random_uuid(), 'coach_used', 'coach',
                      'client_signal', 'succeeded', 'not_applicable', :o, :o, :o,
                      jsonb_build_object('version', 'retention-scopes-v1', 'scopes', jsonb_build_array(
                          jsonb_build_object('kind', 'campaign', 'campaign_id', gen_random_uuid()::text,
                                             'policy_version', 'v0-retention-v1',
                                             'expires_at', to_char(:x AT TIME ZONE 'UTC',
                                                                   'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')))),
                      :x, :x, 'product-activity-event-v1'
                 FROM generate_series(1, :n) g""", o=now - timedelta(days=10), x=now + timedelta(days=80), n=count)
    sql(db, "ANALYZE product_activity_events")


class _Timeline:
    """Horodatage RÉEL (monotone) du lancement et de la durée de chaque unité."""

    def __init__(self, monkeypatch):
        self.units = []
        real = O.ActivityOrchestrator._run_unit

        def run_unit(this, task, totals):
            started = time.monotonic()
            kind = real(this, task, totals)
            self.units.append((task, kind, started, time.monotonic() - started))
            return kind
        monkeypatch.setattr(O.ActivityOrchestrator, "_run_unit", run_unit)

    def gaps(self, task):
        starts = [s for t, _, s, _ in self.units if t == task]
        return [b - a for a, b in zip(starts, starts[1:])]

    def durations(self, kind=None):
        return [d for _, k, _, d in self.units if kind is None or k == kind]


def _run(orc, cycles):
    durations, outcomes = [], []
    for _ in range(cycles):
        report = orc.run_cycle()
        durations.append(report.duration)
        outcomes.append(report.outcome)
        if report.outcome == O.IDLE:
            break
    return durations, outcomes


@pytest.mark.parametrize("volume", [100, 1000, 10000])
def test_a_termination_backlog_is_processed_page_by_page_with_fair_opportunities(db, clock, monkeypatch, volume):  # noqa: F811
    _due_campaigns(db, clock.now, volume)
    timeline = _Timeline(monkeypatch)
    seen, remove = _statements(db)
    orc = O.ActivityOrchestrator(db)
    tracemalloc.start()
    started = time.monotonic()
    try:
        assert orc.start() == O.RUNNING
        cycles = 60 if volume <= 1000 else 30  # 10 000 : débit mesuré sur une fenêtre bornée, jamais exhaustif
        durations, outcomes = _run(orc, 10 ** 6 if volume == 100 else cycles)
        elapsed = time.monotonic() - started
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        remove()
        stop_started = time.monotonic()
        orc.close()
        stop_seconds = time.monotonic() - stop_started
        counters = orc._routes["termination"].session_counters
        cleanup(db)
    cancelled = counters.get(("outcome", "cancelled", None), 0)
    assert O.TECHNICAL_FAILURE not in outcomes and orc.state == O.STOPPED
    if volume == 100:
        assert cancelled == 100 and outcomes[-1] == O.IDLE
    assert cancelled == len([u for u in timeline.units if u[0] == "termination" and u[1] == "page"]) * 5 or \
        cancelled <= volume
    # Équité : chaque parcours admissible reçoit des opportunités malgré le backlog.
    assert len({t for t, *_ in timeline.units}) >= 10
    _report(f"termination_backlog volume={volume}", cancelled=cancelled, cycles=len(durations),
            seconds=round(elapsed, 3), candidates_per_minute=round(cancelled / elapsed * 60, 1),
            transactions_per_minute=round(len([s for s in seen if s.startswith("SET TRANSACTION")]) / elapsed * 60,
                                          1),
            statements=len(seen), python_peak_mb=round(peak / 1e6, 2), stop_seconds=round(stop_seconds, 3),
            cycle=_percentiles(durations), page=_percentiles(timeline.durations("page")),
            bound=_percentiles(timeline.durations("upper_bound")),
            diagnostic=_percentiles(timeline.durations("diagnostic")),
            certified_gap=_percentiles(timeline.gaps("certified")),
            termination_gap=_percentiles(timeline.gaps("termination")))


@pytest.mark.parametrize("volume", [50000, 100000])
def test_events_volumes_bound_and_diagnostic_costs(db, clock, monkeypatch, volume):  # noqa: F811
    _events(db, clock.now, volume)
    try:
        measures = {}
        for name in ("events", "integrity"):
            started = time.monotonic()
            read = sweeps.read_upper_bound(db, R[name])
            measures[f"{name}_bound_seconds"] = round(time.monotonic() - started, 4)
            assert read.outcome == (sweeps.BOUND_EMPTY if name == "events" else sweeps.BOUND_ESTABLISHED)
        for name in diagnostics.DIAGNOSTICS:
            started = time.monotonic()
            report = diagnostics.run_diagnostic(db, name)
            measures[f"diag_{name}_seconds"] = round(time.monotonic() - started, 4)
            assert report.execution == diagnostics.SUCCEEDED, name
        assert diagnostics.run_diagnostic(db, "events").value("overdue") == 0
        # Un cycle borné d'inspection d'intégrité : dix pages au plus, aucune dépendance au volume total.
        timeline = _Timeline(monkeypatch)
        orc = O.ActivityOrchestrator(db, _monotonic=FakeClock(), _wait=lambda t: False)
        orc.start()
        try:
            for state in orc._routes.values():
                if state.route.name != "integrity":
                    state.next_eligible_at = 10.0 ** 12
            orc._head.next_eligible_at = orc._diagnostics.next_eligible_at = 10.0 ** 12
            report = orc.run_cycle()
        finally:
            orc.close()
        assert report.units == O.CYCLE_UNIT_BUDGET and report.examined == 9 * 10
        measures["integrity_page"] = _percentiles(timeline.durations("page"))
        _report(f"events volume={volume}", **measures)
    finally:
        cleanup(db)
        sql(db, "DELETE FROM users WHERE id = 'v0-p5-stress'")


def test_a_continuous_inflow_never_extends_the_sweep_beyond_its_upper_bound(db, clock, monkeypatch):  # noqa: F811
    """B1 : de nouveaux candidats apparaissent derrière le curseur, à
    l'intérieur de l'intervalle et au-delà de la borne ; le balayage s'achève
    à sa borne haute ; les nouveaux candidats sont traités par un balayage
    ultérieur (jamais une photographie transactionnelle)."""
    _due_campaigns(db, clock.now, 40, offset_days=2)
    orc = O.ActivityOrchestrator(db, _monotonic=(monotonic := FakeClock()), _wait=lambda t: False)
    orc.start()
    try:
        for state in orc._routes.values():
            if state.route.name != "termination":
                state.next_eligible_at = 10.0 ** 12
        orc._head.next_eligible_at = orc._diagnostics.next_eligible_at = 10.0 ** 12
        state = orc._routes["termination"]
        inserted = {"n": 0}
        real = sweeps.validate_report

        def inflow(route, report, *, page_size):
            facts = real(route, report, page_size=page_size)
            if route.name == "termination" and inserted["n"] < 6:
                inserted["n"] += 1
                # Afflux : deux candidats derrière le curseur, un dans l'intervalle, deux au-delà de la borne.
                _due_campaigns(db, clock.now, 1, offset_days=40)
                _due_campaigns(db, clock.now, 1, offset_days=3)
                _due_campaigns(db, clock.now, 1, offset_days=1)
            return facts
        monkeypatch.setattr(sweeps, "validate_report", inflow)
        pages = 0
        while state.sweeps_completed == 0:
            orc.run_cycle()
            pages = orc._routes["termination"].session_counters.get(("pages",), 0)
            assert pages < 100  # jamais une poursuite indéfinie de la queue
        first_sweep = state.last_sweep_counters.get(("outcome", "cancelled", None), 0)
        [(remaining,)] = sql(db, "SELECT count(*) FROM product_campaigns WHERE status = 'planned'").all()
        assert remaining > 0 and first_sweep < 40 + 18  # candidats laissés au balayage suivant
        monotonic.advance(61.0)
        for _ in range(300):  # borné
            if orc.run_cycle().outcome == O.IDLE:
                break
        [(remaining,)] = sql(db, "SELECT count(*) FROM product_campaigns WHERE status = 'planned'").all()
        assert remaining == 0 and state.sweeps_completed >= 2
        _report("inflow", first_sweep_cancelled=first_sweep, first_sweep_pages=pages,
                sweeps=state.sweeps_completed, inserted=inserted["n"] * 3)
    finally:
        orc.close()
        cleanup(db)


def test_real_time_fairness_with_heavy_pages_and_the_auxiliary_cost(db, clock, monkeypatch):  # noqa: F811
    _due_campaigns(db, clock.now, 600)
    _events(db, clock.now, 2000)
    timeline = _Timeline(monkeypatch)
    seen, remove = _statements(db)
    orc = O.ActivityOrchestrator(db)
    try:
        orc.start()
        verifications, real_verify = [], orc._verify

        def timed_verify():
            started = time.monotonic()
            result = real_verify()
            verifications.append(time.monotonic() - started)
            return result
        monkeypatch.setattr(orc, "_verify", timed_verify)
        durations, outcomes = _run(orc, 40)
    finally:
        remove()
        orc.close()
        cleanup(db)
        sql(db, "DELETE FROM users WHERE id = 'v0-p5-stress'")
    kinds = {kind: len(timeline.durations(kind)) for kind in O.UNIT_KINDS}
    assert all(duration < 60 for duration in durations)  # budget souple : dépassements rapportés, mesurés
    # Aucun parcours privé d'opportunités : chaque position de l'anneau a été servie.
    served = {task for task, *_ in timeline.units}
    assert {"certified", "termination", "integrity", "diagnostics"} <= served
    _report("fairness", cycles=len(durations), units=kinds, statements=len(seen),
            cycle=_percentiles(durations), verification=_percentiles(verifications),
            certified_gap=_percentiles(timeline.gaps("certified")),
            termination_gap=_percentiles(timeline.gaps("termination")),
            integrity_gap=_percentiles(timeline.gaps("integrity")),
            diagnostics_gap=_percentiles(timeline.gaps("diagnostics")),
            page=_percentiles(timeline.durations("page")), bound=_percentiles(timeline.durations("upper_bound")),
            diagnostic=_percentiles(timeline.durations("diagnostic")))


def test_the_sql_comparison_cost_and_its_budget_unit(db, clock):  # noqa: F811
    route = R["participations"]
    a = sweeps.sl.ParticipationCursor(uuid.uuid4(), "v0-p5-a")
    b = sweeps.sl.ParticipationCursor(a.campaign_id, "v0-p5-B")
    samples = []
    for _ in range(50):
        started = time.monotonic()
        assert sweeps.compare_in_sql(db, route, b, a, b).outcome == sweeps.COMPARED
        samples.append(time.monotonic() - started)
    _report("comparison", sql=_percentiles(samples))


def test_repeated_restarts_can_prevent_a_long_sweep_from_completing(db, clock):  # noqa: F811
    """L18 caractérisée : sans état persistant, chaque nouvelle instance
    repart de la tête ; des redémarrages plus fréquents que la durée du
    balayage l'empêchent de s'achever (les candidats déjà traités ne sont
    simplement plus sélectionnés)."""
    _due_campaigns(db, clock.now, 600)
    try:
        sweeps_completed = []
        for _ in range(3):
            orc = O.ActivityOrchestrator(db, _monotonic=FakeClock(), _wait=lambda t: False)
            orc.start()
            for state in orc._routes.values():
                if state.route.name != "termination":
                    state.next_eligible_at = 10.0 ** 12
            orc._head.next_eligible_at = orc._diagnostics.next_eligible_at = 10.0 ** 12
            orc.run_cycle()
            orc.run_cycle()
            sweeps_completed.append(orc._routes["termination"].sweeps_completed)
            orc.close()
        assert sweeps_completed == [0, 0, 0]
        [(remaining,)] = sql(db, "SELECT count(*) FROM product_campaigns WHERE status = 'planned'").all()
        assert 0 < remaining < 600
        _report("restarts", instances=3, sweeps_completed=sweeps_completed, remaining=remaining)
    finally:
        cleanup(db)


def test_connections_used_by_a_running_orchestrator(pg_url, db, clock):  # noqa: F811
    engine = sa.create_engine(pg_url, pool_size=1, max_overflow=0, connect_args={"application_name": "v0-p5-load"})
    _due_campaigns(db, clock.now, 50)
    try:
        orc = O.ActivityOrchestrator(engine)
        orc.start()
        peak, stop = [], threading.Event()

        def sample():
            while not stop.is_set():
                with db.connect() as conn:
                    peak.append(conn.execute(sa.text("SELECT count(*) FROM pg_stat_activity WHERE "
                                                     "application_name = 'v0-p5-load'")).scalar_one())
                time.sleep(0.01)
        sampler = threading.Thread(target=sample)
        sampler.start()
        try:
            _run(orc, 20)
        finally:
            stop.set()
            sampler.join(10)
            orc.close()
        assert max(peak) <= 2  # session de coordination + une connexion du pool (frontières séquentielles)
        _report("connections", peak=max(peak))
    finally:
        engine.dispose()
        cleanup(db)


# ==========================================================================
# Correctif post-audit R1 (R3) — caractérisation transversale RÉELLE de L17 :
# la purge définitive d'une campagne (deux lectures JSON globales) exécutée
# par l'orchestrateur complet, plusieurs parcours admissibles, sans aucun
# appel manuel contournant l'anneau.
# ==========================================================================

def _measure_line(pytestconfig, label, **measures):
    """Mesures publiées dans le journal (CI comprise, malgré la capture) ;
    jamais des garanties de production."""
    line = f"stress {label} " + " ".join(f"{k}={v}" for k, v in measures.items())
    print(line)
    pytestconfig.get_terminal_writer().line(line)


CERTIFIED_BACKLOG = 300  # preuves certified admissibles réellement présentes (correctif R2, R3-R2)


def _certified_backlog(db, now, count):  # noqa: F811
    """`count` preuves certified admissibles (campagne active cohérente,
    fenêtre ouverte, visite finalisée) : candidates RÉELLES de la reprise."""
    from tests.activity_orchestrator_support import USERS, _campaign, _participants, _proof, _visit
    day, users = timedelta(days=1), USERS[:2]
    forge_users(db, users)
    campaign = _campaign(db, now, status="active", created=-10 * day, activated=-10 * day, close_by=10 * day)
    _participants(db, campaign, users, now - 9 * day, now + 5 * day)
    visits = [_visit(db, campaign, user, now - timedelta(hours=3), finalized=True) for user in users]
    for k in range(count):
        instant = now - timedelta(minutes=90) + timedelta(milliseconds=k)
        _proof(db, campaign, users[k % 2], visits[k % 2], status="certified", created=instant, certified=instant)
    sql(db, "ANALYZE product_activity_proof_registry")


@pytest.mark.parametrize("volume", [50000, 100000])
def test_l17_the_final_campaign_purge_runs_inside_the_full_scheduler(db, clock, monkeypatch, pytestconfig,
                                                                      volume):  # noqa: F811
    from tests.activity_orchestrator_support import _campaign
    day = timedelta(days=1)
    campaign = _campaign(db, clock.now, status="cancelled", created=-200 * day, closed=-150 * day,
                         close_by=-150 * day)  # campagne vide réellement purgeable
    _events(db, clock.now, volume)  # événements cohérents d'AUTRES campagnes (aucune référence)
    _due_campaigns(db, clock.now, 300)  # terminaison simultanément admissible
    _certified_backlog(db, clock.now, CERTIFIED_BACKLOG)  # backlog certified RÉEL (R3-R2)
    timeline = _Timeline(monkeypatch)
    orc = O.ActivityOrchestrator(db)
    verifications = []
    with sa.create_engine(str(db.url), poolclass=sa.pool.NullPool).connect() as probe:
        server = probe.execute(sa.text("SHOW server_version")).scalar_one()
    tracemalloc.start()
    started = time.monotonic()
    certified = orc._routes["certified"]

    def certified_remaining():  # vérité PostgreSQL : parcours ET réexamen de tête comptés
        [(remaining,)] = sql(db, "SELECT count(*) FROM product_activity_proof_registry WHERE status = 'certified'").all()
        return remaining
    try:
        assert orc.start() == O.RUNNING
        real_verify = orc._verify

        def timed_verify():
            begin = time.monotonic()
            result = real_verify()
            verifications.append(time.monotonic() - begin)
            return result
        monkeypatch.setattr(orc, "_verify", timed_verify)
        durations, overruns, state = [], 0, orc._routes["campaigns"]
        for _ in range(600):
            report = orc.run_cycle()
            durations.append(report.duration)
            overruns += report.budget_exceeded
            # Tentative de purge finale exécutée par l'anneau (purgée ou budget L17) ET backlog certified examiné.
            if state.sweeps_completed and certified_remaining() == 0:
                break
        elapsed = time.monotonic() - started
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        stop_started = time.monotonic()
        orc.close()
        stop_seconds = time.monotonic() - stop_started
    try:
        counters = state.session_counters
        purged = counters.get(("outcome", "purged", None), 0)
        budget = counters.get(("outcome", "unknown", "scan_budget_exceeded"), 0)
        [(present,)] = sql(db, "SELECT count(*) FROM product_campaigns WHERE id = :c", c=campaign).all()
        # Purge établie, OU budget de sécurité dépassé (L17) sans AUCUNE suppression partielle.
        assert (purged == 1 and present == 0) or (budget >= 1 and present == 1), (purged, budget, present)
        purge_units = [(start, d) for task, kind, start, d in timeline.units if task == "campaigns" and kind == "page"]
        purge_start, purge_seconds = max(purge_units, key=lambda unit: unit[1])  # unité lourde de purge finale
        # Opportunités certified : pages du parcours ET pages du réexamen de tête (mêmes preuves).
        certified_starts = [start for task, kind, start, _ in timeline.units
                            if (task, kind) in (("certified", O.UNIT_PAGE), (O.CERTIFIED_HEAD, O.UNIT_HEAD))]
        before = sum(start < purge_start for start in certified_starts)
        after = sum(start > purge_start for start in certified_starts)
        assert before >= 2 and after >= 2, (before, after)  # opportunités certified avant ET après l'unité lourde
        spanning = [b - a for a, b in zip(certified_starts, certified_starts[1:]) if a < purge_start < b]
        outcomes = tuple(sorted((key[1], key[2], value) for key, value in certified.session_counters.items()
                                if key[0] == "outcome" and value))
        [(finalized,)] = sql(db, "SELECT count(*) FROM product_activity_proof_registry WHERE status = 'finalized'"
                             ).all()
        assert certified_remaining() == 0 and finalized == CERTIFIED_BACKLOG  # chaque preuve finalisée une fois
        terminated = orc._routes["termination"].session_counters.get(("outcome", "cancelled", None), 0)
        assert terminated > 0  # les autres parcours progressent pendant la charge
        progress = {name: sum(v for key, v in route.session_counters.items() if key[0] == "outcome")
                    for name, route in orc._routes.items()}
        _measure_line(pytestconfig, f"l17_orchestrated volume={volume}", postgresql=server.split()[0],
                      outcome="purged" if purged else "scan_budget_exceeded", seconds=round(elapsed, 3),
                      final_purge_seconds=round(purge_seconds, 4), cycles=len(durations), overruns=overruns,
                      cycle=_percentiles(durations), verification=_percentiles(verifications),
                      certified_backlog=CERTIFIED_BACKLOG, certified_opportunities=len(certified_starts),
                      certified_before_purge=before, certified_after_purge=after,
                      certified_gap=_percentiles(timeline.gaps("certified")),
                      certified_gap_across_purge=round(max(spanning), 4) if spanning else None,
                      certified_outcomes=outcomes, head_pages=orc._head.pages, finalized_in_registry=finalized,
                      termination_gap=_percentiles(timeline.gaps("termination")),
                      terminated=terminated, route_progress=progress, stop_seconds=round(stop_seconds, 3),
                      python_peak_mb=round(peak / 1e6, 2), deadlocks_checked_by_fixture=True)
    finally:
        cleanup(db)
        sql(db, "DELETE FROM users WHERE id = 'v0-p5-stress'")
