"""V0-T08 Lot 2C PR 5 — contre-épreuves du correctif post-audit R2
(HEAD audité e3756745).

B1-R2 — une visite ouverte dont la chronologie est observable future (instant
modifié hors protocole ou régression de l'horloge PostgreSQL), ou dont la
participation parente porte un instant historique futur, est une échéance
INDÉTERMINABLE quelle que soit son échéance nominale d'inactivité : le
diagnostic n'est pas conclusif et aucune récupération n'est émise ; les
observations positives des visites cohérentes sont conservées ; la
récupération n'intervient qu'après restauration d'un état cohérent ET
absence effectivement établie. PostgreSQL réel (16 et 18 en CI).

B2-R2 — un rapport de type exact mais structurellement hors contrat
(cb.PageReport.counts = None) est une violation de contrat (InvalidReport),
jamais une exception générique : alerte critique immédiate, backoff,
consommation normale de l'unité, avancement de l'anneau, dernier curseur
valide conservé, aucune privation des autres parcours.
"""
from datetime import timedelta

import pytest

from core import _activity_lifecycle_diagnostics as diagnostics
from core import _activity_orchestrator as O
from core import _activity_orchestrator_observability as observability
from core._activity_participation_lifecycle import finalize_sessions_page
from core.product_analytics import proofs
from tests.activity_orchestrator_support import (
    USERS,
    FakeClock,
    _campaign,
    _participants,
    _visit,
    cleanup,
    forge_users,
    sql,
)
from tests.test_activity_event_finalization import clock, db, engine  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

D, H, M = timedelta(days=1), timedelta(hours=1), timedelta(minutes=1)
SESSIONS = diagnostics.SESSIONS
SCOPE = f"diagnostic_{SESSIONS}"


@pytest.fixture
def forged(db):  # noqa: F811
    forge_users(db, USERS[:2])
    yield
    cleanup(db)


def _orchestrator(engine):  # noqa: F811
    return O.ActivityOrchestrator(engine, _monotonic=FakeClock(), _wait=lambda t: False)  # supervision seule


def _diag(db):  # noqa: F811
    report = diagnostics.run_diagnostic(db, SESSIONS)
    assert (report.execution, report.coverage) == (diagnostics.SUCCEEDED, diagnostics.NOMINAL), report
    return report


def _observed(report):
    return (report.value(diagnostics.OVERDUE), report.value(diagnostics.INDETERMINATE))


def _active_campaign(db, now, users=USERS[:1]):  # noqa: F811
    campaign = _campaign(db, now, status="active", created=-10 * D, activated=-10 * D, close_by=10 * D)
    _participants(db, campaign, users, now - 9 * D, now + 9 * D)
    return campaign


def _idle_visit(db, now, users=USERS[:1]):  # noqa: F811
    campaign = _active_campaign(db, now, users)
    return campaign, _visit(db, campaign, users[0], now - 2 * H)  # inactivité échue depuis 1 h 30


def _overdue_alert(orc):
    return orc.supervisor.is_active(SCOPE, observability.BUSINESS_DEADLINE_OVERDUE)


def _open_overdue_alert(db, orc):  # noqa: F811
    report = _diag(db)
    assert _observed(report) == (1, 0)
    orc._supervise_diagnostic(report)
    assert _overdue_alert(orc)


def _move_activity(db, visit, instant):  # noqa: F811
    # Hors protocole, CHECK préservés : last_activity_at >= opened_at, idle = activité + 30 min.
    sql(db, "UPDATE product_activity_sessions SET last_activity_at = :t, idle_expires_at = :t + interval '30 minutes' "
            "WHERE id = :v", t=instant, v=visit)


def _finalize_by_protocol(db):  # noqa: F811
    report = finalize_sessions_page(db, limit=10)
    assert report.finalized == 1, report


# ==========================================================================
# B1-R2 — visites temporellement indéterminables masquées par le filtre idle
# ==========================================================================

