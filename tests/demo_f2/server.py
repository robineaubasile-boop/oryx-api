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
Confiance proxy désactivée explicitement (serving.uvicorn_config :
proxy_headers=False, forwarded_allow_ips=[]) : un X-Forwarded-For ne change
jamais l'adresse vue par l'application ; l'état effectif est rapporté.

Frontend (J2-B) : l'interface web-v2 raccordée à F2 est servie sous
/demo-f2/ par frontend.DemoFrontend, EN AMONT de l'enveloppe et dans le seul
périmètre de la démonstration (même origine) ; toute autre requête est
transmise inchangée à l'enveloppe F2 (registre intact : /web-v2 reste 404).

Exclusivité : identité vérifiable du processus dans server.pid
(process.record_self, utilisée par stop et seed) ; verrou consultatif de
démonstration tenu sur la base pendant toute la vie des ressources
(dblock.DemoLock) : seed refuse de réinitialiser la base tant qu'il est tenu.

Arrêt : SIGINT / SIGTERM -> arrêt Uvicorn -> lifespan.shutdown -> DRAINING,
attente des travaux, fermeture des ressources -> CLOSED. Le compte rendu
(server_report.json, sans secret) est écrit à la sortie. drain_timeout reste
None (aucune valeur inventée : F04-E non qualifiée).
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

import uvicorn  # noqa: E402

from core.f2_runtime import entrypoint as ep  # noqa: E402
from core.f2_runtime.database import create_f2_engine  # noqa: E402
from core.f2_runtime.resources import F2Resources, ResourceOwner  # noqa: E402
from tests.demo_f2 import config, dblock, frontend, process, serving, simulators, tls  # noqa: E402
from tests.demo_f2.guidance_classifiers import served_guidance  # noqa: E402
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
    # Pris en premier, fermé en dernier : la base reste tenue jusqu'à la fin.
    lock = dblock.DemoLock(f2_config.database_url, "démarrage du serveur de démonstration")
    owner.own("demo_lock", lock, lock.close)
    try:
        engine = create_f2_engine(f2_config.database_url)
        owner.own("engine", engine, engine.dispose)
        providers = {"supabase": simulators.DemoSupabase(), "mailer": simulators.DemoMailer(),
                     "eodhd": simulators.DemoEodhd(), "fmp": simulators.DemoFmp(), "claude": simulators.DemoClaude()}
        for name in ("supabase", "mailer", "eodhd", "fmp", "claude"):
            owner.own("resend" if name == "mailer" else name, providers[name], None)
        # J3-D1 : accompagnement pédagogique activé ICI seulement ; la composition
        # de production (build_f2_resources) n'en fournit jamais.
        # J3-D3 : tours Éducation enregistrés et tâches capturées, ici seulement.
        # J3-D2 : même accompagnement pour Éducation, dont la route facultative n'est montée qu'ici.
        # J3-E : Coach, même accompagnement et même capture, monté ici seulement.
        # J3-F : analyse du portefeuille, de même, avec un marché synthétique étiqueté.
        # J3-G : lecture de la progression, montée ici seulement.
        return F2Resources(owner, engine=engine, progression=True, guidance=served_guidance(simulators.CALLS.hit),
                           education=True, coach=True, education_capture=True, portfolio_analysis=True,
                           portfolio_market=simulators.DemoMarket(), **providers)
    except BaseException:
        owner.close()
        raise


def loaded_forbidden_modules() -> list:
    return sorted(m for m in sys.modules if m == "api" or m.startswith("core.product_analytics")
                  or m.startswith("core._activity"))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    state = config.state_dir()
    identity = process.record_self(state)
    active = process.active_server(state)
    if active is not None:
        raise RuntimeError("un serveur de démonstration est déjà actif pour ce répertoire d'état")
    url = config.database_url()
    destination = verify_destination(url)
    log.info("[DEMO-F2] destination database=%s server=%s:%s postgres=%s sentinel=ok", destination["database"],
             destination["server_address"], destination["server_port"], destination["postgres_major"])
    cert, key = tls.ensure_certificate()
    envelope = ep.F2Envelope(environ=config.environ(url, config.load_keys()), resources_factory=resources_factory,
                             observer=observe)
    app = frontend.DemoFrontend(envelope)
    uvicorn_config = serving.uvicorn_config(app, port=config.PORT, certfile=cert, keyfile=key)
    server = uvicorn.Server(uvicorn_config)
    started = time.time()
    config.write_private(state / process.PID_FILE, json.dumps(identity))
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
            "proxy_headers": {"configured": uvicorn_config.proxy_headers,
                              "forwarded_allow_ips": list(uvicorn_config.forwarded_allow_ips),
                              "middleware_loaded": serving.trusts_proxy_headers(uvicorn_config)},
            "frontend_served": dict(app.served),
            "uptime_s": round(time.time() - started, 1),
        }
        config.write_private(state / "server_report.json", json.dumps(report, indent=2))
        log.info("[DEMO-F2] final_state=%s outcome=%s", envelope.state, envelope.outcome)
    return 0 if envelope.outcome in (None, ep.GRACEFUL) and envelope.failure is None else 1


if __name__ == "__main__":
    sys.exit(main())
