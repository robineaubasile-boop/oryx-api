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

Correctif post-audit R1 (B1) — validité des conclusions temporelles, distincte
de la réussite technique de lecture :

- unestablished : échéance LÉGITIMEMENT non applicable (campagne planned
  cohérente pour une échéance commune de conservation) ; jamais une anomalie ;
- indeterminate : échéance du périmètre temporel du diagnostic REELLEMENT non
  établie — politique, statut ou dates de campagne hors contrat
  (participation_lifecycle._campaign_anomaly), rattachement absent,
  conservation individuelle incohérente, ou instant historique stocké
  postérieur à l'horloge PostgreSQL (chronologie observable future, L15) ;
  ces lignes sont EXCLUES de tous les agrégats temporels (retard, retard
  maximal, marge, proximité, planned au-delà de la conservation) : aucune
  échéance n'est inventée, aucune durée hors registre n'est utilisée ;
- absence_established(nom) : lecture réussie, couverture nominale, valeur 0
  observée ET indeterminate = 0 observé. Seule une absence ainsi établie
  autorise une récupération d'alerte ; une observation positive des données
  cohérentes reste toujours rapportée. Ce n'est jamais une attestation
  générale de conformité (aucun contrôle global d'intégrité ajouté).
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
UNESTABLISHED = "unestablished"  # échéance légitimement non applicable (campagne planned cohérente)
INDETERMINATE = "indeterminate"  # échéance réellement non établie (hors contrat, rattachement absent, instant futur)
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
OBSERVATIONS = (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, INDETERMINATE, ANOMALIES, MIN_MARGIN_SECONDS, NEAR_DEADLINE,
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
        """Lecture TECHNIQUEMENT établie de l'observation (aucune conclusion
        temporelle)."""
        return self.execution == SUCCEEDED and self.coverage == NOMINAL and self.value(name) is not None

    def conclusive(self) -> bool:
        """Conclusions temporelles valides : aucune échéance indéterminable
        observée dans le périmètre du diagnostic (correctif R1, B1)."""
        return self.established(INDETERMINATE) and self.value(INDETERMINATE) == 0

    def absence_established(self, name: str) -> bool:
        """Absence OBSERVÉE et conclusive : seule base d'une récupération."""
        return self.established(name) and self.value(name) == 0 and self.conclusive()


# --------------------------------------------------------------------------
# Sondes agrégées
# --------------------------------------------------------------------------

def _seconds(interval):
    return func.extract("epoch", interval)


def _count(*criteria):
    return func.count().filter(and_(*criteria)) if criteria else func.count()


def _deadline_reached(deadline, now):
    return deadline <= now  # égalité exacte : échéance atteinte


def _unreliable(*conditions):
    """Échéance non établie si l'une des conditions est vraie ; une condition
    SQL NULL (rattachement absent) compte comme non établie."""
    return func.coalesce(or_(*conditions), sa.true()).is_(sa.true())


def _future(now, *instants):
    """Instant historique stocké postérieur à l'horloge PostgreSQL."""
    return or_(*(and_(instant.is_not(None), instant > now) for instant in instants))


def _campaign_unreliable(campaign, now):
    """Campagne absente, hors contrat (politique, statut, dates :
    participation_lifecycle._campaign_anomaly) ou à chronologie future."""
    return (campaign.id.is_(None), sl._campaign_anomaly(),
            _future(now, campaign.created_at, campaign.activated_at, campaign.closed_at))


def _participation_unreliable(participation, now):
    return (participation.campaign_id.is_(None),
            _future(now, participation.authorization_recorded_at, participation.enrolled_at))


def _finalization_probe(now, status, names, extra):
    """certified / pending : échéance de finalisation du bloc C (participation
    et campagne jointes) ; agrégats temporels limités aux lignes fiables."""
    p, participation, campaign = ProductActivityProof, ProductCampaignParticipant, ProductCampaign
    deadline = proof_lifecycle._finalization_deadline()
    proof_future = (p.created_at,) + ((p.certified_at,) if status == proofs.CERTIFIED else ())
    unreliable = _unreliable(*_campaign_unreliable(campaign, now), *_participation_unreliable(participation, now),
                             deadline.is_(None), _future(now, *proof_future))
    reliable = not_(unreliable)
    reached = and_(reliable, _deadline_reached(deadline, now))
    columns = [_count(reached), func.max(_seconds(now - deadline)).filter(reached)]
    columns += extra(deadline, reliable)
    columns += [_count(unreliable), _count(sl._campaign_anomaly()) if status == proofs.CERTIFIED else
                _count(or_(sl._campaign_anomaly(), _future(now, *proof_future)))]
    statement = (select(*columns)
                 .select_from(p)
                 .outerjoin(participation, and_(participation.campaign_id == p.campaign_id,
                                                participation.user_id == p.user_id))
                 .outerjoin(campaign, campaign.id == p.campaign_id)
                 .where(p.status == status))
    return ((statement, names),)


def _certified_probes(now):
    campaign = ProductCampaign
    near = now + proof_lifecycle.absolute_interval(NEAR_DEADLINE_MARGIN)

    def extra(deadline, reliable):
        return [func.min(_seconds(deadline - now)).filter(and_(reliable, deadline > now)),
                _count(reliable, deadline > now, deadline <= near),
                _count(sa.false()),  # aucune échéance légitimement non applicable pour une preuve certified
                _count(campaign.status.in_(common.TERMINAL_CAMPAIGN_STATUSES))]
    (statement, _), = _finalization_probe(now, proofs.CERTIFIED, (), extra)
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, MIN_MARGIN_SECONDS, NEAR_DEADLINE, UNESTABLISHED,
                         TERMINAL_CAMPAIGN, INDETERMINATE, ANOMALIES)),)


