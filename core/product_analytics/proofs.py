"""Registre provisoire et certification des preuves d'utilisation
significative (V0-T08 Lot 2B-2, bloc B) — DORMANT.

Table product_activity_proof_registry (migration 0024, inchangée). Ce
module ne connaît AUCUN module de la frontière d'autorisation : il reçoit
d'un appelant unique (la frontière privée hors du paquet, seul importateur
autorisé, sans appelant de production) une opération métier DÉJÀ établie
après un COMMIT confirmé (CommittedOperation) et la clé de l'environnement
qui l'a exécutée. Il ne décide jamais qu'une opération a réussi : il refuse
d'enregistrer ou de certifier tout ce qui n'est pas un effet métier NOUVEAU,
rattaché à l'interaction 'activity' émise POUR CETTE opération, acceptée
pendant la fenêtre, et certifié avant les échéances.

Liaison causale interaction -> opération (audit de la PR #253) : l'origine
n'est JAMAIS désignée par l'appelant. open_origin l'émet lui-même pour une
opération établie : clé d'interaction générée ici (uuid4, jamais reçue),
propriétaire = celui de l'opération, visite déterminée par le service 2B-1
(touch_activity_session) dans l'environnement fourni. Le OriginSnapshot
rendu est une CAPACITÉ : il porte l'identité de l'opération pour laquelle il
a été émis (operation_kind, operation_id) et seul CET objet, enregistré à
l'émission, est accepté par register_pending (comparaison d'identité ; une
copie, un dataclasses.replace, un snapshot reconstruit ou lu par
read_origin, ou une origine émise pour une autre opération sont refusés,
origin_unverified, avant tout accès à la base). Une interaction ancienne,
d'un autre appareil ou de la même visite ne peut donc jamais devenir
l'origine d'une nouvelle opération ; une interaction n'est l'origine que
d'une seule opération.

Fonctions (la transaction appartient à l'appelant : flush seulement, jamais
commit() ni rollback() ; toute écriture dans un SAVEPOINT) :

- open_origin : émission de l'origine d'une opération établie à effet
  nouveau (voir ci-dessus) ; touch_activity_session puis relecture
  read_origin dans la même transaction. ProofRefused (motif fermé, rien
  d'écrit) hors observation (not_authorized / window_expired) ; rejeu ou
  no-op : no_new_effect, sans aucun accès à la base.
  Déconnexion (audit PR #253, réserve 2) : l'environnement est la session F2
  ; sa déconnexion est inscrite par close_activity_session (interaction
  'close', même sans visite ouverte). Un environnement déconnecté est
  TERMINAL pour l'émission : open_origin prend D'ABORD les verrous
  consultatifs exacts de touch / close (environnement et clé, même ordre
  trié ; touch les reprend sans attente), puis vérifie sous ce verrou
  qu'aucune clôture n'est inscrite ; sinon not_authorized, rien d'écrit
  (aucune réouverture ni prolongation). Déconnexion committée avant :
  vue ; déconnexion concurrente : sérialisée APRÈS l'émission, qu'elle
  clôt (l'interaction reste historiquement valide). La simple fin d'une
  visite par inactivité n'est pas une déconnexion : une nouvelle visite
  s'ouvre normalement.
- read_origin : lecture SANS verrou ni écriture d'une interaction
  'activity' de la visite, acceptée dans [window_start_at, window_end_at),
  à partir de activated_at et avant close_by_at. Rend un OriginSnapshot NON
  émis (observation seulement : jamais accepté par register_pending) ou
  lève ProofRefused (motif fermé).
- register_pending : inscription IDEMPOTENTE de la preuve pending
  (created_at = horloge PostgreSQL lue après les verrous). Rien n'est écrit
  sans effet nouveau, sans propriétaire identique, sans origine ÉMISE pour
  cette opération et identique en base au snapshot, sans autorisation
  (participation enrolled, campagne active) ou après window_end_at /
  close_by_at. Une preuve existante de la même
  opération est rendue telle quelle si son identité est EXACTEMENT celle
  demandée ; sinon conflit, sans aucune écriture ni réattribution.
- certify_pending : transition contrôlée pending -> certified
  (certified_at = horloge PostgreSQL lue après les verrous), ou pending ->
  rejected (motif fermé, resolved_at, purge_after_at = resolved_at + 168 h)
  quand les verrous révèlent une origine modifiée, une autorisation perdue
  ou une échéance franchie. Une preuve certified est rendue sans écriture ;
  recorded / rejected / indeterminate ne sont jamais modifiées.
- settle : après une certification en échec ou dont le COMMIT est
  incertain, relecture sous verrou de la MÊME preuve (même identifiant,
  même identité) : certified est constatée telle quelle ; pending devient
  indeterminate / technical_uncertainty (terminal) ; rien d'autre n'est
  modifié.

Aucun événement définitif ni aucune attribution définitive n'est écrit ici
(bloc C) ; aucune suppression (lot 2C).

open_origin prend les verrous de touch_activity_session (ordre 2B-1 :
environnement et clé, participation, campagne, visite), dans sa propre
transaction ; register_pending, certify_pending et settle suivent :

Ordre global des verrous (identique aux services 2A / 2B-1, rang preuve
ajouté en dernier) :
  1. pg_advisory_xact_lock de l'identité canonique de la preuve
     (common.identity_lock_key('activity_proof', user_id, nature, id)) ;
  2. participation (campaign_id, user_id) FOR SHARE ;
  3. campagne FOR SHARE (campaigns.lock_campaign) ;
  4. visite et interaction : lectures sans verrou (lignes dont les colonnes
     lues sont immuables ; la clôture ultérieure d'une visite ne change rien
     à la validité historique de l'interaction) ;
  5. preuve FOR UPDATE ;
  6. horloge : clock_timestamp() PostgreSQL, APRÈS tous ces verrous.
settle ne prend que les rangs 1 et 5 (sous-ensemble ordonné). Une clôture
ou annulation de campagne (campagne FOR UPDATE), un retrait (participation
FOR UPDATE) ou une finalisation de visite (visite FOR UPDATE) concurrents
sont donc soit vus, soit mis en attente jusqu'au COMMIT de la décision.

Motifs : rejected pour no_new_effect, source_unverified, origin_unverified,
owner_conflict, visit_conflict, operation_conflict, window_expired,
not_authorized ; indeterminate pour technical_uncertainty.
finalization_expired relève du bloc C (fenêtre de finalisation) et n'est
jamais écrit ici.

V0-T08/A2 — sous-chemins PRIVÉS du parcours renforcé (W21 à W23), consommés
UNIQUEMENT par le pont B dormant (frontière privée hors du paquet, sans
appelant), jamais par une route, un worker ou un autre module. Les fonctions publiques
ci-dessus (open_origin, read_origin, register_pending, certify_pending,
settle) restent inchangées : signatures, horloges et résultats historiques
(recette de bas niveau, exclues de la nouvelle composition).

- _Run : continuation PRIVÉE d'UNE exécution F2 attestée (non persistée,
  non sérialisable, non copiable, jamais exposée). Liée par identité d'objet
  à la sortie attestée, à l'opération, puis à l'origine confirmée et au
  candidat d'identifiant de preuve ; progression monotone, chaque droit de
  phase consommé une seule fois ; fermée en fin d'exécution. Ce n'est ni
  une capacité M, ni une ACL contre du Python arbitraire.
- A0 (W21 + W16) : _prepare_origin (K(env, clé neuve) triées, constat de
  déconnexion sous K, participation S, campagne S, visite X ; faits figés),
  puis, APRÈS le verrou FOR SHARE de la session F2 pris par le pont,
  _emit_origin (t0 = clock_timestamp() lu seul après les verrous ; branche
  unique ; touche privée ; image relue ; t1 ; mêmes faits). Le résultat est
  une origine PROVISOIRE (_Provisional), jamais enregistrée dans _ISSUED ni
  utilisable : _publish ne la convertit en OriginSnapshot qu'après le
  retour _COMMITTED de la transaction, en mémoire, sans SQL.
- A1 (W22) : _register_guarded : K(preuve) -> participation S -> campagne S
  -> visite S -> interaction S -> preuve X (absence constatée sous K) -> t0 ;
  INSERT pending à t0 ; image relue ; t1 ; aucune exigence de visite encore
  ouverte, aucune réauthentification F2 rétroactive.
- A2 (W23) : _certify_guarded : même ordre, MÊME identifiant (le candidat
  de cette exécution) ; promotion à t0 ou rejet historique admissible à t0
  (motif établi à t0 ET à t1) ; une borne franchie pour la première fois à
  t1 annule l'unité (jamais une conversion en rejet ou en règlement).
- A3 (W24) : settle, INCHANGÉ (K(preuve) -> preuve X -> horloge).

Toute violation de garde après une mutation lève
core._activity_temporal._TemporalRefused : le pont annule l'unité entière,
la classe en refus de garde (jamais une perte de propriété ni une erreur
technique) et n'autorise aucun règlement.

Unité propriétaire (audit PR #262, B01 / B02) :

- la continuation reçoit à sa création (_begin) le contrôle SANS SQL de
  l'unité A1 propriétaire et qualifiée, FOURNI par le pont (le mécanisme A1
  existant, inchangé : le scellé _seal de la frontière transactionnelle A1 ;
  Session ouverte et qualifiée par la frontière A1, identités capturées
  intactes, statut INTRANS, aucun SAVEPOINT ni état ORM en attente ; refus
  de propriété sinon). Ce module n'importe pas A1 ; aucun contrôle par
  défaut, aucun repli permissif ;
- chaque sous-chemin renforcé l'exige à l'ENTRÉE (avant toute instruction)
  puis AVANT toute mutation, et lie ses faits à la MÊME Session et à la
  MÊME transaction racine active (sessions._Unit) : un plan préparé dans
  une unité puis soumis à une autre Session ou après la fin de sa
  transaction racine est refusé sans SQL (sessions._UnitRefused) ;
- la publication exige en plus que l'unité d'émission soit TERMINÉE (jamais
  depuis l'unité ouverte) ; le pont ne l'appelle qu'après _COMMITTED ;
- tout refus de continuation (_RunRefused) ou de liaison (_UnitRefused) est
  un refus de composition, reconnu NOMINATIVEMENT par le pont comme refus de
  garde : jamais une erreur technique réglable (aucun règlement A3).
"""
import dataclasses
import uuid
import weakref
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from core.models import (
    ProductActivityProof,
    ProductActivitySession,
    ProductActivitySessionInteraction,
    ProductCampaign,
    ProductCampaignParticipant,
)
from core._activity_temporal import (
    ANCHOR,
    CHRONOLOGY,
    CLOCK_UNAVAILABLE,
    DORMANT,
    IMAGE,
    LOWER,
    T0,
    T1,
    UPPER,
    _Bound,
    _confirm,
    _decide,
    _fact,
    _final_port,
    _instant,
    _TemporalRefused,
    _visit_branch,
)
from core.product_analytics import campaigns, common, sessions
from core.product_analytics.common import (
    ACTIVE,
    ENROLLED,
    ActivitySessionRefused,
    InvalidProductAnalyticsInput,
    ProductAnalyticsError,
)

