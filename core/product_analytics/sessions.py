"""Sessions d'activité produit (visites) des participants (V0-T08 Lot 2B-1)
— DORMANTES.

Tables product_activity_sessions et product_activity_session_interactions
(migration 0023). DISTINCTES des sessions d'authentification F2 : aucune
lecture d'oryx_sessions, aucune durée commune (15 jours absolus côté F2 ;
30 minutes d'inactivité ici), aucune FK. Aucune route, aucun raccordement ;
aucun événement n'est écrit ici (session_started et activités métier :
sous-lot 2B-2).

Règles
------

- Identité : user_id est celui du principal F2 authentifié (précondition du
  futur raccordement) ; un même utilisateur garde la même identité sur
  tous ses appareils — le service ne crée jamais d'utilisateur.
- Environnement de navigation : environment_key, UUID opaque propre à un
  environnement (profil de navigateur), partagé par ses onglets et ses
  rafraîchissements. Seule son empreinte SHA-256 est stockée
  (environment_digest). Deux environnements réellement distincts ont des
  visites distinctes ; plusieurs onglets ou un rafraîchissement du même
  environnement prolongent la MÊME visite. La source de cette clé (cookie
  serveur dédié, par exemple) est un choix du raccordement 2B-2 ; une clé
  fournie par le client ne peut qu'augmenter le nombre de visites de son
  propre titulaire, jamais changer d'utilisateur.
- Horloge : toutes les décisions (ouverture, prolongation, expiration,
  clôture, finalisation) utilisent l'horloge serveur lue APRÈS les verrous ;
  l'appelant ne fournit aucune date.
- Inactivité : une session est vivante sur [last_activity_at,
  last_activity_at + 30 min) (idle_expires_at, imposé en base). Une
  interaction NOUVELLE strictement avant idle_expires_at la prolonge ; à
  idle_expires_at ou après, la visite est finalisée ('inactivity') et une
  nouvelle visite s'ouvre.
- Observation : ouverture et prolongation seulement si la participation est
  enrolled, la campagne active et avant close_by_at, et maintenant dans
  [window_start_at, window_end_at). Après J+12 : refus, aucune session
  ouverte ni prolongée (last_activity_at < window_end_at toujours).
- Rejeu (révision R1 de l'audit) : chaque clé d'interaction ACCEPTÉE est
  inscrite dans product_activity_session_interactions (PK par
  participation), dans le même SAVEPOINT que l'effet qu'elle produit. Tout
  rejeu d'une clé déjà acceptée — la plus récente, une plus ancienne, avant
  ou après l'expiration, ou concurrent — renvoie la visite d'origine sans
  AUCUNE écriture : ni nouvelle visite, ni prolongation, ni clôture. Une clé
  rejouée dans un autre environnement, ou avec un autre type (activité /
  clôture), lève ActivitySessionConflict. Une interaction refusée (hors
  observation) n'est pas inscrite : son rejeu est jugé à nouveau, avec la
  même règle d'observation, et ne peut donc rien créer après J+12.
- Clôture volontaire (déconnexion) : close_activity_session clôt la visite
  ouverte de CET environnement ('logout', finalized_at = maintenant, avant
  l'expiration), sans modifier last_activity_at, la participation ni aucune
  autre visite. Si la visite était déjà expirée, elle est finalisée comme
  'inactivity'. La clé de clôture est inscrite (même sans visite ouverte) :
  son rejeu ne clôt jamais une visite ouverte plus tard. Une déconnexion et
  une interaction concurrentes du même environnement sont sérialisées.
- Fermeture brutale du navigateur : aucune interaction n'arrive ; la session
  reste ouverte jusqu'à finalize_idle_sessions (ou jusqu'à la prochaine
  interaction du même environnement), qui pose finalized_at sans rien
  inventer : la durée de la visite reste [opened_at, last_activity_at].
  Aucun événement n'est créé.

Concurrence : verrous consultatifs (environnement de la participation, clé
d'interaction) puis participation et campagne en partage, puis session
ouverte FOR UPDATE. Toute mutation a lieu À L'INTÉRIEUR d'un SAVEPOINT
(begin_nested() vide d'abord les changements en attente de la Session : une
mutation faite avant lui serait écrite hors SAVEPOINT) ; une violation de
contrainte annule ce seul SAVEPOINT et laisse la transaction de l'appelant
utilisable. Index unique partiel (une session ouverte par environnement) et
PK du registre : défense finale (-> ActivitySessionConflict). Jamais de
commit() ni de rollback() de la transaction de l'appelant.

Conservation : les lignes du registre ne contiennent qu'une clé aléatoire,
son type, l'empreinte d'environnement, la session et un instant serveur ;
elles suivent la conservation de leur participation (purge : lot 2C).

V0-T08/A2 (W16, sous-chemin PRIVÉ consommé uniquement par l'émission A0 du
registre des preuves, elle-même composée par le pont B dormant) :
_prepare_touch / _apply_touch / _touch_image. Ils ne remplacent rien :
touch_activity_session, close_activity_session, finalize_idle_sessions et
les contrats attempt_* gardent leurs signatures, leur horloge historique et
leurs résultats. Le sous-chemin privé :

- prépare SOUS VERROUS (mêmes clés K et même ordre que _lock : K(env, clé)
  triées, participation FOR SHARE, campagne FOR SHARE, visite ouverte FOR
  UPDATE) et fige les faits ORIGINAUX par valeur (_TouchFacts), sans flush
  ni écriture ; une clé déjà vue (même exacte) n'est jamais une interaction
  neuve ;
- applique à l'instant PostgreSQL t0 lu par son appelant (jamais
  common.utcnow) la SEULE branche décidée par la garde temporelle
  (core._activity_temporal) : visite absente (ouverture), continuable
  (prolongation : opened_at et identité conservés), expirée (clôture
  'inactivity' de l'ancienne, flush, nouvelle visite) ; puis l'interaction
  neuve à t0 ; mutations et flush dans un SAVEPOINT libéré avant t1 ;
- relit l'image écrite (lecture par clé primaire, sans verrou nouveau)
  avant t1 ; toute divergence refuse (_TemporalRefused, motif IMAGE).

Liaison à l'unité (audit PR #262, B02) : les faits préparés portent la
liaison PRIVÉE (_Unit) de la Session et de sa transaction racine ACTIVE où
ils ont été capturés. _apply_touch, _held_visit et _touch_image exigent,
AVANT toute instruction ou mutation, la MÊME Session et la MÊME transaction
racine encore active ; sinon _UnitRefused, sans SQL. La qualification de
l'unité A1 propriétaire est exigée par l'appelant (registre des preuves,
contrôle fourni par le pont) avant la préparation et avant l'application ;
ce module n'importe ni A1 ni le pont et ne crée aucune autorité.
"""
import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from core.models import (
    ProductActivitySession,
    ProductActivitySessionInteraction,
    ProductCampaign,
    ProductCampaignParticipant,
)
from core._activity_temporal import (
    IMAGE,
    T1,
    VISIT_ABSENT,
    VISIT_BRANCHES,
    VISIT_CONTINUE,
    VISIT_EXPIRED,
    _fact,
    _TemporalRefused,
    _VisitFacts,
)
from core.product_analytics import campaigns, common
from core.product_analytics.common import (
    ACTIVE,
    ACTIVITY_SESSION_INACTIVITY,
    ENROLLED,
    ActivitySessionConflict,
    ActivitySessionRefused,
    ProductAnalyticsError,
)

