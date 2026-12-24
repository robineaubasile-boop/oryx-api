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
        # Serveur actif : la base est tenue ; aucune réinitialisation, ni depuis ce
        # répertoire d'état (identité du processus), ni depuis un autre (verrou en base).
        from tests.demo_f2 import dblock

        assert dblock.held_elsewhere(pg_url)
        reseed = _run("tests.demo_f2.seed", env)
        assert reseed.returncode == 3 and "serveur de démonstration est actif" in reseed.stderr, reseed.stderr
        other = tmp_path / "other-state"
        other.mkdir(mode=0o700)
        fd = os.open(other / "database_url", os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(pg_url)
        reseed_other = _run("tests.demo_f2.seed", dict(env, ORYX_DEMO_STATE=str(other)))
        assert reseed_other.returncode == 3 and "tenue" in reseed_other.stderr, reseed_other.stderr
        smoke = _run("tests.demo_f2.smoke", env)
        assert smoke.returncode == 0, smoke.stdout[-6000:] + smoke.stderr[-3000:]
        stop = _run("tests.demo_f2.stop", env, timeout=120)
        assert stop.returncode == 0, stop.stdout[-3000:] + stop.stderr[-3000:]
        server.wait(timeout=30)
    finally:
        if server.poll() is None:
            server.kill()
        log.close()
    assert not dblock.held_elsewhere(pg_url)
    server_report = json.loads((state / "server_report.json").read_text())
    assert server_report["proxy_headers"] == {"configured": False, "forwarded_allow_ips": [],
                                              "middleware_loaded": False}
    assert server_report["close_report"]["closed"][-1] == "demo_lock" and not server_report["close_report"]["failed"]
    assert not (state / "server.pid").exists()
    report = json.loads((state / "smoke_report.json").read_text())
    assert report["results"] and all(r["ok"] for r in report["results"])
    # Aucun secret dans ce que la démonstration rend ou journalise.
    texts = [seed.stdout, seed.stderr, reseed.stderr, reseed_other.stdout, reseed_other.stderr, smoke.stdout,
             smoke.stderr, stop.stdout,
             (tmp_path / "server.log").read_text(), (state / "smoke_report.json").read_text(),
             (state / "server_report.json").read_text()]
    keys = config.secret_strings(json.loads((state / "keys.json").read_text()))
    invitations = [i["token"] for i in json.loads((state / "invitations.json").read_text()).values()]
    codes = [json.loads(line)["code"] for line in (state / "outbox.jsonl").read_text().splitlines() if line]
    password = pg_url.split("@")[0].rsplit(":", 1)[-1]
    for secret in keys + invitations + codes + [password]:
        assert not any(secret in text for text in texts)


def test_simulated_help_stays_on_the_moat_step_and_never_changes_another_reply():
    """J3-B : l'aide n'existe que sur l'étape moat et sur demande explicite."""
    from core.decryptage_engine import build_system_prompt
    from core.decryptage_progress import extract_step_marker

    data = {"name": "Orexia Systemes SA", "ticker": "ORXA.PA", "currency": "EUR"}

    def reply(step, message):
        system = build_system_prompt(data, None, in_progress_analysis={"current_step": step, "statements": [],
                                                                       "facts": {}})
        return simulators.simulated_reply(system, f"…\n\nNOUVEAU MESSAGE UTILISATEUR :\n{message}"), system

    helped, _ = reply("moat", f"{simulators.HELP_REQUEST}, je bloque.")
    visible, marker = extract_step_marker(helped)
    assert marker == "moat" and simulators.HELP_ON_MOAT in visible
    for step, message in (("moat", "Une réponse."), ("chiffres", f"{simulators.HELP_REQUEST}, je bloque.")):
        answer, system = reply(step, message)
        assert answer == simulators.simulated_reply(system) and simulators.HELP_ON_MOAT not in answer


def test_the_decrypter_browser_demo_uses_the_texts_of_the_simulators():
    """decrypter_check.js (J3-D1) : mêmes demandes, mêmes explications attendues."""
    from tests.demo_f2 import guidance_classifiers

    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "web", "decrypter_check.js"), encoding="utf-8") as handle:
        script = handle.read()
    for text in (guidance_classifiers.VELUNOR, guidance_classifiers.VELUNOR_NEXT):
        assert f"'{text}'" in script or f'"{text}"' in script
    for constant, label in (("REVENUE", "Moteur de revenus"), ("COSTS", "Structure de coûts & levier opérationnel")):
        title = simulators.POINTS[label][1].split("**")[1]
        assert f"const {constant} = \"{title}\"" in script or f"const {constant} = '{title}'" in script


def test_the_education_browser_demo_uses_the_texts_of_the_simulators():
    """education_check.js (J3-D2) : même question, mêmes explications attendues."""
    from tests.demo_f2 import guidance_classifiers

    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "web", "education_check.js"), encoding="utf-8") as handle:
        script = handle.read()
    assert f'"{guidance_classifiers.OPERATING}"' in script
    for constant, label in (("REVENUE", "Moteur de revenus"), ("COSTS", "Structure de coûts & levier opérationnel")):
        title = simulators.EDUCATION_POINTS[label][1].split("**")[1]
        assert f'const {constant} = "{title}"' in script or f"const {constant} = '{title}'" in script


def test_the_bidirectional_browser_demo_uses_the_texts_of_the_python_demo():
    """bidirectional_check.js (J3-D3) : mêmes demandes, mêmes productions, mêmes copies."""
    from tests.demo_f2 import bidirectional, guidance_classifiers, pedagogy_evaluator

    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "web", "bidirectional_check.js"), encoding="utf-8") as handle:
        script = handle.read()
    for text in (guidance_classifiers.VELUNOR, guidance_classifiers.OPERATING, simulators.EXERCISE_REWORD,
                 simulators.EXERCISE_NEW_CASE, pedagogy_evaluator.ALICE_REWORD, pedagogy_evaluator.ALICE_CASE,
                 *bidirectional.COPIES):
        assert f"'{text}'" in script or f'"{text}"' in script, text
    recalled, explained = simulators.POINTS["Structure de coûts & levier opérationnel"]
    for constant, source in (("EXPLAINED", explained), ("RECALLED", recalled)):
        (text,) = [line.split("'")[1] for line in script.splitlines() if line.startswith(f"const {constant} = '")]
        assert text in source, constant
    # Une copie est un extrait EXACT de l'explication d'Oryx, jamais une paraphrase.
    explanation = simulators.EDUCATION_POINTS["Structure de coûts & levier opérationnel"][1]
    assert all(copy in explanation for copy in bidirectional.COPIES)


