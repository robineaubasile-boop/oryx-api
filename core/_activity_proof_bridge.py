"""Frontière privée F2 -> analytics produit : certification APRÈS COMMIT des
preuves d'utilisation significative (V0-T08 Lot 2B-2, bloc B) — DORMANTE.

UNIQUE module autorisé à consommer la sortie attestée de F2
(AuthorizedTransactionRunner._run_attested) ET à appeler le registre des
preuves (core.product_analytics.proofs). Il n'appartient à aucun des deux
domaines : core.authz_f2 n'importe pas l'analytics, core.product_analytics
n'importe pas F2. AUCUN appelant de production (ni api.py, ni route, ni
worker, ni script ; tests/test_activity_proof_bridge.py) ; aucune variable
d'activation.

run_with_proof_certification(runner, credential, command, *,
analytics_engine, campaign_id) :

L'appelant ne désigne NI utilisateur, NI visite, NI interaction, NI
environnement (audit de la PR #253 : liaison causale interaction ->
opération). Seule la campagne de mesure (configuration serveur) est reçue.

  1. F2 : UN SEUL appel à runner._run_attested(credential, command), sans
     rien capturer ni modifier : son outcome est rendu TEL QUEL (même objet),
     ses exceptions sont celles de run(). Aucune réexécution, jamais. Aucune
     écriture ni lecture analytics avant F2.
  2. Après le retour de F2 (donc après son COMMIT confirmé, seul cas où une
     attestation existe), tout le reste est NON BLOQUANT (toute exception est
     absorbée ici, après le COMMIT métier, jamais dans F2) :
     a. opération établie seulement si : outcome AUTHORIZED, principal
        AuthorizedPrincipal exact, BusinessAttestation exacte, liée au
        principal (propriétaire), à la commande exécutée (nature canonique et
        identifiant canonique : _CERTIFIABLE_COMMANDS) et de qualification
        admise ; new_effect lu sur l'attestation (rejeux et no-op : jamais
        certifiables, aucune écriture analytics, aucune interaction) ;
     a bis. base canonique : la frontière exige que le moteur analytics
        désigne la MÊME base PostgreSQL que le runner F2 (hôte, port, base) ;
        sinon aucune émission (source_unverified) ;
     b. transaction analytics 1 : proofs.open_origin émet l'origine de CETTE
        opération : interaction 'activity' NOUVELLE (clé générée par le
        service), propriétaire = principal.user_id, environnement = la
        session F2 AUTHENTIFIÉE qui a exécuté l'opération
        (principal.session_id, source serveur de environment_key choisie par
        ce raccordement : contrat 2B-1), visite déterminée par le service
        2B-1. Une interaction ancienne, d'un autre appareil ou d'une autre
        session ne peut donc jamais être l'origine ; un environnement dont la
        déconnexion 2B-1 est inscrite n'est jamais rouvert (vérification
        sous le verrou d'environnement de 2B-1 : absent / not_authorized) ;
        PUIS, dans la MÊME transaction et en DERNIER verrou (arbitrage du
        fondateur, option A, exception nominative) : lecture minimale de la
        session F2 canonique (oryx_sessions, id = principal.session_id) FOR
        SHARE ; propriétaire = principal, statut 'active', non révoquée, et
        horloge PostgreSQL < absolute_expires_at (lue après le verrou ;
        l'égalité refuse, comme le runner). Sinon l'émission ENTIÈRE est
        annulée (ROLLBACK : ni interaction, ni visite, ni prolongation) :
        révoquée ou expirée -> not_authorized ; absente, d'un autre
        propriétaire ou incohérente -> source_unverified. Le verrou partagé
        est gardé jusqu'au COMMIT de l'émission : une révocation F2
        (revoke_session, FOR UPDATE sur la même ligne) committée avant est
        vue, une révocation en cours est attendue puis vue, une révocation
        postérieure attend ce COMMIT (l'interaction émise reste
        historiquement valide). Contrôle de non-révocation seulement : ni
        authentification, ni secret, ni génération, ni écriture F2 ;
     c. transaction analytics 2 : proofs.register_pending (seule l'origine
        émise en b, liée à cette opération, est acceptée) ;
     d. transaction analytics 3 : proofs.certify_pending (certified_at =
        horloge PostgreSQL lue après les verrous, après le COMMIT F2 et après
        les transactions 1 et 2) ;
     e. certification en échec ou COMMIT analytics incertain : transaction 4,
        proofs.settle (relecture sous verrou de la MÊME preuve : certified
        constatée, pending -> indeterminate) ; si elle échoue aussi, l'issue
        reste inconnue (UNKNOWN) et rien n'est prétendu.

Aucun événement définitif, aucune attribution (bloc C). Journaux : états et
motifs FERMÉS seulement (aucun identifiant, aucun propriétaire, aucun
contenu, aucun secret).

V0-T08/A1 (A1-T01 à A1-T03, A1-T05 ; corrections R01, R02, R03, R05) :

- toutes les vérifications analytics, y compris le refus STATIQUE du moteur
  (core._activity_transactions._require_engine : moteur inadmissible ->
  ABSENT / source_unverified, comme une autre base), restent APRÈS le
  retour de F2 et la vérification d'une nouvelle attestation admissible ;
  refus, rejeu, no-op, COMMIT F2 incertain : aucune connexion analytics ;
- chaque transaction analytics (1 à 4) est une unité possédée et qualifiée
  séparément (voir _transaction) ; aucune reprise sur une autre connexion ;
- disposition A2 PRIVÉE (R03), enregistrée au point d'appel effectif de
  proofs.certify_pending : seule une tentative admissible (erreur technique
  ordinaire sous propriété établie et rollback ou neutralisation sûrs, ou
  COMMIT incertain après contrôles finaux valides) permet le règlement
  historique de la MÊME preuve, dans une NOUVELLE transaction qualifiée ;
  service jamais atteint, refus de garde, propriété perdue, état ORM
  interdit ou cause indéterminée : aucun règlement, issue UNKNOWN ;
- R05 : un COMMIT incertain reste incertain (jamais un rollback présumé) ;
  toute suite MUTANTE sur la même preuve (certification après inscription
  incertaine, règlement après certification incertaine) exige en plus que
  la connexion de la tentative soit CONSTATÉE écartée (fermée) ; sinon,
  tentative non classable, aucune suite mutante, issue UNKNOWN. Les
  restitutions non mutantes (written=False) restent historiques ;
- e. ci-dessus s'entend donc sous R03 ; aucun nouvel état public, aucun
  nouveau motif, aucune capacité ni autorité (G/M/W, capacité nominative :
  lots ultérieurs) ;
- le contrôle d'URL (a bis) n'est qu'un filtre négatif historique, jamais
  une preuve d'identité physique (A1-T05, transfert B4).

V0-T08/A2 (gardes temporelles, refus des effets tardifs ; spécification
locale A2 V1.1, R01 à R06) — remplace b. à e. ci-dessus par le parcours
renforcé, sans nouveau point d'entrée ni changement F2 :

- continuation PRIVÉE (proofs._Run) créée après la vérification d'une
  nouvelle attestation admissible, liée par identité d'objet à CETTE sortie
  attestée ; chaque phase consomme son droit une seule fois ; fermée en fin
  d'exécution (finally), quoi qu'il arrive ;
- b'. A0 : proofs._prepare_origin (K(env, clé neuve), déconnexion constatée
  sous K, participation S, campagne S, visite X), PUIS la session F2 FOR
  SHARE (_capture_f2_session : faits figés, verrou gardé jusqu'à la fin de
  l'unité ; décision PURE _f2_session_refusal ; échéance absolue passée par
  valeur comme borne haute STRICTE à t0 et à t1), PUIS proofs._emit_origin
  (t0, une seule branche, touche privée, image, t1). Le verrou F2 précède
  désormais t0 et toute mutation (il n'est plus pris après la touche).
  L'origine n'est PUBLIÉE (proofs._publish, en mémoire, sans SQL) qu'après
  le retour _COMMITTED ; _FAILED, _DISCARDED, _UNCERTAIN ou refus : aucune
  origine, même si visite et interaction sont durables ;
- c'. A1 : proofs._register_guarded (V / I FOR SHARE avant R ; t0 ; t1) ;
  seule une inscription ÉCRITE par cette tentative, sur le candidat
  d'identifiant de cette exécution, ouvre la certification ; une preuve
  préexistante exacte ou le gagnant d'une collision n'est qu'une
  restitution ;
- d'. A2 : proofs._certify_guarded sur ce MÊME identifiant ;
- e'. A3 : proofs.settle historique, inchangé, sous les dispositions A1 ;
- un refus de garde temporelle (core._activity_temporal._TemporalRefused :
  borne franchie à t1, horloge indisponible ou en recul, chronologie ou
  image incohérente) est reconnu NOMINATIVEMENT par _transaction avant tout
  COMMIT : unité entière annulée (nettoyage A1 avec refused=True),
  disposition A2_GUARD_REFUSED, aucun règlement, aucune autre branche,
  aucune nouvelle tentative ; jamais converti en _NotOwned ni en erreur
  technique réglable.

Corrections de l'audit de la PR #262 :

- B01 (R03 / R04) : un refus de continuation (proofs._RunRefused :
  continuation absente, étrangère, fermée, droit déjà consommé, identifiant
  étranger) ou de liaison d'unité (proofs._UnitRefused) dans un service
  invoqué n'est JAMAIS une tentative admissible : il est reconnu
  NOMINATIVEMENT par _guard_refused, comme _NotOwned et _TemporalRefused
  (disposition A2_GUARD_REFUSED, unité annulée et écartée, aucun
  règlement), sans être converti en _NotOwned. Les erreurs SQL ordinaires
  et les COMMIT incertains admissibles gardent leur classification ;
- B02 (R01 / R03 / R05) : la continuation reçoit à sa création le contrôle
  SANS SQL de l'unité A1 propriétaire qualifiée (_seal, mécanisme A1
  existant, inchangé) ; les sous-chemins renforcés l'exigent à l'entrée et
  avant toute mutation, et lient leurs faits à la même Session et à la
  même transaction racine active (voir core.product_analytics.proofs).
"""
import logging
import uuid
from dataclasses import dataclass
from types import MappingProxyType

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.authz_f2 import attestations as att
from core.authz_f2 import commands as c
from core.authz_f2.principal import AuthorizedPrincipal
from core.authz_f2.runner import AUTHORIZED, AttestedOutcome, AuthorizedTransactionRunner
from core._activity_temporal import UPPER, _Bound, _TemporalRefused
from core._activity_transactions import (_NEUTRALIZED, _RELEASED, _ROLLED_BACK, _UNESTABLISHED, _NotOwned,
                                         _discard_unit, _neutralize_unit, _open, _owned, _release, _require_engine,
                                         _seal)
