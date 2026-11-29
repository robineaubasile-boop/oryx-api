"""V0-T08 Lot 2C PR 5 — contre-épreuves du correctif post-audit R1
(HEAD audité d4a4972), PostgreSQL réel (16 et 18 en CI) lorsque le constat
dépend de l'état métier ou des contraintes SQL.

B1 — une échéance devenue indéterminable (politique inconnue, chronologie
observable future) n'est jamais une absence de retard : aucune récupération
d'alerte tant que l'incertitude subsiste ; les données cohérentes gardent
leurs observations positives ; une campagne planned cohérente n'est pas une
anomalie ; une campagne planned échue reste en retard de terminaison.
B2 — chaque diagnostic possède son propre compteur d'échecs : un diagnostic
durablement en échec atteint le seuil malgré la réussite des huit autres.
"""
from datetime import timedelta

import pytest

from core import _activity_lifecycle_diagnostics as diagnostics
from core import _activity_orchestrator as O
from core import _activity_orchestrator_observability as observability
from tests.activity_orchestrator_support import (
    USERS,
    FakeClock,
    Harness,
    _campaign,
    _participants,
    _proof,
    _visit,
    cleanup,
    forge_users,
    quiet_report,
    sql,
)
from tests.test_activity_event_finalization import clock, db, engine  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

D = timedelta(days=1)
UNKNOWN_POLICY = "v0-retention-unknown"


def _orchestrator(engine):  # noqa: F811
    orc = O.ActivityOrchestrator(engine, _monotonic=FakeClock(), _wait=lambda t: False)
    return orc  # supervision seule : aucune coordination nécessaire


@pytest.fixture
def forged(db):  # noqa: F811
    forge_users(db, USERS[:2])
    yield
    cleanup(db)


def _diag(db, name):  # noqa: F811
    report = diagnostics.run_diagnostic(db, name)
    assert (report.execution, report.coverage) == (diagnostics.SUCCEEDED, diagnostics.NOMINAL), report
    return report


def _closed_expired_campaign(db, now, users=USERS[:1]):  # noqa: F811
    campaign = _campaign(db, now, status="closed", created=-200 * D, activated=-200 * D, closed=-150 * D,
                         close_by=-150 * D)
    _participants(db, campaign, users, now - 200 * D, now - 188 * D)
    return campaign


def _alert(orc, name, code):
    return orc.supervisor.is_active(f"diagnostic_{name}", code)


# ==========================================================================
# B1 — récupération sur échéance indéterminable
# ==========================================================================

@pytest.mark.parametrize("name", ["participations", "campaigns"])
def test_a_retention_alert_is_never_recovered_once_the_deadline_becomes_indeterminable(db, clock, forged, name):  # noqa: F811
    campaign = _closed_expired_campaign(db, clock.now)
    orc = _orchestrator(db)
    report = _diag(db, name)
    assert report.value("overdue") == 1
    orc._supervise_diagnostic(report)
    assert _alert(orc, name, observability.RETENTION_OVERDUE)
    # Politique inconnue, admise par les contraintes SQL : l'échéance n'est plus établie.
    sql(db, "UPDATE product_campaigns SET retention_policy_version = :p WHERE id = :c", p=UNKNOWN_POLICY,
        c=campaign)
    report = _diag(db, name)
    assert report.value("overdue") == 0 and report.value("indeterminate") == 1
    assert not report.absence_established("overdue")  # lecture réussie, conclusion temporelle non établie
    orc._supervise_diagnostic(report)
    assert _alert(orc, name, observability.RETENTION_OVERDUE)  # jamais une récupération fictive
    assert _alert(orc, name, observability.INTEGRITY_ANOMALY)
    [(present,)] = sql(db, "SELECT count(*) FROM product_campaign_participants WHERE campaign_id = :c",
                       c=campaign).all()
    assert present == 1  # les données restent présentes


