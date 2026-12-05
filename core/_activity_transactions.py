"""Garde-fous de propriété transactionnelle des frontières privées dormantes
du produit analytique (V0-T08 Lot 2C, PR 2 : extraction MÉCANIQUE depuis la
frontière du cycle de vie du registre des preuves, PR 1 ; V0-T08/A1 :
qualification de la transaction racine) — DORMANTS.

AUCUN appelant de production ; aucune logique métier, aucune variable
d'activation, aucun gestionnaire transactionnel générique, aucun écrivain.
Importés seulement par les frontières privées : les quatre familles 2C (par
_owned / _require_engine), la frontière du bloc C (chemins 2C gardés), le
pont du bloc B (après F2), les lectures READ ONLY et la coordination
(_require_effective_transaction, _require_engine, _INTRANS : inchangés).

Historique (PR 1 / PR 2, sémantique conservée) :

- _require_engine : refus STATIQUE, avant toute connexion, de tout ce qui
  n'est pas un `sqlalchemy.Engine` PostgreSQL synchrone transactionnel
  (Connection, Session, URL, None, autre SGBD, moteur asynchrone,
  AUTOCOMMIT configuré, lecture seule). A1 : le TYPE réel est examiné (un
  objet imitant Engine par __class__ est refusé) et toute exception pendant
  l'inspection est un refus, jamais une autorisation ;
- _require_effective_transaction : libpq doit rapporter un bloc de
  transaction effectif (PQTRANS_INTRANS) ; sinon _NotOwned. INCHANGÉ (les
  lectures READ ONLY l'utilisent telles quelles) ;
- _owned(work) : `work` n'est exécuté qu'après ce contrôle, toujours appelé
  en PREMIER et une seule fois par unité (contre-épreuves de comptage).

A1 (A1-T01 / A1-T02, corrections R01 / R02 / R05) — pour chaque unité gardée
(écriture, sélection, relecture 2C ; transactions du pont B) :

1. _open(session, engine), AVANT le premier SET : la Session est neuve et
   privée (aucune transaction, aucun état ORM, autoflush et
   expire_on_commit désactivés) ; elle acquiert SA connexion depuis
   l'Engine admissible ; la Session, sa transaction racine, la Connection,
   sa transaction racine, le handle du pool et la connexion DBAPI physique
   sont capturés et doivent appartenir à cette unité ; le statut libpq
   initial doit être PQTRANS_IDLE. INTRANS, INERROR, ACTIVE, UNKNOWN ou un
   statut illisible : refus, connexion écartée (invalidée : jamais rendue
   saine au pool, jamais nettoyée puis acceptée) ;
2. les SET historiques sont envoyés par la frontière (inchangés) ;
3. le travail gardé (_Guarded) : contrôle historique INTRANS, puis
   _qualify : continuité des identités capturées, autocommit DBAPI
   désactivé, statut INTRANS, aucune mutation ORM en attente ni SAVEPOINT
   ouvert, PUIS un SELECT de qualification unique sur CETTE connexion
   (isolation `read committed`, `transaction_read_only = off`,
   `pg_is_in_recovery() = false`, PID gardé comme diagnostic local
   seulement) ; toute valeur ambiguë refuse ; aucun basculement silencieux
   en READ WRITE ; puis le travail nominatif ; puis _seal ;
4. _seal(session), au retour du travail puis immédiatement avant COMMIT,
   SANS SQL et sans accesseur susceptible de reconnecter : mêmes Session,
   transactions racines actives, Connection ni fermée ni invalidée, même
   connexion physique, autocommit désactivé, INTRANS, aucun SAVEPOINT
   ouvert, aucun INSERT / UPDATE / DELETE ORM en attente (définition
   conservatrice : new, dirty, deleted, instances marquées modifiées) ;
   aucun flush correctif ;
5. nettoyage (R05) : _discard_unit (rollback de l'unité possédée si sa
   propriété est intacte, connexion écartée après tout refus de garde ou
   rollback non confirmé), _neutralize_unit (COMMIT non confirmé),
   _release (fermeture ; échec : connexion écartée). Jamais de reconnexion
   pour nettoyer ou poursuivre ; le nettoyage n'est jamais une preuve
   rétroactive (un rollback après perte d'ACK ne prouve pas l'absence du
   COMMIT ; un COMMIT confirmé le reste malgré un échec de fermeture). Les
   issues restent celles de chaque frontière (aucune mutualisation).

Modèle de confiance (limites assumées) : contrôles locaux, dans le moteur
configuré et le pilote psycopg2 ; ils ne détectent ni un hook arbitraire qui
aurait committé hors contrat, ni un proxy qui substituerait invisiblement le
backend ; l'identité locale d'une transaction n'est pas une preuve
d'identité physique du domaine PostgreSQL (B4 / Q1 / Q3 / Q4). La validité
d'une transaction ne garantit jamais celle d'une transaction ultérieure
ouverte sur le même moteur : chacune est qualifiée.
"""
from sqlalchemy.engine import Engine


