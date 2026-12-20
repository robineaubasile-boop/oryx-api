"""Démonstration isolée F2 (J2-A) : tests du dispositif tests/demo_f2.

- Sans base : configuration de test conforme au contrat F04-B, simulateurs
  (séquence construction_these, entreprises fictives), garde réseau (refus
  hors boucle locale, dans un sous-processus pour ne pas modifier le
  processus pytest).
- Avec la base jetable (ORYX_TEST_DATABASE_URL, mêmes garde-fous que les
  autres tests destructeurs) : le cycle complet de la démonstration en
  sous-processus — seed, serveur HTTPS réel (F2Envelope), contrôles
  fonctionnels et de sécurité, arrêt normal — sur un répertoire d'état et un
  port propres au test.
"""
import json
import os
import socket
import subprocess
import sys
import time

import pytest

from core.f2_runtime.config import load_f2_config
from tests.demo_f2 import config, simulators
from tests.test_migration_0002_analysis_sessions import REPO_ROOT, pg_url  # noqa: F401 — fixture


def test_demo_configuration_satisfies_the_f2_contract_with_independent_test_keys():
    keys = config.generate_keys()
    f2 = load_f2_config(config.environ("postgresql+psycopg2://u:p@127.0.0.1:1/oryx_demo_test", keys))
    assert f2.allowed_origin == config.ORIGIN and config.ORIGIN.startswith("https://localhost:")
    values = config.secret_strings(keys)
    assert len(values) == len(set(values))
    assert keys != config.generate_keys()  # aléatoires, jamais figées
    env = config.environ("postgresql+psycopg2://u:p@127.0.0.1:1/oryx_demo_test", keys)
    for name in ("ORYX_F2_SUPABASE_SERVICE_KEY", "ORYX_F2_SUPABASE_VERIFY_KEY", "ORYX_F2_RESEND_API_KEY",
                 "ORYX_F2_EODHD_API_KEY", "ORYX_F2_FMP_API_KEY", "ORYX_F2_ANTHROPIC_API_KEY"):
        assert env[name] == config.SIMULATED
    assert env["ORYX_F2_SUPABASE_URL"].endswith(".invalid")


def test_simulated_claude_follows_the_open_step_announced_by_the_real_prompt():
    from core.decryptage_engine import build_system_prompt
    from core.decryptage_progress import extract_step_marker

    data = {"name": "Orexia Systemes SA", "ticker": "ORXA.PA", "currency": "EUR"}
    assert extract_step_marker(simulators.simulated_reply(build_system_prompt(data, None)))[1] == "business"
    expected = {"business": "moat", "moat": "chiffres", "chiffres": "valorisation", "valorisation": "risques",
                "risques": "swot_final"}
    for current, following in expected.items():
        system = build_system_prompt(data, None, in_progress_analysis={"current_step": current, "statements": [],
                                                                       "facts": {}})
        visible, marker = extract_step_marker(simulators.simulated_reply(system))
        assert marker == following
        assert visible.startswith(simulators.SIMULATED_PREFIX)


def test_fictional_companies_are_resolved_by_the_real_f2_instrument_rules():
    from core.authz_f2 import decryptage_instrument as di

    for symbol in simulators.TICKERS:
        resolution = di.resolve(symbol, simulators.DemoEodhd().search(symbol, timeout_s=1))
        assert resolution.status == di.IDENTIFIED and resolution.ticker == symbol
        assert resolution.isin.startswith("ZZ")  # préfixe non attribué : aucune entreprise réelle
    assert di.resolve("NOPE.PA", simulators.DemoEodhd().search("NOPE.PA", timeout_s=1)).status == di.NOT_FOUND


GUARD_PROBE = r'''
import json, socket
from tests.demo_f2 import network_guard
network_guard.install()
out = {}
for name, target in (("external_ip", ("203.0.113.10", 443)), ("external_name", ("api.anthropic.com", 443))):
    try:
        socket.create_connection(target, timeout=1)
        out[name] = "connected"
    except PermissionError:
        out[name] = "refused"
    except OSError as exc:
        out[name] = type(exc).__name__
raw = socket.socket()
try:
    raw.connect(("203.0.113.10", 443))  # connexion directe, sans résolution
    out["external_raw_connect"] = "connected"
except PermissionError:
    out["external_raw_connect"] = "refused"
raw.close()
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(1)
c = socket.create_connection(s.getsockname(), timeout=1); c.close(); s.close()
out["loopback"] = "connected"
out["blocked"] = network_guard.blocked()
print(json.dumps(out))
'''


def test_network_guard_refuses_everything_but_loopback():
    out = subprocess.run([sys.executable, "-c", GUARD_PROBE], cwd=REPO_ROOT, capture_output=True, text=True,
                         timeout=60, env={"PATH": os.environ.get("PATH", "")})
    assert out.returncode == 0, out.stderr[-2000:]
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result == {"external_ip": "refused", "external_name": "refused", "external_raw_connect": "refused",
                      "loopback": "connected", "blocked": {"connect": 1, "dns": 2}}


def _run(module, env, timeout=300):
    return subprocess.run([sys.executable, "-m", module], cwd=REPO_ROOT, capture_output=True, text=True,
                          env=env, timeout=timeout)


def test_the_isolated_demo_runs_end_to_end_on_the_real_f2_backend(pg_url, tmp_path):  # noqa: F811
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    fd = os.open(state / "database_url", os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(pg_url)
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]  # port libre de la boucle locale, propre à ce test
    probe.close()
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ORYX_DEMO_STATE": str(state),
           "ORYX_DEMO_PORT": str(port)}
    seed = _run("tests.demo_f2.seed", env)
    assert seed.returncode == 0, seed.stderr[-3000:]
    log = open(tmp_path / "server.log", "w")
    server = subprocess.Popen([sys.executable, "-m", "tests.demo_f2.server"], cwd=REPO_ROOT, env=env,
                              stdout=log, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 60
        while "Application startup complete" not in (tmp_path / "server.log").read_text():
            assert server.poll() is None and time.monotonic() < deadline, (tmp_path / "server.log").read_text()
            time.sleep(0.2)
        smoke = _run("tests.demo_f2.smoke", env)
        assert smoke.returncode == 0, smoke.stdout[-6000:] + smoke.stderr[-3000:]
        stop = _run("tests.demo_f2.stop", env, timeout=120)
        assert stop.returncode == 0, stop.stdout[-3000:] + stop.stderr[-3000:]
        server.wait(timeout=30)
    finally:
        if server.poll() is None:
            server.kill()
        log.close()
    report = json.loads((state / "smoke_report.json").read_text())
    assert report["results"] and all(r["ok"] for r in report["results"])
    # Aucun secret dans ce que la démonstration rend ou journalise.
    texts = [seed.stdout, seed.stderr, smoke.stdout, smoke.stderr, stop.stdout,
             (tmp_path / "server.log").read_text(), (state / "smoke_report.json").read_text(),
             (state / "server_report.json").read_text()]
    keys = config.secret_strings(json.loads((state / "keys.json").read_text()))
    invitations = [i["token"] for i in json.loads((state / "invitations.json").read_text()).values()]
    codes = [json.loads(line)["code"] for line in (state / "outbox.jsonl").read_text().splitlines() if line]
    password = pg_url.split("@")[0].rsplit(":", 1)[-1]
    for secret in keys + invitations + codes + [password]:
        assert not any(secret in text for text in texts)
