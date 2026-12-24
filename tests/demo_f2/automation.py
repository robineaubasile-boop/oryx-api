"""Traitement pédagogique automatique de la démonstration isolée (J4-A).

    python -m tests.demo_f2.automation prepare   # une fois, au démarrage de l'environnement
    python -m tests.demo_f2.automation           # le processus, jusqu'à SIGTERM / SIGINT
    python -m tests.demo_f2.automation stop      # arrêt normal, identité vérifiée

Processus distinct du serveur HTTPS, comme le worker d'évaluation réel. Il ne
fait que lancer core.pedagogical_automation.run_forever sur la base JETABLE
vérifiée (seed.verify_destination). Seul double : le fournisseur d'évaluation
(pedagogy_evaluator.SimulatedEvaluator).

prepare installe et active le référentiel oryx-v1 s'il ne l'est pas, puis fixe
UNE fois le cutoff (automation.json) : un redémarrage garde le même, et ne perd
donc jamais un épisode en attente.

Variables, lues ici seulement :
- ORYX_DEMO_FAULT (FAULTS) : le processus se tue lui-même (SIGKILL, aucun
  nettoyage) dès qu'il atteint ce point ;
- ORYX_DEMO_AUTOMATION=second : instance supplémentaire, pour les contrôles de
  concurrence ; elle n'écrit ni automation.pid ni automation_report.json.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import select  # noqa: E402
import signal  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from datetime import datetime  # noqa: E402

from core import evaluation_runtime as runtime  # noqa: E402
from core import evaluation_worker as worker  # noqa: E402
from core import pedagogical_automation as automation  # noqa: E402
from core import pedagogical_orchestrator as orchestrator  # noqa: E402
from core.pedagogy.taxonomy_bootstrap import (  # noqa: E402
    activate_taxonomy_v1,
    bootstrap_taxonomy_v1,
    verify_taxonomy_v1,
)
from core.taxonomy_service import RELEASE_ACTIVE, TaxonomyReleaseNotFound  # noqa: E402
from tests.demo_f2 import config, process, smoke  # noqa: E402
from tests.demo_f2.pedagogy import session_factory  # noqa: E402
from tests.demo_f2.pedagogy_evaluator import MODEL_ID, SimulatedEvaluator  # noqa: E402

SETTINGS, REPORT = "automation.json", "automation_report.json"
POLL_SECONDS, LEASE_SECONDS = 1, 5  # lease courte : la reprise d'une évaluation interrompue reste observable
BEFORE_PERSISTENCE, AFTER_PERSISTENCE = "before_persistence", "after_persistence"
BETWEEN, DURING_INFERENCE = "between_dossier_and_inference", "during_inference"
FAULTS = (BEFORE_PERSISTENCE, AFTER_PERSISTENCE, BETWEEN, DURING_INFERENCE)


def cutoff() -> datetime:
    return datetime.fromisoformat(json.loads(config.read_private(config.state_dir() / SETTINGS))["cutoff"])


def prepare() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    try:
        with sessions() as db:
            try:
                status = verify_taxonomy_v1(db).status
            except TaxonomyReleaseNotFound:
                status = bootstrap_taxonomy_v1(db).status
            if status != RELEASE_ACTIVE:
                activate_taxonomy_v1(db)
            db.commit()
        if not (config.state_dir() / SETTINGS).exists():
            now = smoke.scalar(engine, "SELECT clock_timestamp()")
            config.write_private(config.state_dir() / SETTINGS, json.dumps({"cutoff": now.isoformat()}))
    finally:
        engine.dispose()
    print(json.dumps({"referentiel": RELEASE_ACTIVE, "cutoff": cutoff().isoformat()}))
    return 0


def _die() -> None:
    print("[DEMO-F2] arrêt brutal provoqué", file=sys.stderr, flush=True)
    os.kill(os.getpid(), signal.SIGKILL)


def _dying_before(owner, name: str) -> None:
    setattr(owner, name, lambda *args, **kwargs: _die())


def _dying_after(owner, name: str) -> None:
    real = getattr(owner, name)

    def call(*args, **kwargs):
        real(*args, **kwargs)
        _die()

    setattr(owner, name, call)


def arm(fault: str, provider) -> None:
    """Place l'arrêt brutal : aucun composant n'est modifié, le processus meurt."""
    if fault == BEFORE_PERSISTENCE:  # run T3 et lease commités, sortie du modèle jamais reçue
        _dying_before(provider, "complete")
    elif fault == AFTER_PERSISTENCE:  # observations commitées, rien d'autre
        _dying_after(runtime, "_persist")
    elif fault == BETWEEN:  # dossier T5 commité, inférence jamais commencée
        _dying_before(orchestrator, "_refresh_inference")
    elif fault == DURING_INFERENCE:  # candidat T6 écrit dans une transaction jamais commitée
        _dying_after(orchestrator, "infer_competency")
    else:
        raise ValueError("ORYX_DEMO_FAULT inconnu")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    state = config.state_dir()
    primary = os.environ.get("ORYX_DEMO_AUTOMATION") != "second"
    identity = process.record_self(state, process.AUTOMATION_MODULE)
    if primary and process.active_automation(state) is not None:
        raise RuntimeError("le traitement automatique est déjà actif pour ce répertoire d'état")
    engine = smoke.db_engine()  # destination vérifiée
    provider, fault = SimulatedEvaluator(), os.environ.get("ORYX_DEMO_FAULT")
    if fault:
        arm(fault, provider)
    counts = {"cycles": 0, "cycles_sans_travail": 0}
    real_cycle = automation.run_cycle

    def counted(*args) -> int:
        processed = real_cycle(*args)
        counts["cycles"] += 1
        counts["cycles_sans_travail"] += not processed
        return processed

    automation.run_cycle = counted
    settings = worker.WorkerConfig(cutoff=cutoff(), poll_seconds=POLL_SECONDS, lease_seconds=LEASE_SECONDS,
                                   llm_timeout_seconds=60, model_id=MODEL_ID)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    if primary:
        config.write_private(state / process.AUTOMATION_PID_FILE, json.dumps(identity))
    else:
        logging.info("[DEMO-F2] second_instance")
    started = time.monotonic()
    try:
        automation.run_forever(session_factory(engine), settings, provider, stop)
    finally:
        engine.dispose()
        if primary:
            config.write_private(state / REPORT, json.dumps({
                **counts, "duree_s": round(time.monotonic() - started, 1), "pause_s": POLL_SECONDS,
                "appels_evaluateur_simule": provider.calls, "network_guard_blocked": network_guard.blocked()}))
    return 0


def stop_running() -> int:
    """Même règle que stop.py : pidfd ouvert AVANT la vérification d'identité.
    Codes : 0 arrêté ; 1 pas d'arrêt dans le délai ; 3 aucun processus vérifié."""
    state = config.state_dir()
    try:
        record = process.parse(config.read_private(state / process.AUTOMATION_PID_FILE))
        pidfd = os.pidfd_open(record["pid"])
    except (FileNotFoundError, ProcessLookupError, PermissionError, process.IdentityError):
        print("aucun traitement automatique actif")
        return 3
    try:
        try:
            process.verify(record, state, process.AUTOMATION_MODULE)
        except process.IdentityError as exc:
            print(f"aucun signal envoyé : {exc}")
            return 3
        signal.pidfd_send_signal(pidfd, signal.SIGTERM)
        if not select.select([pidfd], [], [], 60)[0]:
            print("le traitement automatique ne s'est pas arrêté")
            return 1
    finally:
        os.close(pidfd)
    (state / process.AUTOMATION_PID_FILE).unlink(missing_ok=True)
    print("traitement automatique arrêté")
    return 0


if __name__ == "__main__":
    sys.exit({(): main, ("prepare",): prepare, ("stop",): stop_running}[tuple(sys.argv[1:])]())
