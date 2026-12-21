"""Exclusion serveur / réinitialisation sur la base de démonstration (J2-A).

Verrou consultatif de SESSION PostgreSQL, espace à deux entiers
(objsubid = 2), clé propre à la démonstration :

    (0x4F525958 « ORYX », 0x44454D4F « DEMO »)

distincte de toutes les clés de l'application (verrous à un bigint de
core.auth_f2.abuse et core.taxonomy_service ; clé (0x4F525958, 1) de
l'orchestrateur d'activité).

- le serveur de démonstration le prend au démarrage (resources_factory) et le
  garde sur une connexion dédiée jusqu'à la fermeture de ses ressources ;
- seed le prend, sans attente, AVANT de réinitialiser le schéma et le garde
  jusqu'à la fin de l'initialisation.

Ainsi la base n'est jamais réinitialisée pendant qu'un serveur de
démonstration l'utilise, quel que soit le répertoire d'état qui l'a lancé, et
un serveur ne démarre pas pendant une réinitialisation. Le verrou disparaît
avec la connexion : un serveur interrompu brutalement ne laisse rien derrière
lui.
"""
import sqlalchemy as sa

LOCK_NAMESPACE = 0x4F525958
LOCK_KEY = 0x44454D4F
_ACQUIRE = sa.text("SELECT pg_try_advisory_lock(:namespace, :key)")
_RELEASE = sa.text("SELECT pg_advisory_unlock(:namespace, :key)")
_PARAMS = {"namespace": LOCK_NAMESPACE, "key": LOCK_KEY}


class DemoDatabaseBusy(RuntimeError):
    """La base de démonstration est déjà tenue (serveur actif ou initialisation)."""


class DemoLock:
    """Verrou tenu sur une connexion dédiée (NullPool, AUTOCOMMIT)."""

    def __init__(self, url: str, holder: str):
        self._engine = sa.create_engine(url, poolclass=sa.pool.NullPool, isolation_level="AUTOCOMMIT")
        self._conn = None
        try:
            self._conn = self._engine.connect()
            if not self._conn.execute(_ACQUIRE, _PARAMS).scalar_one():
                raise DemoDatabaseBusy(f"{holder} refusé : la base de démonstration est tenue par un serveur "
                                       "de démonstration actif ou une initialisation en cours")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        conn, self._conn = self._conn, None
        try:
            if conn is not None:
                try:
                    conn.execute(_RELEASE, _PARAMS)
                finally:
                    conn.close()
        finally:
            self._engine.dispose()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def held_elsewhere(url: str) -> bool:
    """Le verrou est-il tenu par une autre session ? (lecture de pg_locks)."""
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            return bool(conn.execute(sa.text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                "AND classid = CAST(:namespace AS oid) AND objid = CAST(:key AS oid) AND objsubid = 2 "
                "AND pid <> pg_backend_pid())"), _PARAMS).scalar_one())
    finally:
        engine.dispose()
