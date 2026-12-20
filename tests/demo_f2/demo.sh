#!/usr/bin/env bash
# Démonstration isolée F2 (J2-A) — orchestration locale.
#
#   tests/demo_f2/demo.sh up        # PostgreSQL jetable + base migrée + invitations + serveur HTTPS
#   tests/demo_f2/demo.sh check     # contrôles fonctionnels et de sécurité (serveur en marche, base fraîche)
#   tests/demo_f2/demo.sh otp EMAIL # dernier code OTP « envoyé » à EMAIL (boîte d'envoi simulée, opérateur)
#   tests/demo_f2/demo.sh down      # arrêt normal du serveur + contrôle du compte rendu
#   tests/demo_f2/demo.sh destroy   # arrêt + suppression du cluster et de l'état
#
# PYTHON : interpréteur où ci/requirements-ci.txt est installé (défaut python3.11).
# Chaque commande Python tourne dans un environnement VIDÉ (env -i) : aucune
# variable Railway, DATABASE_*, PG*, clé fournisseur ni proxy n'est transmise.
set -euo pipefail

cd "$(dirname "$0")/../.."
state="${ORYX_DEMO_STATE:-$HOME/.oryx-demo-f2}"
python="${PYTHON:-python3.11}"
run=(env -i "PATH=/usr/bin:/bin" "HOME=$HOME" "ORYX_DEMO_STATE=$state" "ORYX_DEMO_PORT=${ORYX_DEMO_PORT:-8443}")

case "${1:-}" in
  up)
    ORYX_DEMO_STATE="$state" tests/demo_f2/postgres.sh start
    "${run[@]}" "$python" -m tests.demo_f2.seed
    "${run[@]}" "$python" -m tests.demo_f2.tls
    "${run[@]}" "$python" -m tests.demo_f2.server >"$state/server.log" 2>&1 &
    for _ in $(seq 1 100); do
      grep -q "Application startup complete" "$state/server.log" 2>/dev/null && break
      sleep 0.2
    done
    grep -q "Application startup complete" "$state/server.log" || { tail -20 "$state/server.log"; exit 1; }
    echo "backend F2 prêt : https://localhost:${ORYX_DEMO_PORT:-8443} (certificat : $state/tls-cert.pem)"
    ;;
  check)
    "${run[@]}" "$python" -m tests.demo_f2.smoke
    ;;
  otp)
    "${run[@]}" "$python" -c "import sys; from tests.demo_f2.simulators import read_outbox_code as r; print(r(sys.argv[1]))" "${2:?email}"
    ;;
  down)
    "${run[@]}" "$python" -m tests.demo_f2.stop
    ;;
  destroy)
    "${run[@]}" "$python" -m tests.demo_f2.stop 2>/dev/null || true
    ORYX_DEMO_STATE="$state" tests/demo_f2/postgres.sh destroy
    rm -rf "$state"
    ;;
  *)
    echo "usage: tests/demo_f2/demo.sh up|check|otp EMAIL|down|destroy" >&2
    exit 2
    ;;
esac