# --------------------------------------------------------------------------
# Vocabulaires fermés (identiques aux CHECK de la migration 0024)
# --------------------------------------------------------------------------

PENDING, CERTIFIED, RECORDED, REJECTED, INDETERMINATE = "pending", "certified", "recorded", "rejected", "indeterminate"
PROOF_STATUSES = (PENDING, CERTIFIED, RECORDED, REJECTED, INDETERMINATE)
RESOLVED_STATUSES = (RECORDED, REJECTED, INDETERMINATE)
# État d'une décision quand AUCUNE preuve de cette origine n'existe (rien
# inscrit, ou preuve de la même opération rattachée à une autre origine).
ABSENT = "absent"
DECISION_STATES = (ABSENT,) + PROOF_STATUSES

NO_NEW_EFFECT = "no_new_effect"
SOURCE_UNVERIFIED = "source_unverified"
ORIGIN_UNVERIFIED = "origin_unverified"
OWNER_CONFLICT = "owner_conflict"
VISIT_CONFLICT = "visit_conflict"
OPERATION_CONFLICT = "operation_conflict"
WINDOW_EXPIRED = "window_expired"
FINALIZATION_EXPIRED = "finalization_expired"
NOT_AUTHORIZED = "not_authorized"
TECHNICAL_UNCERTAINTY = "technical_uncertainty"
RESOLUTION_REASONS = (NO_NEW_EFFECT, SOURCE_UNVERIFIED, ORIGIN_UNVERIFIED, OWNER_CONFLICT, VISIT_CONFLICT,
                      OPERATION_CONFLICT, WINDOW_EXPIRED, FINALIZATION_EXPIRED, NOT_AUTHORIZED, TECHNICAL_UNCERTAINTY)
# Répartition par état terminal (non imposée en SQL : décision de ce bloc).
REJECTION_REASONS = (NO_NEW_EFFECT, SOURCE_UNVERIFIED, ORIGIN_UNVERIFIED, OWNER_CONFLICT, VISIT_CONFLICT,
                     OPERATION_CONFLICT, WINDOW_EXPIRED, NOT_AUTHORIZED)
INDETERMINATE_REASONS = (TECHNICAL_UNCERTAINTY, FINALIZATION_EXPIRED)

ACTIVITY = "activity"  # seule nature d'interaction admise comme origine (jamais 'close')

# Natures d'opération CERTIFIABLES aujourd'hui -> (event_type, surface) du
# couple fermé de 0024. assistant_delivery (Éducation, Coach) n'en fait PAS
# partie : aucune preuve de réussite n'existe encore pour ces parcours.
OPERATION_RULES = {
    "decryptage_delivery_ack": ("decrypter_used", "decrypter"),
    "portfolio_position_create": ("portfolio_used", "portfolio"),
    "portfolio_position_update": ("portfolio_used", "portfolio"),
    "portfolio_position_delete": ("portfolio_used", "portfolio"),
}
OPERATION_KINDS = tuple(OPERATION_RULES)

# Conservation d'une preuve résolue : 7 x 24 heures ABSOLUES (CHECK 0024).
REGISTRY_RETENTION = timedelta(hours=168)
SOURCE_OPERATION_UNIQUE = "uq_product_activity_proof_registry_source_operation"
PROOF_LOCK_KIND = "activity_proof"


class ProofRefused(ProductAnalyticsError):
    """Origine non admissible (open_origin, read_origin) : rien n'est lu
    au-delà, rien n'est écrit. reason : RESOLUTION_REASONS."""

    def __init__(self, message: str, *, reason: str):
        super().__init__(message)
        self.reason = reason


# --------------------------------------------------------------------------
# Contrats internes (valeurs fermées, sans contenu utilisateur)
# --------------------------------------------------------------------------