def test_the_coach_browser_demo_uses_the_texts_of_the_python_demo():
    """coach_check.js (J3-E) : mêmes demandes, mêmes productions, mêmes repères."""
    import re

    from tests.demo_f2 import guidance_classifiers, pedagogy_evaluator

    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "web", "coach_check.js"), encoding="utf-8") as handle:
        script = handle.read()
    for text in (guidance_classifiers.COACH_HOLD, guidance_classifiers.VELUNOR_THESIS, guidance_classifiers.NEWS_THESIS,
                 simulators.COACH_ASK, simulators.COACH_TASKS[simulators.COACH_ASK], simulators.COACH_DIRECT,
                 pedagogy_evaluator.ALICE_KEEPS, pedagogy_evaluator.CHLOE_COPY):
        assert f'"{text}"' in script, text
    thesis = "Risques, hypothèses critiques & falsifiabilité"
    for start, points, label in (("const COACH_REVENUE", simulators.COACH_POINTS, "Moteur de revenus"),
                                 ("const COACH_COSTS", simulators.COACH_POINTS, "Structure de coûts & levier opérationnel"),
                                 ("\tdecrypter:", simulators.POINTS, thesis),
                                 ("\teducation:", simulators.EDUCATION_POINTS, thesis)):
        (line,) = [line for line in script.splitlines() if line.startswith(start)]
        marks = [a or b for a, b in re.findall(r"""'([^']+)'|"([^"]+)["]""", line)]
        assert len(marks) == 2 and all(mark in text for mark, text in zip(marks, points[label])), start
    # Une copie est un extrait EXACT de l'explication d'Oryx, jamais une paraphrase.
    assert pedagogy_evaluator.CHLOE_COPY in simulators.POINTS[thesis][1]


def test_the_progression_browser_demo_uses_the_texts_of_the_python_demo():
    """progression_check.js (J3-G) : même question, même raisonnement, même copie, même compétence."""
    from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
    from tests.demo_f2 import guidance_classifiers, pedagogy_evaluator

    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "web", "progression_check.js"), encoding="utf-8") as handle:
        script = handle.read()
    for text in (guidance_classifiers.VELUNOR_THESIS, simulators.COACH_ASK, pedagogy_evaluator.ALICE_KEEPS,
                 pedagogy_evaluator.CHLOE_COPY):
        assert f'"{text}"' in script, text
    (thesis,) = [c["label"] for c in load_taxonomy_v1()[0]["competencies"] if c["competency_code"] == "C11"]
    assert f"const THESIS = '{thesis}';" in script


def test_the_automatic_browser_demo_uses_the_texts_of_the_python_demo():
    """automatic_check.js (J4-A) : mêmes demandes, mêmes productions, mêmes copies, même compétence."""
    from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
    from tests.demo_f2 import bidirectional, guidance_classifiers, pedagogy_evaluator

    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "web", "automatic_check.js"), encoding="utf-8") as handle:
        script = handle.read()
    for text in (guidance_classifiers.VELUNOR, guidance_classifiers.OPERATING, simulators.EXERCISE_REWORD,
                 simulators.EXERCISE_NEW_CASE, pedagogy_evaluator.ALICE_REWORD, pedagogy_evaluator.ALICE_CASE,
                 *bidirectional.COPIES):
        assert f"'{text}'" in script or f'"{text}"' in script, text
    recalled, explained = simulators.POINTS["Structure de coûts & levier opérationnel"]
    for constant, source in (("EXPLAINED", explained), ("RECALLED", recalled)):
        (text,) = [line.split("'")[1] for line in script.splitlines() if line.startswith(f"const {constant} = '")]
        assert text in source, constant
    (topic,) = [c["label"] for c in load_taxonomy_v1()[0]["competencies"] if c["competency_code"] == "C6"]
    assert f"const TOPIC = '{topic}';" in script


def test_the_automatic_demo_never_runs_the_chain_itself():
    """J4-A : le programme joue des utilisateurs ; seul le processus automatique évalue et infère."""
    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "automatic.py"), encoding="utf-8") as handle:
        source = handle.read()
    for forbidden in ("evaluate(", "evaluate,", "refresh(", "refresh,", "refresh_pending", "refresh_user_competencies", "run_once",
                      "run_cycle", "process_new_event", "infer_competency", "join_chloe"):
        assert forbidden not in source, forbidden


def test_the_portfolio_browser_demo_uses_the_texts_of_the_python_demo():
    """portfolio_check.js (J3-F) : mêmes demandes, mêmes lignes, mêmes repères."""
    import re

    from tests.demo_f2 import guidance_classifiers, pedagogy_evaluator, portfolio

    with open(os.path.join(REPO_ROOT, "tests", "demo_f2", "web", "portfolio_check.js"), encoding="utf-8") as handle:
        script = handle.read()
    for text in (guidance_classifiers.COMMON_DECRYPTER, guidance_classifiers.COMMON_EDUCATION, guidance_classifiers.COMMON_COACH,
                 simulators.PORTFOLIO_TASKS[simulators.PORTFOLIO_REPORT], pedagogy_evaluator.ALICE_LINKS,
                 pedagogy_evaluator.CHLOE_REPORT_COPY, simulators.PORTFOLIO_ASK_WEIGHT,
                 simulators.PORTFOLIO_TASKS[simulators.PORTFOLIO_ASK_WEIGHT]):
        assert f'"{text}"' in script, text
    assert f"'{simulators.PORTFOLIO_REPORT}'" in _adapter_source()
    assert re.findall(r"\['([A-Z.]+)', '(\d+)'\]", script) == list(portfolio.HOLDINGS)
    common = "Dépendances & hypothèses communes"
    for start, points, label in (("const REVENUE", simulators.PORTFOLIO_POINTS, "Moteur de revenus"),
                                 ("const COSTS", simulators.PORTFOLIO_POINTS, "Structure de coûts & levier opérationnel"),
                                 ("\treport:", simulators.PORTFOLIO_POINTS, common),
                                 ("\tdecrypter: [", simulators.POINTS, common),
                                 ("\teducation: [", simulators.EDUCATION_POINTS, common),
                                 ("\tcoach: [", simulators.COACH_POINTS, common)):
        (line,) = [line for line in script.splitlines() if line.startswith(start)]
        marks = [a or b for a, b in re.findall(r"""'([^']+)'|"([^"]+)["]""", line)]
        assert len(marks) == 2 and all(mark in text for mark, text in zip(marks, points[label])), start
    # Une copie est un extrait EXACT du rapport d'Oryx, jamais une paraphrase.
    assert pedagogy_evaluator.CHLOE_REPORT_COPY in simulators.PORTFOLIO_POINTS[portfolio.SCENARIO][1]