def test_a_future_last_activity_is_indeterminate_and_never_recovers_the_overdue_alert(db, clock, forged):  # noqa: F811
    _, visit = _idle_visit(db, clock.now)
    orc = _orchestrator(db)
    _open_overdue_alert(db, orc)
    _move_activity(db, visit, clock.now + H)  # inactivité nominale NON échue, chronologie future
    report = _diag(db)
    assert _observed(report) == (0, 1)
    assert not report.conclusive() and not report.absence_established(diagnostics.OVERDUE)
    orc._supervise_diagnostic(report)
    assert _overdue_alert(orc)  # aucune récupération injustifiée
    assert orc.supervisor.is_active(SCOPE, observability.INTEGRITY_ANOMALY)
    # Restauration d'un état cohérent : la visite échue redevient observée, l'alerte reste ouverte.
    _move_activity(db, visit, clock.now - 2 * H)
    report = _diag(db)
    assert _observed(report) == (1, 0)
    orc._supervise_diagnostic(report)
    assert _overdue_alert(orc)
    # Récupération seulement lorsque l'absence est effectivement établie (finalisation par la frontière PR 3).
    _finalize_by_protocol(db)
    report = _diag(db)
    assert _observed(report) == (0, 0) and report.absence_established(diagnostics.OVERDUE)
    orc._supervise_diagnostic(report)
    assert not _overdue_alert(orc)


def test_a_regressed_postgresql_clock_makes_the_open_visit_indeterminate(db, clock, forged, monkeypatch):  # noqa: F811
    _idle_visit(db, clock.now)
    orc = _orchestrator(db)
    _open_overdue_alert(db, orc)
    real = proofs.server_clock
    # Régression de 3 h : ouverture et activité de la visite (il y a 2 h) deviennent postérieures à l'horloge.
    monkeypatch.setattr(proofs, "server_clock", lambda session: real(session) - 3 * H)
    report = _diag(db)
    assert _observed(report) == (0, 1)
    orc._supervise_diagnostic(report)
    assert _overdue_alert(orc)
    monkeypatch.setattr(proofs, "server_clock", real)  # horloge rétablie
    report = _diag(db)
    assert _observed(report) == (1, 0)
    orc._supervise_diagnostic(report)
    assert _overdue_alert(orc)


@pytest.mark.parametrize("column", ["enrolled_at", "authorization_recorded_at"])
def test_a_future_instant_of_the_parent_participation_makes_the_visit_indeterminate(db, clock, forged, column):  # noqa: F811
    campaign, _ = _idle_visit(db, clock.now)
    orc = _orchestrator(db)
    _open_overdue_alert(db, orc)
    # Les instants de la participation font partie de participation_lifecycle._stored_instants.
    sql(db, f"UPDATE product_campaign_participants SET {column} = :t WHERE campaign_id = :c", t=clock.now + H,
        c=campaign)
    report = _diag(db)
    assert _observed(report) == (0, 1)
    orc._supervise_diagnostic(report)
    assert _overdue_alert(orc)
    sql(db, f"UPDATE product_campaign_participants SET {column} = :t WHERE campaign_id = :c", t=clock.now - 9 * D,
        c=campaign)
    assert _observed(_diag(db)) == (1, 0)


def test_an_indeterminate_visit_not_yet_idle_keeps_the_positive_observations_of_coherent_visits(
        db, clock, forged):  # noqa: F811
    _idle_visit(db, clock.now, USERS[:1])  # cohérente, inactivité échue
    _, broken = _idle_visit(db, clock.now, USERS[1:2])
    _move_activity(db, broken, clock.now + 2 * H)
    report = _diag(db)
    assert _observed(report) == (1, 1)
    orc = _orchestrator(db)
    orc._supervise_diagnostic(report)
    assert _overdue_alert(orc)


def test_legitimately_future_contractual_bounds_are_never_indeterminate(db, clock, forged):  # noqa: F811
    # Fenêtre de participation et close_by_at futurs, visite active non échue : aucune indétermination.
    campaign = _active_campaign(db, clock.now)
    _visit(db, campaign, USERS[0], clock.now - 5 * M)
    assert _observed(_diag(db)) == (0, 0)


# ==========================================================================
# B2-R2 — violation de contrat échappant à InvalidReport
# ==========================================================================

from core import _activity_campaign_lifecycle as cb  # noqa: E402
from core import _activity_lifecycle_sweeps as sweeps  # noqa: E402
from tests.activity_orchestrator_support import Harness, cursor_for, report_for  # noqa: E402

R = sweeps.ROUTES_BY_NAME
CB_ROUTES = [name for name, route in R.items() if route.report_type is cb.PageReport]


def _counts(report, value):
    object.__setattr__(report, "counts", value)  # structure hors contrat, type exact conservé
    return report


