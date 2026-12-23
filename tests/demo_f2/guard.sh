# Gardes communes de la démonstration isolée F2 (sourcé par postgres.sh et demo.sh).
#
# Aucune opération (démarrage, arrêt, suppression) ne peut viser autre chose
# que les ressources DÉDIÉES à la démonstration :
#
# - répertoire d'état : chemin absolu canonique, jamais /, $HOME, la racine du
#   dépôt ni un répertoire système ; marqué par .oryx-demo-f2-state. Un
#   répertoire existant, non vide et sans marqueur est refusé ;
# - données du cluster : chemin absolu canonique dont le nom est
#   oryx-demo-f2-<suffixe>, jamais le cluster système ; marqué par
#   .oryx-demo-f2-cluster après initdb. Arrêt et suppression exigent le
#   marqueur ; un répertoire existant sans marqueur n'est jamais touché ;
# - port : 1024..65535, jamais 5432 (port des clusters système).
#
# Chaque refus sort en code 3, sans rien modifier.

DEMO_STATE_MARKER=".oryx-demo-f2-state"
DEMO_CLUSTER_MARKER=".oryx-demo-f2-cluster"
DEMO_MARKER_TEXT="oryx-demo-f2"

demo_refuse() {
  echo "démonstration isolée : refus — $*" >&2
  exit 3
}

demo_canonical() {
  # Chemin absolu canonique (le répertoire peut ne pas exister encore).
  local path="$1"
  [[ "$path" == /* ]] || demo_refuse "chemin non absolu"
  [[ "$path" != *"/../"* && "$path" != *"/.." && "$path" != *"/./"* ]] || demo_refuse "chemin non canonique"
  realpath -m -- "$path"
}

demo_forbidden_dir() {
  local path="$1" repo
  repo="$(realpath -m -- "$(dirname "${BASH_SOURCE[0]}")/../..")"
  case "$path" in
    /|/root|/home|/tmp|/var|/var/tmp|/usr|/usr/*|/etc|/etc/*|/bin|/sbin|/lib|/lib/*|/opt|/srv|/boot|/dev|/dev/*|/proc|/proc/*|/sys|/sys/*|/var/lib|/var/lib/postgresql|/var/lib/postgresql/*)
      return 0 ;;
  esac
  # $HOME lui-même, le dépôt, ses parents et son contenu (jamais d'état ni de données dans le dépôt).
  [[ "$path" == "$(realpath -m -- "$HOME")" || "$path" == "$repo" || "$repo" == "$path"/* \
     || "$path" == "$repo"/* ]] && return 0
  return 1
}

# Valide (et crée au besoin) le répertoire d'état ; affiche son chemin canonique.
demo_state_dir() {
  local state
  state="$(demo_canonical "$1")"
  demo_forbidden_dir "$state" && demo_refuse "répertoire d'état interdit"
  if [[ -e "$state" ]]; then
    [[ -d "$state" && ! -L "$1" ]] || demo_refuse "répertoire d'état invalide"
    if [[ ! -f "$state/$DEMO_STATE_MARKER" ]]; then
      [[ -z "$(ls -A -- "$state")" ]] || demo_refuse "répertoire d'état existant sans marqueur de démonstration"
      printf '%s\n' "$DEMO_MARKER_TEXT" > "$state/$DEMO_STATE_MARKER"
    fi
    [[ "$(cat -- "$state/$DEMO_STATE_MARKER")" == "$DEMO_MARKER_TEXT" ]] || demo_refuse "marqueur d'état invalide"
  else
    mkdir -p -m 0700 -- "$state"
    printf '%s\n' "$DEMO_MARKER_TEXT" > "$state/$DEMO_STATE_MARKER"
  fi
  chmod 0700 -- "$state"
  printf '%s\n' "$state"
}

# Valide le chemin des données du cluster ; affiche son chemin canonique.
demo_cluster_dir() {
  local data
  data="$(demo_canonical "$1")"
  [[ "$(basename -- "$data")" =~ ^oryx-demo-f2-[a-z0-9][a-z0-9-]*$ ]] || demo_refuse "données du cluster hors du nom dédié oryx-demo-f2-*"
  demo_forbidden_dir "$data" && demo_refuse "données du cluster interdites"
  [[ ! -L "$1" ]] || demo_refuse "données du cluster : lien symbolique refusé"
  printf '%s\n' "$data"
}

# Le cluster existant est-il celui de la démonstration ? (0 oui, 1 absent, refus sinon)
demo_cluster_owned() {
  local data="$1"
  if [[ ! -e "$data" ]]; then
    return 1
  fi
  [[ -d "$data" ]] || demo_refuse "données du cluster : pas un répertoire"
  if [[ -f "$data/$DEMO_CLUSTER_MARKER" && -f "$data/PG_VERSION" ]] \
      && [[ "$(cat -- "$data/$DEMO_CLUSTER_MARKER")" == "$DEMO_MARKER_TEXT" ]]; then
    return 0
  fi
  [[ -z "$(ls -A -- "$data")" ]] && return 1
  demo_refuse "répertoire de données existant sans marqueur de démonstration"
}

demo_port() {
  local port="$1"
  [[ "$port" =~ ^[0-9]{4,5}$ ]] && (( port >= 1024 && port <= 65535 && port != 5432 )) \
    || demo_refuse "port PostgreSQL non dédié (1024..65535, jamais 5432)"
  printf '%s\n' "$port"
}