@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False)
class OriginSnapshot:
    """Interaction 'activity' acceptée. recorded_at : instant d'acceptation
    serveur. operation_kind / operation_id : identité de l'opération pour
    laquelle open_origin l'a émise (None : simple observation, read_origin).
    Seul l'objet émis lui-même vaut origine (voir l'en-tête)."""
    campaign_id: uuid.UUID
    user_id: str
    visit_id: uuid.UUID
    interaction_key: uuid.UUID
    recorded_at: datetime
    operation_kind: str | None = None
    operation_id: uuid.UUID | None = None

    def __repr__(self) -> str:
        return "OriginSnapshot(<private>)"


@dataclass(frozen=True, slots=True, repr=False)
class CommittedOperation:
    """Opération métier établie par l'appelant APRÈS un COMMIT confirmé :
    propriétaire serveur, nature canonique (OPERATION_KINDS), identifiant
    canonique et effet nouveau (False pour un rejeu ou un no-op)."""
    owner_user_id: str
    operation_kind: str
    operation_id: uuid.UUID
    new_effect: bool

    def __repr__(self) -> str:
        return f"CommittedOperation({self.operation_kind}, new_effect={self.new_effect})"


@dataclass(frozen=True, slots=True)
class ProofDecision:
    """Issue d'un appel. state : DECISION_STATES (état de LA preuve de cette
    origine après l'appel, ABSENT si aucune) ; reason : motif fermé ou None ;
    written : cet appel a écrit (flush) ; proof_id / created_at /
    certified_at : ceux de la preuve, si elle existe."""
    state: str
    reason: str | None = None
    written: bool = False
    proof_id: uuid.UUID | None = None
    created_at: datetime | None = None
    certified_at: datetime | None = None


def _absent(reason: str) -> ProofDecision:
    return ProofDecision(ABSENT, reason)


def _decision(proof: ProductActivityProof, *, written: bool, reason: str | None = None) -> ProofDecision:
    return ProofDecision(proof.status, reason if reason is not None else proof.resolution_reason, written, proof.id,
                         proof.created_at, proof.certified_at)


# --------------------------------------------------------------------------
# Validation et horloge
# --------------------------------------------------------------------------

def server_clock(db) -> datetime:
    """Horloge serveur PostgreSQL (clock_timestamp(), pas now() : l'instant
    réel de la lecture, après les attentes de verrou), seule source de
    created_at, certified_at et resolved_at. Remplaçable en test."""
    return db.execute(select(func.clock_timestamp())).scalar_one().astimezone(timezone.utc)


def _require_origin(origin) -> OriginSnapshot:
    if type(origin) is not OriginSnapshot:
        raise InvalidProductAnalyticsInput("origin : OriginSnapshot requis")
    common.require_uuid(origin.campaign_id, "campaign_id")
    common.require_user_id(origin.user_id)
    common.require_uuid(origin.visit_id, "visit_id")
    common.require_uuid(origin.interaction_key, "interaction_key")
    common.require_aware(origin.recorded_at, "recorded_at")
    if origin.operation_kind is not None or origin.operation_id is not None:
        common.require_choice(origin.operation_kind, OPERATION_KINDS, "operation_kind")
        if type(origin.operation_id) is not uuid.UUID:
            raise InvalidProductAnalyticsInput("operation_id : uuid.UUID requis")
    return origin


def _require_operation(operation) -> CommittedOperation:
    if type(operation) is not CommittedOperation:
        raise InvalidProductAnalyticsInput("operation : CommittedOperation requise")
    common.require_user_id(operation.owner_user_id)
    common.require_choice(operation.operation_kind, OPERATION_KINDS, "operation_kind")
    if type(operation.operation_id) is not uuid.UUID:
        raise InvalidProductAnalyticsInput("operation_id : uuid.UUID requis")
    if type(operation.new_effect) is not bool:
        raise InvalidProductAnalyticsInput("new_effect : booléen exact requis")
    return operation


# Origines émises par open_origin, encore référencées par leur appelant :
# clé d'interaction -> L'OBJET émis (références faibles : une origine
# abandonnée disparaît avec son dernier détenteur). Jamais persisté.
_ISSUED: "weakref.WeakValueDictionary[uuid.UUID, OriginSnapshot]" = weakref.WeakValueDictionary()


def _issue(observed: OriginSnapshot, operation: CommittedOperation) -> OriginSnapshot:
    """Lie une interaction observée à l'opération pour laquelle elle vient
    d'être acceptée et enregistre l'objet émis (seul accepté ensuite)."""
    issued = dataclasses.replace(observed, operation_kind=operation.operation_kind,
                                 operation_id=operation.operation_id)
    _ISSUED[issued.interaction_key] = issued
    return issued


def _issued_for(origin: OriginSnapshot, operation: CommittedOperation) -> bool:
    """L'origine est-elle EXACTEMENT l'objet émis pour CETTE opération ?"""
    return (_ISSUED.get(origin.interaction_key) is origin
            and (origin.operation_kind, origin.operation_id) == (operation.operation_kind, operation.operation_id))


def proof_lock_key(operation: CommittedOperation) -> int:
    return common.identity_lock_key(PROOF_LOCK_KIND, operation.owner_user_id, operation.operation_kind,
                                    operation.operation_id)


# --------------------------------------------------------------------------
# Lectures
# --------------------------------------------------------------------------

def _participation(db, campaign_id, user_id, *, shared_lock: bool) -> ProductCampaignParticipant | None:
    statement = select(ProductCampaignParticipant).where(ProductCampaignParticipant.campaign_id == campaign_id,
                                                         ProductCampaignParticipant.user_id == user_id)
    if shared_lock:
        statement = statement.with_for_update(read=True)
    return db.execute(statement.execution_options(populate_existing=True)).scalar_one_or_none()


def _accepted_during_observation(recorded_at: datetime, participation, campaign) -> bool:
    """Interaction acceptée à partir de l'activation, dans [window_start_at,
    window_end_at) et avant close_by_at (bornes immuables)."""
    return (campaign.activated_at is not None and campaign.activated_at <= recorded_at
            and participation.window_start_at <= recorded_at < participation.window_end_at
            and recorded_at < campaign.close_by_at)


def _origin_problem(db, *, campaign_id, user_id, visit_id, interaction_key, participation, campaign,
                    recorded_at=None) -> tuple:
    """(motif ou None, interaction) : visite de CETTE participation,
    interaction 'activity' de CETTE visite acceptée pendant l'observation, et
    instant d'acceptation identique au snapshot quand il est fourni."""
    if participation is None or campaign is None:
        return NOT_AUTHORIZED, None
    visit = db.execute(select(ProductActivitySession).where(ProductActivitySession.id == visit_id)
                       .execution_options(populate_existing=True)).scalar_one_or_none()
    if visit is None or (visit.campaign_id, visit.user_id) != (campaign_id, user_id):
        return VISIT_CONFLICT, None
    interaction = db.execute(select(ProductActivitySessionInteraction).where(
        ProductActivitySessionInteraction.campaign_id == campaign_id,
        ProductActivitySessionInteraction.user_id == user_id,
        ProductActivitySessionInteraction.interaction_key == interaction_key)
        .execution_options(populate_existing=True)).scalar_one_or_none()
    if interaction is None or interaction.interaction_kind != ACTIVITY:
        return ORIGIN_UNVERIFIED, None
    if interaction.session_id != visit_id:
        return VISIT_CONFLICT, None
    if recorded_at is not None and interaction.recorded_at != recorded_at:
        return ORIGIN_UNVERIFIED, None
    if not _accepted_during_observation(interaction.recorded_at, participation, campaign):
        return ORIGIN_UNVERIFIED, None
    return None, interaction


