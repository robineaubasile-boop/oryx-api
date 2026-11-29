"""V0-T08 Lot 2C PR 5 — chaînes transversales RÉELLES pilotées par
l'orchestrateur DORMANT, PostgreSQL réel (16 et 18 en CI).

Une fois les données et les conditions temporelles de test en place
(horloge PostgreSQL des services décalée, jamais fournie à une frontière),
seuls les cycles de l'orchestrateur coordonnent les traitements : aucune
primitive de purge, de résolution ni de finalisation n'est appelée à la
main pour débloquer une chaîne. L'horloge MONOTONE simulée ne sert qu'à
écouler les cadences (jamais à décider l'admissibilité métier).

1. Chaîne nominale F2 : campagne et cohorte, invitations et activation F2
   réelles, autorisation, admission J0, visite et interaction, opération
   Portfolio F2 effective (vrai runner, bloc B), preuves certified et
   pending ; puis reprise certified, résolution pending, terminaison,
   finalisation des visites, purge nominale des preuves, expiration des
   événements et attributions, purge des participations, des places, de la
   cohorte et de la campagne ; refus des anciens rejeux ; données F2
   intactes (xmin compris).
2. Chaîne dégradée : campagnes indépendantes A (anomalie de politique), B
   (preuve pending extrêmement tardive après clôture anticipée), C (événement
   historique multifinalité), D (campagne vide échue), E (preuve certified
   admissible), F (document JSON globalement ambigu, L17).
3. Panne prolongée : toutes les échéances dépassées, nouvelle instance,
   traitement progressif sans antidatage ni prolongation.
"""
import uuid
from datetime import timedelta


from core import _activity_orchestrator as O
from core import _activity_orchestrator_observability as observability
from core.authz_f2.runner import AUTHORIZED
from core.product_analytics import campaigns as pc
from core.product_analytics import cohort as ch
from core.product_analytics import common, proofs, retention
from core.product_analytics import participation as pp
from core.product_analytics import participation_lifecycle as pl
from core.product_analytics import sessions as ps
from core.product_analytics.common import ActivitySessionRefused, ProductAnalyticsError
from tests.activity_orchestrator_support import FakeClock, cleanup, forge_users, sql
from tests.activity_proof_support import (
    LAPTOP,
    NOTICE,
    REGISTRY,
    certify,
    committed,
    open_origin,
    open_wave,
    operation,
    register,
    rows,
    touch,
    utc,
)
from tests.authz_f2_support import create_command
from tests.test_activity_campaign_lifecycle_chain import _campaign, _cohort_through_f2, _count, _f2_side
from tests.test_activity_event_finalization import clock, db, engine  # noqa: F401 — fixtures
from tests.test_activity_event_finalization_chain import (  # noqa: F401 — fixtures schema, analytics, env
    analytics,
    env,
    events,
    proof_of,
    run,
    schema,
)
from tests.test_activity_event_lifecycle import _record, _rewrite_scopes
from tests.test_activity_participation_lifecycle_chain import _restore_clock, _shift_clock
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

CAMPAIGNS, COHORTS, SEATS = "product_campaigns", "product_campaign_cohorts", "product_cohort_seats"
DAYS_90 = timedelta(days=90)


def _orchestrator(engine):  # noqa: F811
    monotonic = FakeClock()
    orc = O.ActivityOrchestrator(engine, _monotonic=monotonic, _wait=lambda timeout: False)
    assert orc.start() == O.RUNNING
    return orc, monotonic


def drive(orc, monotonic, *, rounds=6):
    """Cycles jusqu'à l'inactivité, toutes les cadences écoulées entre deux
    tours (horloge monotone SIMULÉE seulement) ; aucune primitive appelée."""
    for _ in range(rounds):
        monotonic.advance(86401.0)
        for _ in range(500):
            if orc.run_cycle().outcome == O.IDLE:
                break
    return orc


def _counter(orc, route, outcome, reason=None):
    return orc._routes[route].session_counters.get(("outcome", outcome, reason), 0)


