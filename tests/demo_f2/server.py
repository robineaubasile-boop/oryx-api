"""Serveur de la démonstration isolée F2 (J2-A).

    python -m tests.demo_f2.server

Sert la VÉRITABLE enveloppe F04-C (core.f2_runtime.entrypoint.F2Envelope),
inchangée, avec son vrai lifespan : configuration F04-B (mappage explicite,
clés de test), moteur F04-B, précontrôle PostgreSQL, compositions Auth et
Personnel, porte F-02A (registre inchangé : /web-v2 reste 404, routes
historiques 410). Seuls les fournisseurs externes sont remplacés, par
resources_factory, comme le banc tests/f04c_support.Bench.

Isolation :
- garde réseau installé AVANT tout import Oryx (network_guard) ;
- destination de la base vérifiée formellement avant le démarrage
  (seed.verify_destination) ; libpq n'étant pas couvert par le garde Python,
  c'est cette vérification qui atteste la base ;
- aucune lecture de os.environ pour F2 ; ni api.py ni product_analytics ne
  sont importés (vérifié et rapporté).

TLS : Uvicorn sert directement https://localhost:8443 (certificat local,
tls.py) ; pair TCP direct, sans proxy : le résolveur IP provisoire
(PeerAddressResolver) est utilisé tel quel, ce qui ne valide PAS P1 / F04-D.

Arrêt : SIGINT / SIGTERM -> arrêt Uvicorn -> lifespan.shutdown -> DRAINING,
attente des travaux, fermeture des ressources -> CLOSED. Le compte rendu
(server_report.json, sans secret) est écrit à la sortie. drain_timeout reste
None (aucune valeur inventée : F04-E non qualifiée).
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

import uvicorn  # noqa: E402

from core.f2_runtime import entrypoint as ep  # noqa: E402
from core.f2_runtime.database import create_f2_engine  # noqa: E402
from core.f2_runtime.resources import F2Resources, ResourceOwner  # noqa: E402
from tests.demo_f2 import config, simulators, tls  # noqa: E402
from tests.demo_f2.seed import verify_destination  # noqa: E402

log = logging.getLogger("oryx.demo_f2")
EVENTS = []
SAFE_KINDS = ("STATE", "OUTCOME")


def observe(kind, fields):
    """Seuls les changements d'état et l'issue sont journalisés (aucun champ
    libre : jamais de secret, d'identifiant de requête ni de corps)."""
    if kind in SAFE_KINDS:
        entry = {"t": round(time.time(), 3), "kind": kind,
                 **{k: v for k, v in fields.items() if k in ("old", "new", "outcome")}}
        EVENTS.append(entry)
        log.info("[DEMO-F2] %s %s", kind, " ".join(f"{k}={v}" for k, v in entry.items() if k not in ("t", "kind")))


def resources_factory(f2_config):
    owner = ResourceOwner()
    engine = create_f2_engine(f2_config.database_url)
    owner.own("engine", engine, engine.dispose)
    providers = {"supabase": simulators.DemoSupabase(), "mailer": simulators.DemoMailer(),
                 "eodhd": simulators.DemoEodhd(), "fmp": simulators.DemoFmp(), "claude": simulators.DemoClaude()}
    for name in ("supabase", "mailer", "eodhd", "fmp", "claude"):
        owner.own("resend" if name == "mailer" else name, providers[name], None)
    return F2Resources(owner, engine=engine, **providers)


def loaded_forbidden_modules() -> list:
    return sorted(m for m in sys.modules if m == "api" or m.startswith("core.product_analytics")
                  or m.startswith("core._activity"))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    url = config.database_url()
    destination = verify_destination(url)
    log.info("[DEMO-F2] destination database=%s server=%s:%s postgres=%s sentinel=ok", destination["database"],
             destination["server_address"], destination["server_port"], destination["postgres_major"])
    cert, key = tls.ensure_certificate()
    envelope = ep.F2Envelope(environ=config.environ(url, config.load_keys()), resources_factory=resources_factory,
                             observer=observe)
    server = uvicorn.Server(uvicorn.Config(envelope, host="127.0.0.1", port=config.PORT, lifespan="on",
                                           ssl_certfile=str(cert), ssl_keyfile=str(key), log_level="info",
                                           server_header=False, date_header=True))
    started = time.time()
    config.write_private(config.state_dir() / "server.pid", str(os.getpid()))
    try:
        server.run()
    finally:
        report = {
            "origin": config.ORIGIN,
            "destination": destination,
            "final_state": envelope.state,
            "outcome": envelope.outcome,
            "startup_failure": envelope.failure,
            "close_report": None if envelope.close_report is None else {
                "closed": list(envelope.close_report.closed), "failed": list(envelope.close_report.failed),
                "borrowed": list(envelope.close_report.borrowed)},
            "events": EVENTS,
            "provider_simulator_calls": simulators.CALLS.counts,
            "network_guard_blocked": network_guard.blocked(),
            "forbidden_modules_loaded": loaded_forbidden_modules(),
            "uptime_s": round(time.time() - started, 1),
        }
        config.write_private(config.state_dir() / "server_report.json", json.dumps(report, indent=2))
        log.info("[DEMO-F2] final_state=%s outcome=%s", envelope.state, envelope.outcome)
    return 0 if envelope.outcome in (None, ep.GRACEFUL) and envelope.failure is None else 1


if __name__ == "__main__":
    sys.exit(main())