# Niveau d'isolation et options qui priveraient la frontière d'une transaction
# autonome capable d'écrire.
_AUTOCOMMIT = "AUTOCOMMIT"
_NOT_OWNABLE = "engine : sqlalchemy.Engine PostgreSQL transactionnel requis (ni Connection, ni Session)"


def _isolation(level) -> str | None:
    return None if level is None else str(level).upper().replace("_", " ")


def _require_engine(engine) -> Engine:
    """Refus AVANT toute connexion (examen statique : aucune instruction)."""
    if not issubclass(type(engine), Engine):  # Connection, Session, URL, None, imitation : transaction d'autrui
        raise TypeError(_NOT_OWNABLE)
    try:
        dialect, options = engine.dialect, engine.get_execution_options()
        refused = (dialect.name != "postgresql" or bool(getattr(dialect, "is_async", False))
                   # aucune transaction : verrous relâchés, écritures hors de tout bloc
                   or _AUTOCOMMIT in (_isolation(options.get("isolation_level")),
                                      _isolation(getattr(dialect, "_on_connect_isolation_level", None)))
                   or bool(options.get("postgresql_readonly")))
    except Exception:  # noqa: BLE001 — inspection impossible : refus, jamais une autorisation
        raise TypeError(_NOT_OWNABLE) from None
    if refused:
        raise TypeError(_NOT_OWNABLE)
    return engine


# Statuts libpq (PQtransactionStatus) ; psycopg2 et psycopg exposent les
# mêmes valeurs. PQTRANS_INTRANS : bloc de transaction ouvert et sain,
# rapporté par le serveur (ReadyForQuery 'T').
_IDLE, _ACTIVE, _INTRANS, _INERROR, _UNKNOWN = 0, 1, 2, 3, 4


class _NotOwned(Exception):
    """La session ne porte pas un bloc de transaction PostgreSQL effectif,
    possédé et qualifié par la frontière."""


def _require_effective_transaction(db) -> None:
    status = db.connection().connection.dbapi_connection.info.transaction_status
    if status != _INTRANS:
        raise _NotOwned()


# --------------------------------------------------------------------------
# A1 — propriété de la transaction racine (R01) et qualification (A1-T02)
# --------------------------------------------------------------------------

# Clé PRIVÉE de Session.info (un objet, jamais une chaîne reconstituable).
_OPENING_KEY = object()
# Un seul SELECT de qualification : faits serveur de CETTE transaction, aucun
# accès métier, aucun registre.
_QUALIFICATION = ("SELECT current_setting('transaction_isolation'), current_setting('transaction_read_only'), "
                  "pg_is_in_recovery(), pg_backend_pid()")
_QUALIFIED = ("read committed", "off", False)

# Issue du nettoyage d'une unité (R05) : rollback confirmé sur la connexion
# possédée, restée saine ; connexion écartée (fermée, jamais rendue saine) ;
# neutralisation non établie ; aucune connexion acquise ; fermeture ordinaire
# d'une unité qui n'exigeait aucune neutralisation (_release seulement).
_ROLLED_BACK, _NEUTRALIZED, _UNESTABLISHED, _NOTHING = "rolled_back", "neutralized", "unestablished", "nothing"
_RELEASED = "released"


class _Opening:
    """Identités capturées à l'ouverture d'UNE unité (jamais réutilisées)."""
    __slots__ = ("session", "session_transaction", "connection", "connection_transaction", "pool_handle",
                 "record", "dbapi", "accepted", "qualified", "refused", "pid", "doubtful")

    def __init__(self, session, connection):
        self.session, self.connection = session, connection
        self.session_transaction = session.get_transaction()
        self.connection_transaction = connection.get_transaction()
        self.pool_handle = connection._dbapi_connection  # attribut : aucune reconnexion
        self.record = getattr(self.pool_handle, "_connection_record", None)  # entrée du pool de CETTE connexion
        self.dbapi = getattr(self.pool_handle, "dbapi_connection", None)
        self.accepted = self.qualified = self.refused = False
        self.doubtful = False  # neutralisation EXIGÉE (refus, rollback non confirmé, COMMIT incertain, fermeture)
        self.pid = None  # diagnostic local seulement, jamais une preuve d'identité physique