from core.product_analytics import proofs

logger = logging.getLogger("oryx.activity_proofs")

# Commande F2 exécutée -> (nature canonique, attribut de l'identifiant
# canonique). Égal au registre attesté de F2 (testé), jamais
# portfolio_write ni assistant_delivery.
_CERTIFIABLE_COMMANDS = MappingProxyType({
    c.AcknowledgeDecryptageDelivery: (att.DECRYPTAGE_DELIVERY_ACK, "assistant_turn_id"),
    c.CreatePortfolioPosition: (att.PORTFOLIO_CREATE, "operation_id"),
    c.ReplacePortfolioPosition: (att.PORTFOLIO_UPDATE, "operation_id"),
    c.DeletePortfolioPosition: (att.PORTFOLIO_DELETE, "operation_id"),
})

# Lecture minimale de la session F2 canonique (exception nominative,
# arbitrage du fondateur, option A du § 5.4) : colonnes de non-révocation
# seulement, jamais secret, empreinte, génération ni écriture. FOR SHARE :
# sérialisée avec revoke_session (FOR UPDATE sur la même ligne).
_F2_SESSION_STATUS = sa.text("SELECT user_id, status, revoked_at, absolute_expires_at FROM oryx_sessions "
                             "WHERE id = :session_id FOR SHARE")