def test_positive_overdue_observations_of_coherent_data_are_kept_beside_an_indeterminate_one(db, clock, forged):  # noqa: F811
    coherent = _closed_expired_campaign(db, clock.now, USERS[:1])
    broken = _closed_expired_campaign(db, clock.now, USERS[1:2])
    sql(db, "UPDATE product_campaigns SET retention_policy_version = :p WHERE id = :c", p=UNKNOWN_POLICY, c=broken)
    report = _diag(db, "participations")
    assert (report.value("overdue"), report.value("indeterminate")) == (1, 1)
    orc = _orchestrator(db)
    orc._supervise_diagnostic(report)
    assert _alert(orc, "participations", observability.RETENTION_OVERDUE)
    del coherent


def test_the_recovery_needs_an_established_absence_without_any_indeterminate_deadline(db, clock, forged):  # noqa: F811
    campaign = _closed_expired_campaign(db, clock.now)
    orc = _orchestrator(db)
    orc._supervise_diagnostic(_diag(db, "participations"))
    sql(db, "UPDATE product_campaigns SET retention_policy_version = :p WHERE id = :c", p=UNKNOWN_POLICY,
        c=campaign)
    orc._supervise_diagnostic(_diag(db, "participations"))
    assert _alert(orc, "participations", observability.RETENTION_OVERDUE)
    # Procédure L6 (hors orchestrateur) : la donnée incohérente est retirée ; l'absence devient établie.
    sql(db, "DELETE FROM product_campaign_participants WHERE campaign_id = :c", c=campaign)
    report = _diag(db, "participations")
    assert report.absence_established("overdue")
    orc._supervise_diagnostic(report)
    assert not _alert(orc, "participations", observability.RETENTION_OVERDUE)


def test_a_coherent_planned_campaign_is_neither_an_anomaly_nor_indeterminate_and_is_late_once_due(
        db, clock, forged):  # noqa: F811
    planned = _campaign(db, clock.now, status="planned", created=-10 * D, close_by=10 * D)
    _participants(db, planned, USERS[:1], clock.now - D, clock.now + 5 * D)  # inscription générique (PR 3)
    reports = {name: _diag(db, name) for name in diagnostics.DIAGNOSTICS}
    for name, report in reports.items():
        assert report.value("anomalies") in (0, None), name
        assert report.value("indeterminate") == 0, name
    # Échéance commune légitimement non applicable : « unestablished », jamais une anomalie.
    assert (reports["participations"].value("unestablished"), reports["participations"].value("overdue")) == (1, 0)
    assert reports["participations"].absence_established("overdue")
    assert reports["termination"].value("overdue") == 0
    sql(db, "UPDATE product_campaigns SET close_by_at = :b WHERE id = :c", b=clock.now - D, c=planned)
    report = _diag(db, "termination")
    assert report.value("overdue") == 1 and report.value("indeterminate") == 0  # terminaison en retard
    orc = _orchestrator(db)
    orc._supervise_diagnostic(report)
    assert _alert(orc, "termination", observability.BUSINESS_DEADLINE_OVERDUE)


def test_planned_beyond_retention_never_uses_an_unknown_policy(db, clock, forged):  # noqa: F811
    planned = _campaign(db, clock.now, status="planned", created=-200 * D, close_by=-150 * D)
    assert _diag(db, "termination").value("planned_beyond_retention") == 1
    sql(db, "UPDATE product_campaigns SET retention_policy_version = :p, retention_days = 1 WHERE id = :c",
        p=UNKNOWN_POLICY, c=planned)
    report = _diag(db, "termination")
    assert report.value("planned_beyond_retention") == 0  # aucune durée hors registre utilisée
    assert report.value("overdue") == 0 and report.value("indeterminate") == 1
    assert not report.absence_established("overdue")