def _total(orc, route, outcome):
    """Toutes les issues `outcome` du parcours, quel que soit leur motif."""
    return sum(v for k, v in orc._routes[route].session_counters.items() if k[:2] == ("outcome", outcome))


def _proof_status(engine, operation_id):  # noqa: F811
    found = proof_of(engine, operation_id)
    return None if found is None else found["status"]


# ==========================================================================
# 1. Chaîne nominale transversale (opérations F2 réelles)
# ==========================================================================

def test_the_nominal_chain_is_coordinated_by_the_orchestrator_cycles_alone(env, analytics, monkeypatch):
    campaign_id, issued, tester, invitations, seats = _cohort_through_f2(env, analytics)  # 1-4
    visit_id, interaction_key = touch(analytics, campaign_id, tester, environment=LAPTOP)  # 5. visite, interaction
    command = create_command()
    result = run(env, analytics, issued, command, campaign_id)  # 6-7. opération F2 réelle, certification B
    assert result.outcome.status == AUTHORIZED and result.proof.state == proofs.CERTIFIED
    pending_op = operation(tester)  # 7. preuve pending (origine émise, jamais certifiée)
    register(analytics, open_origin(analytics, pending_op, campaign_id=campaign_id), pending_op)
    assert _proof_status(analytics, pending_op.operation_id) == proofs.PENDING
    f2_before = _f2_side(analytics)
    orc, monotonic = _orchestrator(analytics)
    try:
        # 8. Reprise certified orchestrée (bloc C) ; la pending n'est pas encore échue.
        drive(orc, monotonic)
        assert _proof_status(analytics, command.operation_id) == proofs.RECORDED
        assert _proof_status(analytics, pending_op.operation_id) == proofs.PENDING
        [event] = events(analytics, tester)
        close_by = utc(_campaign(analytics, campaign_id)["close_by_at"])
        # 9-11. Échéance métier de la campagne : terminaison, résolution pending, visites finalisées.
        _shift_clock(monkeypatch, close_by + timedelta(hours=2))
        drive(orc, monotonic)
        campaign = _campaign(analytics, campaign_id)
        assert campaign["status"] == "closed" and utc(campaign["closed_at"]) == close_by  # jamais repoussée
        assert _proof_status(analytics, pending_op.operation_id) == proofs.INDETERMINATE
        assert rows(analytics, "SELECT count(*) AS n FROM product_activity_sessions WHERE campaign_id = :c "
                               "AND finalized_at IS NULL", c=campaign_id)[0]["n"] == 0
        assert _counter(orc, "sessions", "finalized") >= 1 and _counter(orc, "termination", "closed") == 1
        _restore_clock(monkeypatch)
        # 12. Purge nominale des preuves (168 h depuis leur résolution).
        latest = max(utc(r["purge_after_at"]) for r in rows(analytics, f"SELECT purge_after_at FROM {REGISTRY}"))
        _shift_clock(monkeypatch, latest + timedelta(seconds=1))
        drive(orc, monotonic)
        assert rows(analytics, f"SELECT count(*) AS n FROM {REGISTRY}")[0]["n"] == 0
        assert _counter(orc, "proof_purge", "purged") == 2 and _counter(orc, "campaign_proof_purge", "purged") == 0
        _restore_clock(monkeypatch)
        # 14. Événement et attribution (90 jours depuis occurred_at).
        _shift_clock(monkeypatch, utc(event["occurred_at"]) + DAYS_90 + timedelta(seconds=1))
        drive(orc, monotonic)
        assert events(analytics, tester) == [] and _counter(orc, "events", "purged") == 1
        _restore_clock(monkeypatch)
        # 15-16. Échéance commune : participations et descendants, puis places, cohorte et campagne.
        _shift_clock(monkeypatch, close_by + DAYS_90)
        drive(orc, monotonic)
        assert [_count(analytics, t, campaign_id) for t in (CAMPAIGNS, COHORTS, SEATS)] == [0, 0, 0]
        assert _counter(orc, "participations", "purged") == 1 and _counter(orc, "campaigns", "purged") == 1
        purge = orc._routes["campaigns"].session_counters
        assert purge[("descendants", "seats")] == 5 and purge[("descendants", "cohorts")] == 1
        assert _f2_side(analytics) == f2_before  # utilisateurs, invitations, opérations, sessions F2, reçus, xmin
        assert orc.supervisor.active() == () or all(code != observability.INTEGRITY_ANOMALY
                                                    for _, code, _ in orc.supervisor.active())
    finally:
        orc.close()
        _restore_clock(monkeypatch)
    # 17. Non-recréation historique : anciens rejeux refusés, sans écriture.
    now = common.utcnow()
    replays = (
        lambda s: ch.admit_at_first_eligible_login(s, campaign_id=campaign_id, user_id=tester),
        lambda s: ch.bind_seat_to_activated_invitation(s, campaign_id=campaign_id, seat_id=seats[0]),
        lambda s: pc.activate_campaign(s, campaign_id=campaign_id),
        lambda s: pp.enroll_participant(s, campaign_id=campaign_id, user_id=tester, window_start_at=now,
                                        window_end_at=now + timedelta(days=1), authorization_recorded_at=now,
                                        notice_version=NOTICE),
        lambda s: proofs.open_origin(s, campaign_id=campaign_id, environment_key=LAPTOP, operation=operation(tester)))
    for replay in replays:
        try:
            committed(analytics, replay)
            raise AssertionError("rejeu accepté")
        except ProductAnalyticsError:
            pass
    try:
        committed(analytics, lambda s: ps.touch_activity_session(s, campaign_id=campaign_id, user_id=tester,
                                                                 environment_key=LAPTOP,
                                                                 interaction_key=interaction_key))
        raise AssertionError("visite recréée")
    except ActivitySessionRefused as refused:
        assert refused.reason == "not_participant"
    assert _campaign(analytics, campaign_id) is None and _f2_side(analytics) == f2_before
    del visit_id, invitations