_F2_ACTIVE, _F2_REVOKED = "active", "revoked"

# Garde-fous de chaque transaction analytics (SET LOCAL).
ANALYTICS_GUARDS = ("SET TRANSACTION ISOLATION LEVEL READ COMMITTED", "SET LOCAL lock_timeout = '2s'",
                    "SET LOCAL statement_timeout = '5s'")

# Issue d'une transaction analytics.
_COMMITTED, _FAILED, _UNCERTAIN, _DISCARDED = "committed", "failed", "uncertain", "discarded"


class _Discard(Exception):
    """Levée par un travail analytics pour ANNULER sa transaction (ROLLBACK)
    en rendant une valeur fermée."""

    def __init__(self, value):
        super().__init__("transaction analytics annulée")
        self.value = value

# État rendu quand aucune lecture fiable ne permet de conclure.
UNKNOWN = "unknown"
REPORT_STATES = proofs.DECISION_STATES + (UNKNOWN,)


@dataclass(frozen=True, slots=True)
class ProofReport:
    """Issue de la mesure (jamais une condition de l'opération) : state
    REPORT_STATES (état de la preuve de cette origine après l'appel, ABSENT
    si aucune, UNKNOWN si rien n'a pu être établi) ; reason : motif fermé
    (proofs.RESOLUTION_REASONS) ou None."""
    state: str
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class CertifiedRun:
    """outcome : EXACTEMENT l'AuthorizationOutcome rendu par F2 ; proof :
    ProofReport."""
    outcome: object
    proof: ProofReport