def _dbapi_status(dbapi) -> int | None:
    try:
        status = dbapi.info.transaction_status
    except Exception:  # noqa: BLE001 — statut non vérifiable
        return None
    return status if type(status) is int else None


def _orm_clean(session) -> bool:
    """Aucun INSERT / UPDATE / DELETE ORM en attente (définition
    conservatrice : une instance marquée modifiée l'est, même sans
    changement net) ; aucun SQL."""
    return not (session.new or session.dirty or session.deleted or session.identity_map.check_modified())


def _single_connection(opening) -> bool:
    connections = {id(entry[0]) for entry in opening.session_transaction._connections.values()}
    return connections == {id(opening.connection)}


def _intact(opening, statuses) -> bool:
    """Continuité EN MÉMOIRE des identités capturées : aucun SQL, aucun
    accesseur susceptible de reconnecter (ni Session.connection(), ni
    Connection.connection)."""
    try:
        session, connection, dbapi = opening.session, opening.connection, opening.dbapi
        return (session.info.get(_OPENING_KEY) is opening
                and session.get_transaction() is opening.session_transaction
                and opening.session_transaction.is_active and _single_connection(opening)
                and not connection.closed and not connection.invalidated
                and connection.get_transaction() is opening.connection_transaction
                and opening.connection_transaction.is_active
                and connection._dbapi_connection is opening.pool_handle
                and opening.pool_handle.dbapi_connection is dbapi
                and dbapi is not None and not dbapi.closed and dbapi.autocommit is False
                and _dbapi_status(dbapi) in statuses)
    except Exception:  # noqa: BLE001 — continuité non démontrable : refus
        return False


def _neutralize(opening) -> bool:
    """Écarte la connexion physique ACQUISE EN PROPRE (jamais celle d'un
    appelant, refusée statiquement) : invalidée, donc fermée et jamais
    rendue saine au pool ; aucune reconnexion. True si la fermeture est
    établie. Le serveur abandonne alors toute transaction ouverte : rien
    n'est committé par cette fermeture.

    Connexion déjà rendue au pool (fermeture de Session interrompue) : son
    entrée de pool n'est invalidée que si elle détient ENCORE cette
    connexion physique et n'est pas reprise ; sinon, la connexion physique
    n'est jamais fermée sous un autre détenteur et la neutralisation n'est
    pas établie (False).

    L'unité est marquée comme EXIGEANT une neutralisation (doubtful) : sa
    fermeture ultérieure (_release) ne la déclare établie que sur constat
    physique (connexion DBAPI fermée), jamais sur une exception ni sur ce
    retour. Si l'invalidation échoue, la connexion encore détenue est
    détachée du pool (jamais resservie) avant la tentative de fermeture."""
    opening.doubtful = True
    connection, dbapi, record = opening.connection, opening.dbapi, opening.record
    try:
        if not connection.closed and not connection.invalidated:
            try:
                connection.invalidate()  # connexion encore détenue par l'unité
            except Exception:  # noqa: BLE001 — invalidation interrompue : retirée du pool
                if not connection.invalidated:
                    connection.detach()
        elif (connection.closed and record is not None and getattr(record, "dbapi_connection", None) is dbapi
              and getattr(record, "fairy_ref", None) is None):
            record.invalidate()  # rendue au pool, non reprise : jamais resservie saine
    except Exception:  # noqa: BLE001
        pass
    try:
        if dbapi is None:
            return False
        if dbapi.closed:
            return True
        if connection.closed:
            return False  # jamais une fermeture sous un autre détenteur
        dbapi.close()
        return bool(dbapi.closed)
    except Exception:  # noqa: BLE001 — neutralisation non établie
        return False


def _discarded(opening) -> bool:
    """Constat PHYSIQUE, sans SQL ni reconnexion : la connexion DBAPI de
    l'unité est fermée (le serveur abandonne alors toute transaction)."""
    try:
        return opening.dbapi is not None and bool(opening.dbapi.closed)
    except Exception:  # noqa: BLE001
        return False


