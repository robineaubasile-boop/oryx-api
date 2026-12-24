"""Initialisation de la démonstration isolée F2 (J2-A) : base jetable migrée,
clés de test, état anti-abus et invitations des deux utilisateurs fictifs.

    python -m tests.demo_f2.seed

Ordre (chaque étape destructive est précédée de la vérification formelle de
la destination) :

  0. refus si un serveur de démonstration est actif : identité vérifiée du
     processus de server.pid (process.active_server ; un server.pid
     illisible est aussi un refus), puis, sur la base elle-même, verrou
     consultatif de démonstration pris sans attente (dblock.DemoLock) et
     gardé jusqu'à la fin : il est tenu par tout serveur de démonstration
     actif, quel que soit son répertoire d'état ;

  1. vérification de la base visée (verify_destination) : URL de test
     (tests/pg_guard.validate_test_database_url : PostgreSQL, boucle locale,
     nom ^oryx_[a-z0-9_]*_test$, aucune variable Railway / DATABASE_* / PG*
     dans l'environnement), puis côté serveur dans une connexion réelle
     (assert_disposable_connection : current_database(), adresse serveur de
     boucle locale, commentaire sentinelle 'oryx-disposable-test-db'),
     version majeure qualifiée (16 ou 18) ;
  2. schéma recréé puis `alembic upgrade head` (tests/f2_support.prepare_schema,
     migrations existantes inchangées, mêmes garde-fous) ;
  3. clés de TEST aléatoires (config.generate_keys), fichier keys.json 0600 ;
  4. état anti-abus initialisé (core.auth_f2.abuse, fonction existante) ;
  5. deux invitations par le VRAI service F2 (F2AuthService.create_invitation),
     jetons écrits dans invitations.json 0600 : l'activation, la liaison
     e-mail et la connexion passent ensuite par les VRAIES routes HTTP.

Aucun profil ni aucune identité n'est inséré directement : le profil naît de
l'activation de l'invitation et l'identité de la liaison e-mail F2.
Sortie : attestation de destination et résumé SANS secret.
"""
import json
import sys

import sqlalchemy as sa

from core.auth_f2 import abuse
from core.auth_f2.service import F2AuthService
from core.f2_runtime.config import load_f2_config
from tests.demo_f2 import config, dblock, process
from tests.demo_f2.simulators import DemoMailer, DemoSupabase
from tests.f2_support import prepare_schema
from tests.pg_guard import assert_disposable_connection, validate_test_database_url

USERS = (
    {"label": "alice", "email": "alice.demo@oryx-demo.invalid"},
    {"label": "bruno", "email": "bruno.demo@oryx-demo.invalid"},
)
COHORT = "demo-j2a"


def verify_destination(url: str) -> dict:
    """Attestation (sans secret) que url désigne la base JETABLE locale."""
    parsed = validate_test_database_url(url)
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            assert_disposable_connection(conn)
            database, server, port, version, comment = conn.execute(sa.text(
                "SELECT current_database(), host(inet_server_addr()), inet_server_port(), "
                "current_setting('server_version_num')::int / 10000, "
                "shobj_description((SELECT oid FROM pg_database WHERE datname = current_database()), "
                "'pg_database')")).one()
    finally:
        engine.dispose()
    if version not in (16, 18):
        raise RuntimeError("version PostgreSQL non qualifiée")
    return {"database": database, "url_host": parsed.host, "server_address": server, "server_port": port,
            "postgres_major": version, "sentinel": comment}


REFUSED = 3


def _refuse(reason: str) -> int:
    print(json.dumps({"seed": "refusé", "reason": reason}, ensure_ascii=False), file=sys.stderr)
    return REFUSED


def main() -> int:
    state = config.state_dir()
    try:
        if process.active_server(state) is not None:
            return _refuse("un serveur de démonstration est actif : arrêtez-le (demo.sh down) avant toute "
                           "réinitialisation de la base")
        if process.active_automation(state) is not None:
            return _refuse("le traitement pédagogique automatique est actif : arrêtez-le (demo.sh down) avant "
                           "toute réinitialisation de la base")
    except process.IdentityError as exc:
        return _refuse(f"état du serveur indéterminé : {exc}")
    url = config.database_url()
    attestation = verify_destination(url)
    print(json.dumps({"destination": attestation}, ensure_ascii=False))
    try:
        lock = dblock.DemoLock(url, "réinitialisation de la base")
    except dblock.DemoDatabaseBusy as exc:
        return _refuse(str(exc))
    with lock:
        return _seed(url)


def invite(service, email: str) -> dict:
    created = service.create_invitation(cohort=COHORT, recipient_email=email)
    return {"email": email, "invitation_id": str(created.invitation_id), "token": created.token.reveal()}


def add_user(label: str) -> dict:
    """Invitation d'un utilisateur fictif supplémentaire (J3-D3), par le même
    service F2, sur la base de démonstration déjà initialisée."""
    url = config.database_url()
    verify_destination(url)
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    try:
        f2 = load_f2_config(config.environ(url, config.load_keys()))
        created = invite(F2AuthService(engine, f2.keyring, DemoSupabase(), DemoMailer()),
                         f"{label}.demo@oryx-demo.invalid")
    finally:
        engine.dispose()
    path = config.state_dir() / "invitations.json"
    config.write_private(path, json.dumps({**json.loads(config.read_private(path)), label: created}))
    return created


def _seed(url: str) -> int:
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    try:
        prepare_schema(url, engine)  # revérifie la destination dans la connexion du DROP
        keys = config.generate_keys()
        config.save_keys(keys)
        f2 = load_f2_config(config.environ(url, keys))
        abuse.initialize_abuse_key_state(engine, f2.keyring, f2.keyring.current_version("abuse"))
        service = F2AuthService(engine, f2.keyring, DemoSupabase(), DemoMailer())
        invitations = {user["label"]: invite(service, user["email"]) for user in USERS}
        config.write_private(config.state_dir() / "invitations.json", json.dumps(invitations))
        outbox = config.state_dir() / "outbox.jsonl"
        if outbox.exists():
            outbox.unlink()
        with engine.connect() as conn:
            head = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
            counts = {t: conn.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()
                      for t in ("users", "auth_identities", "invitations", "auth_abuse_key_state")}
    finally:
        engine.dispose()
    print(json.dumps({"alembic_head": head, "rows": counts, "users": [u["email"] for u in USERS],
                      "state_files": ["database_url", "keys.json", "invitations.json"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