# Disposition A2 (R03) : métadonnée PRIVÉE d'une tentative locale, jamais
# persistée, jamais exposée ni transmise hors de cette frontière, jamais une
# capacité ou une autorité (G/M/W et capacité nominative : lots ultérieurs).
A2_NOT_REACHED = "not_reached"  # service jamais invoqué (refus moteur, ouverture, SET, qualification)
A2_GUARD_REFUSED = "guard_refused"  # garde finale refusée, propriété perdue, état interdit (même après invocation)
A2_TECHNICAL_FAILURE = "technical_failure"  # invoqué, erreur technique ordinaire, propriété et rollback sûrs
A2_COMMITTED = "committed"  # contrôles finaux valides, COMMIT confirmé
A2_COMMIT_UNCERTAIN = "commit_uncertain"  # contrôles finaux valides, COMMIT non confirmé, connexion CONSTATÉE écartée
A2_UNCLASSIFIABLE = "unclassifiable"  # cause, propriété, progression ou nettoyage insuffisamment établis
A2_DISPOSITIONS = (A2_NOT_REACHED, A2_GUARD_REFUSED, A2_TECHNICAL_FAILURE, A2_COMMITTED, A2_COMMIT_UNCERTAIN,
                   A2_UNCLASSIFIABLE)
# Seules dispositions qui permettent le règlement historique de la MÊME preuve
# (dans une NOUVELLE transaction qualifiée) ; nécessaires, jamais suffisantes
# dans la composition cible (B4).
_SETTLEABLE = (A2_TECHNICAL_FAILURE, A2_COMMIT_UNCERTAIN)


class _Attempt:
    """Progression d'UNE transaction analytics du pont. `reached` est
    enregistré AU POINT D'APPEL EFFECTIF du service (invoke), jamais à la
    construction du travail ni à l'ouverture de la transaction. `cleanup` :
    issue du nettoyage avant ou au COMMIT (rollback confirmé, neutralisation
    établie ou non) ; `released` : issue de la libération, CONSTATÉE
    (core._activity_transactions._release)."""
    __slots__ = ("reached", "refused", "intact", "cleanup", "released", "sealed", "disposition")

    def __init__(self):
        self.reached = self.refused = self.intact = self.sealed = False
        self.cleanup = self.released = None
        self.disposition = A2_UNCLASSIFIABLE

    def discarded(self) -> bool:
        """COMMIT non confirmé : la connexion de la tentative est CONSTATÉE
        écartée (fermée) après sa libération. Ne dit RIEN du COMMIT lui-même
        (ni effectué, ni absent) ; condition nécessaire de toute suite
        mutante sur la même preuve (R05)."""
        return self.cleanup in (_NEUTRALIZED, _UNESTABLISHED) and self.released == _NEUTRALIZED

    def invoke(self, service, db, **arguments):
        self.reached = True
        return service(db, **arguments)