def read_origin(db, *, campaign_id: uuid.UUID, user_id: str, visit_id: uuid.UUID,
                interaction_key: uuid.UUID) -> OriginSnapshot:
    """Origine déjà acceptée, lue AVANT l'opération métier : lecture seule,
    aucun verrou. ProofRefused si elle n'est pas admissible."""
    common.require_uuid(campaign_id, "campaign_id")
    common.require_user_id(user_id)
    common.require_uuid(visit_id, "visit_id")
    common.require_uuid(interaction_key, "interaction_key")
    participation = _participation(db, campaign_id, user_id, shared_lock=False)
    campaign = None
    if participation is not None:
        campaign = db.execute(select(ProductCampaign).where(ProductCampaign.id == campaign_id)
                              .execution_options(populate_existing=True)).scalar_one_or_none()
    reason, interaction = _origin_problem(db, campaign_id=campaign_id, user_id=user_id, visit_id=visit_id,
                                          interaction_key=interaction_key, participation=participation,
                                          campaign=campaign)
    if reason is not None:
        raise ProofRefused("origine non admissible", reason=reason)
    return OriginSnapshot(campaign_id, user_id, visit_id, interaction_key,
                          interaction.recorded_at.astimezone(timezone.utc))


# Refus 2B-1 (SESSION_REFUSAL_REASONS) -> motif fermé du registre.
SESSION_REFUSALS = {
    "not_participant": NOT_AUTHORIZED,
    "participation_inactive": NOT_AUTHORIZED,
    "campaign_not_active": NOT_AUTHORIZED,
    "before_observation": NOT_AUTHORIZED,
    "campaign_closed": WINDOW_EXPIRED,
    "observation_ended": WINDOW_EXPIRED,
}


def session_lock_keys(campaign_id, user_id, digest: str, interaction_key) -> tuple:
    """Clés consultatives EXACTES de touch_activity_session et
    close_activity_session (2B-1, sessions._lock ; égalité testée)."""
    return (common.identity_lock_key("activity_session", campaign_id, user_id, digest),
            common.identity_lock_key("activity_interaction", campaign_id, user_id, interaction_key))


def _logged_out(db, campaign_id, user_id, digest: str) -> bool:
    """Une déconnexion (interaction 'close') est-elle inscrite dans cet
    environnement ? Lecture après le verrou d'environnement."""
    return db.execute(select(ProductActivitySessionInteraction.interaction_key).where(
        ProductActivitySessionInteraction.campaign_id == campaign_id,
        ProductActivitySessionInteraction.user_id == user_id,
        ProductActivitySessionInteraction.environment_digest == digest,
        ProductActivitySessionInteraction.interaction_kind == sessions.CLOSE).limit(1)).first() is not None


def open_origin(db, *, campaign_id: uuid.UUID, environment_key: uuid.UUID,
                operation: CommittedOperation) -> OriginSnapshot:
    """Émet l'origine de `operation` (voir l'en-tête) : interaction
    'activity' NOUVELLE (clé générée ici) du propriétaire de l'opération,
    visite déterminée par le service 2B-1 dans `environment_key`. Rend
    l'OriginSnapshot émis, lié à l'opération, ou lève ProofRefused (rien
    d'écrit). Flush sans commit."""
    operation = _require_operation(operation)
    common.require_uuid(campaign_id, "campaign_id")
    common.require_uuid(environment_key, "environment_key")
    if not operation.new_effect:
        raise ProofRefused("aucun effet nouveau", reason=NO_NEW_EFFECT)  # rejeu, no-op : aucune interaction
    interaction_key = uuid.uuid4()  # jamais fournie par l'appelant
    owner, digest = operation.owner_user_id, sessions.environment_digest(environment_key)
    # Rang 1 de 2B-1 pris ICI (mêmes clés, même ordre trié) : une déconnexion
    # concurrente du même environnement est sérialisée avec cette émission.
    common.lock_identities(db, *session_lock_keys(campaign_id, owner, digest, interaction_key))
    if _logged_out(db, campaign_id, owner, digest):
        raise ProofRefused("environnement déconnecté", reason=NOT_AUTHORIZED)  # jamais rouvert
    try:
        touched = sessions.touch_activity_session(db, campaign_id=campaign_id, user_id=operation.owner_user_id,
                                                  environment_key=environment_key, interaction_key=interaction_key)
    except ActivitySessionRefused as refused:
        raise ProofRefused("interaction hors observation",
                           reason=SESSION_REFUSALS.get(refused.reason, ORIGIN_UNVERIFIED)) from None
    if touched.outcome not in (sessions.OPENED, sessions.CONTINUED):
        raise ProofRefused("interaction non nouvelle", reason=ORIGIN_UNVERIFIED)  # clé neuve : jamais un rejeu
    observed = read_origin(db, campaign_id=campaign_id, user_id=operation.owner_user_id,
                           visit_id=touched.session.id, interaction_key=interaction_key)
    return _issue(observed, operation)


def _identity(origin: OriginSnapshot, operation: CommittedOperation) -> dict:
    event_type, surface = OPERATION_RULES[operation.operation_kind]
    return {"campaign_id": origin.campaign_id, "user_id": operation.owner_user_id, "visit_id": origin.visit_id,
            "interaction_key": origin.interaction_key, "interaction_kind": ACTIVITY, "event_type": event_type,
            "surface": surface, "source_operation_kind": operation.operation_kind,
            "source_operation_id": operation.operation_id}


def _identity_mismatch(proof: ProductActivityProof, identity: dict) -> str | None:
    """None si la preuve stockée a EXACTEMENT cette identité ; sinon le motif
    du conflit (la preuve stockée n'est jamais modifiée)."""
    if all(getattr(proof, field) == value for field, value in identity.items()):
        return None
    if proof.user_id != identity["user_id"]:
        return OWNER_CONFLICT
    if proof.campaign_id == identity["campaign_id"] and proof.visit_id != identity["visit_id"]:
        return VISIT_CONFLICT
    return OPERATION_CONFLICT


def _proof_for_update(db, operation: CommittedOperation) -> ProductActivityProof | None:
    return db.execute(select(ProductActivityProof).where(
        ProductActivityProof.user_id == operation.owner_user_id,
        ProductActivityProof.source_operation_kind == operation.operation_kind,
        ProductActivityProof.source_operation_id == operation.operation_id)
        .with_for_update()
        .execution_options(populate_existing=True)).scalar_one_or_none()


def _lock_scope(db, origin: OriginSnapshot, operation: CommittedOperation) -> tuple:
    """Rangs 1 à 3 de l'ordre global : identité, participation, campagne."""
    common.lock_identities(db, proof_lock_key(operation))
    participation = _participation(db, origin.campaign_id, origin.user_id, shared_lock=True)
    campaign = campaigns.lock_campaign(db, origin.campaign_id, shared=True) if participation is not None else None
    return participation, campaign


def _eligibility_problem(participation, campaign, now: datetime) -> str | None:
    """Autorisation et échéances à l'instant `now` (lu après les verrous)."""
    if participation.participation_status != ENROLLED or campaign.status != ACTIVE:
        return NOT_AUTHORIZED
    if now >= participation.window_end_at or now >= campaign.close_by_at:
        return WINDOW_EXPIRED
    return None


def _write(db, apply) -> None:
    with db.begin_nested():
        apply()
        db.flush()


