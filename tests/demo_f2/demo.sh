#!/usr/bin/env bash
# Démonstration isolée F2 (J2-A, J2-B) — orchestration locale.
#
#   tests/demo_f2/demo.sh up        # PostgreSQL jetable + base migrée + invitations + serveur HTTPS
#   tests/demo_f2/demo.sh check     # contrôles fonctionnels et de sécurité (serveur en marche, base fraîche)
#   tests/demo_f2/demo.sh browser   # parcours web-v2 complet dans Chromium (Playwright local, base fraîche)
#   tests/demo_f2/demo.sh pedagogy  # J3-B : deux profils pédagogiques inférés (serveur en marche, base fraîche)
#   tests/demo_f2/demo.sh profiles  # J3-B : relit ces profils depuis la base (nouveau processus)
#   tests/demo_f2/demo.sh guidance  # J3-C : consignes adaptées à ces profils (après pedagogy, serveur facultatif)
#   tests/demo_f2/demo.sh decrypter # J3-D1 : même demande Décrypter pour ces deux profils (après pedagogy)
#   tests/demo_f2/demo.sh decrypter-browser
#                                   # J3-D1 : la même démonstration dans web-v2 (Chromium, après pedagogy)
#   tests/demo_f2/demo.sh education # J3-D2 : même question Éducation pour ces deux profils (après pedagogy)
#   tests/demo_f2/demo.sh education-browser
#                                   # J3-D2 : la même démonstration dans web-v2 (Chromium, après pedagogy)
#   tests/demo_f2/demo.sh bidirectional
#                                   # J3-D3 : apprendre dans Éducation, en bénéficier dans Décrypter (après pedagogy,
#                                   # une seule fois par base ; ajoute une utilisatrice fictive, chloe)
#   tests/demo_f2/demo.sh bidirectional-browser
#                                   # J3-D3 : la même démonstration dans web-v2 (Chromium, après pedagogy seulement)
#   tests/demo_f2/demo.sh coach     # J3-E : Coach et le profil commun, dans les deux sens (après pedagogy, une seule
#                                   # fois par base, sans bidirectional ; ajoute une utilisatrice fictive, chloe)
#   tests/demo_f2/demo.sh coach-browser
#                                   # J3-E : la même démonstration dans web-v2 (Chromium, après pedagogy seulement)
#   tests/demo_f2/demo.sh progression
#                                   # J3-G : progression réelle lue dans Profil (après pedagogy, une seule fois par
#                                   # base, sans bidirectional ; ajoute deux utilisatrices fictives, chloe et daphne)
#   tests/demo_f2/demo.sh progression-browser
#                                   # J3-G : la même démonstration dans web-v2 (Chromium, après pedagogy seulement)
#   tests/demo_f2/demo.sh up-automatic
#                                   # J4-A : up, puis traitement pédagogique automatique (processus distinct) ; à la
#                                   # place de up, jamais avec les démonstrations où l'opérateur évalue lui-même
#   tests/demo_f2/demo.sh automatic # J4-A : la chaîne avance seule, pannes et concurrence (après up-automatic, base fraîche)
#   tests/demo_f2/demo.sh automatic-browser
#                                   # J4-A : le même parcours dans web-v2 (Chromium, après up-automatic, base fraîche)
#   tests/demo_f2/demo.sh invitation alice|bruno
#                                   # lien d'activation de l'interface (jeton dans le fragment, opérateur)
#   tests/demo_f2/demo.sh otp EMAIL # dernier code OTP « envoyé » à EMAIL (boîte d'envoi simulée, opérateur)
#   tests/demo_f2/demo.sh down      # arrêt normal du serveur + contrôle du compte rendu
#   tests/demo_f2/demo.sh destroy   # arrêt + suppression du cluster et de l'état
#
# PYTHON : interpréteur où ci/requirements-ci.txt est installé (défaut python3.11).
# Chaque commande Python tourne dans un environnement VIDÉ (env -i) : aucune
# variable Railway, DATABASE_*, PG*, clé fournisseur ni proxy n'est transmise.
#
# Ressources DÉDIÉES uniquement (tests/demo_f2/guard.sh, refus en code 3) :
# répertoire d'état validé et marqué .oryx-demo-f2-state avant toute
# commande ; `up` refuse de démarrer si un serveur de démonstration est déjà
# actif ; l'arrêt passe par stop.py (identité du processus vérifiée avant
# tout signal) ; `destroy` refuse tant qu'un serveur est actif, puis ne
# supprime que les fichiers connus de la démonstration et le répertoire
# d'état s'il est alors vide (jamais rm -rf).
set -euo pipefail