def _disposition(attempt, status) -> str:
    if not attempt.reached:
        return A2_NOT_REACHED
    if status == _COMMITTED and attempt.sealed:
        return A2_COMMITTED
    if status == _UNCERTAIN and attempt.sealed:
        # Panne pendant le COMMIT après contrôles valides : le COMMIT RESTE incertain (jamais un rollback
        # présumé). L'admissibilité d'une suite mutante (A3) est distincte : elle exige en plus la
        # neutralisation CONSTATÉE de la connexion ; sinon, tentative non classable, aucun règlement.
        return A2_COMMIT_UNCERTAIN if attempt.discarded() else A2_UNCLASSIFIABLE
    if attempt.refused or (status == _FAILED and not attempt.intact):
        return A2_GUARD_REFUSED
    if (status == _FAILED and attempt.cleanup in (_ROLLED_BACK, _NEUTRALIZED)
            and attempt.released in (_RELEASED, _NEUTRALIZED)):
        return A2_TECHNICAL_FAILURE  # erreur SQL ordinaire (deadlock, INERROR...) : pas une substitution
    return A2_UNCLASSIFIABLE  # dont : libération non établie après un rollback ou une neutralisation


def _guard_refused(error) -> bool:
    """Refus de garde reconnus NOMINATIVEMENT (type exact, jamais une
    sous-classe ni un motif textuel) : propriété A1 (_NotOwned), garde
    temporelle (_TemporalRefused), continuation (_RunRefused) et liaison
    d'unité (_UnitRefused). Jamais une erreur technique réglable."""
    return type(error) in (_NotOwned, _TemporalRefused, proofs._RunRefused, proofs._UnitRefused)


def _transaction(engine, work, attempt=None):
    """(issue, valeur) d'une transaction analytics DISTINCTE de F2. Jamais
    d'exception : _FAILED (rien committé), _DISCARDED (annulée par le travail
    lui-même, rien committé ; valeur de _Discard), _UNCERTAIN (COMMIT envoyé,
    issue inconnue ; la valeur est celle calculée avant le COMMIT),
    _COMMITTED.

    V0-T08/A1 : mêmes gardes que les chemins 2C gardés — refus statique du
    moteur, ouverture AVANT le premier SET (Session neuve, connexion acquise
    en propre, statut libpq initial IDLE, identités capturées), travail
    gardé (_owned : INTRANS, qualification serveur, contrôle de sortie),
    scellé SANS SQL immédiatement avant le COMMIT ; tout refus de garde,
    rollback non confirmé, COMMIT non confirmé ou échec de fermeture écarte
    la connexion possédée (R05). `attempt` (privé) reçoit la disposition
    A2 de la tentative (R03)."""
    attempt = _Attempt() if attempt is None else attempt
    try:
        _require_engine(engine)  # après F2 seulement (point 2 de l'en-tête)
        session = Session(bind=engine, autoflush=False, expire_on_commit=False)
    except Exception:  # noqa: BLE001 — moteur inutilisable ou inadmissible
        attempt.disposition = _disposition(attempt, _FAILED)
        return _FAILED, None
    status, value = _FAILED, None
    try:
        try:
            _open(session, engine)  # R01 : avant le premier SET
            for guard in ANALYTICS_GUARDS:
                session.execute(sa.text(guard))
            value = _owned(work)(session)
            _seal(session)  # immédiatement avant COMMIT, sans SQL ni flush correctif
            attempt.sealed = True
        except _Discard as discard:  # refus : rien n'est committé (aucun COMMIT envoyé)
            attempt.intact, attempt.cleanup = _discard_unit(session, refused=False)
            if attempt.intact and attempt.cleanup in (_ROLLED_BACK, _NEUTRALIZED):
                status, value = _DISCARDED, discard.value
            return status, value  # propriété ou nettoyage non établis : _FAILED, jamais un refus présumé
        except Exception as error:  # noqa: BLE001 — rien n'est committé
            # A2 (R04, B01) : un refus de garde temporelle, de continuation ou de liaison d'unité est reconnu
            # NOMINATIVEMENT, comme un refus de garde A1, jamais comme une perte de propriété ni une erreur
            # technique réglable.
            attempt.refused = _guard_refused(error)
            attempt.intact, attempt.cleanup = _discard_unit(session, refused=attempt.refused)
            value = None
            return status, value
        try:
            session.commit()
        except Exception:  # noqa: BLE001 — confirmation perdue : jamais présumée
            # État douteux : connexion écartée, jamais rendue saine au pool ; l'issue de la
            # neutralisation est PROPAGÉE (jamais présumée), le COMMIT reste incertain.
            attempt.cleanup = _NEUTRALIZED if _neutralize_unit(session) else _UNESTABLISHED
            status = _UNCERTAIN
            return status, value
        status = _COMMITTED
        return status, value
    finally:
        attempt.released = _release(session)  # constatée ; un COMMIT confirmé le reste malgré un échec
        attempt.disposition = _disposition(attempt, status)


