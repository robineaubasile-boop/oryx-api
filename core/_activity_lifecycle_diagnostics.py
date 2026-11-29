"""Neuf diagnostics temporels agrégés du cycle de vie analytique (V0-T08
Lot 2C, PR 5) — DORMANTS.

AUCUN appelant de production (seul core/_activity_orchestrator.py, lui-même
sans appelant) ; aucune écriture, aucun verrou de ligne, aucune primitive
destructive appelée, aucun identifiant métier rendu. Chaque diagnostic est
UNE unité autonome de lecture seule (core._activity_lifecycle_sweeps.read_only :
READ COMMITTED, READ ONLY effectif, PQTRANS_INTRANS, lock_timeout 2 s,
statement_timeout 5 s), composée de lectures agrégées (sondes) exécutées
dans l'ordre ; l'horloge est celle de PostgreSQL (proofs.server_clock, lue
dans la transaction), jamais l'horloge monotone ni une date fournie.

Structure du rapport (correction B2) — trois dimensions INDÉPENDANTES :

- execution : succeeded (toutes les sondes établies), incomplete (au moins
  une sonde établie puis un échec), failed (aucune) ;
- coverage : nominal (périmètre nominal entièrement lu), partial, unknown ;
- observations : ((nom fermé, valeur), ...) ; valeur None = AUCUNE
  information (sonde non établie), jamais une absence observée ; 0 = absence
  OBSERVÉE dans le périmètre nominal, jamais une certification générale de
  conformité. Un même diagnostic rapporte simultanément retard et anomalie.

Échéances : celles des contrats historiques, en SQL absolu (secondes) :
finalisation min(window_end_at + FINALIZATION_GRACE, close_by_at)
(proof_lifecycle._finalization_deadline, extrait sans changement de la
sélection pending) ; conservation commune de campagne
participation_lifecycle._potential_deadline (indicative, jamais pour une
campagne planned ni une campagne hors contrat, signalées séparément par
participation_lifecycle._campaign_anomaly) ; purge_after_at des preuves
terminales (resolved_at + 168 h) ; next_scope_expires_at des événements.
Aucune durée de substitution, aucune nouvelle politique.

Nature du retard : business (certified, pending, termination, sessions) ou
retention (proof_purge, campaign_proof_purge, events, participations,
campaigns) ; jamais confondues.
"""
from dataclasses import dataclass
from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy import and_, func, literal, not_, or_, select

from core._activity_lifecycle_sweeps import ESTABLISHED, FAILED, INCOMPLETE, read_only
from core.models import (
    ProductActivityEvent,
    ProductActivityProof,
    ProductActivitySession,
    ProductCampaign,
    ProductCampaignParticipant,
)
from core.product_analytics import common, proof_lifecycle, proofs
from core.product_analytics import participation_lifecycle as sl

CERTIFIED = "certified"
PENDING = "pending"
TERMINATION = "termination"
SESSIONS = "sessions"
PROOF_PURGE = "proof_purge"
CAMPAIGN_PROOF_PURGE = "campaign_proof_purge"
EVENTS = "events"
PARTICIPATIONS = "participations"
CAMPAIGNS = "campaigns"
DIAGNOSTICS = (CERTIFIED, PENDING, TERMINATION, SESSIONS, PROOF_PURGE, CAMPAIGN_PROOF_PURGE, EVENTS, PARTICIPATIONS,
               CAMPAIGNS)

BUSINESS, RETENTION = "business", "retention"
KINDS = {CERTIFIED: BUSINESS, PENDING: BUSINESS, TERMINATION: BUSINESS, SESSIONS: BUSINESS, PROOF_PURGE: RETENTION,
         CAMPAIGN_PROOF_PURGE: RETENTION, EVENTS: RETENTION, PARTICIPATIONS: RETENTION, CAMPAIGNS: RETENTION}

SUCCEEDED = "succeeded"
EXECUTIONS = (SUCCEEDED, INCOMPLETE, FAILED)
NOMINAL, PARTIAL, UNKNOWN = "nominal", "partial", "unknown"
COVERAGES = (NOMINAL, PARTIAL, UNKNOWN)