cd "$(dirname "$0")/../.."
source tests/demo_f2/guard.sh
state="$(demo_state_dir "${ORYX_DEMO_STATE:-$HOME/.oryx-demo-f2}")"
python="${PYTHON:-python3.11}"
run=(env -i "PATH=/usr/bin:/bin" "HOME=$HOME" "ORYX_DEMO_STATE=$state" "ORYX_DEMO_PORT=${ORYX_DEMO_PORT:-8443}")
# Fichiers que la démonstration écrit dans son répertoire d'état (seuls supprimés).
state_files=("$DEMO_STATE_MARKER" database_url keys.json invitations.json outbox.jsonl tls-cert.pem tls-key.pem
             server.pid server.log server_report.json smoke_report.json pedagogy_report.json pedagogy_profiles.md
             guidance_report.json guidance_comparison.md decrypter_report.json decrypter_comparison.md
             education_report.json education_comparison.md
             bidirectional_state.json bidirectional_report.json bidirectional_comparison.md
             coach_report.json coach_comparison.md portfolio_report.json portfolio_comparison.md
             progression_report.json progression_comparison.md progression_cards.json
             automation.pid automation.log automation.json automation_report.json
             automatic_report.json automatic_comparison.md)

server_active() {
  # 0 : serveur actif ; 1 : aucun ; autre : indéterminé (traité comme actif).
  local status=0
  "${run[@]}" "$python" -m tests.demo_f2.process status >/dev/null || status=$?
  return "$status"
}

stop_automation() {
  # Code 3 : aucun processus vérifié, rien à arrêter.
  local status=0
  [[ -e "$state/automation.pid" ]] || return 0
  "${run[@]}" "$python" -m tests.demo_f2.automation stop || status=$?
  [[ "$status" == "0" || "$status" == "3" ]] || demo_refuse "traitement automatique toujours actif"
}