def _committed_operation(command, attested) -> tuple:
    """(proofs.CommittedOperation, None) ou (None, motif) depuis la SEULE
    sortie attestée de F2 ; ne lève jamais."""
    try:
        if type(attested) is not AttestedOutcome:
            return None, proofs.SOURCE_UNVERIFIED
        outcome, attestation = attested.outcome, attested.attestation
        expected = _CERTIFIABLE_COMMANDS.get(type(command))
        if outcome.status != AUTHORIZED or expected is None or type(attestation) is not att.BusinessAttestation:
            return None, proofs.SOURCE_UNVERIFIED  # refus, rollback, COMMIT incertain, aucune attestation
        principal = outcome.principal
        operation_id = getattr(command, expected[1])
        if (type(principal) is not AuthorizedPrincipal or type(operation_id) is not uuid.UUID
                or attestation.owner_user_id != principal.user_id or attestation.operation != expected[0]
                or attestation.operation_id != operation_id
                or attestation.qualification not in att.ADMISSIBLE[attestation.operation]):
            return None, proofs.SOURCE_UNVERIFIED
        return proofs.CommittedOperation(principal.user_id, attestation.operation, operation_id,
                                         attestation.qualification in att.NEW_EFFECTS), None
    except Exception:  # noqa: BLE001
        return None, proofs.SOURCE_UNVERIFIED


def _report(decision) -> ProofReport:
    return ProofReport(decision.state, decision.reason)


def _same_canonical_database(runner, engine) -> bool:
    """Le moteur analytics désigne-t-il la MÊME base PostgreSQL que le runner
    F2 (hôte, port, nom de base) ? Lecture seule de la configuration ;
    jamais d'exception (doute : non).

    V0-T08/A1 (A1-T05) : filtre NÉGATIF historique par URL, conservé pour
    compatibilité ; il n'a AUCUNE valeur probante d'identité physique ni de
    domaine de verrouillage (une URL identique ne prouve pas le même
    primaire, la même époque ni le même routage futur). Aucune composition
    B4 ne pourra reposer sur lui : B4 consommera une composition canonique
    et la preuve de primaire / topologie / époque, Q1 / Q3 / Q4 qualifieront
    les connexions réelles."""
    try:
        f2, analytics = runner._engine.url, engine.url
        return (f2.database is not None and f2.get_backend_name() == analytics.get_backend_name() == "postgresql"
                and (f2.host, f2.port, f2.database) == (analytics.host, analytics.port, analytics.database))
    except Exception:  # noqa: BLE001
        return False


@dataclass(frozen=True, slots=True)
class _F2Session:
    """Faits de non-révocation de la session F2, capturés SOUS son verrou FOR
    SHARE (valeurs seulement, jamais secret, empreinte ni génération)."""
    user_id: str
    status: str
    revoked_at: object
    absolute_expires_at: object


def _capture_f2_session(db, principal) -> _F2Session | None:
    """Capture verrouillée (A2, R01) : DERNIER rang de A0 avant t0, après les
    verrous analytics et AVANT toute mutation ; verrou partagé gardé jusqu'à
    la fin de l'unité. None : session absente."""
    row = db.execute(_F2_SESSION_STATUS, {"session_id": str(principal.session_id)}).mappings().one_or_none()
    if row is None:
        return None
    return _F2Session(row["user_id"], row["status"], row["revoked_at"], row["absolute_expires_at"])