def _pending_probes(now):
    def extra(deadline, reliable):
        return [_count(sa.false())]
    (statement, _), = _finalization_probe(now, proofs.PENDING, (), extra)
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, INDETERMINATE, ANOMALIES)),)


def _retention_end(campaign):
    return campaign.close_by_at + sl._absolute_seconds(campaign.retention_days * literal(sl.SECONDS_PER_DAY, sa.Float()))


def _termination_probes(now):
    c = ProductCampaign
    open_ = c.status.in_((common.PLANNED, common.ACTIVE))
    unreliable = _unreliable(*_campaign_unreliable(c, now))
    reliable = not_(unreliable)
    reached = and_(reliable, _deadline_reached(c.close_by_at, now))
    due = select(
        _count(reached),
        func.max(_seconds(now - c.close_by_at)).filter(reached),
        # Durée de conservation du REGISTRE seulement (campagne fiable) ; jamais une politique inconnue.
        _count(reliable, c.status == common.PLANNED, _deadline_reached(_retention_end(c), now)),
        _count(unreliable)).where(open_)
    anomalies = select(_count(sl._campaign_anomaly()))
    return ((due, (OVERDUE, MAX_OVERDUE_SECONDS, PLANNED_BEYOND_RETENTION, INDETERMINATE)),
            (anomalies, (ANOMALIES,)))


def _sessions_probes(now):
    v, s, c = ProductActivitySession, ProductCampaignParticipant, ProductCampaign
    idle = _deadline_reached(v.idle_expires_at, now)
    # Une visite d'une campagne jamais activée (planned) est hors contrat (PR 3) : indéterminable.
    # Instants historiques vérifiés : ceux de participation_lifecycle._stored_instants (campagne,
    # participation parente, visite ouverte) ; jamais les bornes contractuelles (fenêtre, close_by_at).
    unreliable = _unreliable(*_campaign_unreliable(c, now), *_participation_unreliable(s, now),
                             c.status == common.PLANNED, _future(now, v.opened_at, v.last_activity_at))
    reliable = not_(unreliable)
    retained = and_(reliable, sl._potential_deadline() > now)
    expired = and_(reliable, _deadline_reached(sl._potential_deadline(), now))
    statement = (select(
        _count(idle, retained),
        func.max(_seconds(now - v.idle_expires_at)).filter(and_(idle, retained)),
        _count(idle, expired),
        # Correctif R2 (B1-R2) : indéterminable QUELLE QUE SOIT l'échéance nominale d'inactivité, qui
        # dérive elle-même d'un instant non fiable (idle_expires_at = last_activity_at + 30 min).
        _count(unreliable))
        .select_from(v)
        .outerjoin(s, and_(s.campaign_id == v.campaign_id, s.user_id == v.user_id))
        .outerjoin(c, c.id == v.campaign_id).where(v.finalized_at.is_(None)))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, RETENTION_EXPIRED, INDETERMINATE)),)


def _proof_purge_probes(now):
    p = ProductActivityProof
    coherent = and_(p.resolved_at.is_not(None), p.purge_after_at.is_not(None),
                    p.purge_after_at == p.resolved_at + proof_lifecycle.absolute_interval(proofs.REGISTRY_RETENTION))
    unreliable = _unreliable(not_(coherent), _future(now, p.created_at, p.resolved_at))
    reached = and_(not_(unreliable), _deadline_reached(p.purge_after_at, now))
    statement = select(
        _count(reached),
        func.max(_seconds(now - p.purge_after_at)).filter(reached),
        _count(unreliable),
        _count(not_(coherent))).where(p.status.in_(proofs.RESOLVED_STATUSES))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, INDETERMINATE, ANOMALIES)),)


def _campaign_proof_probes(now):
    p, c = ProductActivityProof, ProductCampaign
    deadline = sl._potential_deadline()
    # Correctif de clôture B1 : instants historiques de la preuve vérifiés par la primitive PR 4
    # (created_at, certified_at, resolved_at) ; jamais purge_after_at (échéance contractuelle).
    unreliable = _unreliable(*_campaign_unreliable(c, now), _future(now, p.created_at, p.certified_at, p.resolved_at))
    applicable = and_(c.status != common.PLANNED, not_(unreliable))
    reached = and_(applicable, _deadline_reached(deadline, now))
    statement = (select(
        _count(reached),
        func.max(_seconds(now - deadline)).filter(reached),
        _count(reached, or_(p.purge_after_at.is_(None), p.purge_after_at > now)),
        _count(c.status == common.PLANNED, not_(unreliable)),
        _count(unreliable),
        _count(sl._campaign_anomaly()))
        .select_from(p).join(c, c.id == p.campaign_id))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, INDIVIDUAL_NOT_DUE, UNESTABLISHED, INDETERMINATE,
                         ANOMALIES)),)