# Observations (noms fermés).
OVERDUE = "overdue"  # objets dont l'échéance est atteinte (égalité comprise)
MAX_OVERDUE_SECONDS = "max_overdue_seconds"
UNESTABLISHED = "unestablished"  # échéance non calculable (planned, campagne hors contrat, rattachement absent)
ANOMALIES = "anomalies"  # incohérence observable (politique, chronologie, conservation)
MIN_MARGIN_SECONDS = "min_margin_seconds"  # certified : marge contractuelle minimale avant échéance
NEAR_DEADLINE = "near_deadline"  # certified : marge restante <= 5 minutes, échéance non atteinte
TERMINAL_CAMPAIGN = "terminal_campaign"  # certified : campagne déjà terminale (autorisation perdue)
PLANNED_BEYOND_RETENTION = "planned_beyond_retention"  # planned échue depuis plus que sa durée de conservation
RETENTION_EXPIRED = "retention_expired"  # visites : inactivité échue ET conservation échue (relève de la PR 3 B)
INDIVIDUAL_NOT_DUE = "individual_not_due"  # preuves : échéance parente atteinte, individuelle non atteinte
PURGE_OVERDUE = "purge_overdue"  # événements : suppression totale (purge_after_at) atteinte
ACTIVE_BEYOND_RETENTION = "active_beyond_retention"  # campagnes active au-delà de l'échéance maximale
NOT_TERMINATED = "not_terminated"  # campagnes planned / active (aucune échéance commune établie ou finale)
OBSERVATIONS = (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, ANOMALIES, MIN_MARGIN_SECONDS, NEAR_DEADLINE,
                TERMINAL_CAMPAIGN, PLANNED_BEYOND_RETENTION, RETENTION_EXPIRED, INDIVIDUAL_NOT_DUE, PURGE_OVERDUE,
                ACTIVE_BEYOND_RETENTION, NOT_TERMINATED)

NEAR_DEADLINE_MARGIN = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class DiagnosticReport:
    """Rapport agrégé (voir l'en-tête). observations : une entrée par nom
    attendu du diagnostic, valeur None si non établie. Aucun identifiant."""
    diagnostic: str
    kind: str
    execution: str
    coverage: str
    observations: tuple

    def value(self, name: str):
        return dict(self.observations).get(name)

    def established(self, name: str) -> bool:
        return self.execution == SUCCEEDED and self.coverage == NOMINAL and self.value(name) is not None


# --------------------------------------------------------------------------
# Sondes agrégées
# --------------------------------------------------------------------------

def _seconds(interval):
    return func.extract("epoch", interval)


def _count(*criteria):
    return func.count().filter(and_(*criteria)) if criteria else func.count()


def _deadline_reached(deadline, now):
    return deadline <= now  # égalité exacte : échéance atteinte


def _commons(now):
    return sa.literal(now, sa.DateTime(timezone=True))


def _certified_probes(now):
    p, participation, campaign = ProductActivityProof, ProductCampaignParticipant, ProductCampaign
    deadline = proof_lifecycle._finalization_deadline()
    near = now + proof_lifecycle.absolute_interval(NEAR_DEADLINE_MARGIN)
    statement = (select(
        _count(_deadline_reached(deadline, now)),
        func.max(_seconds(now - deadline)).filter(_deadline_reached(deadline, now)),
        func.min(_seconds(deadline - now)).filter(deadline > now),
        _count(deadline > now, deadline <= near),
        _count(deadline.is_(None)),
        _count(sl._campaign_anomaly()),
        _count(campaign.status.in_(common.TERMINAL_CAMPAIGN_STATUSES)))
        .select_from(p)
        .outerjoin(participation, and_(participation.campaign_id == p.campaign_id, participation.user_id == p.user_id))
        .outerjoin(campaign, campaign.id == p.campaign_id)
        .where(p.status == proofs.CERTIFIED))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, MIN_MARGIN_SECONDS, NEAR_DEADLINE, UNESTABLISHED, ANOMALIES,
                         TERMINAL_CAMPAIGN)),)


