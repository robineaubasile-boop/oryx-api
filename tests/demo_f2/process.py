"""Identité du processus serveur de la démonstration isolée F2 (J2-A).

Aucun signal n'est envoyé, et aucune réinitialisation n'est refusée ou
permise, sur la seule foi d'un PID : un PID est réutilisable. Le serveur
enregistre à son démarrage (record_self) une identité vérifiable :

- pid ;
- boot_id du noyau (/proc/sys/kernel/random/boot_id) : un PID d'un
  démarrage antérieur de la machine ne désigne jamais le serveur ;
- instant de démarrage du processus (champ 22 de /proc/<pid>/stat, en tops
  d'horloge depuis le démarrage) : un PID réattribué a un autre instant ;
- ligne de commande exacte, qui doit être `<python> -m tests.demo_f2.server` ;
- répertoire d'état de la démonstration (ORYX_DEMO_STATE du processus),
  comparé sous forme canonique.

verify() relit /proc et exige l'égalité de chacun de ces éléments, et que le
processus ne soit pas un zombie. stop.py ouvre un pidfd AVANT la
vérification puis signale par ce pidfd : le processus vérifié est celui qui
reçoit le signal, même si le PID est réattribué entre-temps.

Le traitement pédagogique automatique (J4-A, tests.demo_f2.automation) suit la
même règle, avec son propre fichier automation.pid.

Module SANS import Oryx ni garde réseau : utilisable par stop, seed, demo.sh
et les tests.

    python -m tests.demo_f2.process status   # code 0 : serveur actif ; 1 : aucun
"""
import json
import os
import sys
from pathlib import Path

SERVER_MODULE = "tests.demo_f2.server"
PID_FILE = "server.pid"
AUTOMATION_MODULE = "tests.demo_f2.automation"
AUTOMATION_PID_FILE = "automation.pid"
SCHEMA = "oryx-demo-f2-server-identity-v1"


class IdentityError(RuntimeError):
    """L'enregistrement ne désigne pas (ou plus) le serveur de démonstration."""


def _boot_id() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()


def _stat(pid) -> tuple:
    """(état, instant de démarrage en tops) depuis /proc/<pid>/stat."""
    text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    fields = text.rsplit(")", 1)[1].split()
    return fields[0], int(fields[19])  # champs 3 et 22 de proc(5)


def _cmdline(pid) -> list:
    raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def _environ_state(pid) -> str:
    raw = Path(f"/proc/{pid}/environ").read_bytes()
    env = dict(part.decode("utf-8", "replace").split("=", 1) for part in raw.split(b"\0") if b"=" in part)
    return env.get("ORYX_DEMO_STATE") or str(Path(env.get("HOME", "/nonexistent")) / ".oryx-demo-f2")


def canonical_state(state) -> str:
    return os.path.realpath(state)


def record_self(state, module=SERVER_MODULE) -> dict:
    """Identité du processus courant (le serveur), à écrire dans server.pid."""
    pid = os.getpid()
    cmdline = _cmdline(pid)
    if cmdline[1:] != ["-m", module]:
        raise IdentityError(f"ce processus de démonstration doit être lancé par `python -m {module}`")
    return {"schema": SCHEMA, "pid": pid, "boot_id": _boot_id(), "start_ticks": _stat(pid)[1],
            "cmdline": cmdline, "state": canonical_state(state)}


def parse(text: str) -> dict:
    try:
        record = json.loads(text)
    except ValueError as exc:
        raise IdentityError("server.pid illisible (format inattendu)") from exc
    if not isinstance(record, dict) or record.get("schema") != SCHEMA:
        raise IdentityError("server.pid illisible (format inattendu)")
    if not isinstance(record.get("pid"), int) or record["pid"] <= 1:
        raise IdentityError("server.pid : PID invalide")
    return record


def verify(record: dict, state, module=SERVER_MODULE) -> int:
    """PID du serveur de démonstration vivant que record désigne ; sinon
    IdentityError (processus terminé, PID réattribué, autre programme, autre
    répertoire d'état ou autre démarrage de la machine)."""
    pid = record["pid"]
    if record.get("state") != canonical_state(state):
        raise IdentityError("server.pid ne provient pas de ce répertoire d'état")
    if record.get("boot_id") != _boot_id():
        raise IdentityError("server.pid date d'un autre démarrage de la machine")
    try:
        status, start = _stat(pid)
        cmdline = _cmdline(pid)
        environ_state = _environ_state(pid)
    except (FileNotFoundError, ProcessLookupError) as exc:
        raise IdentityError("aucun processus pour ce PID (serveur arrêté)") from exc
    except PermissionError as exc:
        raise IdentityError("processus d'un autre utilisateur") from exc
    if status in ("Z", "X"):
        raise IdentityError("processus terminé (zombie)")
    if start != record.get("start_ticks"):
        raise IdentityError("PID réattribué à un autre processus (instant de démarrage différent)")
    if cmdline != record.get("cmdline") or cmdline[1:] != ["-m", module]:
        raise IdentityError("le processus n'est pas le serveur de démonstration")
    if canonical_state(environ_state) != canonical_state(state):
        raise IdentityError("le processus sert un autre répertoire d'état")
    return pid


def active_server(state, module=SERVER_MODULE, pid_file=PID_FILE):
    """PID du serveur de démonstration actif pour ce répertoire d'état, ou
    None s'il n'y en a pas (pas de server.pid, ou enregistrement périmé).
    Un server.pid illisible lève IdentityError : l'état est indéterminé."""
    path = Path(state) / pid_file
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    record = parse(text)
    try:
        return verify(record, state, module)
    except IdentityError:
        return None


def active_automation(state):
    """Comme active_server, pour le traitement pédagogique automatique."""
    return active_server(state, AUTOMATION_MODULE, AUTOMATION_PID_FILE)


def main(argv) -> int:
    if argv[1:] != ["status"]:
        print("usage: python -m tests.demo_f2.process status", file=sys.stderr)
        return 2
    state = os.environ.get("ORYX_DEMO_STATE") or str(Path.home() / ".oryx-demo-f2")
    try:
        pid = active_server(state)
    except IdentityError as exc:
        print(f"état du serveur indéterminé : {exc}", file=sys.stderr)
        return 3
    print("serveur de démonstration actif" if pid else "aucun serveur de démonstration actif")
    return 0 if pid else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