def _initially_owned(opening, engine) -> bool:
    try:
        session, connection = opening.session, opening.connection
        transaction = opening.session_transaction
        return (connection.engine is engine
                and transaction is not None and transaction.parent is None and transaction.session is session
                and transaction.is_active and _single_connection(opening)
                and opening.connection_transaction is not None and opening.connection_transaction.is_active
                and opening.connection_transaction.connection is connection
                and not connection.in_nested_transaction() and not session.in_nested_transaction()
                and opening.pool_handle is not None and opening.dbapi is not None and not opening.dbapi.closed
                and _dbapi_status(opening.dbapi) == _IDLE)
    except Exception:  # noqa: BLE001 — état initial non établi : refus
        return False


def _open(session, engine) -> _Opening:
    """R01 — AVANT le premier SET de l'unité : Session privée neuve,
    connexion acquise en propre depuis l'Engine admissible, identités
    capturées, statut libpq initial PQTRANS_IDLE. Sinon _NotOwned, connexion
    écartée sans aucune instruction (une transaction héritée n'est jamais
    nettoyée puis acceptée)."""
    if (session.info.get(_OPENING_KEY) is not None or session.in_transaction() or session.autoflush
            or session.expire_on_commit or not _orm_clean(session) or len(session.identity_map)):
        raise _NotOwned()
    connection = session.connection()  # acquisition propre : aucune instruction avec psycopg2
    try:
        opening = _Opening(session, connection)
    except Exception:  # noqa: BLE001 — identités non capturables
        try:
            connection.invalidate()
        except Exception:  # noqa: BLE001
            pass
        raise _NotOwned() from None
    session.info[_OPENING_KEY] = opening
    if not _initially_owned(opening, engine):
        opening.refused = True
        _neutralize(opening)
        raise _NotOwned()
    opening.accepted = True
    return opening


def _opening_of(session):
    try:
        opening = session.info.get(_OPENING_KEY)
    except Exception:  # noqa: BLE001
        return None
    return opening if type(opening) is _Opening and opening.session is session else None


def _context(session) -> _Opening:
    opening = _opening_of(session)
    if opening is None or not opening.accepted or opening.refused:
        raise _NotOwned()  # unité non ouverte par une frontière A1 : échec fermé, jamais un chemin non gardé
    return opening


def _refuse(opening):
    opening.refused = True
    raise _NotOwned()


def _qualify(session) -> None:
    """A1-T02 — après les SET historiques, avant tout travail : continuité,
    INTRANS, autocommit désactivé, aucun état ORM ni SAVEPOINT, PUIS le
    SELECT de qualification unique sur la connexion capturée."""
    opening = _context(session)
    if (opening.qualified or not _intact(opening, (_INTRANS,)) or session.in_nested_transaction()
            or opening.connection.in_nested_transaction() or not _orm_clean(session)):
        _refuse(opening)
    row = tuple(opening.connection.exec_driver_sql(_QUALIFICATION).one())
    if (len(row) != 4 or type(row[0]) is not str or type(row[1]) is not str or type(row[2]) is not bool
            or type(row[3]) is not int or row[:3] != _QUALIFIED):
        _refuse(opening)  # isolation inattendue, lecture seule, réplique, valeur ambiguë : jamais corrigé
    if not _intact(opening, (_INTRANS,)):
        _refuse(opening)
    opening.qualified, opening.pid = True, row[3]


def _seal(session) -> None:
    """Contrôle final SANS SQL (retour du travail, puis immédiatement avant
    COMMIT) ; aucun flush correctif."""
    opening = _context(session)
    if not (opening.qualified and _intact(opening, (_INTRANS,)) and not session.in_nested_transaction()
            and not opening.connection.in_nested_transaction() and _orm_clean(session)):
        _refuse(opening)


class _Guarded:
    """Travail d'une unité gardée (marqueur nominatif, reconnu par
    `type(...) is _Guarded`) : contrôle historique INTRANS en premier,
    qualification, travail, contrôle final. Hors d'une unité ouverte par
    _open : _NotOwned (jamais une dégradation en chemin non gardé)."""
    __slots__ = ("_work", "_arguments")

    def __init__(self, work, arguments=None):
        self._work, self._arguments = work, dict(arguments or {})

    def __call__(self, db, **kwargs):
        _require_effective_transaction(db)  # historique : un contrôle initial par unité
        _qualify(db)
        value = self._work(db, **self._arguments, **kwargs)
        _seal(db)
        return value