@pytest.mark.parametrize("name", ["certified", "pending"])
def test_finalization_diagnostics_exclude_incoherent_policies_and_future_chronologies(db, clock, forged, name):  # noqa: F811
    status = "certified" if name == "certified" else "pending"
    campaign = _campaign(db, clock.now, status="active", created=-30 * D, activated=-30 * D, close_by=30 * D)
    _participants(db, campaign, USERS[:1], clock.now - 20 * D, clock.now - 8 * D)  # finalisation échue
    visit = _visit(db, campaign, USERS[0], clock.now - 15 * D, finalized=True)
    created = clock.now - 15 * D
    _proof(db, campaign, USERS[0], visit, status=status, created=created,
           certified=created if status == "certified" else None)
    report = _diag(db, name)
    assert (report.value("overdue"), report.value("indeterminate")) == (1, 0)
    orc = _orchestrator(db)
    orc._supervise_diagnostic(report)
    assert _alert(orc, name, observability.BUSINESS_DEADLINE_OVERDUE)
    sql(db, "UPDATE product_campaigns SET retention_policy_version = :p WHERE id = :c", p=UNKNOWN_POLICY,
        c=campaign)
    report = _diag(db, name)
    assert (report.value("overdue"), report.value("indeterminate")) == (0, 1)
    assert report.value("max_overdue_seconds") is None  # aucun agrégat temporel fondé sur une donnée incohérente
    orc._supervise_diagnostic(report)
    assert _alert(orc, name, observability.BUSINESS_DEADLINE_OVERDUE)
    # Chronologie observable future (preuve créée « après » l'horloge PostgreSQL) : indéterminable.
    sql(db, "UPDATE product_campaigns SET retention_policy_version = 'v0-retention-v1' WHERE id = :c", c=campaign)
    clock.set(created - timedelta(microseconds=1))
    report = _diag(db, name)
    assert report.value("indeterminate") == 1 and report.value("overdue") == 0


def test_future_historical_instants_make_retention_deadlines_indeterminable(db, clock, forged):  # noqa: F811
    campaign = _closed_expired_campaign(db, clock.now)
    report = _diag(db, "participations")
    assert (report.value("overdue"), report.value("indeterminate")) == (1, 0)
    sql(db, "UPDATE product_campaign_participants SET enrolled_at = :t, authorization_recorded_at = :t "
            "WHERE campaign_id = :c", t=clock.now + D, c=campaign)  # admis par les CHECK
    report = _diag(db, "participations")
    assert report.value("overdue") == 0 and report.value("indeterminate") == 1


# ==========================================================================
# B2 — échecs persistants d'un diagnostic masqués par les autres
# ==========================================================================

def _failed(name):
    report = quiet_report(name)
    return diagnostics.DiagnosticReport(name, report.kind, diagnostics.FAILED, diagnostics.UNKNOWN,
                                        tuple((n, None) for n, _ in report.observations))


def test_a_persistently_failing_diagnostic_reaches_its_own_threshold_despite_the_others(monkeypatch):
    h = Harness(monkeypatch)
    h.diagnostics.scripts["participations"] = [_failed("participations") for _ in range(10)]
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    d = orc._diagnostics
    for _ in range(200):
        if d.sweeps_completed >= 3:
            break
        h.clock.now = max(h.clock(), d.backoff_until, d.next_eligible_at)
        orc.run_cycle()
    assert d.sweeps_completed >= 3
    assert orc.supervisor.is_active("diagnostic_participations", observability.TECHNICAL_FAILURES)
    assert not orc.supervisor.is_active("diagnostic_events", observability.TECHNICAL_FAILURES)
    # Réussite d'un AUTRE diagnostic : jamais une récupération de celui-ci.
    assert orc.supervisor.is_active("diagnostic_participations", observability.TECHNICAL_FAILURES)
    # Réussite du diagnostic concerné : récupération.
    h.diagnostics.scripts["participations"] = []
    for _ in range(200):
        if not orc.supervisor.is_active("diagnostic_participations", observability.TECHNICAL_FAILURES):
            break
        h.clock.now = max(h.clock(), d.backoff_until, d.next_eligible_at)
        orc.run_cycle()
    assert not orc.supervisor.is_active("diagnostic_participations", observability.TECHNICAL_FAILURES)