def _resolve(proof: ProductActivityProof, status: str, reason: str, now: datetime) -> None:
    """Résolution terminale : certified_at éventuel conservé."""
    proof.status = status
    proof.resolution_reason = reason
    proof.resolved_at = now
    proof.purge_after_at = now + REGISTRY_RETENTION
    proof.recorded_event_id = None


# --------------------------------------------------------------------------
# Transitions
# --------------------------------------------------------------------------

def register_pending(db, *, origin: OriginSnapshot, operation: CommittedOperation) -> ProofDecision:
    """Inscription idempotente de la preuve pending (voir l'en-tête)."""
    origin, operation = _require_origin(origin), _require_operation(operation)
    if not operation.new_effect:
        return _absent(NO_NEW_EFFECT)  # rejeu ou no-op : aucune trace, aucune lecture
    if operation.owner_user_id != origin.user_id:
        return _absent(OWNER_CONFLICT)
    if not _issued_for(origin, operation):
        return _absent(ORIGIN_UNVERIFIED)  # origine non émise pour CETTE opération : aucune lecture
    participation, campaign = _lock_scope(db, origin, operation)
    problem, _ = _origin_problem(db, campaign_id=origin.campaign_id, user_id=origin.user_id,
                                 visit_id=origin.visit_id, interaction_key=origin.interaction_key,
                                 participation=participation, campaign=campaign, recorded_at=origin.recorded_at)
    existing = _proof_for_update(db, operation)
    now = server_clock(db)  # après TOUS les verrous
    identity = _identity(origin, operation)
    if existing is not None:
        mismatch = _identity_mismatch(existing, identity)
        return _absent(mismatch) if mismatch is not None else _decision(existing, written=False)
    if problem is not None:
        return _absent(problem)
    if now < origin.recorded_at:  # horloges incohérentes : causalité non établie
        return _absent(TECHNICAL_UNCERTAINTY)
    refusal = _eligibility_problem(participation, campaign, now)
    if refusal is not None:
        return _absent(refusal)
    proof = ProductActivityProof(id=uuid.uuid4(), status=PENDING, created_at=now, certified_at=None,
                                 resolved_at=None, recorded_event_id=None, resolution_reason=None,
                                 purge_after_at=None, **identity)
    try:
        _write(db, lambda: db.add(proof))
    except IntegrityError as exc:
        if not common.is_unique_violation(exc, SOURCE_OPERATION_UNIQUE):
            raise
        # Défense finale (écrivain hors service) : relecture, jamais d'écrasement.
        winner = _proof_for_update(db, operation)
        if winner is None:
            raise
        mismatch = _identity_mismatch(winner, identity)
        return _absent(mismatch) if mismatch is not None else _decision(winner, written=False)
    return _decision(proof, written=True)


def certify_pending(db, *, origin: OriginSnapshot, operation: CommittedOperation,
                    proof_id: uuid.UUID) -> ProofDecision:
    """pending -> certified, ou pending -> rejected (voir l'en-tête)."""
    origin, operation = _require_origin(origin), _require_operation(operation)
    common.require_uuid(proof_id, "proof_id")
    if not operation.new_effect:
        return _absent(NO_NEW_EFFECT)
    if operation.owner_user_id != origin.user_id:
        return _absent(OWNER_CONFLICT)
    participation, campaign = _lock_scope(db, origin, operation)
    problem, _ = _origin_problem(db, campaign_id=origin.campaign_id, user_id=origin.user_id,
                                 visit_id=origin.visit_id, interaction_key=origin.interaction_key,
                                 participation=participation, campaign=campaign, recorded_at=origin.recorded_at)
    proof = _proof_for_update(db, operation)
    now = server_clock(db)  # après TOUS les verrous : instant de certification
    if proof is None:
        return _absent(TECHNICAL_UNCERTAINTY)  # la preuve inscrite n'est pas (ou plus) là : rien n'est créé ici
    mismatch = _identity_mismatch(proof, _identity(origin, operation))
    if mismatch is not None or proof.id != proof_id:
        return _absent(mismatch or OPERATION_CONFLICT)  # jamais la preuve d'une autre origine
    if proof.status != PENDING:
        return _decision(proof, written=False)  # certified : idempotent ; résolue : jamais ressuscitée
    if now < proof.created_at:
        return _decision(proof, written=False, reason=TECHNICAL_UNCERTAINTY)  # aucune date inventée
    reason = problem if problem is not None else _eligibility_problem(participation, campaign, now)
    if reason is not None:
        _write(db, lambda: _resolve(proof, REJECTED, reason, now))
        return _decision(proof, written=True)

    def certify():
        proof.status = CERTIFIED
        proof.certified_at = now
    _write(db, certify)
    return _decision(proof, written=True)


def settle(db, *, origin: OriginSnapshot, operation: CommittedOperation, proof_id: uuid.UUID) -> ProofDecision:
    """Après une certification en échec ou incertaine : relecture sous
    verrou de la MÊME preuve. certified constatée ; pending ->
    indeterminate / technical_uncertainty ; sinon aucune écriture."""
    origin, operation = _require_origin(origin), _require_operation(operation)
    common.require_uuid(proof_id, "proof_id")
    common.lock_identities(db, proof_lock_key(operation))  # rang 1, puis rang 5 : sous-ensemble ordonné
    proof = _proof_for_update(db, operation)
    now = server_clock(db)
    if proof is None:
        return _absent(TECHNICAL_UNCERTAINTY)
    mismatch = _identity_mismatch(proof, _identity(origin, operation))
    if mismatch is not None or proof.id != proof_id:
        return _absent(mismatch or OPERATION_CONFLICT)
    if proof.status != PENDING or now < proof.created_at:
        return _decision(proof, written=False)
    _write(db, lambda: _resolve(proof, INDETERMINATE, TECHNICAL_UNCERTAINTY, now))
    return _decision(proof, written=True)


# --------------------------------------------------------------------------
# V0-T08/A2 — parcours renforcé PRIVÉ (voir l'en-tête)
# --------------------------------------------------------------------------

# Phases de la continuation, dans leur seul ordre possible.
_FRESH, _ORIGIN, _PUBLISHED, _REGISTRATION, _CERTIFICATION, _SETTLEMENT, _CLOSED = (
    "fresh", "origin", "published", "registration", "certification", "settlement", "closed")
_NEXT = {_ORIGIN: (_FRESH,), _REGISTRATION: (_PUBLISHED,), _CERTIFICATION: (_REGISTRATION,),
         _SETTLEMENT: (_CERTIFICATION,)}


class _RunRefused(ProductAnalyticsError):
    """Continuation absente, étrangère, fermée, ou droit de phase déjà
    consommé : rien n'est lu ni écrit."""


# Refus de liaison des faits à leur unité (B02), défini par la touche privée.
_UnitRefused = sessions._UnitRefused


