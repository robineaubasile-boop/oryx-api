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
        h.clock.now = max([h.clock(), d.next_eligible_at] + list(d.backoff_until.values()))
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
        h.clock.now = max([h.clock(), d.next_eligible_at] + list(d.backoff_until.values()))
        orc.run_cycle()
    assert not orc.supervisor.is_active("diagnostic_participations", observability.TECHNICAL_FAILURES)


def test_each_diagnostic_has_its_own_backoff_and_last_success_and_the_others_keep_running(monkeypatch):
    h = Harness(monkeypatch)
    h.diagnostics.scripts["participations"] = [_failed("participations") for _ in range(50)]
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    d = orc._diagnostics
    for _ in range(400):
        if d.sweeps_completed >= 6:
            break
        orc.run_cycle()
        h.clock.advance(5.0)
    calls = h.diagnostics.calls
    assert d.sweeps_completed >= 6
    for name in diagnostics.DIAGNOSTICS:
        if name != "participations":
            assert calls.count(name) >= d.sweeps_completed - 1, name  # aucun diagnostic sain immobilisé
            assert d.failures.get(name, 0) == 0 and name in d.last_success_at
    assert calls.count("participations") <= d.sweeps_completed + 1  # une tentative par balayage, aucun retry immédiat
    assert "participations" not in d.last_success_at and d.failures["participations"] >= 3
    assert set(d.backoff_until) == {"participations"}  # backoff du seul diagnostic défaillant


