"""Démonstration J3-D1 : Décrypter adapté aux profils inférés par J3-B.

    python -m tests.demo_f2.decrypter    # après demo.sh pedagogy, serveur démarré (demo.sh decrypter)

Alice et Bruno se reconnectent (OTP) et soumettent, par HTTPS, la MÊME demande
sur la MÊME entreprise au véritable chemin F2 : réservation, lecture validée
du profil, consignes J3-C, génération, finalisation, rejeu, ACK. Seuls
doubles : les fournisseurs externes, les trois classificateurs et le
générateur, qui ne reçoit que les prompts d'Oryx.

Les réponses sont SIMULÉES : elles montrent que les consignes atteignent le
générateur, pas la qualité pédagogique d'un modèle. Ces nouveaux tours ne sont
PAS évalués : la trace de support ne relie pas la réponse affichée aux
consignes prévues (docs/j3_d1_decrypter_guidance.md).

Sorties (répertoire d'état) : decrypter_report.json, decrypter_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402

import sqlalchemy as sa  # noqa: E402

from tests.demo_f2 import config, simulators, smoke  # noqa: E402
from tests.demo_f2.client import AUTH, V2, Browser  # noqa: E402
from tests.demo_f2.guidance_classifiers import THANKS, VELUNOR, VELUNOR_NEXT  # noqa: E402
from tests.demo_f2.pedagogy import (  # noqa: E402
    EVIDENCE_TABLES,
    STATE_TABLES,
    dump,
    known_users,
    observations_of,
    profiles,
    session_factory,
)

TICKER = "VELU.PA"
REVENUE, COSTS = "Moteur de revenus", "Structure de coûts & levier opérationnel"
OTP_INTERVAL_S = 61.0  # au plus un code par minute et par adresse (règle F2)
GUIDANCE_LOG = re.compile(r"decryptage_f2 guidance status=(\S+) error=(\S+) classifier_calls=(\d+)")
check = smoke.check


def guidance_log() -> list:
    """[(issue, erreur, appels aux classificateurs)] journalisés par le serveur."""
    text = (config.state_dir() / "server.log").read_text(encoding="utf-8")
    return [(s, e, int(n)) for s, e, n in GUIDANCE_LOG.findall(text)]


def sign_in(label: str, email: str) -> Browser:
    sent = [json.loads(line)["sent_at"] for line in
            config.read_private(config.state_dir() / "outbox.jsonl").splitlines() if json.loads(line)["to"] == email]
    time.sleep(max(0.0, max(sent, default=0.0) + OTP_INTERVAL_S - time.time()))
    browser = Browser(label)
    status, started = browser.request("POST", AUTH + "/sign-in/start", body={"email": email})
    if status != 202:
        raise RuntimeError(f"code refusé : {status}")
    status, data = browser.request("POST", AUTH + "/sign-in/verify", body={
        "operation_id": started["operation_id"], "candidate_id": started["candidate_id"],
        "code": simulators.read_outbox_code(email)})
    if status != 200:
        raise RuntimeError(f"connexion refusée : {status}")
    browser.generation_id = data["generation_id"]
    smoke.resolve(browser)
    return browser


def reopened(browser) -> Browser:
    """Nouveau client, mêmes cookies : navigateur fermé puis rouvert."""
    other = Browser(browser.label)
    other.import_cookies(browser.export_cookies())
    other.generation_id = browser.generation_id
    status, _ = smoke.resolve(other)
    if status != 200:
        raise RuntimeError(f"session non reprise : {status}")
    return other


def request_body(conversation: str, question: str) -> dict:
    return {"conversation_key": conversation, "client_turn_id": str(uuid.uuid4()), "ticker_input": TICKER,
            "question": question, "context": "", "last_method_id": None}


def ask(browser, body) -> dict:
    for _ in range(20):  # 202 : reprise par la même intention
        status, data = browser.request("POST", V2 + "/me/decryptage/turns", body=body)
        if status != 202:
            break
    if status != 200:
        raise RuntimeError(f"tour Décrypter refusé : {status}")
    return data


def explained(text: str) -> list:
    """Notions réellement expliquées dans la réponse affichée."""
    return [label for label in (REVENUE, COSTS) if simulators.POINTS[label][1] in text]


def recalled(text: str) -> list:
    """Notions seulement rappelées dans la réponse affichée."""
    return [label for label in (REVENUE, COSTS) if simulators.POINTS[label][0] in text]


def comparison(replies, following) -> str:
    def cells(render) -> str:
        return " | ".join(render(replies[label]) for label in replies)

    lines = ["# Même demande Décrypter, deux réponses (données, classificateurs et générateur simulés)", "",
             f"Entreprise : {TICKER}. Demande : « {VELUNOR} »", "", "| | Alice | Bruno |", "|---|---|---|",
             f"| Rappelé en une phrase | {cells(lambda r: ', '.join(recalled(r)))} |",
             f"| Expliqué | {cells(lambda r: ', '.join(explained(r)))} |", ""]
    for title, group in ((VELUNOR, replies), (f"Après reprise de session : {VELUNOR_NEXT}", following)):
        lines += [f"## {title}", ""]
        for label, text in group.items():
            lines += [f"### Réponse affichée à {label.capitalize()}", "", *(f"> {line}".rstrip()
                                                                           for line in text.splitlines()), ""]
    return "\n".join(lines)


def main() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    users = known_users(engine)
    if set(users) != {"alice", "bruno"} or not all(s.competencies for s in profiles(sessions, users).values()):
        print("profils J3-B absents : lancer d'abord demo.sh pedagogy", file=sys.stderr)
        return 3
    if smoke.scalar(engine, "SELECT count(*) FROM analysis_sessions WHERE ticker = :t", t=TICKER):
        print("démonstration déjà jouée sur cette base : relancer up puis pedagogy", file=sys.stderr)
        return 3
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    snapshots = profiles(sessions, users)
    before = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    logged = len(guidance_log())

    # 1. Mêmes conditions, même demande -------------------------------------------
    browsers = {label: sign_in(label, invitations[label]["email"]) for label in users}
    me = {label: browser.request("GET", V2 + "/me")[1] for label, browser in browsers.items()}
    check("connexions_et_memes_preferences", {k: m["user_id"] for k, m in me.items()} == users
          and {m["level"] for m in me.values()} == {"debutant"})
    bodies = {label: request_body(f"conv-j3d1-{label}", VELUNOR) for label in users}
    answers = {label: ask(browsers[label], bodies[label]) for label in users}
    replies = {label: data["payload"]["analysis"] for label, data in answers.items()}
    check("reponses_etiquetees_simulees", all(r.startswith(simulators.SIMULATED_PREFIX.strip())
                                               for r in replies.values()))
    check("reponses_adaptees_aux_acquis", replies["alice"] != replies["bruno"]
          and (recalled(replies["alice"]), explained(replies["alice"])) == ([REVENUE], [COSTS])
          and (recalled(replies["bruno"]), explained(replies["bruno"])) == ([COSTS], [REVENUE]))
    figures = {label: [line for line in r.splitlines() if line.startswith("Données fournies")]
               for label, r in replies.items()}
    payloads = {label: {k: v for k, v in data["payload"].items() if k != "analysis"} for label, data in answers.items()}
    check("memes_donnees_financieres", figures["alice"] == figures["bruno"] and len(figures["alice"]) == 1
          and re.search(r"marge opérationnelle 9(\.0)?\s?%", figures["alice"][0]) is not None
          and payloads["alice"] == payloads["bruno"], ligne=figures["alice"])
    check("etape_ouverte_sans_parcours_force", all(smoke.step_of(r) == "business" and "Si tu veux" in r
                                                    for r in replies.values()))
    calls = guidance_log()[logged:]
    check("trois_appels_aux_classificateurs_par_demande", calls == [("applied", "None", 3)] * 2, journal=calls)

    # 2. Rejeu et ACK -----------------------------------------------------------------
    replayed = {label: ask(browsers[label], bodies[label]) for label in users}
    check("rejeu_identique_sans_nouvel_appel", all(
        replayed[k]["payload"] == answers[k]["payload"]
        and replayed[k]["assistant_turn_id"] == answers[k]["assistant_turn_id"] for k in users)
        and len(guidance_log()) == logged + 2)
    status, _ = smoke.ack(browsers["bruno"], bodies["alice"]["conversation_key"], answers["alice"])
    check("ack_de_la_livraison_dautrui_refuse", status == 404, status=status)
    check("ack", all(smoke.ack(browsers[k], bodies[k]["conversation_key"], answers[k])[0] == 200 for k in users))

    # 3. Reprise de session ----------------------------------------------------------------
    browsers = {label: reopened(browser) for label, browser in browsers.items()}
    later = {label: ask(browsers[label], request_body(f"conv-j3d1-reprise-{label}", VELUNOR_NEXT)) for label in users}
    following = {label: data["payload"]["analysis"] for label, data in later.items()}
    check("continuite_apres_reprise", all(
        (recalled(following[k]), explained(following[k])) == (recalled(replies[k]), explained(replies[k]))
        and smoke.step_of(following[k]) == "business" for k in users))
    for label in users:
        smoke.ack(browsers[label], f"conv-j3d1-reprise-{label}", later[label])

    # 4. Sans consigne applicable : Décrypter répond avec ses propres règles ------------------
    plain = {question: ask(browsers["alice"], request_body(f"conv-j3d1-{n}", question))["payload"]["analysis"]
             for n, question in enumerate((THANKS, "Demande inconnue des classificateurs simulés."))}
    expected = simulators.SIMULATED_PREFIX + simulators.QUESTIONS["moat"]
    check("reponse_historique_sans_consigne", set(plain.values()) == {expected}, recu=sorted(plain.values()))
    check("issues_journalisees", guidance_log()[logged + 4:] == [("empty", "None", 1), ("unavailable", "TaskClassifierCallError", 1)],
          journal=guidance_log()[logged + 4:])

    # 5. Rien d'interne ne sort, aucune preuve fabriquée -------------------------------------------
    observed = [text for u in users.values() for o in observations_of(engine, u) for text in (o["id"], o["observation_text"])]
    internal = ["CONSIGNES", "ARTICULATION", "Points d'appui", "Points à expliciter", "safe_stages", "C4_B", "C6_C",
                "@r1", "tes acquis", "ton niveau", REVENUE, COSTS, *observed,
                *(str(c.active_inference_run_id) for s in snapshots.values() for c in s.competencies
                  if c.active_inference_run_id is not None)]
    visible = [json.dumps(d, ensure_ascii=False) for d in (*answers.values(), *replayed.values(), *later.values())]
    log = (config.state_dir() / "server.log").read_text(encoding="utf-8")
    check("aucune_donnee_interne_dans_les_reponses", not any(i in v for i in internal for v in visible),
          valeurs_controlees=len(internal))
    # Les identifiants techniques déjà journalisés par Décrypter ([DB-TRACKING],
    # antérieur à J3-D1) sont hors de ce contrôle ; la ligne J3-D1 n'en a aucun.
    lines = [line for line in log.splitlines() if "decryptage_f2 guidance" in line]
    check("aucune_donnee_pedagogique_dans_le_journal", not any(i in log for i in [*internal, VELUNOR, VELUNOR_NEXT])
          and lines and all(GUIDANCE_LOG.fullmatch(line) for line in lines), lignes=len(lines))
    with engine.connect() as conn:
        tables = conn.execute(sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars().all()
    stored = dump(engine, tables)
    check("consignes_jamais_enregistrees", not any(
        mark in row for rows in stored.values() for row in rows
        for mark in ("CONSIGNES D'ACCOMPAGNEMENT", "ARTICULATION AVEC", "Points à expliciter")), tables=len(tables))
    check("nouveaux_tours_non_evalues", dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before
          and profiles(sessions, users) == snapshots)
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    document = comparison(replies, following)
    report = json.dumps({"results": smoke.RESULTS, "guidance_log": guidance_log()[logged:]}, ensure_ascii=False, indent=2)
    secrets = [s for b in browsers.values() for s in b.secret_values()] + config.secret_strings(config.load_keys())
    if any(s in report + document for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "decrypter_report.json", report)
    config.write_private(config.state_dir() / "decrypter_comparison.md", document)
    for browser in browsers.values():
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