def test_the_portfolio_simulator_never_invents_facts_nor_names_the_common_assumption():
    """J3-F : question sous protocole seulement ; rien sans ligne ; aucun seuil, aucun verdict."""
    import re

    from core.authz_f2.education_capture import split_reply, with_protocol
    from core.authz_f2.portfolio_generation import portfolio_surface

    surface = portfolio_surface()
    base = surface.build_system(None, "debutant")

    def reply(user, protocol=True):
        system = with_protocol(base, surface.protocol) if protocol else base
        return split_reply(simulators.DemoClaude().create_message(
            model="simulé", system=system, user=user, max_tokens=1, timeout_s=1))

    message = f"NOUVEAU MESSAGE UTILISATEUR :\n{simulators.PORTFOLIO_REPORT}"
    held = f"COMPOSITION\n- ORXA.PA\n\n{message}"
    posed = reply(held)
    assert posed.state == "new" and posed.text[posed.offset:].strip() == simulators.PORTFOLIO_TASKS[simulators.PORTFOLIO_REPORT]
    assert "Velunor apporte" not in posed.text  # ligne absente : jamais commentée
    assert reply(message).state == "none" and simulators.PORTFOLIO_TASKS[simulators.PORTFOLIO_REPORT] not in reply(held, False).text
    texts = " ".join([*(t for pair in simulators.PORTFOLIO_POINTS.values() for t in pair), *simulators.PORTFOLIO_ROLES.values(),
                      simulators.PORTFOLIO_KEEP, *simulators.PORTFOLIO_TASKS.values()])
    assert not re.search(r"usine|industri|\d ?%|diversifié|tu devrais|trop ", texts, re.I)


def test_the_coach_simulator_follows_its_instructions_and_never_decides():
    """J3-E : question de construction sous protocole seulement ; aucun verdict."""
    from core.authz_f2.coach_generation import COACH
    from core.authz_f2.education_capture import split_reply, with_protocol

    base = COACH.build_system(None, "debutant")
    message = "NOUVEAU MESSAGE UTILISATEUR :\n"
    assert simulators.COACH_PLAIN in simulators.simulated_reply(base, message + simulators.COACH_ASK)

    def reply(user):
        return split_reply(simulators.DemoClaude().create_message(
            model="simulé", system=with_protocol(base, COACH.protocol), user=user, max_tokens=1, timeout_s=1))

    posed = reply(message + simulators.COACH_ASK)
    assert posed.state == "new" and posed.text[posed.offset:].strip() == simulators.COACH_TASKS[simulators.COACH_ASK]
    history = f"[ASSISTANT] {posed.text}\n{message}"
    assert reply(history + simulators.COACH_DIRECT).state == "none"  # demander un verdict ne clôt rien
    kept, reduced = reply(history + "Je garde, car…"), reply(history + "Je réduis, car…")
    assert kept == reduced and kept.state == "done"  # la conclusion ne change rien à l'accueil


def test_the_simulated_exercise_exists_only_under_the_task_protocol():
    """J3-D3 : sans protocole (capture inactive), la réponse J3-D2 est inchangée."""
    from core.authz_f2.education_capture import split_reply, with_protocol
    from core.education_engine import build_system_prompt

    base = build_system_prompt(None)

    def reply(user):  # enveloppe exacte du transport
        return split_reply(simulators.DemoClaude().create_message(
            model="simulé", system=with_protocol(base), user=user, max_tokens=1, timeout_s=1))

    message = "NOUVEAU MESSAGE UTILISATEUR :\n"
    assert simulators.simulated_reply(base, message + simulators.EXERCISE_NEW_CASE) == simulators.simulated_reply(base)
    posed = reply(message + simulators.EXERCISE_NEW_CASE)
    assert posed.state == "new" and "ORYX_TASK" not in posed.text
    assert posed.text[posed.offset:].strip() == simulators.TASKS[simulators.EXERCISE_NEW_CASE]
    history = f"[ASSISTANT] {posed.text}\n{message}"
    hint = reply(history + simulators.UNDERSTOOD)
    assert hint.state == "none"
    done = reply(history + "Le loyer reste, donc le résultat fond.")
    assert done.state == "done"


def test_the_education_simulator_only_follows_the_instructions_it_receives():
    from core.education_engine import build_system_prompt
    from tests.demo_f2.simulators import (EDUCATION_MODEL, EDUCATION_PLAIN, EDUCATION_POINTS, GUIDANCE_MARK,
                                          SIMULATED_PREFIX, simulated_reply)

    base = build_system_prompt(None)  # vrai prompt d'Éducation
    assert simulated_reply(base) == f"{SIMULATED_PREFIX.strip()}\n\n{EDUCATION_PLAIN}"
    revenue, costs = list(EDUCATION_POINTS)[:2]
    guided = simulated_reply(f"{base}{GUIDANCE_MARK}\n- Points d'appui :\n  - {revenue} — a (b)\n"
                             f"- Points à expliciter :\n  - {costs} — c")
    assert EDUCATION_POINTS[revenue][0] in guided and EDUCATION_POINTS[revenue][1] not in guided
    assert EDUCATION_POINTS[costs][1] in guided and guided.endswith(EDUCATION_MODEL)


def test_the_guided_simulator_only_follows_the_instructions_it_receives():
    """J3-D1 : sans consignes, réponse J2 inchangée ; avec, points reçus seulement."""
    from tests.demo_f2.simulators import GUIDANCE_MARK, POINTS, QUESTIONS, SIMULATED_PREFIX, simulated_reply

    base = "Marge opérationnelle : 9.0%\n"
    assert simulated_reply(base) == f"{SIMULATED_PREFIX}{QUESTIONS['business']}\n<!--ORYX_STEP:business-->"
    revenue, costs = list(POINTS)[:2]
    guided = simulated_reply(f"{base}{GUIDANCE_MARK}\n- Points d'appui :\n  - {revenue} — a (b)\n"
                             f"- Points à expliciter :\n  - {costs} — c\n  - Autre notion — sa définition")
    assert POINTS[revenue][0] in guided and POINTS[revenue][1] not in guided and POINTS[costs][1] in guided
    assert "**Autre notion.** sa définition" in guided and "marge opérationnelle 9.0%" in guided
    reserved = simulated_reply(f"{base}{GUIDANCE_MARK}\n- donne des repères sans livrer la conclusion.")
    assert "quelle conclusion en tires-tu ?" in reserved and guided.startswith(SIMULATED_PREFIX.strip())