def _owned(work):
    """`work` n'est exécuté que dans une unité ouverte, possédée et qualifiée
    par une frontière A1 (voir l'en-tête) ; sinon exception : rien n'est lu
    ni écrit, la transaction est annulée (_FAILED)."""
    return _Guarded(work)


def _guarded(work) -> bool:
    return type(work) is _Guarded


def _bind(work, **arguments):
    """Liaison privée des arguments d'un travail (frontière C : écriture et
    relecture) : un travail gardé reste gardé ; un travail historique non
    gardé garde exactement sa forme historique."""
    if type(work) is _Guarded:
        return _Guarded(work._work, {**work._arguments, **arguments})
    return lambda db: work(db, **arguments)


# --------------------------------------------------------------------------
# A1 — nettoyage des ressources possédées (R05) ; issues : aux frontières
# --------------------------------------------------------------------------

def _idle_on_same_connection(opening) -> bool:
    try:
        return (not opening.connection.closed and not opening.connection.invalidated
                and opening.connection._dbapi_connection is opening.pool_handle
                and opening.pool_handle.dbapi_connection is opening.dbapi and not opening.dbapi.closed
                and _dbapi_status(opening.dbapi) == _IDLE)
    except Exception:  # noqa: BLE001
        return False


def _discard_unit(session, *, refused: bool) -> tuple:
    """Échec avant toute tentative de COMMIT : (propriété intacte au moment
    de l'échec, issue du nettoyage). Rollback de l'unité possédée seulement
    si sa propriété est intacte (statut INTRANS ou INERROR : une erreur SQL
    ordinaire n'est pas une substitution) ; après un refus de garde, ou si
    le rollback n'est pas confirmé sur la même connexion, celle-ci est
    écartée. Jamais de reconnexion. Le ROLLBACK est émis sur la transaction
    de la connexion possédée (jamais Session.rollback(), qui la rendrait au
    pool AVANT la vérification) : la connexion reste détenue par l'unité
    jusqu'à _release, ou est invalidée."""
    opening = _opening_of(session)
    if opening is None:  # aucune connexion acquise par l'unité
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        return False, _NOTHING
    intact = opening.accepted and _intact(opening, (_INTRANS, _INERROR))
    rolled_back = False
    if intact:
        try:
            opening.connection_transaction.rollback()  # même connexion, toujours détenue
            rolled_back = _idle_on_same_connection(opening)
        except Exception:  # noqa: BLE001 — rollback non confirmé
            rolled_back = False
    if rolled_back and not refused and not opening.refused:
        return intact, _ROLLED_BACK
    return intact, (_NEUTRALIZED if _neutralize(opening) else _UNESTABLISHED)


def _neutralize_unit(session) -> bool:
    """COMMIT envoyé, confirmation perdue : la connexion est écartée ; cela
    ne prouve ni le COMMIT ni son absence."""
    opening = _opening_of(session)
    return opening is not None and _neutralize(opening)


def _release(session) -> str:
    """Fermeture de la Session possédée. N'altère jamais l'issue déjà
    établie (un COMMIT confirmé le reste, un COMMIT incertain le reste) ;
    rend l'issue de la LIBÉRATION, établie sur constat :

    - _NOTHING : aucune connexion acquise par l'unité ;
    - _RELEASED : unité qui n'exigeait aucune neutralisation, Session fermée
      normalement (connexion rendue au pool après COMMIT confirmé ou rollback
      confirmé sur la même connexion) ;
    - _NEUTRALIZED : neutralisation exigée (refus, rollback non confirmé,
      COMMIT incertain) ou fermeture en échec, et connexion DBAPI de l'unité
      CONSTATÉE fermée ;
    - _UNESTABLISHED : neutralisation exigée mais non constatée ; jamais
      présumée d'une exception de fermeture.

    Une unité douteuse dont la neutralisation n'est pas encore constatée est
    de nouveau neutralisée AVANT la fermeture de la Session (jamais rendue
    au pool comme saine)."""
    opening = _opening_of(session)
    if opening is not None and opening.doubtful and not _discarded(opening):
        _neutralize(opening)
    try:
        session.close()
        closed = True
    except Exception:  # noqa: BLE001
        closed = False
    if opening is None:
        return _NOTHING
    if not closed and not opening.doubtful:
        _neutralize(opening)  # fermeture en échec : connexion écartée, puis constat
    if opening.doubtful:
        return _NEUTRALIZED if _discarded(opening) else _UNESTABLISHED
    return _RELEASED