class _Run:
    """Continuation PRIVÉE d'une exécution (voir l'en-tête). Aucun état
    persistant, aucun registre global, aucun TTL ; non sérialisable, non
    copiable."""
    __slots__ = ("_attested", "_operation", "_owned", "_stage", "_entered", "_plan", "_provisional", "_origin",
                 "_candidate", "__weakref__")

    def __init__(self, attested, operation: CommittedOperation, owned):
        self._attested, self._operation, self._owned = attested, operation, owned
        self._stage, self._entered = _FRESH, False
        self._plan = self._provisional = self._origin = self._candidate = None

    def __reduce_ex__(self, protocol):
        raise TypeError("continuation privée non sérialisable")

    def __copy__(self):
        raise TypeError("continuation privée non copiable")

    def __deepcopy__(self, memo):
        raise TypeError("continuation privée non copiable")

    def __repr__(self) -> str:
        return "_Run(<private>)"

    def _bound(self, attested) -> bool:
        """Liée à CETTE sortie attestée (identité d'objet), non fermée."""
        return self._stage != _CLOSED and self._attested is attested

    def _take(self, phase: str, *, proof_id=None) -> None:
        """Consomme le droit de `phase` AVANT l'appel effectif ; un refus ou
        une erreur ultérieure n'en rend jamais un second."""
        if phase not in _NEXT or self._stage not in _NEXT[phase]:
            raise _RunRefused("progression refusée")
        if phase == _REGISTRATION and self._origin is None:
            raise _RunRefused("origine non confirmée")
        if phase == _CERTIFICATION and (self._candidate is None or proof_id != self._candidate):
            raise _RunRefused("identifiant étranger à cette inscription")
        self._stage, self._entered = phase, False

    def _enter(self, phase: str) -> None:
        if self._stage != phase or self._entered:
            raise _RunRefused("droit de phase absent ou déjà consommé")
        self._entered = True

    def _close(self) -> None:
        """Fin de l'exécution : plus aucune phase ; références abandonnées."""
        self._stage, self._entered = _CLOSED, True
        self._attested = self._operation = self._plan = self._provisional = self._origin = self._candidate = None
        self._owned = None


def _begin(attested, operation: CommittedOperation, *, owned) -> _Run:
    """Continuation d'une exécution F2 attestée à effet nouveau. `owned` :
    contrôle SANS SQL de l'unité A1 propriétaire qualifiée, fourni par le
    pont (voir l'en-tête) ; obligatoire, jamais par défaut."""
    operation = _require_operation(operation)
    if attested is None or not operation.new_effect:
        raise _RunRefused("aucune exécution à effet nouveau")
    if not callable(owned):
        raise _RunRefused("contrôle d'unité requis")
    return _Run(attested, operation, owned)


def _require_run(run, phase: str) -> _Run:
    if type(run) is not _Run:
        raise _RunRefused("continuation privée requise")
    run._enter(phase)
    return run


def _owned_unit(run: _Run, db) -> sessions._Unit:
    """Contrôle d'ENTRÉE d'un sous-chemin renforcé, SANS SQL : unité A1
    propriétaire qualifiée (contrôle fourni par le pont ; _NotOwned sinon),
    puis liaison à sa transaction racine active."""
    owned = run._owned
    if owned is None:
        raise _RunRefused("continuation fermée")
    owned(db)
    return sessions._unit_of(db)


def _same_unit(run: _Run, db, unit) -> None:
    """AVANT toute mutation, SANS SQL : la même unité A1 propriétaire
    qualifiée, la même Session et la même transaction racine active que
    celles des faits capturés."""
    owned = run._owned
    if owned is None:
        raise _RunRefused("continuation fermée")
    owned(db)
    sessions._require_unit(db, unit)


def _pg_instant(db, point: str) -> datetime:
    """clock_timestamp() PostgreSQL, lu dans SA PROPRE instruction, après
    les acquisitions (ni now(), ni transaction_timestamp(), ni
    statement_timestamp(), ni heure Python). Lecture impossible, NULL ou
    naïve : refus fermé, jamais une heure présumée."""
    try:
        value = db.execute(select(func.clock_timestamp())).scalar_one()
    except Exception:  # noqa: BLE001 — source indisponible : refus fermé, la propriété reste qualifiée par A1
        raise _TemporalRefused(CLOCK_UNAVAILABLE, point) from None
    return _instant(value, point)


# ---- A0 : préparation, émission provisoire, publication après COMMIT -----

@dataclass(frozen=True, slots=True)
class _Plan:
    """Faits originaux A0 figés sous verrous (aucune référence ORM)."""
    touch: sessions._TouchFacts
    logged_out: bool


@dataclass(frozen=True, slots=True, repr=False)
class _Provisional:
    """Image PROVISOIRE de l'origine, calculée avant t1 : jamais une origine
    utilisable (ni OriginSnapshot, ni _ISSUED) avant _publish."""
    campaign_id: uuid.UUID
    user_id: str
    visit_id: uuid.UUID
    interaction_key: uuid.UUID
    recorded_at: datetime

    def __repr__(self) -> str:
        return "_Provisional(<private>)"


def _prepare_origin(db, *, run: _Run, campaign_id: uuid.UUID, environment_key: uuid.UUID):
    """A0, avant le verrou F2 : _Plan, ou motif fermé (rien d'écrit). Clé
    d'interaction neuve générée ici ; mêmes clés K et même ordre que la
    touche / la clôture 2B-1 ; un environnement déconnecté est terminal."""
    run = _require_run(run, _ORIGIN)
    unit = _owned_unit(run, db)  # avant toute instruction
    common.require_uuid(campaign_id, "campaign_id")
    common.require_uuid(environment_key, "environment_key")
    operation = run._operation
    interaction_key = uuid.uuid4()  # jamais fournie par l'appelant
    owner, digest = operation.owner_user_id, sessions.environment_digest(environment_key)
    common.lock_identities(db, *session_lock_keys(campaign_id, owner, digest, interaction_key))
    if _logged_out(db, campaign_id, owner, digest):
        return NOT_AUTHORIZED  # constaté sous K(env) : jamais rouvert, aucune autre prise
    try:
        touch = sessions._prepare_touch(db, campaign_id=campaign_id, user_id=owner, environment_key=environment_key,
                                        interaction_key=interaction_key)
    except ActivitySessionRefused as refused:
        return SESSION_REFUSALS.get(refused.reason, ORIGIN_UNVERIFIED)
    if touch.key_seen:
        return ORIGIN_UNVERIFIED  # A0 exige une interaction NEUVE
    sessions._require_unit(db, touch.unit)
    if touch.unit.root is not unit.root:
        raise _UnitRefused("faits hors de leur unité")
    run._plan = _Plan(touch, False)
    return run._plan


def _acquisition_bounds(participation_status, campaign_status, activated_at, window_start_at, window_end_at,
                        close_by_at) -> tuple:
    """(motif d'état ou None, bornes) communs aux acquisitions A0 à A2 :
    activation (ANCHOR : une activation future est incohérente), J0 (LOWER),
    close_by_at et fin de fenêtre (UPPER strictes)."""
    if participation_status != ENROLLED or campaign_status != ACTIVE:
        return NOT_AUTHORIZED, ()
    if activated_at is None:
        return ORIGIN_UNVERIFIED, ()
    return None, (_Bound("campaign_close_by_at", UPPER, close_by_at, WINDOW_EXPIRED),
                  _Bound("window_start_at", LOWER, window_start_at, NOT_AUTHORIZED),
                  _Bound("window_end_at", UPPER, window_end_at, WINDOW_EXPIRED),
                  _Bound("campaign_activated_at", ANCHOR, activated_at, CHRONOLOGY))