@pytest.mark.parametrize("name", CB_ROUTES)
@pytest.mark.parametrize("counts", ["none", "list", "dict", "short_entry", "string"])
def test_a_campaign_report_with_illegal_raw_counts_is_an_invalid_report(name, counts):
    route = R[name]
    report = report_for(route, {route.outcomes[0]: 1})
    raw = report.counts
    value = {"none": None, "list": list(raw), "dict": dict(raw), "short_entry": raw[:-1] + ((raw[-1][0],),),
             "string": "counts"}[counts]
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, _counts(report, value), page_size=route.page_size)


def test_valid_campaign_reports_are_still_accepted_with_their_raw_counts():
    for name in CB_ROUTES:
        route = R[name]
        cursor = cursor_for(route, 1) if route.page_size == 1 else None  # curseur si et seulement si page pleine
        report = report_for(route, {route.outcomes[0]: 1}, next_cursor=cursor)
        facts = sweeps.validate_report(route, report, page_size=route.page_size)
        assert facts.examined == 1


def _ring_after(h, monkeypatch):
    return h.tasks(monkeypatch)


def test_counts_none_is_a_contract_violation_with_backoff_ring_progress_and_kept_cursor(monkeypatch):
    h = Harness(monkeypatch)
    route = R["termination"]
    h.bounds.at("termination", 100)
    first = cursor_for(route, 1)
    h.pages.scripts["termination"] = [report_for(route, {"not_due": route.page_size}, next_cursor=first),
                                      _counts(report_for(route, {"not_due": 1}), None)]
    log = h.tasks(monkeypatch)
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    state = orc._routes["termination"]
    outcomes = []
    for _ in range(4):
        outcomes.append(orc.run_cycle().outcome)
        if state.violation:
            break
    assert O.TECHNICAL_FAILURE not in outcomes  # jamais une panne générique du cycle
    assert state.violation and state.cursor == first  # dernier curseur valide conservé
    assert state.backoff_until is not None and state.backoff_until > h.clock()
    assert orc.supervisor.active().count(("termination", observability.TECHNICAL_FAILURES,
                                          observability.CRITICAL)) == 1  # alerte critique immédiate
    violation = [a for a in orc.supervisor.emitted if a.scope == "termination"][-1]
    assert dict(violation.details) == {"contract_violation": True, "kind": "invalid_report"}
    # Unité consommée (comptée dans le cycle) et anneau avancé au-delà de la position de la violation.
    report = orc._last_cycle
    assert report.outcome != O.TECHNICAL_FAILURE and dict(report.unit_kinds).get(O.UNIT_PAGE, 0) >= 1
    assert orc._ring_position != O.RING.index("termination")
    for _ in range(3):
        assert orc.run_cycle().outcome != O.TECHNICAL_FAILURE
    index = [i for i, task in enumerate(log) if task == "termination"][1]
    assert log[index + 1:] and log[index + 1] != "termination"  # tâche suivante lancée, aucun retry immédiat
    assert [after for name, _, after in h.pages.calls if name == "termination"] == [None, first]  # backoff


def test_a_repeated_counts_none_never_deprives_the_other_routes(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)  # tous les parcours restent en balayage
    route = R["termination"]
    broken = lambda after: _counts(report_for(route, {"not_due": 1}), None)  # noqa: E731
    from tests.activity_orchestrator_support import _Endless
    h.pages.scripts["termination"] = _Endless(broken)
    log = h.tasks(monkeypatch)
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    outcomes = [orc.run_cycle().outcome for _ in range(40)]
    assert O.TECHNICAL_FAILURE not in outcomes
    executed = set(log)
    for name in ("certified", "pending", "proof_purge", "campaign_proof_purge", "events", "sessions",
                 "participations", "campaigns", "integrity"):
        assert name in executed, name  # aucune privation par la violation répétée
    state = orc._routes["termination"]
    assert state.violation and state.cursor is None
    assert orc.supervisor.is_active("termination", observability.TECHNICAL_FAILURES)


def test_an_exception_of_the_boundary_itself_stays_a_technical_failure_not_a_contract_violation(monkeypatch):
    h = Harness(monkeypatch)
    h.bounds.at("termination", 100)
    h.pages.scripts["termination"] = [TypeError("panne de la frontière")]
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    state = orc._routes["termination"]
    for _ in range(3):
        assert orc.run_cycle().outcome != O.TECHNICAL_FAILURE
    assert not state.violation and state.page_failures == 1  # issue de page non établie, seuil commun
    assert not orc.supervisor.is_active("termination", observability.TECHNICAL_FAILURES)
