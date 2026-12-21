#!/usr/bin/env bash
# Démonstration isolée F2 (J2-A) : PostgreSQL 16 JETABLE, local, hors de tout
# cluster existant.
#
#   tests/demo_f2/postgres.sh start   # crée (si besoin) et démarre le cluster
#   tests/demo_f2/postgres.sh stop    # arrêt rapide
#   tests/demo_f2/postgres.sh destroy # arrêt + suppression du répertoire de données
#
# - Répertoire d'état : $ORYX_DEMO_STATE (défaut ~/.oryx-demo-f2), hors du dépôt ;
#   données du cluster : $ORYX_DEMO_PG_DATA (défaut /var/tmp/oryx-demo-f2-pg16,
#   accessible à l'utilisateur système postgres quand la démo tourne en root).
# - Écoute 127.0.0.1 uniquement (listen_addresses), port $ORYX_DEMO_PG_PORT
#   (défaut 55433), socket Unix à côté des données ; authentification
#   scram-sha-256, mot de passe aléatoire (openssl rand), jamais affiché.
# - Base unique oryx_demo_j2a_test, marquée du commentaire sentinelle
#   'oryx-disposable-test-db' (tests/pg_guard.py) : aucune autre base n'est
#   jamais visée par la démonstration.
# - L'URL (avec le mot de passe) est écrite dans $STATE/database_url, mode 0600.
# Aucune variable PG* ni DATABASE_* n'est exportée.
#
# Ressources DÉDIÉES uniquement (tests/demo_f2/guard.sh, refus en code 3) :
# - état : chemin absolu, jamais /, $HOME, le dépôt ni un répertoire système,
#   marqué .oryx-demo-f2-state ; un répertoire non vide sans marqueur est refusé ;
# - données : nom oryx-demo-f2-*, jamais sous /var/lib/postgresql, marquées
#   .oryx-demo-f2-cluster dès initdb ; arrêt et suppression exigent ce marqueur
#   et PG_VERSION ; un répertoire existant non marqué n'est jamais touché ;
# - port : jamais 5432 ;
# - suppression : le répertoire de données marqué, le répertoire de socket s'il
#   est vide, et le seul fichier database_url de l'état ; rien d'autre.
set -euo pipefail

source "$(dirname "$0")/guard.sh"

action="${1:?usage: tests/demo_f2/postgres.sh start|stop|destroy}"
state="$(demo_state_dir "${ORYX_DEMO_STATE:-$HOME/.oryx-demo-f2}")"
port="$(demo_port "${ORYX_DEMO_PG_PORT:-55433}")"
bin="/usr/lib/postgresql/16/bin"
data="$(demo_cluster_dir "${ORYX_DEMO_PG_DATA:-/var/tmp/oryx-demo-f2-pg16}")"
socket="$(demo_cluster_dir "$data-socket")"
database="oryx_demo_j2a_test"
role="oryx_demo"

require_pg() {
  if [[ ! -x "$bin/postgres" ]]; then
    echo "PostgreSQL 16 introuvable ($bin)" >&2
    exit 2
  fi
}

# initdb et postgres refusent root : exécution sous l'utilisateur système postgres.
as_pg() {
  if [[ "$(id -u)" == "0" ]]; then
    runuser -u postgres -- "$@"
  else
    "$@"
  fi
}

case "$action" in
  start)
    require_pg
    if ! demo_cluster_owned "$data"; then
      [[ ! -e "$socket" || -z "$(ls -A -- "$socket")" ]] || demo_refuse "répertoire de socket existant non vide"
      mkdir -p -m 0700 "$data" "$socket"
      [[ "$(id -u)" == "0" ]] && chown postgres:postgres "$data" "$socket"
      password="$(openssl rand -hex 24)"
      as_pg "$bin/initdb" -D "$data" -U postgres --auth-local=peer --auth-host=scram-sha-256 \
        --encoding=UTF8 --locale=C.UTF-8 >/dev/null
      printf '%s\n' "$DEMO_MARKER_TEXT" > "$data/$DEMO_CLUSTER_MARKER"
      [[ "$(id -u)" == "0" ]] && chown postgres:postgres "$data/$DEMO_CLUSTER_MARKER"
      cat >> "$data/postgresql.conf" <<EOF
listen_addresses = '127.0.0.1'
port = $port
unix_socket_directories = '$socket'
EOF
      as_pg "$bin/pg_ctl" -D "$data" -l "$data/server.log" -w start >/dev/null
      # Mot de passe transmis par l'entrée standard, jamais en argument de processus.
      as_pg "$bin/psql" -h "$socket" -p "$port" -U postgres -d postgres -v ON_ERROR_STOP=1 -q <<SQL
CREATE ROLE $role LOGIN PASSWORD '$password';
CREATE DATABASE $database OWNER $role;
COMMENT ON DATABASE $database IS 'oryx-disposable-test-db';
SQL
      as_pg "$bin/psql" -h "$socket" -p "$port" -U postgres -d "$database" -v ON_ERROR_STOP=1 -q \
        -c "ALTER SCHEMA public OWNER TO $role"
      umask 077
      printf 'postgresql+psycopg2://%s:%s@127.0.0.1:%s/%s\n' "$role" "$password" "$port" "$database" > "$state/database_url"
      echo "cluster jetable créé : base $database, 127.0.0.1:$port"
    else
      as_pg "$bin/pg_ctl" -D "$data" -l "$data/server.log" -w start >/dev/null 2>&1 || true
      echo "cluster jetable démarré : base $database, 127.0.0.1:$port"
    fi
    ;;
  stop)
    if demo_cluster_owned "$data"; then
      require_pg
      as_pg "$bin/pg_ctl" -D "$data" -m fast -w stop >/dev/null 2>&1 || true
      echo "cluster jetable arrêté"
    else
      echo "aucun cluster de démonstration"
    fi
    ;;
  destroy)
    if demo_cluster_owned "$data"; then
      require_pg
      as_pg "$bin/pg_ctl" -D "$data" -m fast -w stop >/dev/null 2>&1 || true
      if as_pg "$bin/pg_ctl" -D "$data" status >/dev/null 2>&1; then
        demo_refuse "le cluster de démonstration ne s'est pas arrêté"
      fi
      rm -rf -- "$data"
    elif [[ -d "$data" ]]; then
      rmdir -- "$data"  # répertoire vide (initdb interrompu)
    fi
    if [[ -d "$socket" ]]; then
      rmdir -- "$socket" || demo_refuse "répertoire de socket non vide : laissé en place"
    fi
    rm -f -- "$state/database_url"
    echo "cluster jetable supprimé"
    ;;
  *)
    echo "action inconnue : $action" >&2
    exit 2
    ;;
esac
