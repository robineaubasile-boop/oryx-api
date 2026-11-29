"""Coordination exclusive de l'orchestrateur du cycle de vie analytique
(V0-T08 Lot 2C, PR 5) — DORMANTE.

AUCUN appelant de production (ni api.py, ni route, ni worker, ni script, ni
service Railway ; tests/test_activity_orchestrator*.py) ; aucune variable
d'activation ; aucune connexion à l'import ni à la construction.

Verrou consultatif PostgreSQL de SESSION, dans l'espace à DEUX entiers
(pg_locks : classid, objid, objsubid = 2), distinct de l'espace à un bigint
de toutes les clés métier du dépôt (common.identity_lock_key, taxonomie,
F2 : verrous consultatifs transactionnels à une clé bigint, objsubid = 1). Clé FIGÉE, stable entre
les versions, non configurable :

    (ORCHESTRATOR_LOCK_NAMESPACE, ORCHESTRATOR_LOCK_KEY) = (0x4F525958, 1)

CoordinationHandle est le propriétaire EXCLUSIF d'une session physique
dédiée :

- obtenue du MÊME Engine que les traitements métier (même base cible), par
  engine.raw_connection(), puis IMMÉDIATEMENT détachée du pool
  (PoolProxiedConnection.detach) avant toute instruction : la place du pool
  est restituée (un pool_size=1 sans overflow reste disponible pour les
  frontières), la connexion n'est JAMAIS rendue au pool, sa fermeture est
  physique ;
- utilisée directement au niveau DBAPI (psycopg2, seul pilote du dépôt,
  exigé) : aucune reconnexion transparente possible (SQLAlchemy Connection
  revaliderait une connexion invalidée en en ouvrant une autre ; psycopg2 ne
  le fait jamais) ; jamais transmise aux frontières métier ;
- chaque instruction de coordination est une transaction COURTE (SET LOCAL
  statement_timeout = 5 s, lock_timeout = 2 s, PQTRANS_INTRANS vérifié),
  terminée aussitôt (COMMIT de l'acquisition, ROLLBACK des lectures) : aucune
  transaction ouverte entre deux vérifications, aucun verrou de ligne ;
- acquisition UNIQUE et non bloquante (pg_try_advisory_lock) ; jamais
  réacquise pour vérifier la possession (réacquérir incrémenterait le
  compteur du verrou de session) ;
- vérification NON RÉENTRANTE sur la session propriétaire elle-même :
  continuité de l'objet DBAPI (jamais fermé, même PID libpq), PID serveur,
  instant de démarrage du backend, nom et OID de la base, et ligne pg_locks
  attendue (advisory, classid / objid de la clé, objsubid = 2,
  ExclusiveLock, granted, ce backend, cette base) ; aucune nouvelle
  connexion n'est jamais ouverte pour faire passer une vérification ;
- libération par pg_advisory_unlock de CETTE clé seulement (jamais une
  libération de tous les verrous de la session), puis fermeture physique ; une libération
  incertaine n'est jamais présentée comme constatée par le serveur, mais la
  session locale est détruite et rendue inutilisable.

Limites (docs/v0_t08_2c_pr5.md, L19) : un verrou de session n'est pas un
mécanisme de fencing des transactions métier déjà lancées ; les délais
réseau de libpq (pas de délai client par instruction) peuvent retarder la
détection d'une perte ; un proxy en transaction pooling (PgBouncer en mode
transaction) ou un routage changeant de base est incompatible.

Journaux : aucun (les états sont rapportés par l'orchestrateur) ; aucun PID,
aucune URL, aucun secret dans les représentations.
"""
import threading

from core._activity_transactions import _INTRANS, _require_engine

ORCHESTRATOR_LOCK_NAMESPACE = 0x4F525958
ORCHESTRATOR_LOCK_KEY = 1
LOCK_KEY = (ORCHESTRATOR_LOCK_NAMESPACE, ORCHESTRATOR_LOCK_KEY)  # espace à deux entiers (objsubid = 2)
TWO_INT_KEY_SPACE = 2

COORDINATION_GUARDS = ("SET LOCAL statement_timeout = '5s'", "SET LOCAL lock_timeout = '2s'")
SUPPORTED_DRIVER = "psycopg2"
_IDLE = 0  # libpq PQTRANS_IDLE : aucune transaction ouverte

# Issues d'acquisition et de libération (vocabulaires fermés).
ACQUIRED = "acquired"
BUSY = "busy"  # verrou détenu par une autre session : aucune possession
FAILED = "failed"  # erreur ou acquisition incertaine : session détruite, aucune possession
ACQUISITION_OUTCOMES = (ACQUIRED, BUSY, FAILED)
RELEASED = "released"
NOT_HELD = "not_held"  # le serveur répond que la session ne détenait pas le verrou
UNCERTAIN = "uncertain"  # libération non établie : session détruite, aucune constatation serveur présumée
RELEASE_OUTCOMES = (RELEASED, NOT_HELD, UNCERTAIN)