def _pending_probes(now):
    p, participation, campaign = ProductActivityProof, ProductCampaignParticipant, ProductCampaign
    deadline = proof_lifecycle._finalization_deadline()
    statement = (select(
        _count(_deadline_reached(deadline, now)),
        func.max(_seconds(now - deadline)).filter(_deadline_reached(deadline, now)),
        _count(deadline.is_(None)),
        _count(or_(sl._campaign_anomaly(), p.created_at > now)))
        .select_from(p)
        .outerjoin(participation, and_(participation.campaign_id == p.campaign_id, participation.user_id == p.user_id))
        .outerjoin(campaign, campaign.id == p.campaign_id)
        .where(p.status == proofs.PENDING))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, ANOMALIES)),)


def _retention_end(campaign):
    return campaign.close_by_at + sl._absolute_seconds(campaign.retention_days * literal(sl.SECONDS_PER_DAY, sa.Float()))


def _termination_probes(now):
    c = ProductCampaign
    open_ = c.status.in_((common.PLANNED, common.ACTIVE))
    due = select(
        _count(_deadline_reached(c.close_by_at, now)),
        func.max(_seconds(now - c.close_by_at)).filter(_deadline_reached(c.close_by_at, now)),
        _count(c.status == common.PLANNED, _deadline_reached(_retention_end(c), now))).where(open_)
    anomalies = select(_count(sl._campaign_anomaly()))
    return ((due, (OVERDUE, MAX_OVERDUE_SECONDS, PLANNED_BEYOND_RETENTION)), (anomalies, (ANOMALIES,)))


def _coherent_parent(campaign):
    return and_(campaign.status != common.PLANNED, not_(sl._campaign_anomaly()))


def _sessions_probes(now):
    v, c = ProductActivitySession, ProductCampaign
    idle = _deadline_reached(v.idle_expires_at, now)
    retained = and_(_coherent_parent(c), sl._potential_deadline() > now)
    expired = and_(_coherent_parent(c), _deadline_reached(sl._potential_deadline(), now))
    statement = (select(
        _count(idle, retained),
        func.max(_seconds(now - v.idle_expires_at)).filter(and_(idle, retained)),
        _count(idle, expired),
        _count(idle, or_(c.status == common.PLANNED, sl._campaign_anomaly(), c.id.is_(None))))
        .select_from(v).outerjoin(c, c.id == v.campaign_id).where(v.finalized_at.is_(None)))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, RETENTION_EXPIRED, UNESTABLISHED)),)


def _proof_purge_probes(now):
    p = ProductActivityProof
    coherent = and_(p.resolved_at.is_not(None), p.purge_after_at.is_not(None),
                    p.purge_after_at == p.resolved_at + proof_lifecycle.absolute_interval(proofs.REGISTRY_RETENTION))
    reached = and_(coherent, _deadline_reached(p.purge_after_at, now))
    statement = select(
        _count(reached),
        func.max(_seconds(now - p.purge_after_at)).filter(reached),
        _count(not_(coherent))).where(p.status.in_(proofs.RESOLVED_STATUSES))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, ANOMALIES)),)


def _campaign_proof_probes(now):
    p, c = ProductActivityProof, ProductCampaign
    deadline = sl._potential_deadline()
    reached = and_(_coherent_parent(c), _deadline_reached(deadline, now))
    statement = (select(
        _count(reached),
        func.max(_seconds(now - deadline)).filter(reached),
        _count(reached, or_(p.purge_after_at.is_(None), p.purge_after_at > now)),
        _count(c.status == common.PLANNED),
        _count(sl._campaign_anomaly()))
        .select_from(p).join(c, c.id == p.campaign_id))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, INDIVIDUAL_NOT_DUE, UNESTABLISHED, ANOMALIES)),)


def _events_probes(now):
    e = ProductActivityEvent
    statement = select(
        _count(_deadline_reached(e.next_scope_expires_at, now)),
        func.max(_seconds(now - e.next_scope_expires_at)).filter(_deadline_reached(e.next_scope_expires_at, now)),
        _count(_deadline_reached(e.purge_after_at, now)))
    # Aucune anomalie de document observable par agrégat (L6, L15) : ANOMALIES
    # reste None (aucune information), jamais 0.
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, PURGE_OVERDUE)),)