ENVIRONMENT_DIGEST_NAMESPACE = b"oryx-v0t08-activity-environment-v1\x00"
OPEN_ENVIRONMENT_UNIQUE = "uq_product_activity_sessions_open_environment"
INTERACTION_PRIMARY_KEY = "product_activity_session_interactions_pkey"

INACTIVITY, LOGOUT = "inactivity", "logout"
END_REASONS = (INACTIVITY, LOGOUT)
ACTIVITY, CLOSE = "activity", "close"
INTERACTION_KINDS = (ACTIVITY, CLOSE)

OPENED, CONTINUED, REPLAYED = "opened", "continued", "replayed"
TOUCH_OUTCOMES = (OPENED, CONTINUED, REPLAYED)
CLOSED, EXPIRED, NO_OPEN_SESSION = "closed", "expired", "no_open_session"
CLOSE_OUTCOMES = (CLOSED, EXPIRED, NO_OPEN_SESSION, REPLAYED)
REFUSED, CONFLICT, FAILED = "refused", "conflict", "failed"
ATTEMPT_STATUSES = TOUCH_OUTCOMES + (CLOSED, EXPIRED, NO_OPEN_SESSION, REFUSED, CONFLICT, FAILED)


def environment_digest(environment_key: uuid.UUID) -> str:
    """Empreinte stockée de la clé d'environnement (jamais la clé brute)."""
    common.require_uuid(environment_key, "environment_key")
    return hashlib.sha256(ENVIRONMENT_DIGEST_NAMESPACE + environment_key.bytes).hexdigest()