# ==========================================================================
# 2. Chaîne dégradée (campagnes indépendantes A à F)
# ==========================================================================

def _users(db, count):  # noqa: F811
    users = [f"v0-p5-chain-{index}" for index in range(count)]
    forge_users(db, users)
    return users


def _illegible_event(db, user, now):  # noqa: F811
    """F : document de finalités structurellement illisible (écrivain hors
    service), accepté par les contraintes SQL."""
    event_id = uuid.uuid4()
    sql(db, "INSERT INTO product_activity_events (id, user_id, visit_id, idempotency_key, event_type, surface, "
            "source, outcome, delivery_status, occurred_at, recorded_at, updated_at, retention_scopes, "
            "next_scope_expires_at, purge_after_at, schema_version) VALUES (:i, :u, gen_random_uuid(), "
            "gen_random_uuid(), 'coach_used', 'coach', 'client_signal', 'succeeded', 'not_applicable', :t, :t, :t, "
            "CAST(:d AS jsonb), :x, :x, 'product-activity-event-v1')", i=event_id, u=user, t=now,
        x=now + DAYS_90, d='{"version": "retention-scopes-v1", "scopes": ["opaque"]}')
    return event_id


def test_the_degraded_chain_reports_anomalies_and_lets_independent_campaigns_progress(db, clock):  # noqa: F811
    u_a, u_b, u_c, u_e, u_f = _users(db, 5)
    t0 = clock.now
    a = open_wave(db, u_a)  # A
    b = open_wave(db, u_b)  # B
    pending_b = operation(u_b)
    register(db, open_origin(db, pending_b, campaign_id=b), pending_b)
    c1, c2 = open_wave(db, u_c), open_wave(db, u_c)  # C : deux finalités
    event_c = _record(db, u_c, event_type="coach_used", surface="coach", source="client_signal")
    occurred = utc(rows(db, "SELECT occurred_at FROM product_activity_events WHERE id = :i", i=event_c.id)[0][
        "occurred_at"])
    _rewrite_scopes(db, event_c.id, {c1: occurred + timedelta(days=10)})  # finalité C1 raccourcie (L1, hors service)
    d = committed(db, lambda s: pc.create_campaign(s, code=f"wave-{uuid.uuid4().hex[:10]}", name="Vague 0",
                                                   purpose="Mesurer.", close_by_at=t0 + timedelta(days=30),
                                                   retention_days=90, retention_policy_version="v0-retention-v1",
                                                   measurement_policy_version="v0-measurement-v1").id)  # D
    e = open_wave(db, u_e)  # E : certified admissible
    certified_e = operation(u_e)
    origin = open_origin(db, certified_e, campaign_id=e)
    registered = register(db, origin, certified_e)
    assert certify(db, origin, certified_e, registered.proof_id).state == proofs.CERTIFIED
    f = open_wave(db, u_f)
    event_f = _illegible_event(db, u_f, t0)  # F : document indéterminable (L17)
    sql(db, "UPDATE product_campaigns SET retention_policy_version = 'v0-retention-unknown' WHERE id = :a", a=a)
    orc, monotonic = _orchestrator(db)
    try:
        drive(orc, monotonic)
        assert _proof_status(db, certified_e.operation_id) == proofs.RECORDED  # E : bloc C, reprise certified
        assert orc.supervisor.is_active("integrity", observability.INTEGRITY_ANOMALY)  # F signalé, jamais réparé
        assert _counter(orc, "termination", "conflict", "policy_incoherent") >= 1  # A refusée et signalée
        assert orc.supervisor.is_active("termination", observability.INTEGRITY_ANOMALY)
        clock.advance(days=3)
        committed(db, lambda s: pc.close_campaign(s, campaign_id=b))  # B : clôture anticipée
        committed(db, lambda s: pc.cancel_campaign(s, campaign_id=d))  # D : campagne vide annulée
        clock.set(occurred + timedelta(days=10))  # C1 échue (égalité), C2 conservée
        drive(orc, monotonic)
        assert _counter(orc, "events", "pruned") == 1  # retrait EXCLUSIF de la finalité échue
        scopes = retention.parse_retention_scopes(rows(db, "SELECT retention_scopes FROM product_activity_events "
                                                           "WHERE id = :i", i=event_c.id)[0]["retention_scopes"])
        assert c1 not in {s.campaign_id for s in scopes} and c2 in {s.campaign_id for s in scopes}
        deadline_b = pl.participation_retention_deadline(committed(db, lambda s: s.get(pc.ProductCampaign, b)))
        clock.set(deadline_b + timedelta(minutes=1))
        drive(orc, monotonic)
        # B : preuve pending tardive traitée par le parcours EXCEPTIONNEL (résolution + suppression atomiques).
        assert _proof_status(db, pending_b.operation_id) is None
        # Résolution par le parcours pending (son échéance de finalisation précède l'échéance parente) ou par
        # la purge exceptionnelle ; suppression TOUJOURS par la purge exceptionnelle (168 h non écoulées).
        breakdown = {k: v for k, v in orc._routes["campaign_proof_purge"].session_counters.items()
                     if k[0] == "resolution"}
        exceptional = _counter(orc, "campaign_proof_purge", "resolved_and_purged")
        assert sum(breakdown.values()) == exceptional
        assert _total(orc, "pending", "resolved") + exceptional >= 1
        assert _counter(orc, "campaign_proof_purge", "purged") + exceptional >= 1
        assert rows(db, "SELECT count(*) AS n FROM product_campaign_participants WHERE campaign_id = :b",
                    b=b)[0]["n"] == 0
        # L17 : le document indéterminable bloque toute purge définitive ; jamais de suppression forcée.
        assert _campaign(db, b) is not None and _campaign(db, d) is not None
        assert _counter(orc, "campaigns", "conflict", "retention_incoherent") >= 2
        assert _campaign(db, a) is not None  # A : jamais purgée sur une échéance non établie
        # Les campagnes indépendantes progressent : E terminée, son événement expiré à 90 jours.
        assert _campaign(db, e)["status"] == "closed" and _campaign(db, c1)["status"] == "closed"
        # Procédure L6 (hors orchestrateur, explicite) : l'anomalie F est retirée ; aucune réparation automatique.
        sql(db, "DELETE FROM product_activity_events WHERE id = :i", i=event_f)
        drive(orc, monotonic)
        assert _campaign(db, b) is None and _campaign(db, d) is None
        assert _campaign(db, a) is not None
        assert orc.supervisor.is_active("participations", observability.INTEGRITY_ANOMALY) or \
            orc.supervisor.is_active("campaigns", observability.INTEGRITY_ANOMALY)
    finally:
        orc.close()
        cleanup(db)
        sql(db, "DELETE FROM users WHERE id LIKE 'v0-p5-chain-%'")
    del f