def _events_probes(now):
    e = ProductActivityEvent
    unreliable = _unreliable(_future(now, e.occurred_at, e.recorded_at, e.updated_at))
    reliable = not_(unreliable)
    reached = and_(reliable, _deadline_reached(e.next_scope_expires_at, now))
    statement = select(
        _count(reached),
        func.max(_seconds(now - e.next_scope_expires_at)).filter(reached),
        _count(reliable, _deadline_reached(e.purge_after_at, now)),
        _count(unreliable))
    # Aucune anomalie de document observable par agrégat (L6, L15) : ANOMALIES
    # reste None (aucune information), jamais 0.
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, PURGE_OVERDUE, INDETERMINATE)),)


def _participations_probes(now):
    s, c = ProductCampaignParticipant, ProductCampaign
    deadline = sl._potential_deadline()
    unreliable = _unreliable(*_campaign_unreliable(c, now), *_participation_unreliable(s, now))
    applicable = and_(c.status != common.PLANNED, not_(unreliable))
    reached = and_(applicable, _deadline_reached(deadline, now))
    statement = (select(
        _count(reached),
        func.max(_seconds(now - deadline)).filter(reached),
        _count(c.status == common.PLANNED, not_(unreliable)),
        _count(unreliable),
        _count(sl._campaign_anomaly()))
        .select_from(s).join(c, c.id == s.campaign_id))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, INDETERMINATE, ANOMALIES)),)


def _campaigns_probes(now):
    c = ProductCampaign
    deadline = sl._potential_deadline()
    unreliable = _unreliable(*_campaign_unreliable(c, now))
    reliable = not_(unreliable)
    terminal = c.status.in_(common.TERMINAL_CAMPAIGN_STATUSES)
    reached = and_(reliable, or_(terminal, c.status == common.ACTIVE), _deadline_reached(deadline, now))
    statement = select(
        _count(reached),
        func.max(_seconds(now - deadline)).filter(reached),
        _count(reliable, c.status == common.ACTIVE, _deadline_reached(deadline, now)),
        _count(c.status.in_((common.PLANNED, common.ACTIVE))),
        _count(unreliable),
        _count(sl._campaign_anomaly()))
    return ((statement, (OVERDUE, MAX_OVERDUE_SECONDS, ACTIVE_BEYOND_RETENTION, NOT_TERMINATED, INDETERMINATE,
                         ANOMALIES)),)


_PROBES = {CERTIFIED: _certified_probes, PENDING: _pending_probes, TERMINATION: _termination_probes,
           SESSIONS: _sessions_probes, PROOF_PURGE: _proof_purge_probes, CAMPAIGN_PROOF_PURGE: _campaign_proof_probes,
           EVENTS: _events_probes, PARTICIPATIONS: _participations_probes, CAMPAIGNS: _campaigns_probes}
EXPECTED = {CERTIFIED: (OVERDUE, MAX_OVERDUE_SECONDS, MIN_MARGIN_SECONDS, NEAR_DEADLINE, UNESTABLISHED, ANOMALIES,
                        TERMINAL_CAMPAIGN, INDETERMINATE),
            PENDING: (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, ANOMALIES, INDETERMINATE),
            TERMINATION: (OVERDUE, MAX_OVERDUE_SECONDS, PLANNED_BEYOND_RETENTION, ANOMALIES, INDETERMINATE),
            SESSIONS: (OVERDUE, MAX_OVERDUE_SECONDS, RETENTION_EXPIRED, INDETERMINATE),
            PROOF_PURGE: (OVERDUE, MAX_OVERDUE_SECONDS, ANOMALIES, INDETERMINATE),
            CAMPAIGN_PROOF_PURGE: (OVERDUE, MAX_OVERDUE_SECONDS, INDIVIDUAL_NOT_DUE, UNESTABLISHED, ANOMALIES,
                                   INDETERMINATE),
            EVENTS: (OVERDUE, MAX_OVERDUE_SECONDS, PURGE_OVERDUE, ANOMALIES, INDETERMINATE),
            PARTICIPATIONS: (OVERDUE, MAX_OVERDUE_SECONDS, UNESTABLISHED, ANOMALIES, INDETERMINATE),
            CAMPAIGNS: (OVERDUE, MAX_OVERDUE_SECONDS, ACTIVE_BEYOND_RETENTION, NOT_TERMINATED, ANOMALIES,
                        INDETERMINATE)}
# Anomalies de document NON observables par agrégat : jamais une absence d'anomalie.
ANOMALIES_UNOBSERVABLE = frozenset({EVENTS})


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