@dataclass(frozen=True)
class SessionTouch:
    """session : la visite courante (ou d'origine, pour un rejeu) ; outcome :
    TOUCH_OUTCOMES ; finalized : session expirée du même environnement
    finalisée par cet appel."""
    session: ProductActivitySession
    outcome: str
    finalized: ProductActivitySession | None = None


@dataclass(frozen=True)
class SessionClose:
    """outcome : CLOSE_OUTCOMES ; session : visite clôturée ou finalisée
    (None si aucune visite n'était ouverte dans cet environnement)."""
    outcome: str
    session: ProductActivitySession | None = None


def _require_observable(participation: ProductCampaignParticipant, campaign: ProductCampaign, now: datetime) -> None:
    if participation.participation_status != ENROLLED:
        raise ActivitySessionRefused("participation inactive", reason="participation_inactive")
    if campaign.status != ACTIVE:
        raise ActivitySessionRefused(f"campagne à l'état {campaign.status}", reason="campaign_not_active")
    if now >= campaign.close_by_at:
        raise ActivitySessionRefused("échéance close_by_at atteinte", reason="campaign_closed")
    if now < participation.window_start_at:
        raise ActivitySessionRefused("avant le J0", reason="before_observation")
    if now >= participation.window_end_at:
        raise ActivitySessionRefused("fenêtre d'observation terminée", reason="observation_ended")


def _validate(campaign_id, user_id, environment_key, interaction_key) -> str:
    common.require_uuid(campaign_id, "campaign_id")
    common.require_user_id(user_id)
    digest = environment_digest(environment_key)
    common.require_uuid(interaction_key, "interaction_key")
    return digest