def test_the_pedagogical_demo_infers_two_distinct_profiles_from_decrypter(pg_url, tmp_path):  # noqa: F811
    """J3-B : Décrypter (HTTPS F2) -> worker (fournisseur simulé) -> T5 -> T6
    -> lecture validée, puis relecture dans un nouveau processus. J3-C :
    ces mêmes profils persistés donnent des consignes distinctes. J3-D1 :
    ces consignes atteignent le générateur de Décrypter, sans nouvelle preuve.
    J3-D2 : et celui d'Éducation, encore après déconnexion et reconnexion."""
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    fd = os.open(state / "database_url", os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(pg_url)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ORYX_DEMO_STATE": str(state),
           "ORYX_DEMO_PORT": str(port)}
    seed = _run("tests.demo_f2.seed", env)
    assert seed.returncode == 0, seed.stderr[-3000:]
    server_log = state / "server.log"  # lu par la démonstration J3-D1, comme sous demo.sh
    with open(server_log, "w") as log:
        server = subprocess.Popen([sys.executable, "-m", "tests.demo_f2.server"], cwd=REPO_ROOT, env=env,
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 60
            while "Application startup complete" not in server_log.read_text():
                assert server.poll() is None and time.monotonic() < deadline, server_log.read_text()
                time.sleep(0.2)
            demo = _run("tests.demo_f2.pedagogy", env)
            assert demo.returncode == 0, demo.stdout[-6000:] + demo.stderr[-3000:]
            again = _run("tests.demo_f2.pedagogy", env)
            assert again.returncode == 3, again.stdout[-3000:]  # base déjà utilisée : jamais complétée
            # J3-D1 : la même demande Décrypter, par HTTPS, adaptée à ces profils.
            decrypter = _run("tests.demo_f2.decrypter", env)
            assert decrypter.returncode == 0, decrypter.stdout[-6000:] + decrypter.stderr[-3000:]
            # J3-D2 : ces acquis, démontrés dans Décrypter, servent dans Éducation.
            education = _run("tests.demo_f2.education", env)
            assert education.returncode == 0, education.stdout[-6000:] + education.stderr[-3000:]
            stop = _run("tests.demo_f2.stop", env, timeout=120)
            assert stop.returncode == 0, stop.stdout[-3000:] + stop.stderr[-3000:]
            server.wait(timeout=30)
        finally:
            if server.poll() is None:
                server.kill()
    report = json.loads((state / "pedagogy_report.json").read_text())
    assert len(report["results"]) == 20 and all(r["ok"] for r in report["results"])
    # Serveur arrêté, nouveau processus : les profils persistés sont relus à l'identique.
    reread = subprocess.run([sys.executable, "-m", "tests.demo_f2.pedagogy", "read"], cwd=REPO_ROOT, env=env,
                            capture_output=True, text=True, timeout=60)
    assert reread.returncode == 0, reread.stderr[-3000:]
    document = (state / "pedagogy_profiles.md").read_text()
    assert reread.stdout.strip() == document.strip()
    alice, bruno = document.split("## Bruno")
    assert "business** : application" in alice and "Cash-flow** : non établi" in alice
    assert "business** : découverte" in bruno and "Rentabilité** : application" in bruno
    guidance = _run("tests.demo_f2.guidance", env)
    assert guidance.returncode == 0, guidance.stdout[-6000:] + guidance.stderr[-3000:]
    report = json.loads((state / "guidance_report.json").read_text())
    assert len(report["results"]) == 15 and all(r["ok"] for r in report["results"])
    report = json.loads((state / "decrypter_report.json").read_text())
    assert len(report["results"]) == 17 and all(r["ok"] for r in report["results"])
    calls = json.loads((state / "server_report.json").read_text())["provider_simulator_calls"]
    # 7 tours J3-B par personne sans tâche connue, 6 demandes J3-D1 (4 traitées), 12 questions J3-D2
    # (8 traitées) : 3 appels au plus par demande.
    assert calls["pedagogy.focus"] == calls["pedagogy.support"] == 4 + 8
    report = json.loads((state / "education_report.json").read_text())
    assert len(report["results"]) == 18 and all(r["ok"] for r in report["results"])


def _demo_after_pedagogy(module, name, pg_url, tmp_path, state) -> list:  # noqa: F811
    """Démonstration jouée sur les profils J3-B, serveur réel ; ses contrôles."""
    state.mkdir(mode=0o700)
    fd = os.open(state / "database_url", os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(pg_url)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ORYX_DEMO_STATE": str(state),
           "ORYX_DEMO_PORT": str(port)}
    seed = _run("tests.demo_f2.seed", env)
    assert seed.returncode == 0, seed.stderr[-3000:]
    server_log = state / "server.log"
    with open(server_log, "w") as log:
        server = subprocess.Popen([sys.executable, "-m", "tests.demo_f2.server"], cwd=REPO_ROOT, env=env,
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 60
            while "Application startup complete" not in server_log.read_text():
                assert server.poll() is None and time.monotonic() < deadline, server_log.read_text()
                time.sleep(0.2)
            too_early = _run(module, env)
            assert too_early.returncode == 3, too_early.stdout[-3000:]  # jamais de profil fabriqué
            pedagogy = _run("tests.demo_f2.pedagogy", env)
            assert pedagogy.returncode == 0, pedagogy.stdout[-6000:] + pedagogy.stderr[-3000:]
            demo = _run(module, env, timeout=600)
            assert demo.returncode == 0, demo.stdout[-9000:] + demo.stderr[-3000:]
            stop = _run("tests.demo_f2.stop", env, timeout=120)
            assert stop.returncode == 0, stop.stdout[-3000:] + stop.stderr[-3000:]
            server.wait(timeout=30)
        finally:
            if server.poll() is None:
                server.kill()
    return json.loads((state / f"{name}_report.json").read_text())["results"]


def test_the_bidirectional_demo_learns_in_education_and_benefits_decrypter(pg_url, tmp_path):  # noqa: F811
    """J3-D3 : sur les profils J3-B, un raisonnement produit dans Éducation est
    capturé, évalué et inféré par la chaîne commune, puis change Décrypter ; la
    copie des explications d'Oryx ne change rien."""
    state = tmp_path / "state"
    results = _demo_after_pedagogy("tests.demo_f2.bidirectional", "bidirectional", pg_url, tmp_path, state)
    assert len(results) == 27 and all(r["ok"] for r in results)
    assert (state / "bidirectional_comparison.md").read_text().strip()


def test_the_coach_demo_shares_the_profile_in_both_directions(pg_url, tmp_path):  # noqa: F811
    """J3-E : Coach s'adapte aux profils J3-B ; un raisonnement construit dans
    Coach change ensuite Décrypter et Éducation ; les contre-épreuves, non."""
    state = tmp_path / "state"
    results = _demo_after_pedagogy("tests.demo_f2.coach", "coach", pg_url, tmp_path, state)
    assert len(results) == 31 and all(r["ok"] for r in results)
    assert (state / "coach_comparison.md").read_text().strip()


def test_the_portfolio_demo_shares_the_profile_in_both_directions(pg_url, tmp_path):  # noqa: F811
    """J3-F : mêmes faits, explications selon le profil ; un raisonnement construit
    dans Portefeuille change ensuite les trois autres surfaces ; les contre-épreuves, non."""
    state = tmp_path / "state"
    results = _demo_after_pedagogy("tests.demo_f2.portfolio", "portfolio", pg_url, tmp_path, state)
    assert len(results) == 43 and all(r["ok"] for r in results)
    assert (state / "portfolio_comparison.md").read_text().strip()


def test_the_progression_demo_shows_what_the_engine_infers(pg_url, tmp_path):  # noqa: F811
    """J3-G : Profil montre les profils J3-B, suit un raisonnement construit dans Coach,
    ne bouge ni pour une copie ni pour un niveau, et refuse un profil inexploitable."""
    state = tmp_path / "state"
    results = _demo_after_pedagogy("tests.demo_f2.progression", "progression", pg_url, tmp_path, state)
    assert len(results) == 29 and all(r["ok"] for r in results)
    assert (state / "progression_comparison.md").read_text().strip()


def test_the_automatic_demo_moves_every_profile_without_an_operator(pg_url, tmp_path):  # noqa: F811
    """J4-A : la chaîne avance seule depuis les quatre surfaces, survit à SIGKILL en
    quatre points, ne duplique rien à deux processus et reste au repos sans travail."""
    from tests.demo_f2 import process

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    fd = os.open(state / "database_url", os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(pg_url)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ORYX_DEMO_STATE": str(state),
           "ORYX_DEMO_PORT": str(port)}

    def automation(mode):
        return subprocess.run([sys.executable, "-m", "tests.demo_f2.automation", mode], cwd=REPO_ROOT, env=env,
                              capture_output=True, text=True, timeout=120)

    seed = _run("tests.demo_f2.seed", env)
    assert seed.returncode == 0, seed.stderr[-3000:]
    server_log, children = state / "server.log", []
    try:
        for module, log in (("tests.demo_f2.server", server_log), ("tests.demo_f2.automation", state / "automation.log")):
            if len(children) == 1:
                too_early = _run("tests.demo_f2.automatic", env)
                assert too_early.returncode == 3, too_early.stdout[-3000:]  # jamais sans le processus automatique
                prepared = [automation("prepare") for _ in range(2)]
                assert [p.returncode for p in prepared] == [0, 0], prepared[0].stderr[-3000:]
                assert prepared[0].stdout == prepared[1].stdout  # cutoff fixé une seule fois
            with open(log, "a") as handle:
                children.append(subprocess.Popen([sys.executable, "-m", module], cwd=REPO_ROOT, env=env, stdout=handle,
                                                 stderr=subprocess.STDOUT))
            marker = "Application startup complete" if len(children) == 1 else "automation_started"
            deadline = time.monotonic() + 60
            while marker not in log.read_text():
                assert children[-1].poll() is None and time.monotonic() < deadline, log.read_text()
                time.sleep(0.2)
        assert process.active_automation(state) == children[1].pid
        refused = _run("tests.demo_f2.seed", env)
        assert refused.returncode == 3 and "actif" in refused.stderr  # aucune réinitialisation pendant le traitement
        demo = _run("tests.demo_f2.automatic", env, timeout=600)
        assert demo.returncode == 0, demo.stdout[-9000:] + demo.stderr[-3000:]
        stopped = automation("stop")
        assert stopped.returncode == 0 and process.active_automation(state) is None, stopped.stdout
        assert automation("stop").returncode == 3  # plus rien à arrêter, aucun signal envoyé
        stop = _run("tests.demo_f2.stop", env, timeout=120)
        assert stop.returncode == 0, stop.stdout[-3000:] + stop.stderr[-3000:]
        children[0].wait(timeout=30)
    finally:
        automation("stop")
        for child in children:
            if child.poll() is None:
                child.kill()
    results = json.loads((state / "automatic_report.json").read_text())["results"]
    assert len(results) == 46 and all(r["ok"] for r in results)
    assert (state / "automatic_comparison.md").read_text().strip()


# ---------------------------------------------------------------------------
# Corrections d'audit J2-A : ressources dédiées, identité du processus,
# confiance proxy désactivée, aucune réinitialisation pendant un serveur actif.
# ---------------------------------------------------------------------------

DEMO_DIR = os.path.join(REPO_ROOT, "tests", "demo_f2")
REFUSED = 3


def _shell(script, *args, env_extra=None, home):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "PYTHON": sys.executable}
    env.update(env_extra or {})
    return subprocess.run(["bash", os.path.join(DEMO_DIR, script), *args], cwd=REPO_ROOT, capture_output=True,
                          text=True, env=env, timeout=120)


def _sentinel(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "PG_VERSION").write_text("16\n")
    (directory / "precieux.txt").write_text("ne pas toucher")
    return directory


@pytest.mark.parametrize("action", ["start", "stop", "destroy"])
def test_postgres_script_refuses_a_data_directory_that_is_not_the_dedicated_demo_cluster(tmp_path, action):
    state = tmp_path / "home" / ".oryx-demo-f2"
    foreign = _sentinel(tmp_path / "pgdata")  # nom hors oryx-demo-f2-*
    unmarked = _sentinel(tmp_path / "oryx-demo-f2-unmarked")  # bon nom, sans marqueur
    for data in (foreign, unmarked, "/var/lib/postgresql/16/main", "relative/oryx-demo-f2-x"):
        out = _shell("postgres.sh", action, home=tmp_path / "home",
                     env_extra={"ORYX_DEMO_STATE": str(state), "ORYX_DEMO_PG_DATA": str(data)})
        assert out.returncode == REFUSED, (data, out.stdout, out.stderr)
        assert "refus" in out.stderr
    for directory in (foreign, unmarked):
        assert sorted(p.name for p in directory.iterdir()) == ["PG_VERSION", "precieux.txt"]
    assert not (tmp_path / "oryx-demo-f2-unmarked-socket").exists()


def test_postgres_script_refuses_the_system_port_and_non_dedicated_state_directories(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    data = str(tmp_path / "oryx-demo-f2-pg")
    out = _shell("postgres.sh", "stop", home=home,
                 env_extra={"ORYX_DEMO_STATE": str(tmp_path / "s"), "ORYX_DEMO_PG_DATA": data,
                            "ORYX_DEMO_PG_PORT": "5432"})
    assert out.returncode == REFUSED and "5432" in out.stderr
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "precieux.txt").write_text("x")
    for state in ("/", str(home), REPO_ROOT, os.path.join(REPO_ROOT, "tests"), str(occupied), "relative/state",
                  "/var/lib/postgresql"):
        for script, action in (("postgres.sh", "destroy"), ("demo.sh", "destroy")):
            out = _shell(script, action, home=home, env_extra={"ORYX_DEMO_STATE": state, "ORYX_DEMO_PG_DATA": data})
            assert out.returncode == REFUSED, (script, state, out.stdout, out.stderr)
    assert (occupied / "precieux.txt").read_text() == "x" and sorted(os.listdir(occupied)) == ["precieux.txt"]


def test_demo_destroy_removes_only_the_demo_files_and_never_a_foreign_one(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    state = tmp_path / "state"
    data = tmp_path / "oryx-demo-f2-absent"  # aucun cluster : rien à arrêter
    env = {"ORYX_DEMO_STATE": str(state), "ORYX_DEMO_PG_DATA": str(data)}
    out = _shell("demo.sh", "destroy", home=home, env_extra=env)  # répertoire neuf : marqué puis supprimé
    assert out.returncode == 0, out.stderr
    assert not state.exists()
    state.mkdir(mode=0o700)
    (state / ".oryx-demo-f2-state").write_text("oryx-demo-f2\n")
    for name in ("database_url", "keys.json", "invitations.json", "server.log", "smoke_report.json"):
        (state / name).write_text("demo")
    (state / "etranger.txt").write_text("à garder")
    out = _shell("demo.sh", "destroy", home=home, env_extra=env)
    assert out.returncode == 0, out.stderr
    assert sorted(os.listdir(state)) == ["etranger.txt"]
    assert "laissé en place" in out.stderr


FAKE_SERVER = r'''
import json, os, sys, time
from pathlib import Path
from tests.demo_f2 import process
state = os.environ["ORYX_DEMO_STATE"]
fd = os.open(Path(state) / process.PID_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as handle:
    handle.write(json.dumps(process.record_self(state)))
print("ready", flush=True)
time.sleep(120)
'''


@pytest.fixture
def fake_server(tmp_path):
    """Processus qui porte EXACTEMENT l'identité d'un serveur de démonstration
    (`python -m tests.demo_f2.server`, ORYX_DEMO_STATE) sans en être un : il
    écrit son server.pid avec la vraie fonction process.record_self."""
    root = tmp_path / "fake"
    (root / "tests" / "demo_f2").mkdir(parents=True)
    (root / "tests" / "__init__.py").write_text("")
    (root / "tests" / "demo_f2" / "__init__.py").write_text("")
    (root / "tests" / "demo_f2" / "process.py").write_text(
        open(os.path.join(DEMO_DIR, "process.py"), encoding="utf-8").read())
    (root / "tests" / "demo_f2" / "server.py").write_text(FAKE_SERVER)
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    proc = subprocess.Popen([sys.executable, "-m", "tests.demo_f2.server"], cwd=root, stdout=subprocess.PIPE,
                            text=True, env={"PATH": os.environ.get("PATH", ""), "ORYX_DEMO_STATE": str(state)})
    try:
        assert proc.stdout.readline().strip() == "ready"
        yield proc, state
    finally:
        proc.kill()
        proc.wait(timeout=10)


def _record(state):
    from tests.demo_f2 import process

    return process.parse((state / process.PID_FILE).read_text())


def test_server_identity_is_verified_and_any_mismatch_is_refused(fake_server, tmp_path):
    from tests.demo_f2 import process

    proc, state = fake_server
    record = _record(state)
    assert record["pid"] == proc.pid and record["cmdline"][1:] == ["-m", "tests.demo_f2.server"]
    assert process.verify(record, state) == proc.pid
    assert process.active_server(state) == proc.pid
    other_state = tmp_path / "other"
    other_state.mkdir()
    mismatches = {
        "pid_reattribue": dict(record, start_ticks=record["start_ticks"] - 1),
        "autre_demarrage_machine": dict(record, boot_id="00000000-0000-0000-0000-000000000000"),
        "autre_programme": dict(record, pid=os.getpid()),  # le processus pytest
        "ligne_de_commande": dict(record, cmdline=[record["cmdline"][0], "-m", "tests.demo_f2.smoke"]),
    }
    for name, forged in mismatches.items():
        with pytest.raises(process.IdentityError):
            process.verify(forged, state)
    with pytest.raises(process.IdentityError):
        process.verify(dict(record, state=str(other_state)), other_state)  # autre répertoire d'état
    proc.kill()
    proc.wait(timeout=10)
    with pytest.raises(process.IdentityError):
        process.verify(record, state)  # serveur terminé
    assert process.active_server(state) is None
    (state / process.PID_FILE).write_text(str(record["pid"]))  # ancien format : un PID nu
    with pytest.raises(process.IdentityError):
        process.active_server(state)


def test_stop_never_signals_a_process_whose_identity_does_not_match(fake_server):
    from tests.demo_f2 import process

    proc, state = fake_server
    record = _record(state)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(state), "ORYX_DEMO_STATE": str(state)}
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        for forged in (dict(record, start_ticks=record["start_ticks"] + 1),  # PID réattribué
                       dict(record, pid=bystander.pid)):  # autre programme
            fd = os.open(state / process.PID_FILE, os.O_WRONLY | os.O_TRUNC)
            with os.fdopen(fd, "w") as handle:
                handle.write(json.dumps(forged))
            out = _run("tests.demo_f2.stop", env, timeout=60)
            assert out.returncode == REFUSED, out.stdout + out.stderr
            assert json.loads(out.stdout.strip().splitlines()[-1])["signal_sent"] is False
            assert (state / process.PID_FILE).exists()
        time.sleep(0.5)
        assert proc.poll() is None and bystander.poll() is None  # aucun des deux n'a été signalé
    finally:
        bystander.kill()
        bystander.wait(timeout=10)
    (state / process.PID_FILE).unlink()
    out = _run("tests.demo_f2.stop", env, timeout=60)
    assert out.returncode == REFUSED and proc.poll() is None


def test_seed_refuses_to_reset_while_a_demo_server_is_active(fake_server):
    from tests.demo_f2 import process

    proc, state = fake_server
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(state), "ORYX_DEMO_STATE": str(state)}
    # Aucun database_url : sans le refus, seed échouerait autrement (code 1), jamais en 3.
    out = _run("tests.demo_f2.seed", env, timeout=120)
    assert out.returncode == REFUSED, out.stdout + out.stderr
    assert "serveur de démonstration est actif" in out.stderr
    record = _record(state)
    (state / process.PID_FILE).write_text(str(record["pid"]))  # état indéterminé : refus aussi
    os.chmod(state / process.PID_FILE, 0o600)
    out = _run("tests.demo_f2.seed", env, timeout=120)
    assert out.returncode == REFUSED and "indéterminé" in out.stderr
    assert proc.poll() is None


