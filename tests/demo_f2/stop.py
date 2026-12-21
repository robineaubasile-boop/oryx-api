"""Arrêt normal du serveur de démonstration (J2-A) et contrôle du compte rendu.

    python -m tests.demo_f2.stop

Identité vérifiée AVANT tout signal (process.verify) : un pidfd est ouvert
sur le PID de server.pid, puis le processus doit être le serveur de
démonstration enregistré (même démarrage de la machine, même instant de
démarrage, ligne de commande `python -m tests.demo_f2.server`, même
répertoire d'état). Sinon : refus, aucun signal envoyé, server.pid laissé
en place (code 3). SIGTERM est envoyé PAR LE PIDFD : il atteint le processus
vérifié, jamais un processus qui aurait reçu le même PID entre-temps.

Attend ensuite sa sortie, puis vérifie server_report.json : état final
CLOSED, issue GRACEFUL, ressources fermées sans échec (moteur F04-B et verrou
de démonstration inclus), confiance proxy désactivée, aucune connexion réseau
refusée par le garde (aucune tentative hors boucle locale), aucun module
api / Product Analytics chargé. Sortie : contrôles SANS secret ; code 0 si
tous passent.
"""
import json
import os
import select
import signal
import sys
import time

from tests.demo_f2 import config, process

REFUSED = 3


def _refuse(reason: str) -> int:
    print(json.dumps({"stopped": False, "signal_sent": False, "reason": reason}, ensure_ascii=False))
    return REFUSED


def main() -> int:
    state = config.state_dir()
    try:
        record = process.parse(config.read_private(state / process.PID_FILE))
    except FileNotFoundError:
        return _refuse("aucun server.pid : aucun serveur de démonstration enregistré")
    except (process.IdentityError, PermissionError) as exc:
        return _refuse(str(exc))
    try:
        pidfd = os.pidfd_open(record["pid"])
    except ProcessLookupError:
        return _refuse("aucun processus pour ce PID (serveur arrêté)")
    try:
        try:
            process.verify(record, state)
        except process.IdentityError as exc:
            return _refuse(str(exc))
        report_path = state / "server_report.json"
        if report_path.exists():
            report_path.unlink()
        signal.pidfd_send_signal(pidfd, signal.SIGTERM)
        # Le pidfd devient lisible à la sortie du processus (zombie compris).
        if not select.select([pidfd], [], [], 60)[0]:
            print(json.dumps({"stopped": False, "signal_sent": True}))
            return 1
    finally:
        os.close(pidfd)
    for _ in range(50):
        if report_path.exists():
            break
        time.sleep(0.1)
    else:
        print(json.dumps({"stopped": True, "signal_sent": True, "server_report": "absent"}))
        return 1
    report = json.loads(config.read_private(report_path))
    closed = (report.get("close_report") or {}).get("closed", [])
    checks = {
        "arret_etat_final_closed": report["final_state"] == "closed",
        "arret_issue_graceful": report["outcome"] == "graceful",
        "arret_ressources_fermees_sans_echec": {"engine", "demo_lock"} <= set(closed)
        and not report["close_report"]["failed"],
        "confiance_proxy_desactivee": report.get("proxy_headers") == {
            "configured": False, "forwarded_allow_ips": [], "middleware_loaded": False},
        "isolation_aucune_connexion_externe_tentee": report["network_guard_blocked"] == {"connect": 0, "dns": 0},
        "aucun_module_api_ni_analytics_charge": report["forbidden_modules_loaded"] == [],
    }
    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'ÉCHEC'}] {name}")
    print(json.dumps({"final_state": report["final_state"], "outcome": report["outcome"],
                      "close_report": report["close_report"], "events": [
                          {k: v for k, v in e.items() if k != "t"} for e in report["events"]],
                      "provider_simulator_calls": report["provider_simulator_calls"],
                      "network_guard_blocked": report["network_guard_blocked"],
                      "proxy_headers": report.get("proxy_headers")}, ensure_ascii=False))
    (state / process.PID_FILE).unlink(missing_ok=True)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