def _emit_origin(db, *, run: _Run, plan: _Plan, upper_bounds: tuple):
    """A0, APRÈS le verrou FOR SHARE de la session F2 (pris par le pont) :
    t0, décision d'une seule branche sur les faits originaux (dont les
    bornes hautes F2 fournies par valeur), touche privée, image relue, t1,
    mêmes prédicats, port final dormant. _Provisional ou motif fermé (rien
    d'écrit) ; _TemporalRefused après mutation (unité annulée)."""
    if type(run) is not _Run or run._stage != _ORIGIN or not run._entered or plan is not run._plan \
            or type(plan) is not _Plan or run._provisional is not None:
        raise _RunRefused("émission hors de sa continuation")
    if not all(type(bound) is _Bound and bound.kind == UPPER for bound in upper_bounds):
        raise _RunRefused("bornes F2 invalides")
    touch = plan.touch
    _same_unit(run, db, touch.unit)  # AVANT t0 et toute mutation : plan lié à CETTE unité possédée
    if plan.logged_out:
        return NOT_AUTHORIZED
    status, bounds = _acquisition_bounds(touch.participation_status, touch.campaign_status, touch.activated_at,
                                         touch.window_start_at, touch.window_end_at, touch.close_by_at)
    if status is not None:
        return status
    bounds = bounds + tuple(upper_bounds)
    t0 = _pg_instant(db, T0)  # APRÈS toutes les acquisitions, instruction distincte
    reason = _decide(bounds, t0)
    if reason is not None:
        return reason  # aucune mutation engagée
    branch, visit_bounds = _visit_branch(touch.visit, t0, common.ACTIVITY_SESSION_INACTIVITY)
    _same_unit(run, db, touch.unit)  # immédiatement avant la mutation
    image = sessions._apply_touch(db, touch, branch, t0)
    sessions._touch_image(db, touch, image)  # avant t1 ; SAVEPOINT déjà libéré
    provisional = _Provisional(touch.campaign_id, touch.user_id, image.visit_id, image.interaction_key,
                               image.recorded_at)
    t1 = _pg_instant(db, T1)  # DERNIÈRE instruction SQL de l'unité
    _confirm(bounds + visit_bounds, t0, t1)  # faits ORIGINAUX (jamais la nouvelle échéance)
    _final_port(DORMANT, t0=t0, t1=t1)  # profil local : aucun permis produit
    run._provisional = provisional
    return provisional


def _publish(run: _Run, provisional: _Provisional) -> OriginSnapshot:
    """APRÈS le retour _COMMITTED de la transaction A0 seulement : origine
    confirmée de CETTE exécution, en mémoire, sans SQL ni relecture. Jamais
    enregistrée dans _ISSUED (aucune voie historique ne l'accepte)."""
    if (type(run) is not _Run or run._stage != _ORIGIN or not run._entered or run._origin is not None
            or type(provisional) is not _Provisional or provisional is not run._provisional
            or type(run._plan) is not _Plan or not sessions._unit_ended(run._plan.touch.unit)):
        raise _RunRefused("publication refusée")  # jamais depuis l'unité d'émission encore ouverte
    operation = run._operation
    run._origin = OriginSnapshot(provisional.campaign_id, provisional.user_id, provisional.visit_id,
                                 provisional.interaction_key, provisional.recorded_at, operation.operation_kind,
                                 operation.operation_id)
    run._stage, run._provisional = _PUBLISHED, None
    return run._origin


# ---- A1 / A2 : verrous, faits et image ------------------------------------

@dataclass(frozen=True, slots=True)
class _ScopeFacts:
    """Faits ORIGINAUX des phases A1 / A2, capturés sous K(preuve), P S, C S,
    V S, I S et R X (valeurs seulement)."""
    participation_status: str | None
    campaign_status: str | None
    activated_at: datetime | None
    window_start_at: datetime | None
    window_end_at: datetime | None
    close_by_at: datetime | None
    origin_problem: str | None
    proof: tuple | None  # (id, status, created_at, certified_at, resolved_at, resolution_reason, purge_after_at,
    #                       recorded_event_id, identité)


_PROOF_COLUMNS = ("id", "status", "created_at", "certified_at", "resolved_at", "resolution_reason", "purge_after_at",
                  "recorded_event_id")


def _proof_values(proof) -> tuple | None:
    if proof is None:
        return None
    identity = tuple(getattr(proof, field) for field in ("campaign_id", "user_id", "visit_id", "interaction_key",
                                                         "interaction_kind", "event_type", "surface",
                                                         "source_operation_kind", "source_operation_id"))
    values = tuple(getattr(proof, column) for column in _PROOF_COLUMNS)
    return values[:2] + tuple(_fact(v, required=False) for v in values[2:5]) + values[5:6] + (
        _fact(values[6], required=False), values[7], identity)


def _locked_scope(db, origin: OriginSnapshot, operation: CommittedOperation) -> _ScopeFacts:
    """K(preuve) -> participation S -> campagne S -> visite S -> interaction S
    -> preuve X, puis faits figés. V / I sont préverrouillées AVANT R (FK de
    l'INSERT, protection contre leur purge) et relues sous verrou ; aucune
    première prise de V / I après R."""
    common.lock_identities(db, proof_lock_key(operation))
    participation = _participation(db, origin.campaign_id, origin.user_id, shared_lock=True)
    campaign = campaigns.lock_campaign(db, origin.campaign_id, shared=True) if participation is not None else None
    visit = db.execute(select(ProductActivitySession).where(ProductActivitySession.id == origin.visit_id)
                       .with_for_update(read=True).execution_options(populate_existing=True)).scalar_one_or_none()
    interaction = db.execute(select(ProductActivitySessionInteraction).where(
        ProductActivitySessionInteraction.campaign_id == origin.campaign_id,
        ProductActivitySessionInteraction.user_id == origin.user_id,
        ProductActivitySessionInteraction.interaction_key == origin.interaction_key)
        .with_for_update(read=True).execution_options(populate_existing=True)).scalar_one_or_none()
    proof = _proof_for_update(db, operation)
    problem = None
    if participation is None or campaign is None:
        problem = NOT_AUTHORIZED
    elif visit is None or (visit.campaign_id, visit.user_id) != (origin.campaign_id, origin.user_id):
        problem = VISIT_CONFLICT
    elif interaction is None or interaction.interaction_kind != ACTIVITY:
        problem = ORIGIN_UNVERIFIED
    elif interaction.session_id != origin.visit_id:
        problem = VISIT_CONFLICT
    elif interaction.recorded_at != origin.recorded_at:
        problem = ORIGIN_UNVERIFIED
    return _ScopeFacts(
        None if participation is None else participation.participation_status,
        None if campaign is None else campaign.status,
        None if campaign is None else _fact(campaign.activated_at, required=False),
        None if participation is None else _fact(participation.window_start_at, required=True),
        None if participation is None else _fact(participation.window_end_at, required=True),
        None if campaign is None else _fact(campaign.close_by_at, required=True),
        problem, _proof_values(proof))


def _origin_bounds(scope: _ScopeFacts, origin: OriginSnapshot) -> tuple:
    """(motif ou None, bornes) : origine historiquement admissible (acceptée
    à partir de l'activation, dans [J0, fin de fenêtre) et avant
    close_by_at : ORIGIN_UNVERIFIED sinon, comme read_origin), puis état
    P / C et bornes d'acquisition ; ANCHOR : origine <= t (jamais
    d'antidate)."""
    if scope.origin_problem is not None:
        return scope.origin_problem, ()
    recorded = origin.recorded_at
    if not (scope.activated_at is not None and scope.activated_at <= recorded
            and scope.window_start_at <= recorded < scope.window_end_at and recorded < scope.close_by_at):
        return ORIGIN_UNVERIFIED, ()
    status, bounds = _acquisition_bounds(scope.participation_status, scope.campaign_status, scope.activated_at,
                                         scope.window_start_at, scope.window_end_at, scope.close_by_at)
    if status is not None:
        return status, ()
    return None, bounds + (_Bound("origin_recorded_at", ANCHOR, recorded, CHRONOLOGY),)