_ACQUIRE = "SELECT pg_try_advisory_lock(%(namespace)s, %(orchestrator_key)s)"
_IDENTITY = """
SELECT pg_backend_pid(), current_database(), d.oid::bigint, a.backend_start,
       (SELECT count(*) FROM pg_locks l
         WHERE l.locktype = 'advisory' AND l.pid = pg_backend_pid() AND l.database = d.oid
           AND l.classid = CAST(%(namespace)s AS oid) AND l.objid = CAST(%(orchestrator_key)s AS oid)
           AND l.objsubid = %(key_space)s AND l.mode = 'ExclusiveLock' AND l.granted),
       (SELECT count(*) FROM pg_locks l
         WHERE l.locktype = 'advisory' AND l.database = d.oid
           AND l.classid = CAST(%(namespace)s AS oid) AND l.objid = CAST(%(orchestrator_key)s AS oid)
           AND l.objsubid = %(key_space)s AND l.granted)
  FROM pg_database d, pg_stat_activity a
 WHERE d.datname = current_database() AND a.pid = pg_backend_pid()
"""
_RELEASE = "SELECT pg_advisory_unlock(%(namespace)s, %(orchestrator_key)s)"
_PARAMETERS = {"namespace": ORCHESTRATOR_LOCK_NAMESPACE, "orchestrator_key": ORCHESTRATOR_LOCK_KEY,
               "key_space": TWO_INT_KEY_SPACE}


class CoordinationUnavailable(Exception):
    """Instruction de coordination impossible ou non établie (message fermé)."""


def _require_coordination_engine(engine):
    """Engine PostgreSQL synchrone transactionnel (garde-fou historique,
    jamais affaibli) ET pilote psycopg2 (sémantique DBAPI vérifiée)."""
    engine = _require_engine(engine)
    if engine.dialect.driver != SUPPORTED_DRIVER:
        raise TypeError("engine : pilote psycopg2 requis pour la coordination de session")
    return engine