def test_demo_up_refuses_and_destroy_stops_the_verified_server_before_removing_anything(fake_server, tmp_path):
    from tests.demo_f2 import process

    proc, state = fake_server
    (state / ".oryx-demo-f2-state").write_text("oryx-demo-f2\n")
    (state / "keys.json").write_text("demo")
    env = {"ORYX_DEMO_STATE": str(state), "ORYX_DEMO_PG_DATA": str(tmp_path / "oryx-demo-f2-absent")}
    out = _shell("demo.sh", "up", home=tmp_path, env_extra=env)  # aucun second serveur, aucune réinitialisation
    assert out.returncode == REFUSED, (out.stdout, out.stderr)
    assert proc.poll() is None and (state / "keys.json").exists()
    record = (state / process.PID_FILE).read_text()
    (state / process.PID_FILE).write_text(str(_record(state)["pid"]))  # état indéterminé
    out = _shell("demo.sh", "destroy", home=tmp_path, env_extra=env)
    assert out.returncode == REFUSED, (out.stdout, out.stderr)
    assert proc.poll() is None and (state / "keys.json").exists()
    (state / process.PID_FILE).write_text(record)
    out = _shell("demo.sh", "destroy", home=tmp_path, env_extra=env)  # identité vérifiée : arrêt, puis suppression
    assert proc.wait(timeout=30) == -15  # SIGTERM, envoyé par stop.py au processus vérifié
    assert out.returncode == 0, (out.stdout, out.stderr)
    assert not state.exists()


