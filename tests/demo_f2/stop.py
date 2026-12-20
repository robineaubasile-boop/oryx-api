"""Arrêt normal du serveur de démonstration (J2-A) et contrôle du compte rendu.

    python -m tests.demo_f2.stop

Envoie SIGTERM au serveur (PID de server.pid), attend sa sortie, puis vérifie
server_report.json : état final CLOSED, issue GRACEFUL, ressources fermées
sans échec (moteur F04-B inclus), aucune connexion réseau refusée par le
garde (aucune tentative hors boucle locale), aucun module api / Product
Analytics chargé. Sortie : contrôles SANS secret ; code 0 si tous passent.
"""
import json
import os
import signal
import sys
import time

from tests.demo_f2 import config


def _alive(pid: int) -> bool:
    """Processus encore en cours (un zombie non encore attendu par son parent
    est terminé)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def main() -> int:
    state = config.state_dir()
    pid = int(config.read_private(state / "server.pid"))
    report_path = state / "server_report.json"
    if report_path.exists():
        report_path.unlink()
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if not _alive(pid):
            break
        time.sleep(0.2)
    else:
        print(json.dumps({"stopped": False}))
        return 1
    for _ in range(50):
        if report_path.exists():
            break
        time.sleep(0.1)
    report = json.loads(config.read_private(report_path))
    closed = (report.get("close_report") or {}).get("closed", [])
    checks = {
        "arret_etat_final_closed": report["final_state"] == "closed",
        "arret_issue_graceful": report["outcome"] == "graceful",
        "arret_ressources_fermees_sans_echec": "engine" in closed and not report["close_report"]["failed"],
        "isolation_aucune_connexion_externe_tentee": report["network_guard_blocked"] == {"connect": 0, "dns": 0},
        "aucun_module_api_ni_analytics_charge": report["forbidden_modules_loaded"] == [],
    }
    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'ÉCHEC'}] {name}")
    print(json.dumps({"final_state": report["final_state"], "outcome": report["outcome"],
                      "close_report": report["close_report"], "events": [
                          {k: v for k, v in e.items() if k != "t"} for e in report["events"]],
                      "provider_simulator_calls": report["provider_simulator_calls"],
                      "network_guard_blocked": report["network_guard_blocked"]}, ensure_ascii=False))
    (state / "server.pid").unlink(missing_ok=True)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