case "${1:-}" in
  up-automatic)
    "$0" up
    "${run[@]}" "$python" -m tests.demo_f2.automation prepare
    "${run[@]}" "$python" -m tests.demo_f2.automation >>"$state/automation.log" 2>&1 &
    for _ in $(seq 1 100); do
      grep -q "automation_started" "$state/automation.log" 2>/dev/null && break
      sleep 0.2
    done
    grep -q "automation_started" "$state/automation.log" || { tail -20 "$state/automation.log"; exit 1; }
    echo "traitement pédagogique automatique actif (démonstration seulement)"
    ;;
  automatic)
    "${run[@]}" "$python" -m tests.demo_f2.automatic
    ;;
  up)
    status=0
    server_active || status=$?
    [[ "$status" == "1" ]] || demo_refuse "un serveur de démonstration est déjà actif, ou état indéterminé (demo.sh down)"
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
  pedagogy)
    "${run[@]}" "$python" -m tests.demo_f2.pedagogy
    ;;
  profiles)
    "${run[@]}" "$python" -m tests.demo_f2.pedagogy read
    ;;
  guidance)
    "${run[@]}" "$python" -m tests.demo_f2.guidance
    ;;
  decrypter)
    "${run[@]}" "$python" -m tests.demo_f2.decrypter
    ;;
  education)
    "${run[@]}" "$python" -m tests.demo_f2.education
    ;;
  bidirectional)
    "${run[@]}" "$python" -m tests.demo_f2.bidirectional
    ;;
  coach)
    "${run[@]}" "$python" -m tests.demo_f2.coach
    ;;
  portfolio)
    "${run[@]}" "$python" -m tests.demo_f2.portfolio
    ;;
  progression)
    "${run[@]}" "$python" -m tests.demo_f2.progression
    ;;
  progression-browser)
    # Opérateur (préparation, puis évaluation) et navigateur alternent.
    "${run[@]}" "$python" -m tests.demo_f2.progression prepare
    "$0" progression-page avant
    "${run[@]}" "$python" -m tests.demo_f2.progression evaluate
    "$0" progression-page apres
    ;;
  automatic-browser)
    # Aucune étape d'opérateur entre les messages et le profil.
    "${run[@]}" "$python" -m tests.demo_f2.automatic prepare
    "$0" automatic-page
    ;;
  bidirectional-browser|coach-browser|portfolio-browser)
    # Opérateur (préparation, puis évaluation) et navigateur alternent.
    "${run[@]}" "$python" -m tests.demo_f2.bidirectional prepare
    [[ "$1" != portfolio-browser ]] || "${run[@]}" "$python" -m tests.demo_f2.portfolio theses
    "$0" "${1%-browser}-page" avant
    "${run[@]}" "$python" -m tests.demo_f2.bidirectional evaluate
    "$0" "${1%-browser}-page" apres
    ;;
  browser|bidirectional-page|coach-page|portfolio-page|progression-page|decrypter-browser|education-browser|automatic-page)
    script="${1%-browser}"  # browser, decrypter ou education
    script="${script%-page}"
    # Outil local hors CI : Node et le module playwright de la machine.
    env -i "PATH=$PATH" "HOME=$HOME" "NODE_PATH=${NODE_PATH:-}" "ORYX_DEMO_STATE=$state" \
      "PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH:-}" "ORYX_DEMO_PORT=${ORYX_DEMO_PORT:-8443}" \
      "ORYX_DEMO_SHOTS=${ORYX_DEMO_SHOTS:-}" \
      node "tests/demo_f2/web/${script}_check.js" "${2:-}"
    ;;
  invitation)
    # Le jeton est placé dans le FRAGMENT (#invitation=...) : jamais transmis au
    # serveur, jamais journalisé ; l'interface le retire de l'URL aussitôt lu.
    "${run[@]}" "$python" -c "import json, os, sys
inv = json.load(open(os.path.join(os.environ['ORYX_DEMO_STATE'], 'invitations.json')))[sys.argv[1]]
print('https://localhost:%s/demo-f2/#invitation=%s' % (os.environ['ORYX_DEMO_PORT'], inv['token']))" "${2:?alice|bruno}"
    ;;
  otp)
    "${run[@]}" "$python" -c "import sys; from tests.demo_f2.simulators import read_outbox_code as r; print(r(sys.argv[1]))" "${2:?email}"
    ;;
  down)
    stop_automation
    "${run[@]}" "$python" -m tests.demo_f2.stop
    ;;
  destroy)
    stop_automation
    status=0
    server_active || status=$?
    if [[ "$status" == "0" ]]; then
      "${run[@]}" "$python" -m tests.demo_f2.stop || true
      status=0
      server_active || status=$?
    fi
    [[ "$status" == "1" ]] || demo_refuse "serveur de démonstration actif ou état indéterminé : rien n'est supprimé"
    ORYX_DEMO_STATE="$state" tests/demo_f2/postgres.sh destroy
    for name in "${state_files[@]}"; do
      rm -f -- "$state/$name" "$state/$name.tmp"
    done
    rmdir -- "$state" 2>/dev/null || echo "répertoire d'état non vide (fichiers étrangers à la démonstration) : laissé en place" >&2
    ;;
  *)
    echo "usage: tests/demo_f2/demo.sh up|check|pedagogy|profiles|guidance|decrypter|education|browser|decrypter-browser|education-browser|bidirectional|bidirectional-browser|coach|coach-browser|portfolio|portfolio-browser|progression|progression-browser|up-automatic|automatic|automatic-browser|invitation NAME|otp EMAIL|down|destroy" >&2
    exit 2
    ;;
esac