class CoordinationHandle:
    """Propriétaire exclusif de la session physique de coordination (voir
    l'en-tête). Aucune connexion à la construction ; une seule acquisition
    par instance ; après destruction, inutilisable. Non thread-safe par
    contrat : l'orchestrateur sérialise ses appels ; un verrou interne refuse
    néanmoins toute utilisation concurrente ou réentrante."""

    __slots__ = ("_engine", "_fairy", "_dbapi", "_identity", "_attempted", "_destroyed", "_guard")

    def __init__(self, engine):
        self._engine = _require_coordination_engine(engine)
        self._fairy = None
        self._dbapi = None
        self._identity = None
        self._attempted = False
        self._destroyed = False
        self._guard = threading.Lock()

    def __repr__(self) -> str:
        return f"CoordinationHandle(held={self.held})"

    @property
    def held(self) -> bool:
        """Possession établie à l'acquisition et non encore détruite (jamais
        une vérification : voir verify)."""
        return self._identity is not None and not self._destroyed

    @property
    def destroyed(self) -> bool:
        return self._destroyed

    # ------------------------------------------------------------------
    # Instructions de coordination (transactions courtes)
    # ------------------------------------------------------------------

    def _short(self, statement, *, commit: bool):
        """UNE instruction dans UNE transaction courte, terminée avant le
        retour ; CoordinationUnavailable sinon (la transaction n'est jamais
        laissée ouverte : en cas de doute, l'appelant détruit la session)."""
        dbapi = self._dbapi
        if dbapi is None or dbapi.closed:
            raise CoordinationUnavailable("session de coordination fermée")
        if dbapi.info.transaction_status != _IDLE:
            raise CoordinationUnavailable("transaction de coordination inattendue")
        try:
            with dbapi.cursor() as cursor:
                for guard in COORDINATION_GUARDS:
                    cursor.execute(guard)
                if dbapi.info.transaction_status != _INTRANS:
                    raise CoordinationUnavailable("bloc de transaction non effectif")
                cursor.execute(statement, _PARAMETERS)
                rows = cursor.fetchall()
            if commit:
                dbapi.commit()
            else:
                dbapi.rollback()
        except CoordinationUnavailable:
            self._abandon_transaction()
            raise
        except Exception:  # noqa: BLE001 — jamais de détail (connexion, paramètres)
            self._abandon_transaction()
            raise CoordinationUnavailable("instruction de coordination non établie") from None
        if dbapi.info.transaction_status != _IDLE:
            raise CoordinationUnavailable("transaction de coordination non terminée")
        return rows

    def _abandon_transaction(self) -> None:
        try:
            if self._dbapi is not None and not self._dbapi.closed:
                self._dbapi.rollback()
        except Exception:  # noqa: BLE001
            pass

    def _observed_identity(self) -> tuple:
        rows = self._short(_IDENTITY, commit=False)
        if len(rows) != 1:
            raise CoordinationUnavailable("identité de session non établie")
        return rows[0]

    # ------------------------------------------------------------------
    # Acquisition
    # ------------------------------------------------------------------

    def acquire(self) -> str:
        """UNE tentative non bloquante, une seule fois par instance.
        ACQUIRED : session conservée, identité mémorisée ; BUSY : verrou tenu
        ailleurs, session fermée physiquement ; FAILED : erreur ou issue
        incertaine, session détruite (jamais rendue au pool)."""
        if not self._guard.acquire(blocking=False):
            raise RuntimeError("coordination : utilisation concurrente refusée")
        try:
            if self._attempted or self._destroyed:
                raise RuntimeError("coordination : une seule acquisition par instance")
            self._attempted = True
            return self._acquire()
        finally:
            self._guard.release()

    def _acquire(self) -> str:
        try:
            fairy = self._engine.raw_connection()
        except Exception:  # noqa: BLE001 — aucune session obtenue
            self._destroyed = True
            return FAILED
        try:
            fairy.detach()  # AVANT toute instruction : jamais rendue au pool
            self._fairy, self._dbapi = fairy, fairy.dbapi_connection
        except Exception:  # noqa: BLE001
            self._fairy, self._dbapi = fairy, getattr(fairy, "dbapi_connection", None)
            self._destroy()
            return FAILED
        try:
            if self._dbapi.autocommit:
                raise CoordinationUnavailable("session en AUTOCOMMIT")
            [(locked,)] = self._short(_ACQUIRE, commit=True)
        except Exception:  # noqa: BLE001 — issue incertaine : la session peut détenir le verrou
            self._destroy()
            return FAILED
        if locked is not True:
            self._destroy()
            return BUSY
        try:
            pid, database, database_oid, backend_start, owned, holders = self._observed_identity()
        except Exception:  # noqa: BLE001
            self._destroy()
            return FAILED
        expected_database = self._engine.url.database
        if (owned != 1 or holders != 1 or pid != self._dbapi.info.backend_pid
                or (expected_database is not None and database != expected_database)):
            self._destroy()
            return FAILED
        self._identity = (id(self._dbapi), pid, database, database_oid, backend_start)
        return ACQUIRED

    # ------------------------------------------------------------------
    # Vérification non réentrante
    # ------------------------------------------------------------------

    def verify(self) -> bool:
        """Possession TOUJOURS établie sur la session propriétaire elle-même :
        False dès qu'un élément manque ou diffère (aucune réacquisition,
        aucune nouvelle connexion, aucune réparation)."""
        if not self._guard.acquire(blocking=False):
            raise RuntimeError("coordination : utilisation concurrente refusée")
        try:
            if not self.held:
                return False
            dbapi = self._dbapi
            identity_id, pid, database, database_oid, backend_start = self._identity
            if dbapi is None or id(dbapi) != identity_id or dbapi.closed or dbapi.info.backend_pid != pid:
                return False
            try:
                observed = self._observed_identity()
            except Exception:  # noqa: BLE001
                return False
            return tuple(observed) == (pid, database, database_oid, backend_start, 1, 1)
        finally:
            self._guard.release()

    # ------------------------------------------------------------------
    # Libération et destruction
    # ------------------------------------------------------------------

    def release(self) -> str:
        """pg_advisory_unlock de CETTE clé seulement, puis fermeture
        physique dans tous les cas. Idempotente : après destruction,
        UNCERTAIN si la possession n'a jamais été libérée explicitement."""
        if not self._guard.acquire(blocking=False):
            raise RuntimeError("coordination : utilisation concurrente refusée")
        try:
            if self._destroyed or self._dbapi is None:
                self._destroy()
                return UNCERTAIN
            try:
                [(released,)] = self._short(_RELEASE, commit=True)
            except Exception:  # noqa: BLE001 — jamais présumée constatée par le serveur
                return UNCERTAIN
            finally:
                self._destroy()
            return RELEASED if released is True else NOT_HELD
        finally:
            self._guard.release()

    def destroy(self) -> None:
        """Fermeture physique sans libération explicite (le serveur libère le
        verrou de session lorsqu'il constate la déconnexion, à un instant qui
        n'est jamais présumé). Idempotente."""
        if not self._guard.acquire(blocking=False):
            raise RuntimeError("coordination : utilisation concurrente refusée")
        try:
            self._destroy()
        finally:
            self._guard.release()

    def _destroy(self) -> None:
        dbapi, fairy = self._dbapi, self._fairy
        self._dbapi = self._fairy = None
        self._destroyed = True
        if dbapi is not None:
            try:
                dbapi.close()  # fermeture PHYSIQUE (détachée : jamais rendue au pool)
            except Exception:  # noqa: BLE001
                pass
        if fairy is not None:
            try:
                fairy.invalidate()  # entrée détachée : aucune restitution, aucun effet sur le pool
            except Exception:  # noqa: BLE001
                pass