def _f2_session_refusal(facts, principal) -> str | None:
    """Décision PURE sur les faits capturés (aucune instruction) : None si la
    session est active, non révoquée, du principal, avec une échéance
    absolue ; sinon motif fermé. L'échéance elle-même est une borne haute
    STRICTE vérifiée à t0 et à t1 (_f2_session_bounds)."""
    if type(facts) is not _F2Session or facts.user_id != principal.user_id:
        return proofs.SOURCE_UNVERIFIED  # absente ou d'un autre propriétaire
    if facts.status == _F2_REVOKED:
        return proofs.NOT_AUTHORIZED  # logout, admin ou security : même protection
    if facts.status != _F2_ACTIVE or facts.revoked_at is not None or facts.absolute_expires_at is None:
        return proofs.SOURCE_UNVERIFIED  # incohérente
    return None


def _f2_session_bounds(facts: _F2Session) -> tuple:
    """Échéance absolue F2 : borne haute stricte (l'égalité refuse, comme le
    runner) ; une valeur illisible refuse (_TemporalRefused)."""
    return (_Bound("f2_session_absolute_expires_at", UPPER, facts.absolute_expires_at, proofs.NOT_AUTHORIZED),)


def _open_origin(engine, run, campaign_id, principal) -> tuple:
    """(OriginSnapshot PUBLIÉE après COMMIT confirmé, None) ou (None, motif
    fermé) ; ne lève jamais. Panne, refus, COMMIT incertain : aucune origine
    (le registre n'a pas été touché)."""
    run._take(proofs._ORIGIN)  # droit consommé AVANT l'appel effectif

    def emit(db):
        try:
            plan = proofs._prepare_origin(db, run=run, campaign_id=campaign_id,
                                          environment_key=principal.session_id)
        except proofs.InvalidProductAnalyticsInput:
            raise _Discard((None, proofs.ORIGIN_UNVERIFIED)) from None
        if type(plan) is str:
            raise _Discard((None, plan))  # rien n'a été écrit
        facts = _capture_f2_session(db, principal)  # FS S : avant t0 et avant toute mutation
        problem = _f2_session_refusal(facts, principal)
        if problem is not None:
            raise _Discard((None, problem))
        provisional = proofs._emit_origin(db, run=run, plan=plan, upper_bounds=_f2_session_bounds(facts))
        if type(provisional) is str:
            raise _Discard((None, provisional))  # refus à t0 : aucune mutation engagée
        return provisional

    status, value = _transaction(engine, emit)
    if status == _DISCARDED:
        return value
    if status != _COMMITTED:
        return None, proofs.TECHNICAL_UNCERTAINTY  # aucune origine utilisable, même si V / I sont durables
    try:
        return proofs._publish(run, value), None  # APRÈS le COMMIT confirmé, en mémoire, sans SQL
    except Exception:  # noqa: BLE001 — publication impossible : mesure perdue, aucun rattrapage
        return None, proofs.TECHNICAL_UNCERTAINTY