def _participations_probes(now):
    s, c = ProductCampaignParticipant, ProductCampaign
    deadline = sl._potential_deadline()
    reached = and_(_coherent_parent(c), _deadline_reached(deadline, now))
    statement = (select(
        _count(reached),
        func.max(_seconds(now - deadline)).filter(reached),
        _count(c.status == common.PLANNED),
        _count(sl._campaign_anomaly()))
        .select_from(s).join(c, c.id == s.campaign_id))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, ANOMALIES)),)


def _campaigns_probes(now):
    c = ProductCampaign
    deadline = sl._potential_deadline()
    coherent = not_(sl._campaign_anomaly())
    terminal = c.status.in_(common.TERMINAL_CAMPAIGN_STATUSES)
    reached = and_(coherent, or_(terminal, c.status == common.ACTIVE), _deadline_reached(deadline, now))
    statement = select(
        _count(reached),
        func.max(_seconds(now - deadline)).filter(reached),
        _count(coherent, c.status == common.ACTIVE, _deadline_reached(deadline, now)),
        _count(c.status.in_((common.PLANNED, common.ACTIVE))),
        _count(not_(coherent)))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, ACTIVE_BEYOND_RETENTION, NOT_TERMINATED, ANOMALIES)),)


_PROBES = {CERTIFIED: _certified_probes, PENDING: _pending_probes, TERMINATION: _termination_probes,
           SESSIONS: _sessions_probes, PROOF_PURGE: _proof_purge_probes, CAMPAIGN_PROOF_PURGE: _campaign_proof_probes,
           EVENTS: _events_probes, PARTICIPATIONS: _participations_probes, CAMPAIGNS: _campaigns_probes}
EXPECTED = {CERTIFIED: (OVERDUE, MAX_OVERDUE_SECONDS, MIN_MARGIN_SECONDS, NEAR_DEADLINE, UNESTABLISHED, ANOMALIES,
                        TERMINAL_CAMPAIGN),
            PENDING: (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, ANOMALIES),
            TERMINATION: (OVERDUE, MAX_OVERDUE_SECONDS, PLANNED_BEYOND_RETENTION, ANOMALIES),
            SESSIONS: (OVERDUE, MAX_OVERDUE_SECONDS, RETENTION_EXPIRED, UNESTABLISHED),
            PROOF_PURGE: (OVERDUE, MAX_OVERDUE_SECONDS, ANOMALIES),
            CAMPAIGN_PROOF_PURGE: (OVERDUE, MAX_OVERDUE_SECONDS, INDIVIDUAL_NOT_DUE, UNESTABLISHED, ANOMALIES),
            EVENTS: (OVERDUE, MAX_OVERDUE_SECONDS, PURGE_OVERDUE, ANOMALIES),
            PARTICIPATIONS: (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, ANOMALIES),
            CAMPAIGNS: (OVERDUE, MAX_OVERDUE_SECONDS, ACTIVE_BEYOND_RETENTION, NOT_TERMINATED, ANOMALIES)}


def _value(raw):
    if raw is None:
        return None  # agrégat vide (max / min sans ligne) : aucune valeur, pas une absence d'objet
    if isinstance(raw, bool):
        raise TypeError("valeur booléenne inattendue")
    return int(raw) if isinstance(raw, int) else float(raw)


def run_diagnostic(engine, diagnostic: str) -> DiagnosticReport:
    """UNE unité de lecture seule ; jamais d'exception (sauf nom ou moteur
    invalides, avant toute connexion)."""
    if diagnostic not in _PROBES:
        raise ValueError("diagnostic hors registre")
    expected = EXPECTED[diagnostic]

    def work(db, sink):
        now = proofs.server_clock(db)  # horloge PostgreSQL
        for statement, names in _PROBES[diagnostic](now):
            row = db.execute(statement).one()
            sink.extend(zip(names, (_value(value) for value in row)))
        return tuple(sink)
    status, found = read_only(engine, work)
    observed = dict(found or ())
    observations = tuple((name, observed.get(name)) for name in expected)
    if status == ESTABLISHED:
        execution, coverage = SUCCEEDED, NOMINAL
    elif status == INCOMPLETE:
        execution, coverage = INCOMPLETE, PARTIAL
    else:
        execution, coverage = FAILED, UNKNOWN
    return DiagnosticReport(diagnostic, KINDS[diagnostic], execution, coverage, observations)