PROXY_PROBE = r'''
import json, os, sys, threading, time
import httpx, uvicorn
from tests.demo_f2 import serving, tls

async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            await send({"type": message["type"] + ".complete"})
            if message["type"] == "lifespan.shutdown":
                return
    body = json.dumps({"client": scope["client"][0], "scheme": scope["scheme"]}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})

cert, key = tls.ensure_certificate()
out = {}
for name, port in (("demo", int(sys.argv[1])), ("uvicorn_default", int(sys.argv[2]))):
    if name == "demo":
        config = serving.uvicorn_config(app, port=port, certfile=cert, keyfile=key, log_level="warning")
    else:  # témoin : les défauts Uvicorn, que la démonstration ne doit pas reprendre
        config = uvicorn.Config(app, host="127.0.0.1", port=port, ssl_certfile=str(cert), ssl_keyfile=str(key),
                                log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    with httpx.Client(base_url=f"https://localhost:{port}", verify=str(cert), trust_env=False) as client:
        response = client.get("/", headers={"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "http",
                                            "Forwarded": "for=203.0.113.7;proto=http"})
    out[name] = dict(response.json(), proxy_headers=config.proxy_headers,
                     forwarded_allow_ips=config.forwarded_allow_ips,
                     middleware_loaded=serving.trusts_proxy_headers(config))
    server.should_exit = True
    thread.join(timeout=10)
print(json.dumps(out))
'''