def _proof_image(db, expected: tuple) -> None:
    """Relit la preuve écrite AVANT t1 (clé primaire ; la ligne est déjà
    verrouillée ou créée par l'unité) ; refus si elle diffère."""
    table = ProductActivityProof.__table__
    columns = [table.c[name] for name in _PROOF_COLUMNS]
    identity = [table.c[name] for name in ("campaign_id", "user_id", "visit_id", "interaction_key",
                                           "interaction_kind", "event_type", "surface", "source_operation_kind",
                                           "source_operation_id")]
    rows = db.execute(select(*columns, *identity).where(table.c.id == expected[0])).all()
    found = [tuple(row[:len(columns)]) + (tuple(row[len(columns):]),) for row in rows]
    if found != [expected]:
        raise _TemporalRefused(IMAGE, T1)


def _decision_of(values: tuple, *, written: bool, reason=None) -> ProofDecision:
    """ProofDecision construite depuis des VALEURS (aucun accès ORM, donc
    aucun chargement paresseux après t1)."""
    return ProofDecision(values[1], reason if reason is not None else values[5], written, values[0], values[2],
                         values[3])


def _expected_identity(origin: OriginSnapshot, operation: CommittedOperation) -> tuple:
    identity = _identity(origin, operation)
    return tuple(identity[field] for field in ("campaign_id", "user_id", "visit_id", "interaction_key",
                                               "interaction_kind", "event_type", "surface",
                                               "source_operation_kind", "source_operation_id"))


def _mismatch(values: tuple, expected: tuple) -> str | None:
    """Comme _identity_mismatch, sur des valeurs."""
    stored = values[8]
    if stored == expected:
        return None
    if stored[1] != expected[1]:
        return OWNER_CONFLICT
    if stored[0] == expected[0] and stored[2] != expected[2]:
        return VISIT_CONFLICT
    return OPERATION_CONFLICT


# ---- A1 : inscription renforcée ------------------------------------------

def _register_guarded(db, *, run: _Run) -> ProofDecision:
    """W22 renforcé (voir l'en-tête). Origine = celle confirmée de CETTE
    exécution ; nouvel identifiant = candidat de cette tentative, retenu par
    la continuation AVANT l'INSERT."""
    run = _require_run(run, _REGISTRATION)
    unit = _owned_unit(run, db)  # avant toute instruction
    origin, operation = run._origin, run._operation
    scope = _locked_scope(db, origin, operation)
    t0 = _pg_instant(db, T0)
    expected = _expected_identity(origin, operation)
    if scope.proof is not None:
        mismatch = _mismatch(scope.proof, expected)
        # Restitution PURE d'un état existant : aucune date ni garde de création réappliquée.
        return _absent(mismatch) if mismatch is not None else _decision_of(scope.proof, written=False)
    reason, bounds = _origin_bounds(scope, origin)
    if reason is not None:
        return _absent(reason)
    if t0 < origin.recorded_at:
        return _absent(TECHNICAL_UNCERTAINTY)  # horloges incohérentes : causalité non établie (historique)
    reason = _decide(bounds, t0)
    if reason is not None:
        return _absent(reason)
    _same_unit(run, db, unit)  # avant la mutation
    candidate = uuid.uuid4()
    run._candidate = candidate  # retenu AVANT l'INSERT : seul identifiant certifiable ensuite
    identity = _identity(origin, operation)
    proof = ProductActivityProof(id=candidate, status=PENDING, created_at=t0, certified_at=None, resolved_at=None,
                                 recorded_event_id=None, resolution_reason=None, purge_after_at=None, **identity)
    try:
        _write(db, lambda: db.add(proof))
    except IntegrityError as exc:
        if not common.is_unique_violation(exc, SOURCE_OPERATION_UNIQUE):
            raise
        # Défense finale (écrivain hors service) : relecture PURE de la même identité, au rang R ;
        # jamais un écrasement, jamais une suite mutante sur le gagnant.
        run._candidate = None
        winner = _proof_values(_proof_for_update(db, operation))
        if winner is None:
            raise
        mismatch = _mismatch(winner, expected)
        return _absent(mismatch) if mismatch is not None else _decision_of(winner, written=False)
    values = (candidate, PENDING, t0, None, None, None, None, None, expected)
    _proof_image(db, values)
    decision = _decision_of(values, written=True)
    t1 = _pg_instant(db, T1)  # DERNIÈRE instruction SQL de l'unité
    _confirm(bounds, t0, t1)
    _final_port(DORMANT, t0=t0, t1=t1)
    return decision


# ---- A2 : certification renforcée ----------------------------------------

def _certify_guarded(db, *, run: _Run, proof_id: uuid.UUID) -> ProofDecision:
    """W23 renforcé (voir l'en-tête) : MÊME identifiant (candidat de cette
    exécution, exigé égal à `proof_id`), même origine, mêmes bornes
    originales."""
    if type(run) is not _Run or run._candidate is None or proof_id != run._candidate:
        raise _RunRefused("identifiant étranger à cette inscription")
    run = _require_run(run, _CERTIFICATION)
    unit = _owned_unit(run, db)  # avant toute instruction
    origin, operation = run._origin, run._operation
    scope = _locked_scope(db, origin, operation)
    t0 = _pg_instant(db, T0)
    if scope.proof is None:
        return _absent(TECHNICAL_UNCERTAINTY)  # rien n'est créé ici
    stored = scope.proof
    mismatch = _mismatch(stored, _expected_identity(origin, operation))
    if mismatch is not None or stored[0] != proof_id:
        return _absent(mismatch or OPERATION_CONFLICT)
    if stored[1] != PENDING:
        return _decision_of(stored, written=False)  # certified : idempotent ; résolue : jamais ressuscitée
    created_at = stored[2]
    if not (origin.recorded_at <= created_at <= t0):
        return _decision_of(stored, written=False, reason=TECHNICAL_UNCERTAINTY)  # aucune date inventée
    chronology = (_Bound("origin_recorded_at", ANCHOR, origin.recorded_at, CHRONOLOGY),
                  _Bound("proof_created_at", ANCHOR, created_at, CHRONOLOGY))
    reason, bounds = _origin_bounds(scope, origin)
    if reason is None:
        reason = _decide(bounds, t0)
    if reason is not None:
        # Rejet historique ADMISSIBLE à t0 : motif terminal fermé établi à t0, chronologie établie ;
        # la borne haute franchie n'est pas réappliquée à une résolution dont elle est le motif.
        values = (proof_id, REJECTED, created_at, stored[3], t0, reason, t0 + REGISTRY_RETENTION, None, stored[8])

        def apply():
            row = db.get(ProductActivityProof, proof_id)
            _resolve(row, REJECTED, reason, t0)
        final = chronology
    else:
        values = (proof_id, CERTIFIED, created_at, t0, None, None, None, None, stored[8])

        def apply():
            row = db.get(ProductActivityProof, proof_id)
            row.status = CERTIFIED
            row.certified_at = t0
        final = chronology + bounds
    _same_unit(run, db, unit)  # avant la mutation
    _write(db, apply)
    _proof_image(db, values)
    decision = _decision_of(values, written=True)
    t1 = _pg_instant(db, T1)  # DERNIÈRE instruction SQL de l'unité
    _confirm(final, t0, t1)
    if values[1] == REJECTED:
        # Même branche, même motif à t1 (faits originaux immuables sous verrous, t1 >= t0).
        again, again_bounds = _origin_bounds(scope, origin)
        if (again or _decide(again_bounds, t1)) != reason:
            raise _TemporalRefused(reason, T1)
    _final_port(DORMANT, t0=t0, t1=t1)
    return decision