# ==========================================================================
# 3. Chaîne après panne prolongée
# ==========================================================================

def test_after_a_prolonged_outage_a_new_instance_processes_progressively_without_antedating(db, clock):  # noqa: F811
    [user] = _users(db, 1)
    campaign_id = open_wave(db, user, close_days=20)
    touch(db, campaign_id, user)
    certified_op, pending_op = operation(user), operation(user)
    origin = open_origin(db, certified_op, campaign_id=campaign_id)
    registered = register(db, origin, certified_op)
    certify(db, origin, certified_op, registered.proof_id)
    register(db, open_origin(db, pending_op, campaign_id=campaign_id), pending_op)
    event = _record(db, user, event_type="coach_used", surface="coach", source="client_signal")
    first, monotonic = _orchestrator(db)
    first.close()  # instance arrêtée avant toute échéance ; aucune persistance de son état
    close_by = utc(_campaign(db, campaign_id)["close_by_at"])
    outage_end = close_by + DAYS_90 + timedelta(days=30)  # TOUTES les échéances dépassées
    clock.set(outage_end)
    orc, monotonic = _orchestrator(db)
    try:
        assert all(s.cursor is None and s.session_counters == {} for s in orc._routes.values())
        drive(orc, monotonic)
        assert _campaign(db, campaign_id) is None  # traitement progressif jusqu'au terme
        assert rows(db, f"SELECT count(*) AS n FROM {REGISTRY} WHERE campaign_id = :c", c=campaign_id)[0]["n"] == 0
        assert rows(db, "SELECT count(*) AS n FROM product_activity_events WHERE id = :i", i=event.id)[0]["n"] == 0
        # Aucun antidatage : la certified tardive n'a produit AUCUN événement (échéance de finalisation dépassée).
        assert _counter(orc, "certified", "finalized") == 0
        assert _counter(orc, "certified", "resolved", "finalization_expired") + _counter(
            orc, "campaign_proof_purge", "resolved_and_purged") >= 1
        # Terminaison à close_by_at (fin effective jamais repoussée) : établie par les compteurs de terminaison.
        assert _counter(orc, "termination", "closed") == 1
        # Aucune visite finalisée hors conservation (PR 3 refuse) : supprimée avec sa participation.
        assert _counter(orc, "sessions", "finalized") == 0
        assert _counter(orc, "participations", "purged") == 1 and _counter(orc, "campaigns", "purged") == 1
    finally:
        orc.close()
        cleanup(db)
        sql(db, "DELETE FROM users WHERE id LIKE 'v0-p5-chain-%'")


def test_a_terminated_campaign_keeps_its_effective_end_even_when_terminated_very_late(db, clock):  # noqa: F811
    [user] = _users(db, 1)
    campaign_id = open_wave(db, user, close_days=13)
    close_by = utc(_campaign(db, campaign_id)["close_by_at"])
    clock.set(close_by + timedelta(days=40))  # terminaison tardive après une longue indisponibilité
    orc, monotonic = _orchestrator(db)
    try:
        monotonic.advance(1.0)
        for _ in range(30):
            if orc.run_cycle().outcome == O.IDLE:
                break
        campaign = _campaign(db, campaign_id)
        assert campaign["status"] == "closed" and utc(campaign["closed_at"]) == close_by
        deadline = pl.participation_retention_deadline(committed(db, lambda s: s.get(pc.ProductCampaign,
                                                                                   campaign_id)))
        assert deadline == close_by + DAYS_90  # aucune prolongation par le retard de traitement
    finally:
        orc.close()
        cleanup(db)
        sql(db, "DELETE FROM users WHERE id LIKE 'v0-p5-chain-%'")