def _lock(db, campaign_id, user_id, digest, interaction_key):
    """Verrous consultatifs (environnement, clé), puis participation et
    campagne en partage (même ordre que les événements 2A). Refus sans
    participation."""
    common.lock_identities(db, common.identity_lock_key("activity_session", campaign_id, user_id, digest),
                           common.identity_lock_key("activity_interaction", campaign_id, user_id, interaction_key))
    enrolled = db.execute(
        select(ProductCampaignParticipant)
        .where(ProductCampaignParticipant.campaign_id == campaign_id, ProductCampaignParticipant.user_id == user_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if enrolled is None:
        raise ActivitySessionRefused("aucune participation à cette campagne", reason="not_participant")
    return enrolled, campaigns.lock_campaign(db, campaign_id, shared=True)


def _accepted(db, campaign_id, user_id, interaction_key, *, kind: str,
              digest: str) -> ProductActivitySessionInteraction | None:
    """Clé déjà acceptée ? Même environnement et même type exigés."""
    seen = db.execute(select(ProductActivitySessionInteraction).where(
        ProductActivitySessionInteraction.campaign_id == campaign_id,
        ProductActivitySessionInteraction.user_id == user_id,
        ProductActivitySessionInteraction.interaction_key == interaction_key)
        .execution_options(populate_existing=True)).scalar_one_or_none()
    if seen is not None and (seen.environment_digest, seen.interaction_kind) != (digest, kind):
        raise ActivitySessionConflict(
            "clé d'interaction déjà utilisée dans un autre environnement ou pour un autre type d'interaction")
    return seen


def _session(db, session_id) -> ProductActivitySession | None:
    if session_id is None:
        return None
    return db.execute(select(ProductActivitySession).where(ProductActivitySession.id == session_id)
                      .execution_options(populate_existing=True)).scalar_one()


def _open_session(db, campaign_id, user_id, digest) -> ProductActivitySession | None:
    return db.execute(select(ProductActivitySession).where(
        ProductActivitySession.campaign_id == campaign_id, ProductActivitySession.user_id == user_id,
        ProductActivitySession.environment_digest == digest, ProductActivitySession.finalized_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)).scalar_one_or_none()


def _write(db, apply) -> None:
    """Mutations ET flush à l'intérieur d'un même SAVEPOINT. Violation
    d'unicité -> ActivitySessionConflict ; toute autre IntegrityError est
    propagée ; dans les deux cas seul le SAVEPOINT est annulé."""
    try:
        with db.begin_nested():
            apply()
            db.flush()
    except IntegrityError as exc:
        for constraint in (OPEN_ENVIRONMENT_UNIQUE, INTERACTION_PRIMARY_KEY):
            if common.is_unique_violation(exc, constraint):
                raise ActivitySessionConflict(f"unicité de session occupée ({constraint})") from None
        raise


def _record(db, *, campaign_id, user_id, interaction_key, kind, digest, session_id, now) -> None:
    db.add(ProductActivitySessionInteraction(
        campaign_id=campaign_id, user_id=user_id, interaction_key=interaction_key, interaction_kind=kind,
        environment_digest=digest, session_id=session_id, recorded_at=now))


def touch_activity_session(
    db,
    *,
    campaign_id: uuid.UUID,
    user_id: str,
    environment_key: uuid.UUID,
    interaction_key: uuid.UUID,
) -> SessionTouch:
    """Interaction d'un participant dans un environnement : ouvre, prolonge
    ou rejoue sa visite. Lève ActivitySessionRefused (rien d'écrit) hors
    observation. Flush sans commit."""
    digest = _validate(campaign_id, user_id, environment_key, interaction_key)
    enrolled, campaign = _lock(db, campaign_id, user_id, digest, interaction_key)
    seen = _accepted(db, campaign_id, user_id, interaction_key, kind=ACTIVITY, digest=digest)
    if seen is not None:
        return SessionTouch(_session(db, seen.session_id), REPLAYED)
    current = _open_session(db, campaign_id, user_id, digest)
    now = common.utcnow()  # après TOUS les verrous
    _require_observable(enrolled, campaign, now)
    record = {"campaign_id": campaign_id, "user_id": user_id, "interaction_key": interaction_key, "kind": ACTIVITY,
              "digest": digest, "now": now}
    if current is not None and now < current.idle_expires_at:
        def extend():
            current.last_activity_at = now
            current.idle_expires_at = now + ACTIVITY_SESSION_INACTIVITY
            _record(db, session_id=current.id, **record)
        _write(db, extend)
        return SessionTouch(current, CONTINUED)
    session = ProductActivitySession(
        id=uuid.uuid4(), campaign_id=campaign_id, user_id=user_id, environment_digest=digest, opened_at=now,
        last_activity_at=now, idle_expires_at=now + ACTIVITY_SESSION_INACTIVITY, finalized_at=None, end_reason=None)

    def reopen():
        if current is not None:  # expirée : finalisée sans aucune activité inventée
            current.finalized_at = now
            current.end_reason = INACTIVITY
            db.flush()  # libère l'index partiel avant l'ouverture
        db.add(session)
        db.flush()
        _record(db, session_id=session.id, **record)
    _write(db, reopen)
    return SessionTouch(session, OPENED, current)


def close_activity_session(
    db,
    *,
    campaign_id: uuid.UUID,
    user_id: str,
    environment_key: uuid.UUID,
    interaction_key: uuid.UUID,
) -> SessionClose:
    """Déconnexion volontaire dans un environnement : clôt sa visite ouverte
    ('logout') sans rien inventer, ou la finalise ('inactivity') si elle
    était déjà expirée. N'exige pas l'observation en cours (aucune activité
    n'est créée) ; exige une participation. Flush sans commit."""
    digest = _validate(campaign_id, user_id, environment_key, interaction_key)
    _lock(db, campaign_id, user_id, digest, interaction_key)
    seen = _accepted(db, campaign_id, user_id, interaction_key, kind=CLOSE, digest=digest)
    if seen is not None:
        return SessionClose(REPLAYED, _session(db, seen.session_id))
    current = _open_session(db, campaign_id, user_id, digest)
    now = common.utcnow()  # après TOUS les verrous
    if current is None:
        outcome = NO_OPEN_SESSION
    elif now < current.idle_expires_at:
        outcome = CLOSED
    else:
        outcome = EXPIRED

    def close():
        if outcome == CLOSED:
            # Jamais avant la dernière activité (horloge serveur monotone attendue).
            current.finalized_at = max(now, current.last_activity_at)
            current.end_reason = LOGOUT
        elif outcome == EXPIRED:
            current.finalized_at = now
            current.end_reason = INACTIVITY
        _record(db, campaign_id=campaign_id, user_id=user_id, interaction_key=interaction_key, kind=CLOSE,
                digest=digest, session_id=current.id if current is not None else None, now=now)
    _write(db, close)
    return SessionClose(outcome, current)


def finalize_idle_sessions(db, *, campaign_id: uuid.UUID) -> list:
    """Finalise ('inactivity') les sessions ouvertes de la campagne dont
    l'inactivité a atteint trente minutes (fermeture brutale du navigateur
    comprise) : finalized_at = maintenant, aucun autre champ modifié, aucun
    événement. Fonctionne aussi après la clôture de la campagne. Retourne
    les sessions finalisées. Flush sans commit."""
    common.require_uuid(campaign_id, "campaign_id")
    candidates = db.execute(
        select(ProductActivitySession)
        .where(ProductActivitySession.campaign_id == campaign_id, ProductActivitySession.finalized_at.is_(None),
               ProductActivitySession.idle_expires_at <= common.utcnow())
        .order_by(ProductActivitySession.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalars().all()
    now = common.utcnow()  # après les verrous : une prolongation concurrente est vue
    finalized = [s for s in candidates if s.finalized_at is None and s.idle_expires_at <= now]
    if finalized:
        def finalize():
            for session in finalized:
                session.finalized_at = now
                session.end_reason = INACTIVITY
        _write(db, finalize)
    return finalized


@dataclass(frozen=True)
class SessionAttempt:
    """Issue d'une interaction ou d'une clôture ; jamais une exception.
    status : ATTEMPT_STATUSES ; reason : raison fermée (refus) ou nom de
    classe d'erreur ; session_id : visite concernée (visit_id futur des
    événements 2B-2)."""
    status: str
    reason: str | None = None
    session_id: uuid.UUID | None = None


def _attempt(db, operation, **kwargs) -> SessionAttempt:
    try:
        with db.begin_nested():
            result = operation(db, **kwargs)
        return SessionAttempt(result.outcome, None, result.session.id if result.session is not None else None)
    except ActivitySessionRefused as exc:
        return SessionAttempt(REFUSED, exc.reason)
    except ProductAnalyticsError as exc:
        return SessionAttempt(CONFLICT, type(exc).__name__)
    except Exception as exc:  # noqa: BLE001 — panne technique : jamais propagée à la requête métier
        return SessionAttempt(FAILED, type(exc).__name__)


def attempt_session_touch(db, *, campaign_id: uuid.UUID, user_id: str, environment_key: uuid.UUID,
                          interaction_key: uuid.UUID) -> SessionAttempt:
    """Contrat non bloquant de touch_activity_session : n'interrompt jamais
    la requête de l'appelant ; toute écriture est isolée dans un SAVEPOINT
    annulé en cas d'échec."""
    return _attempt(db, touch_activity_session, campaign_id=campaign_id, user_id=user_id,
                    environment_key=environment_key, interaction_key=interaction_key)


def attempt_session_close(db, *, campaign_id: uuid.UUID, user_id: str, environment_key: uuid.UUID,
                          interaction_key: uuid.UUID) -> SessionAttempt:
    """Contrat non bloquant de close_activity_session (future déconnexion
    F2, hors périmètre) : n'interrompt jamais la déconnexion."""
    return _attempt(db, close_activity_session, campaign_id=campaign_id, user_id=user_id,
                    environment_key=environment_key, interaction_key=interaction_key)


# --------------------------------------------------------------------------
# V0-T08/A2 — sous-chemin PRIVÉ de la touche (W16), consommé par A0 seulement
# --------------------------------------------------------------------------

class _UnitRefused(ProductAnalyticsError):
    """Faits préparés soumis hors de leur unité (autre Session, transaction
    racine terminée ou remplacée) ou unité sans transaction racine active :
    rien n'est lu ni écrit. Refus de composition, jamais une erreur
    technique réglable."""


class _Unit:
    """Liaison PRIVÉE des faits à l'unité où ils ont été capturés :
    identités d'objets de la Session et de sa transaction racine. Jamais une
    autorité, jamais sérialisée ni copiée."""
    __slots__ = ("session", "root")

    def __init__(self, session, root):
        self.session, self.root = session, root

    def __reduce_ex__(self, protocol):
        raise TypeError("liaison d'unité non sérialisable")

    def __copy__(self):
        raise TypeError("liaison d'unité non copiable")

    def __deepcopy__(self, memo):
        raise TypeError("liaison d'unité non copiable")

    def __repr__(self) -> str:
        return "_Unit(<private>)"


def _root_of(db):
    try:
        root = db.get_transaction()
        active = root is not None and root.parent is None and root.is_active
    except Exception:  # noqa: BLE001 — Session illisible : refus, jamais une autorisation
        return None
    return root if active else None


def _unit_of(db) -> _Unit:
    """Liaison de l'unité COURANTE, sans SQL : transaction racine active
    exigée (jamais ouverte ici)."""
    root = _root_of(db)
    if root is None:
        raise _UnitRefused("aucune unité active")
    return _Unit(db, root)


def _require_unit(db, unit) -> None:
    """Même Session, même transaction racine, toujours active ; sans SQL."""
    if type(unit) is not _Unit or unit.session is not db or _root_of(db) is not unit.root:
        raise _UnitRefused("faits hors de leur unité")


def _unit_ended(unit) -> bool:
    """La transaction racine liée est terminée (COMMIT ou ROLLBACK) ; sans SQL."""
    try:
        return type(unit) is _Unit and not unit.root.is_active
    except Exception:  # noqa: BLE001
        return False


@dataclass(frozen=True, slots=True)
class _TouchFacts:
    """Faits ORIGINAUX d'une touche A0, capturés sous verrous AVANT toute
    mutation : valeurs seulement (aucune référence ORM vivante)."""
    campaign_id: uuid.UUID
    user_id: str
    digest: str
    interaction_key: uuid.UUID
    participation_status: str
    window_start_at: datetime
    window_end_at: datetime
    campaign_status: str
    activated_at: datetime | None
    close_by_at: datetime
    key_seen: bool
    visit: _VisitFacts
    unit: _Unit = field(compare=False, repr=False)  # liaison PRIVÉE à l'unité de capture (B02)

    def __post_init__(self):
        if type(self.unit) is not _Unit:
            raise _UnitRefused("faits sans unité")
        for name in ("window_start_at", "window_end_at", "close_by_at"):
            object.__setattr__(self, name, _fact(getattr(self, name), required=True))
        object.__setattr__(self, "activated_at", _fact(self.activated_at, required=False))


@dataclass(frozen=True, slots=True)
class _TouchImage:
    """Image attendue de la branche appliquée à t0 (valeurs) : visite courante
    et, pour la branche expirée, visite close."""
    branch: str
    visit_id: uuid.UUID
    opened_at: datetime
    last_activity_at: datetime
    idle_expires_at: datetime
    interaction_key: uuid.UUID
    recorded_at: datetime
    closed_visit_id: uuid.UUID | None = None


def _prepare_touch(db, *, campaign_id: uuid.UUID, user_id: str, environment_key: uuid.UUID,
                   interaction_key: uuid.UUID) -> _TouchFacts:
    """Rangs K(env, clé) -> participation FOR SHARE -> campagne FOR SHARE ->
    visite ouverte FOR UPDATE (mêmes clés et même ordre que la touche
    historique), puis faits figés par valeur. Aucune écriture ni flush.
    ActivitySessionRefused('not_participant') sans participation. Les faits
    sont liés à l'unité courante (transaction racine active exigée AVANT
    toute instruction)."""
    unit = _unit_of(db)
    digest = _validate(campaign_id, user_id, environment_key, interaction_key)
    enrolled, campaign = _lock(db, campaign_id, user_id, digest, interaction_key)
    seen = db.execute(select(ProductActivitySessionInteraction.interaction_key).where(
        ProductActivitySessionInteraction.campaign_id == campaign_id,
        ProductActivitySessionInteraction.user_id == user_id,
        ProductActivitySessionInteraction.interaction_key == interaction_key).limit(1)).first() is not None
    current = _open_session(db, campaign_id, user_id, digest)
    visit = _VisitFacts(False) if current is None else _VisitFacts(
        True, current.id, current.opened_at, current.last_activity_at, current.idle_expires_at, current.finalized_at,
        current.end_reason)
    return _TouchFacts(campaign_id, user_id, digest, interaction_key, enrolled.participation_status,
                       enrolled.window_start_at, enrolled.window_end_at, campaign.status, campaign.activated_at,
                       campaign.close_by_at, seen, visit, unit)


def _held_visit(db, facts: _TouchFacts) -> ProductActivitySession:
    """Visite déjà verrouillée par _prepare_touch (carte d'identité de la
    Session : aucune instruction) ; ses valeurs doivent être EXACTEMENT les
    faits originaux."""
    _require_unit(db, getattr(facts, "unit", None))
    visit = db.get(ProductActivitySession, facts.visit.id)
    original = facts.visit
    if (visit is None or (visit.campaign_id, visit.user_id, visit.environment_digest)
            != (facts.campaign_id, facts.user_id, facts.digest)
            or (visit.opened_at, visit.last_activity_at, visit.idle_expires_at, visit.finalized_at, visit.end_reason)
            != (original.opened_at, original.last_activity_at, original.idle_expires_at, original.finalized_at,
                original.end_reason)):
        raise _TemporalRefused(IMAGE, T1)
    return visit


def _apply_touch(db, facts: _TouchFacts, branch: str, t0: datetime) -> _TouchImage:
    """Applique la SEULE branche décidée à t0 (dates écrites = t0 selon le
    contrat 2B-1), dans un SAVEPOINT libéré avant le retour. La décision
    d'admissibilité appartient à l'appelant (garde temporelle)."""
    if type(facts) is not _TouchFacts:
        raise _UnitRefused("faits absents")
    _require_unit(db, facts.unit)  # AVANT toute mutation : même Session, même transaction racine active
    if branch not in VISIT_BRANCHES or facts.key_seen:
        raise _TemporalRefused(IMAGE, T1)
    if (branch == VISIT_ABSENT) is facts.visit.exists:
        raise _TemporalRefused(IMAGE, T1)
    record = {"campaign_id": facts.campaign_id, "user_id": facts.user_id, "interaction_key": facts.interaction_key,
              "kind": ACTIVITY, "digest": facts.digest, "now": t0}
    idle = t0 + ACTIVITY_SESSION_INACTIVITY
    if branch == VISIT_CONTINUE:
        current = _held_visit(db, facts)

        def extend():
            current.last_activity_at = t0
            current.idle_expires_at = idle
            _record(db, session_id=current.id, **record)
        _write(db, extend)
        return _TouchImage(branch, current.id, facts.visit.opened_at, t0, idle, facts.interaction_key, t0)
    current = _held_visit(db, facts) if branch == VISIT_EXPIRED else None
    session = ProductActivitySession(
        id=uuid.uuid4(), campaign_id=facts.campaign_id, user_id=facts.user_id, environment_digest=facts.digest,
        opened_at=t0, last_activity_at=t0, idle_expires_at=idle, finalized_at=None, end_reason=None)

    def reopen():
        if current is not None:  # expirée : finalisée sans aucune activité inventée
            current.finalized_at = t0
            current.end_reason = INACTIVITY
            db.flush()  # libère l'index partiel avant l'ouverture
        db.add(session)
        db.flush()
        _record(db, session_id=session.id, **record)
    _write(db, reopen)
    return _TouchImage(branch, session.id, t0, t0, idle, facts.interaction_key, t0,
                       current.id if current is not None else None)


def _touch_image(db, facts: _TouchFacts, image: _TouchImage) -> None:
    """Relit l'image écrite AVANT t1 (clés primaires, sans verrou nouveau :
    lignes déjà verrouillées ou créées par l'unité) ; refus si elle diffère
    de l'image attendue."""
    _require_unit(db, getattr(facts, "unit", None))
    table, interactions = ProductActivitySession.__table__, ProductActivitySessionInteraction.__table__
    expected = [(image.visit_id, facts.campaign_id, facts.user_id, facts.digest, image.opened_at,
                 image.last_activity_at, image.idle_expires_at, None, None)]
    ids = [image.visit_id]
    if image.closed_visit_id is not None:
        original = facts.visit
        expected.append((image.closed_visit_id, facts.campaign_id, facts.user_id, facts.digest, original.opened_at,
                         original.last_activity_at, original.idle_expires_at, image.recorded_at, INACTIVITY))
        ids.append(image.closed_visit_id)
    columns = (table.c.id, table.c.campaign_id, table.c.user_id, table.c.environment_digest, table.c.opened_at,
               table.c.last_activity_at, table.c.idle_expires_at, table.c.finalized_at, table.c.end_reason)
    found = {row[0]: tuple(row) for row in db.execute(select(*columns).where(table.c.id.in_(ids))).all()}
    interaction = db.execute(select(interactions.c.interaction_kind, interactions.c.environment_digest,
                                    interactions.c.session_id, interactions.c.recorded_at).where(
        interactions.c.campaign_id == facts.campaign_id, interactions.c.user_id == facts.user_id,
        interactions.c.interaction_key == image.interaction_key)).all()
    if ([found.get(identity) for identity in ids] != expected
            or [tuple(row) for row in interaction] != [(ACTIVITY, facts.digest, image.visit_id, image.recorded_at)]):
        raise _TemporalRefused(IMAGE, T1)