def _free_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def test_demo_uvicorn_ignores_forwarded_headers_even_from_loopback_and_with_forwarded_allow_ips(tmp_path):
    state = tmp_path / "state"
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ORYX_DEMO_STATE": str(state),
           "FORWARDED_ALLOW_IPS": "*"}  # la variable d'environnement ne doit jamais rétablir la confiance
    out = subprocess.run([sys.executable, "-c", PROXY_PROBE, str(_free_port()), str(_free_port())], cwd=REPO_ROOT,
                         capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-3000:]
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["demo"] == {"client": "127.0.0.1", "scheme": "https", "proxy_headers": False,
                              "forwarded_allow_ips": [], "middleware_loaded": False}
    # Témoin : avec les défauts Uvicorn, l'en-tête aurait choisi l'adresse vue par l'application.
    assert result["uvicorn_default"]["client"] == "203.0.113.7"
    assert result["uvicorn_default"]["middleware_loaded"] is True


def test_the_demo_server_builds_its_uvicorn_configuration_only_through_serving():
    source = open(os.path.join(DEMO_DIR, "server.py"), encoding="utf-8").read()
    assert "serving.uvicorn_config(" in source
    assert "uvicorn.Config(" not in source and "uvicorn.Server(uvicorn_config)" in source


def test_seed_refuses_while_the_demo_database_lock_is_held(pg_url, tmp_path):  # noqa: F811
    import sqlalchemy as sa

    from tests.demo_f2 import dblock

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    fd = os.open(state / "database_url", os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(pg_url)
    engine = sa.create_engine(pg_url, poolclass=sa.pool.NullPool)
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE IF NOT EXISTS demo_lock_canary (id int)"))
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ORYX_DEMO_STATE": str(state)}
        with dblock.DemoLock(pg_url, "test") as held:
            assert held is not None and dblock.held_elsewhere(pg_url)
            out = _run("tests.demo_f2.seed", env)
            assert out.returncode == REFUSED, out.stdout + out.stderr
            assert "tenue" in out.stderr
            with engine.connect() as conn:  # rien n'a été réinitialisé
                assert conn.execute(sa.text("SELECT to_regclass('public.demo_lock_canary')")).scalar() is not None
            with pytest.raises(dblock.DemoDatabaseBusy):
                dblock.DemoLock(pg_url, "second")
        assert not dblock.held_elsewhere(pg_url)
    finally:
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE IF EXISTS demo_lock_canary"))
        engine.dispose()


# --------------------------------------------------------------------------
# J2-B — frontend de la démonstration (web-v2 raccordé à F2), sans base
# --------------------------------------------------------------------------

def _web_v2_source():
    from tests.demo_f2 import frontend
    return frontend.WEB_V2.read_text(encoding="utf-8")


def test_demo_page_is_web_v2_unchanged_except_the_adapter_insertion_and_the_external_fonts():
    import base64
    import hashlib
    import re

    from tests.demo_f2 import frontend

    source = _web_v2_source()
    html, digest = frontend.build_page(source)
    assert html.count(frontend.INJECTION) == 1
    expected = source
    for line in frontend.EXTERNAL_FONT_LINES:
        expected = expected.replace(line, "")
    expected = frontend.EXTERNAL_FONT_STYLESHEET.sub("", expected)
    assert html.replace(frontend.INJECTION, "") == expected
    assert len(source) - len(expected) < 400  # trois liens de polices, rien d'autre
    # Aucune ressource externe chargée par la page servie.
    assert not re.findall(r'(?:src|href)\s*=\s*"(?:https?:)?//', html)
    assert "https://" not in html.split("<body", 1)[0]
    # Empreinte CSP = script en ligne de web-v2, octet pour octet.
    inline = source.split("<script>", 1)[1].split("</script>", 1)[0]
    assert digest == base64.b64encode(hashlib.sha256(inline.encode("utf-8")).digest()).decode("ascii")
    # L'adaptateur précède le script web-v2.
    assert html.index(frontend.ADAPTER_JS) < html.index("<script>")


@pytest.mark.parametrize("mutation", [
    lambda s: s.replace("</body>", "<script>alert(1)</script></body>"),
    lambda s: s.replace("<body", '<body onload="x()"', 1),
    lambda s: s.replace('<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n', ""),
    lambda s: s.replace("</head>", '<link rel="stylesheet" href="https://cdn.example.com/x.css">\n</head>'),
])
def test_demo_page_build_refuses_a_web_v2_that_no_longer_matches_its_assumptions(mutation):
    from tests.demo_f2 import frontend

    with pytest.raises(frontend.PageBuildError):
        frontend.build_page(mutation(_web_v2_source()))


def _asgi_request(app, method, path, *, query=b"", raw_path=None):
    import asyncio

    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": method, "path": path, "query_string": query,
             "raw_path": path.encode() if raw_path is None else raw_path, "headers": []}
    asyncio.run(app(scope, receive, send))
    start = sent[0]
    return start["status"], dict(start["headers"]), b"".join(m.get("body", b"") for m in sent[1:])