def test_a_diagnostic_still_under_backoff_at_its_turn_is_deferred_without_blocking_the_sweep(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    d = orc._diagnostics
    d.backoff_until["participations"] = h.clock() + 10 ** 6  # backoff encore en cours à son tour
    units = []
    for _ in range(100):
        if d.sweeps_completed:
            break
        report = orc.run_cycle()
        units.append(dict(report.unit_kinds).get("diagnostic", 0))
    assert d.sweeps_completed == 1 and sum(units) == 8  # huit unités, budget transversal inchangé
    assert "participations" not in h.diagnostics.calls  # reporté : aucune unité, aucun retry immédiat
    assert orc.snapshot()["diagnostics"]["index"] == 0


# ==========================================================================
# B3 — classification, anomalies de tête, couverture des balayages vides
# ==========================================================================

from core import _activity_lifecycle_sweeps as sweeps  # noqa: E402
from tests.activity_orchestrator_support import cursor_for, report_for  # noqa: E402

R = sweeps.ROUTES_BY_NAME


def _run_until(orc, h, predicate, limit=200, step=1.0):
    for _ in range(limit):
        if predicate():
            return
        orc.run_cycle()
        h.clock.advance(step)
    raise AssertionError("condition non atteinte")


def test_a_clock_incoherent_unknown_keeps_both_its_uncertainty_and_its_chronological_nature(monkeypatch):
    route = R["termination"]
    facts = sweeps.validate_report(route, report_for(route, {("unknown", "clock_incoherent"): 1}), page_size=5)
    assert facts.uncertain == 1 and dict(facts.categories) == {sweeps.CLOCK_ANOMALY: 1}  # un seul compte
    h = Harness(monkeypatch)
    h.bounds.at("termination", 100)
    h.pages.scripts["termination"] = [report_for(route, {("unknown", "clock_incoherent"): 1, "not_due": 2})]
    orc = h.orchestrator
    orc.start()
    _run_until(orc, h, lambda: orc._routes["termination"].sweeps_completed)
    [alert] = [a for a in orc.supervisor.emitted if a.scope == "termination" and a.code == "integrity_anomaly"]
    assert dict(alert.details) == {"clock_anomaly": 1, "qualification": "l15_indistinguishable"}


@pytest.mark.parametrize("outcome, reason, category", [
    ("conflict", "write_unconfirmed", sweeps.CONCURRENT_CONFLICT),
    ("unknown", "scan_budget_exceeded", sweeps.CAPACITY_LIMIT),
    ("not_admissible", "deadline_unestablished", sweeps.DEADLINE_UNESTABLISHED),
    ("unknown", "technical_uncertainty", sweeps.UNCERTAIN),
])
def test_conflicts_capacity_limits_and_unestablished_deadlines_are_never_established_anomalies(
        monkeypatch, outcome, reason, category):
    route = R["campaigns"]
    assert sweeps.classify(route, outcome, reason) == category
    h = Harness(monkeypatch)
    h.bounds.at("campaigns", 100)
    h.pages.scripts["campaigns"] = [report_for(route, {(outcome, reason): 1}, next_cursor=cursor_for(route, 100))]
    orc = h.orchestrator
    orc.start()
    _run_until(orc, h, lambda: orc._routes["campaigns"].sweeps_completed)
    assert not orc.supervisor.is_active("campaigns", "integrity_anomaly")


def test_an_established_mutation_with_a_technical_reason_stays_a_mutation():
    route = R["certified"]
    facts = sweeps.validate_report(route, report_for(route, {("resolved", "technical_uncertainty"): 2}), page_size=5)
    assert (facts.established, facts.uncertain) == (2, 0)
    assert dict(facts.categories) == {sweeps.ESTABLISHED_MUTATION: 2}


def test_a_head_anomaly_during_the_principal_sweep_blocks_its_recovery(monkeypatch):
    h = Harness(monkeypatch)
    route = R["certified"]
    orc = h.orchestrator
    orc.start()
    principal = orc._routes["certified"]
    # 1-2. Alerte certified déjà ouverte ; un balayage principal commence.
    orc.supervisor.raise_alert("certified", "integrity_anomaly", "warning")
    h.clock.advance(1.0)
    principal.sweep_started_at = h.clock()
    principal.upper_bound = cursor_for(route, 3)
    # 3. Le réexamen de tête observe une nouvelle anomalie du même périmètre.
    h.clock.advance(1.0)
    h.pages.scripts["certified"] = [report_for(route, {("conflict", "record_incoherent"): 1})]
    orc._head_unit({"examined": 0, "established": 0, "uncertain": 0})
    assert principal.last_anomaly_at > principal.sweep_started_at
    # 4-5. Les pages principales suivantes sont propres ; le balayage s'achève.
    orc._complete_sweep(principal)
    assert orc.supervisor.is_active("certified", "integrity_anomaly")
    # Une anomalie de tête ouvre l'alerte du périmètre lorsqu'elle n'est pas ouverte.
    orc.supervisor.recover("certified", "integrity_anomaly")
    h.pages.scripts["certified"] = [report_for(route, {("conflict", "record_incoherent"): 1})]
    orc._head_unit({"examined": 0, "established": 0, "uncertain": 0})
    assert orc.supervisor.is_active("certified", "integrity_anomaly")


def test_the_last_positive_observation_rule_applies_to_the_self_recovering_integrity_route(monkeypatch):
    h = Harness(monkeypatch)
    route = R["integrity"]
    orc = h.orchestrator
    orc.start()
    state = orc._routes["integrity"]
    orc.supervisor.raise_alert("integrity", "integrity_anomaly", "warning")
    h.clock.advance(1.0)
    state.sweep_started_at = h.clock()
    h.clock.advance(1.0)
    facts = sweeps.validate_report(route, report_for(route, {("inconsistent", "retention_incoherent"): 1}),
                                   page_size=10)
    orc._anomalies("integrity", facts, state)  # observation positive APRÈS le début du balayage
    orc._complete_sweep(state)
    assert orc.supervisor.is_active("integrity", "integrity_anomaly")
    assert O.SELF_RECOVERING_ROUTES == ("integrity",)


def test_a_violation_or_an_unresolved_uncertainty_never_makes_a_clean_integrity_sweep(monkeypatch):
    for spoil in ("violation", "uncertain"):
        h = Harness(monkeypatch)
        orc = h.orchestrator
        orc.start()
        state = orc._routes["integrity"]
        orc.supervisor.raise_alert("integrity", "integrity_anomaly", "warning")
        state.last_anomaly_at = h.clock()
        h.clock.advance(1.0)
        state.sweep_started_at = h.clock()
        if spoil == "violation":
            state.sweep_violations = 1
        else:
            state.sweep_uncertain = 1
        orc._complete_sweep(state)
        assert orc.supervisor.is_active("integrity", "integrity_anomaly"), spoil


def _illegible_expired_event(db, user, now):  # noqa: F811
    import uuid as _uuid
    event_id = _uuid.uuid4()
    sql(db, "INSERT INTO product_activity_events (id, user_id, visit_id, idempotency_key, event_type, surface, "
            "source, outcome, delivery_status, occurred_at, recorded_at, updated_at, retention_scopes, "
            "next_scope_expires_at, purge_after_at, schema_version) VALUES (:i, :u, gen_random_uuid(), "
            "gen_random_uuid(), 'coach_used', 'coach', 'client_signal', 'succeeded', 'not_applicable', :t, :t, :t, "
            "CAST(:d AS jsonb), :x, :x, 'product-activity-event-v1')", i=event_id, u=user, t=now - 100 * D,
        x=now - 10 * D, d='{"version": "retention-scopes-v1", "scopes": ["opaque"]}')
    return event_id


def test_an_empty_selective_sweep_never_recovers_an_anomaly_still_present(db, clock, forged):  # noqa: F811
    event_id = _illegible_expired_event(db, USERS[0], clock.now)
    monotonic = FakeClock()
    orc = O.ActivityOrchestrator(db, _monotonic=monotonic, _wait=lambda t: False)
    try:
        assert orc.start() == O.RUNNING
        for state in orc._routes.values():
            if state.route.name != "events":
                state.next_eligible_at = 10.0 ** 12
        orc._head.next_eligible_at = orc._diagnostics.next_eligible_at = 10.0 ** 12
        events = orc._routes["events"]
        for _ in range(20):
            if events.sweeps_completed:
                break
            orc.run_cycle()
        assert orc.supervisor.is_active("events", "integrity_anomaly")  # conflict / retention_incoherent
        # Modification HORS PROTOCOLE : l'objet incohérent reste présent mais sort de la sélection.
        sql(db, "UPDATE product_activity_events SET next_scope_expires_at = :x, purge_after_at = :x WHERE id = :i",
            x=clock.now + 30 * D, i=event_id)
        monotonic.advance(61.0)
        for _ in range(20):
            if events.sweeps_completed >= 2:
                break
            orc.run_cycle()
        assert events.sweeps_completed >= 2  # balayage à borne haute vide achevé
        assert orc.supervisor.is_active("events", "integrity_anomaly")  # jamais une preuve de disparition
        # L'inspection d'intégrité (couverture inconditionnelle) retrouve l'incohérence.
        integrity = orc._routes["integrity"]
        integrity.next_eligible_at = 0.0
        for _ in range(20):
            if integrity.sweeps_completed:
                break
            orc.run_cycle()
        assert orc.supervisor.is_active("integrity", "integrity_anomaly")
    finally:
        orc.close()
        sql(db, "DELETE FROM product_activity_events WHERE id = :i", i=event_id)


# ==========================================================================
# B4 — stagnations sans tentative échouée
# ==========================================================================

def _stall(orc, scope, cause=None):
    for alert in orc.supervisor.emitted:
        if alert.scope == scope and alert.code == "selection_stalled" and alert.transition == "opened":
            if cause is None or dict(alert.details).get("cause") == cause:
                return alert
    return None


def test_a_route_admissible_but_never_selected_is_stalled_then_recovered_once_executed(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    orc.start()
    _run_until(orc, h, lambda: orc._routes["campaigns"].sweeps_completed)
    real = O.ActivityOrchestrator._task_at
    monkeypatch.setattr(O.ActivityOrchestrator, "_task_at",
                        lambda self, position, now: None if O.RING[position] == "campaigns" else real(self, position,
                                                                                                         now))
    for _ in range(40):
        h.clock.advance(30.0)
        orc.run_cycle()
    alert = _stall(orc, "campaigns", O.CAUSE_NOT_EXECUTED)
    assert alert is not None and dict(alert.details)["seconds"] >= 600.0  # seuil de 10 min de la purge finale
    assert _stall(orc, "events") is None  # les parcours servis ne sont jamais en stagnation
    monkeypatch.setattr(O.ActivityOrchestrator, "_task_at", real)
    orc.run_cycle()
    assert not orc.supervisor.is_active("campaigns", "selection_stalled")  # réexécution après reprise


def test_heavy_units_temporarily_deprive_routes_head_and_diagnostics(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc = h.orchestrator
    orc.start()
    for _ in range(3):
        orc.run_cycle()
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name, step=lambda: h.clock.advance(120.0))  # unités lourdes de deux minutes
    for _ in range(4):
        orc.run_cycle()
    assert _stall(orc, "termination", O.CAUSE_NOT_EXECUTED) is not None
    assert _stall(orc, "certified_head", O.CAUSE_NOT_EXECUTED) is not None or \
        _stall(orc, "diagnostics", O.CAUSE_NOT_EXECUTED) is not None


def test_a_suspended_auxiliary_progression_is_a_stall_of_its_own(monkeypatch):
    h = Harness(monkeypatch)
    route = R["participations"]
    h.bounds.at("participations", 10 ** 6)
    h.pages.scripts["participations"] = [report_for(route, {"purged": 5}, next_cursor=cursor_for(route, 1))]
    monkeypatch.setattr(sweeps, "compare_in_sql", lambda *a: sweeps.Comparison(sweeps.COMPARISON_FAILED))
    orc = h.orchestrator
    orc.start()
    for _ in range(60):
        orc.run_cycle()
        h.clock.advance(20.0)
    assert orc._routes["participations"].progress_pending
    assert _stall(orc, "participations", O.CAUSE_PROGRESS_SUSPENDED) is not None


def test_a_daily_integrity_cadence_is_never_a_stall(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    orc.start()
    _run_until(orc, h, lambda: orc._routes["integrity"].sweeps_completed)
    for _ in range(100):  # vingt heures de fonctionnement normal
        h.clock.advance(720.0)
        for _ in range(50):
            if orc.run_cycle().outcome == O.IDLE:
                break
    assert _stall(orc, "integrity") is None and not orc.supervisor.is_active("integrity", "sweep_stalled")


# ==========================================================================
# R1 — rapports incohérents acceptés au HEAD audité
# ==========================================================================

from core import _activity_campaign_lifecycle as cb  # noqa: E402
from core import _activity_participation_lifecycle as sb  # noqa: E402
from core import _activity_proof_lifecycle as pb  # noqa: E402


def _with(report, **changes):
    fields = {f: getattr(report, f) for f in report.__dataclass_fields__}
    return type(report)(**{**fields, **changes})


@pytest.mark.parametrize("case", ["full_page_without_cursor", "absent_unconfirmed_none", "finalized_in_purge",
                                  "purged_in_certified", "finalized_in_pending", "purge_reason_in_certified",
                                  "duplicate_resolutions", "zero_resolution", "duplicate_raw_counts",
                                  "descendants_none", "seats_none"])
def test_reports_accepted_at_the_audited_head_are_now_refused(case):
    events, purge, certified, pending = R["events"], R["proof_purge"], R["certified"], R["pending"]
    proof_campaign, participations, campaigns = R["campaign_proof_purge"], R["participations"], R["campaigns"]
    route, report = {
        "full_page_without_cursor": lambda: (events, report_for(events, {"not_due": 10})),
        "absent_unconfirmed_none": lambda: (purge, _with(report_for(purge, {"purged": 2}), absent_unconfirmed=None)),
        "finalized_in_purge": lambda: (purge, report_for(purge, {"finalized": 1})),
        "purged_in_certified": lambda: (certified, report_for(certified, {"purged": 1})),
        "finalized_in_pending": lambda: (pending, report_for(pending, {"finalized": 1})),
        "purge_reason_in_certified": lambda: (certified, report_for(certified, {("not_admissible", "not_due"): 1})),
        "duplicate_resolutions": lambda: (proof_campaign, report_for(proof_campaign, {"resolved_and_purged": 2},
                                                                     resolutions=(("rejected", "not_authorized", 1),
                                                                                  ("rejected", "not_authorized", 1)))),
        "zero_resolution": lambda: (proof_campaign, report_for(proof_campaign, {"resolved_and_purged": 1}, resolutions=(
            ("rejected", "not_authorized", 1), ("indeterminate", "finalization_expired", 0)))),
        "duplicate_raw_counts": lambda: (proof_campaign, _with(
            report_for(proof_campaign, {"purged": 1}),
            counts=tuple(report_for(proof_campaign, {"purged": 1}).counts) + (("purged", 1),))),
        "descendants_none": lambda: (participations, _with(report_for(participations, {"purged": 1}, interactions=2),
                                                           sessions=None)),
        "seats_none": lambda: (campaigns, _with(report_for(campaigns, {"blocked": 1},
                                                           next_cursor=cursor_for(campaigns, 1)), seats=None)),
    }[case]()
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, report, page_size=route.page_size)


def test_the_possible_outcomes_of_the_shared_pr1_vocabulary_cover_the_historical_classification():
    assert set(R["certified"].possible) == {"finalized", "resolved", "absent", "not_admissible", "conflict", "unknown"}
    assert set(R["pending"].possible) == {"resolved", "absent", "not_admissible", "conflict", "unknown"}
    assert set(R["proof_purge"].possible) == {"purged", "absent", "still_present", "not_admissible", "conflict",
                                              "unknown"}
    assert set(pb.OUTCOMES) == set(R["certified"].possible) | set(R["proof_purge"].possible)
    assert cb.PageReport is R["campaigns"].report_type and sb.PurgePageReport is R["participations"].report_type


# ==========================================================================
# R2 — boucle principale, fermeture et concurrence locale (barrières)
# ==========================================================================

import threading  # noqa: E402

from tests.activity_orchestrator_support import FakeHandle  # noqa: E402


def test_a_second_main_loop_is_refused_atomically(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    inside, release = threading.Event(), threading.Event()
    h.on_wait = lambda timeout: (inside.set(), release.wait(10))
    first = threading.Thread(target=orc.run_until_stopped, daemon=True)
    first.start()
    outcome = []
    try:
        assert inside.wait(10)  # la première boucle détient la propriété

        def second_loop():
            try:
                outcome.append(orc.run_until_stopped())
            except O.OrchestratorReentrancy:
                outcome.append("refused")
        second = threading.Thread(target=second_loop, daemon=True)
        second.start()
        second.join(5)  # borné : une seconde boucle acceptée échoue, jamais ne bloque le test
    finally:
        orc.request_stop()
        release.set()
        first.join(10)
    assert outcome == ["refused"]
    assert not first.is_alive() and orc.state == O.STOPPED


def test_a_concurrent_close_between_the_state_read_and_the_cycle_ends_the_loop_normally(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    orc.start()
    real_cycle = O.ActivityOrchestrator.run_cycle
    closed = []

    def close_first(self):
        if not closed:  # fermeture légitime entre la lecture de l'état et le cycle
            closer = threading.Thread(target=lambda: closed.append(self.close()))
            closer.start()
            closer.join(10)
        return real_cycle(self)
    monkeypatch.setattr(O.ActivityOrchestrator, "run_cycle", close_first)
    assert orc.run_until_stopped() == O.STOPPED and closed == [O.STOPPED]
    assert FakeHandle.instances[0].released


def test_a_stop_during_standby_ends_the_loop_without_any_held_session(monkeypatch):
    h = Harness(monkeypatch)
    FakeHandle.acquire_outcome = O.coordination.BUSY
    orc = h.orchestrator
    waiting, release = threading.Event(), threading.Event()
    h.on_wait = lambda timeout: (waiting.set(), release.wait(10))
    loop = threading.Thread(target=orc.run_until_stopped)
    loop.start()
    assert waiting.wait(10)
    closer = threading.Thread(target=orc.close)
    closer.start()
    closer.join(10)
    release.set()
    loop.join(10)
    assert not loop.is_alive() and orc.state == O.STOPPED and orc._handle is None


def test_a_stop_between_the_last_check_and_the_launch_never_launches_the_unit(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    orc.start()
    real = O.ActivityOrchestrator._begin_unit

    def stop_first(self):
        self.request_stop()  # arrêt enregistré juste avant la frontière atomique
        return real(self)
    monkeypatch.setattr(O.ActivityOrchestrator, "_begin_unit", stop_first)
    report = orc.run_cycle()
    assert report.outcome == O.STOP_REQUESTED and report.units == 0 and orc.state == O.STOPPED
    assert h.bounds.calls == [] and h.pages.calls == []


def test_a_stop_after_the_launch_lets_the_running_unit_finish_without_blocking(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    route = R["certified"]
    orc = h.orchestrator
    orc.start()
    observed = []

    def page(after):
        observed.append(orc.unit_running)
        orc.request_stop()  # non bloquant pendant l'unité
        return report_for(route, {"not_admissible": 5}, next_cursor=cursor_for(route, 1))
    h.bounds.at("certified", 100)
    h.pages.scripts["certified"] = [page]
    orc._ring_position = 0
    orc.run_cycle()  # borne haute
    report = orc.run_cycle() if orc.state == O.RUNNING else None
    assert observed in ([True], []) and orc.state == O.STOPPED
    del report


def test_an_unexpected_exit_of_the_loop_releases_the_coordination(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator

    def interrupted(timeout):
        raise KeyboardInterrupt()
    h.on_wait = lambda timeout: interrupted(timeout)
    with pytest.raises(KeyboardInterrupt):
        orc.run_until_stopped()
    assert orc.state == O.STOPPED and FakeHandle.instances[0].released and orc._handle is None


def test_coordination_lost_stays_terminal_under_a_concurrent_close(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    orc.start()
    FakeHandle.verify_hook = lambda: False
    assert orc.run_cycle().outcome == O.CYCLE_COORDINATION_LOST
    closer = threading.Thread(target=orc.close)
    closer.start()
    closer.join(10)
    assert orc.run_until_stopped() == O.COORDINATION_LOST and orc.state == O.COORDINATION_LOST


# ==========================================================================
# R4 — vocabulaire fermé nominatif de supervision
# ==========================================================================

import ast  # noqa: E402

from core import _activity_orchestrator_observability as obs  # noqa: E402
from tests.test_migration_0002_analysis_sessions import REPO_ROOT  # noqa: E402


@pytest.mark.parametrize("details", [{"user_id": "alice"}, {"kind": "alice"}, {"kind": "bob42"},
                                     {"cause": "wave_0_spring"}, {"finding": "v0_p5_a"}, {"state": "alice"},
                                     {"campaign_code": "wave_0"}, {"overdue": "12"}, {"contract_violation": 1},
                                     {"seconds": True}])
def test_values_or_fields_matching_the_old_syntax_are_refused(details):
    supervisor = obs.Supervisor(lambda: 0.0)
    with pytest.raises(TypeError):
        supervisor.raise_alert("events", obs.TECHNICAL_FAILURES, obs.WARNING, **details)


def test_scopes_and_event_names_are_nominative():
    supervisor = obs.Supervisor(lambda: 0.0)
    for scope in ("alice", "bob42", "wave_0_spring", "diagnostic_alice"):
        with pytest.raises(ValueError):
            supervisor.raise_alert(scope, obs.TECHNICAL_FAILURES, obs.WARNING)
    with pytest.raises(ValueError):
        obs.event("alice_logged")
    assert obs.ROUTE_SCOPES == sweeps.ROUTE_NAMES and obs.DIAGNOSTIC_NAMES == diagnostics.DIAGNOSTICS
    assert supervisor.raise_alert("diagnostic_participations", obs.TECHNICAL_FAILURES, obs.WARNING, consecutive=3,
                                  execution="failed").transition == "opened"


def test_every_detail_and_text_value_emitted_by_the_orchestrator_is_listed():
    tree = ast.parse((REPO_ROOT / "core" / "_activity_orchestrator.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                node.func.attr in ("raise_alert", "recover", "event"):
            for keyword in node.keywords:
                if keyword.arg is None:
                    continue
                assert keyword.arg in obs.DETAIL_FIELDS, keyword.arg
                if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                    assert keyword.value.value in obs.TEXT_FIELDS[keyword.arg], keyword.value.value
    for constant in (O.CAUSE_NOT_EXECUTED, O.CAUSE_SELECTION_FAILED, O.CAUSE_PROGRESS_SUSPENDED):
        assert constant in obs.TEXT_FIELDS["cause"]
    assert set(O.STATES) == obs.TEXT_FIELDS["state"] and set(O.CYCLE_OUTCOMES) | {"none"} == obs.TEXT_FIELDS[
        "last_cycle"]
    for category in sweeps.ANOMALY_CATEGORIES:
        assert category in obs.NUMERIC_FIELDS


def test_a_head_contract_violation_raises_an_immediate_critical_alert(monkeypatch):
    h = Harness(monkeypatch)
    route = R["certified"]
    orc = h.orchestrator
    orc.start()
    h.pages.scripts["certified"] = [report_for(route, {"purged": 1})]  # issue impossible pour certified
    orc._head_unit({"examined": 0, "established": 0, "uncertain": 0})
    [alert] = [a for a in orc.supervisor.emitted if a.scope == "certified_head" and a.code == "technical_failures"]
    assert alert.severity == "critical" and dict(alert.details) == {"contract_violation": True,
                                                                    "kind": "invalid_report"}
    assert orc._head.failures == 1  # le seuil des pannes transitoires reste distinct