def _certify(engine, run, origin, operation) -> ProofReport:
    """Transactions analytics 2 à 4 (voir l'en-tête, c'. à e.)."""
    run._take(proofs._REGISTRATION)
    registration = _Attempt()
    status, registered = _transaction(engine, lambda db: proofs._register_guarded(db, run=run), registration)
    if status == _FAILED:
        return ProofReport(UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)  # rien n'a été inscrit
    if registered.state != proofs.PENDING:
        return _report(registered)  # absente (motif), déjà certifiée, ou déjà résolue : rien n'a été écrit
    if not registered.written or registered.proof_id != run._candidate:
        # A2 (R03) : une preuve pending préexistante exacte ou le gagnant d'une collision n'est pas une
        # inscription de CETTE tentative : restitution pure, aucune suite mutante sur un ID étranger.
        return _report(registered)
    if status == _UNCERTAIN and not registration.discarded():
        # R05 : COMMIT de l'inscription incertain et connexion non constatée écartée : aucune suite
        # mutante (ni certification, ni règlement) ; issue inconnue.
        return ProofReport(UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    # COMMIT de l'inscription incertain (connexion écartée) : la certification relit la MÊME preuve
    # (identifiant candidat de cette exécution et identité) sous verrou et ne crée jamais rien.
    proof_id = registered.proof_id
    run._take(proofs._CERTIFICATION, proof_id=proof_id)
    attempt = _Attempt()
    status, certified = _transaction(engine, lambda db: attempt.invoke(proofs._certify_guarded, db, run=run,
                                                                       proof_id=proof_id),
                                     attempt)
    if status == _COMMITTED:
        return _report(certified)
    if status == _UNCERTAIN and not certified.written:
        return _report(certified)  # rien n'était à écrire : l'état lu sous verrou suffit
    # R03 / R05 : le règlement n'est permis qu'après une tentative ADMISSIBLE
    # (erreur technique ordinaire sous propriété établie, rollback ou
    # neutralisation sûrs et libération constatée ; ou COMMIT incertain après
    # contrôles finaux valides ET connexion constatée écartée). Service jamais
    # atteint, refus de garde (dont le refus temporel A2), propriété perdue,
    # neutralisation non établie ou cause indéterminée : aucun règlement,
    # issue inconnue (pending éventuelle inchangée). Une restitution non
    # mutante (written=False) ci-dessus reste historique.
    if attempt.disposition not in _SETTLEABLE:
        return ProofReport(UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    run._take(proofs._SETTLEMENT)
    status, settled = _transaction(engine, lambda db: proofs.settle(db, origin=origin, operation=operation,
                                                                    proof_id=proof_id))
    if status != _COMMITTED and (status == _FAILED or settled.written):
        return ProofReport(UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    return _report(settled)


def _admissible_engine(engine) -> bool:
    """Filtre statique Analytics (A1-T01), après F2 seulement ; aucune
    connexion, jamais d'exception."""
    try:
        _require_engine(engine)
    except Exception:  # noqa: BLE001
        return False
    return True


def _log(report: ProofReport) -> None:
    level = logging.INFO if report.state in (proofs.CERTIFIED, proofs.ABSENT) else logging.WARNING
    logger.log(level, "activity_proof state=%s reason=%s", report.state, report.reason)


def run_with_proof_certification(runner, credential, command, *, analytics_engine, campaign_id) -> CertifiedRun:
    """Opération F2 inchangée, puis mesure non bloquante (voir l'en-tête)."""
    if type(runner) is not AuthorizedTransactionRunner:
        raise TypeError("AuthorizedTransactionRunner attendu")

    attested = runner._run_attested(credential, command)  # UN SEUL appel F2 ; jamais rejoué

    run = None
    try:
        operation, reason = _committed_operation(command, attested)
        if operation is None:
            report = ProofReport(proofs.ABSENT, reason)
        elif not operation.new_effect:
            report = ProofReport(proofs.ABSENT, proofs.NO_NEW_EFFECT)  # rejeu, no-op : rien n'est écrit
        elif not _admissible_engine(analytics_engine) or not _same_canonical_database(runner, analytics_engine):
            # Moteur inadmissible (refus statique) ou autre base : rien n'est écrit, aucune connexion.
            report = ProofReport(proofs.ABSENT, proofs.SOURCE_UNVERIFIED)
        else:
            # Continuation PRIVÉE de CETTE exécution (A2, R03) ; environnement = session F2 authentifiée
            # qui a exécuté l'opération (principal vérifié par _committed_operation) ; jamais l'appelant.
            run = proofs._begin(attested, operation, owned=_seal)  # contrôle A1 sans SQL de l'unité possédée
            origin, origin_reason = _open_origin(analytics_engine, run, campaign_id, attested.outcome.principal)
            if origin is None:
                report = ProofReport(proofs.ABSENT, origin_reason)
            elif not run._bound(attested):
                report = ProofReport(UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
            else:
                report = _certify(analytics_engine, run, origin, operation)
    except Exception:  # noqa: BLE001 — la mesure ne fait jamais échouer l'opération
        report = ProofReport(UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    finally:
        if run is not None:
            try:
                run._close()  # fin de l'exécution : plus aucune phase, références abandonnées
            except Exception:  # noqa: BLE001
                pass
    try:
        _log(report)
    except Exception:  # noqa: BLE001
        pass
    return CertifiedRun(attested.outcome, report)