def test_demo_frontend_serves_only_its_closed_list_and_delegates_everything_else_to_f2():
    from tests.demo_f2 import frontend

    delegated = []

    async def f2_app(scope, receive, send):
        delegated.append((scope["method"], scope["path"]))
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    app = frontend.DemoFrontend(f2_app)
    status, headers, body = _asgi_request(app, "GET", "/demo-f2/")
    assert status == 200 and headers[b"content-type"].startswith(b"text/html")
    csp = headers[b"content-security-policy"].decode()
    for directive in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'", "base-uri 'none'",
                      "form-action 'none'"):
        assert directive in csp
    assert "unsafe-eval" not in csp and "'unsafe-inline'" not in csp.split("script-src", 1)[1].split(";", 1)[0]
    for name, value in frontend.COMMON_HEADERS:
        assert headers[name] == value
    assert frontend.ADAPTER_JS.encode() in body
    status, headers, body = _asgi_request(app, "HEAD", "/demo-f2/")
    assert status == 200 and body == b"" and int(headers[b"content-length"]) > 100_000
    assert _asgi_request(app, "GET", "/demo-f2/f2-adapter.js")[0] == 200
    assert _asgi_request(app, "GET", "/demo-f2/f2-adapter.css")[0] == 200
    status, headers, _ = _asgi_request(app, "GET", "/demo-f2")
    assert status == 308 and headers[b"location"] == b"/demo-f2/"
    assert _asgi_request(app, "POST", "/demo-f2/")[0] == 405
    assert _asgi_request(app, "GET", "/demo-f2/", query=b"x=1")[0] == 400
    for unknown in ("/demo-f2/index.html", "/demo-f2/../web-v2", "/demo-f2/f2-adapter.js.map", "/demo-f2/web/"):
        assert _asgi_request(app, "GET", unknown)[0] == 404
    assert _asgi_request(app, "GET", "/demo-f2/f2-adapter.js", raw_path=b"/demo-f2/f2%2dadapter.js")[0] == 404
    assert app.served == {"/demo-f2/": 2, "/demo-f2/f2-adapter.js": 1, "/demo-f2/f2-adapter.css": 1}
    assert delegated == []
    for method, path in (("GET", "/web-v2"), ("GET", "/demo-f2x"), ("GET", "/api/v2/me"), ("POST", "/decryptage"),
                         ("GET", "/api/user/x")):
        assert _asgi_request(app, method, path)[0] == 404
    assert delegated == [("GET", "/web-v2"), ("GET", "/demo-f2x"), ("GET", "/api/v2/me"), ("POST", "/decryptage"),
                         ("GET", "/api/user/x")]


def _adapter_source():
    from tests.demo_f2 import frontend
    return (frontend.ASSETS / "f2-adapter.js").read_text(encoding="utf-8")


def test_adapter_catalogue_is_exactly_the_fictional_companies_of_the_simulators():
    import re

    found = re.findall(r"\{ ticker: '([A-Z.]+)', name: '([^']+)' \}", _adapter_source())
    assert found == [(c["symbol"], c["name"]) for c in simulators.COMPANIES]


def test_adapter_calls_only_registered_f2_routes_and_never_a_legacy_one():
    import re

    from core.route_policy import registry

    source = _adapter_source()
    calls = re.findall(r"(?:f2|portfolioMutation)\('(GET|POST|PUT|DELETE)', (?:(AUTH|V2) \+ '([^']+)'|`\$\{V2\}([^`]+)`)",
                       source)
    assert len(calls) == 21  # J3-D2 : + tour Éducation ; J3-D3 : + son ACK ; J3-E : ces deux appels servent Coach
    views = re.search(r"const CONVERSATION_VIEWS = \[([^\]]+)\];", source).group(1).replace("'", "").split(", ")
    assert views == ["education", "coach"]  # vues de /web-chat, et surfaces des deux routes
    report = re.search(r"const REPORT_VIEW = '([^']+)';", source).group(1)  # J3-F : même appel, route de Portefeuille
    assert set(re.findall(r"converse\(([A-Za-z_]+),", source)) == {"view", "REPORT_VIEW"}
    views.append(report)
    shared = [call for call in calls if "${view}" in call[3] or "${shown.view}" in call[3]]
    assert len(shared) == 2
    calls = [c for c in calls if c not in shared] + [
        (m, b, x, t.replace("${view}", view).replace("${shown.view}", view)) for m, b, x, t in shared for view in views]
    allowed = registry.pairs_of(registry.F2_AUTH, registry.F2_PERSONAL, registry.F2_PERSONAL_OPTIONAL,
                                registry.F2_PERSONAL_COACH, registry.F2_PERSONAL_PORTFOLIO_ANALYSIS,
                                registry.F2_PERSONAL_PROGRESSION)
    for method, base, suffix, template in calls:
        if base:
            path = (registry.AUTH_NAMESPACE if base == "AUTH" else registry.PERSONAL_NAMESPACE) + suffix
        else:
            path = registry.PERSONAL_NAMESPACE + re.sub(r"\$\{[a-zA-Z_.]+\}", lambda m: (
                "{thesis_id}" if "thesis" in m.group(0) else "{position_id}"), template)
        assert (method, path) in allowed, (method, path)
    # Seul point d'émission réseau : realFetch, appelé par bootstrapCsrf et f2.
    assert source.count("realFetch(") == 2
    assert "realFetch(AUTH + '/csrf/bootstrap'" in source and ("GET", "/api/auth/f2/csrf/bootstrap") in allowed
    assert "XMLHttpRequest" not in source and "sendBeacon" not in source and "WebSocket" not in source
    assert "http://" not in source and "https://" not in source
