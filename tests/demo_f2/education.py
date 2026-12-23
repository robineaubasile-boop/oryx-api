"""Démonstration J3-D2 : Éducation adaptée aux profils inférés par J3-B dans Décrypter.

    python -m tests.demo_f2.education    # après demo.sh pedagogy, serveur démarré (demo.sh education)

Alice et Bruno posent, par HTTPS, la MÊME question libre à la véritable route
F2 d'Éducation. Leurs profils viennent UNIQUEMENT de leurs réponses dans
Décrypter (J3-B) : ce programme ne crée ni ne modifie aucun profil, et
vérifie qu'aucune preuve n'en naît. Depuis J3-D3 le serveur de démonstration
enregistre chaque réponse comme livraison canonique, confirmée après réception ;
une question libre n'ouvre aucune tâche, donc aucun événement cognitif. Seuls doubles : les
fournisseurs externes, les trois classificateurs et le générateur, qui ne
reçoit que les prompts d'Oryx.

Les réponses sont SIMULÉES : elles montrent que les consignes atteignent le
générateur, pas la qualité pédagogique d'un modèle
(docs/j3_d2_education_guidance.md).

Sorties (répertoire d'état) : education_report.json, education_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import uuid  # noqa: E402

import sqlalchemy as sa  # noqa: E402

from tests.demo_f2 import config, simulators, smoke  # noqa: E402
from tests.demo_f2.client import AUTH, V2  # noqa: E402
from tests.demo_f2.decrypter import COSTS, REVENUE, sign_in  # noqa: E402
from tests.demo_f2.guidance_classifiers import OPERATING, OPERATING_RESERVED, THANKS  # noqa: E402
from tests.demo_f2.pedagogy import dump, known_users, observations_of, profiles, session_factory  # noqa: E402

TURNS, ACK = V2 + "/me/education/turns", V2 + "/me/education/ack"
DELIVERIES = {"oryx_sessions", "assistant_deliveries", "conversation_identities"}
GUIDANCE_LOG = re.compile(r"education_f2 guidance status=(\S+) error=(\S+) classifier_calls=(\d+)")
UNKNOWN = "Demande inconnue des classificateurs simulés."
check = smoke.check


def server_log() -> str:
    return (config.state_dir() / "server.log").read_text(encoding="utf-8")


def guidance_log() -> list:
    """[(issue, erreur, appels aux classificateurs)] journalisés par le serveur."""
    return [(s, e, int(n)) for s, e, n in GUIDANCE_LOG.findall(server_log())]


def turn_body(question: str, context: str = "", conversation: str | None = None) -> dict:
    return {"conversation_key": conversation or f"conv-j3d2-{uuid.uuid4()}", "client_turn_id": str(uuid.uuid4()),
            "question": question, "context": context}


def send(browser, body: dict) -> dict:
    status, data = browser.request("POST", TURNS, body=body)
    if status != 200 or set(data) != {"response", "assistant_turn_id", "delivery_status"}:
        raise RuntimeError(f"tour Éducation refusé : {status}")
    return data


def ack(browser, conversation: str, data: dict) -> tuple:
    return browser.request("POST", ACK, body={"conversation_key": conversation,
                                              "assistant_turn_id": data["assistant_turn_id"]})


def ask(browser, question: str, context: str = "", conversation: str | None = None) -> str:
    """Tour puis ACK de la réponse reçue ; nouvelle conversation par défaut."""
    body = turn_body(question, context, conversation)
    data = send(browser, body)
    if ack(browser, body["conversation_key"], data)[0] != 200:
        raise RuntimeError("ACK Éducation refusé")
    return data["response"]


def recalled(text: str) -> list:
    return [label for label in (REVENUE, COSTS) if simulators.EDUCATION_POINTS[label][0] in text]


def explained(text: str) -> list:
    return [label for label in (REVENUE, COSTS) if simulators.EDUCATION_POINTS[label][1] in text]


def everything(engine) -> dict:
    with engine.connect() as conn:
        tables = conn.execute(sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars().all()
    return dump(engine, tables)


def changed(before, after) -> set:
    return {t for t in after if after[t] != before[t]}


def comparison(replies) -> str:
    lines = ["# Même question Éducation, deux réponses (classificateurs et générateur simulés)", "",
             f"Question : « {OPERATING} »", "", "| | Alice | Bruno |", "|---|---|---|",
             "| Rappelé en une phrase | " + " | ".join(", ".join(recalled(r)) for r in replies.values()) + " |",
             "| Expliqué | " + " | ".join(", ".join(explained(r)) for r in replies.values()) + " |", ""]
    for label, text in replies.items():
        lines += [f"## Réponse affichée à {label.capitalize()}", "",
                  *(f"> {line}".rstrip() for line in text.splitlines()), ""]
    return "\n".join(lines)


def main() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    users = known_users(engine)
    if set(users) != {"alice", "bruno"} or not all(s.competencies for s in profiles(sessions, users).values()):
        print("profils J3-B absents : lancer d'abord demo.sh pedagogy", file=sys.stderr)
        return 3
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    snapshots = profiles(sessions, users)
    logged = len(guidance_log())

    # 1. Mêmes conditions, même question ---------------------------------------------
    browsers = {label: sign_in(label, invitations[label]["email"]) for label in users}
    me = {label: browser.request("GET", V2 + "/me")[1] for label, browser in browsers.items()}
    check("connexions_et_memes_preferences", {k: m["user_id"] for k, m in me.items()} == users
          and {m["level"] for m in me.values()} == {"debutant"})
    before = everything(engine)
    replies = {label: ask(browsers[label], OPERATING) for label in users}
    check("reponses_etiquetees_simulees", all(r.startswith(simulators.SIMULATED_PREFIX.strip())
                                               for r in replies.values()))
    check("reponses_adaptees_aux_acquis", (recalled(replies["alice"]), explained(replies["alice"])) == ([REVENUE], [COSTS])
          and (recalled(replies["bruno"]), explained(replies["bruno"])) == ([COSTS], [REVENUE]))
    calls = guidance_log()[logged:]
    check("trois_appels_aux_classificateurs_par_question", calls == [("applied", "None", 3)] * 2, journal=calls)
    check("meme_profil_meme_reponse", {k: ask(browsers[k], OPERATING) for k in users} == replies)

    # 2. La demande explicite reste prioritaire ---------------------------------------
    reserved = {label: ask(browsers[label], OPERATING_RESERVED) for label in users}
    check("demande_explicite_prioritaire", all("quelle conclusion en tires-tu ?" in r and not explained(r)
                                               for r in reserved.values()))

    # 3. Sans consigne applicable : Éducation répond normalement --------------------------
    plain = {ask(browsers[label], question) for label in users for question in (THANKS, UNKNOWN)}
    check("reponse_normale_sans_consigne", plain == {
        f"{simulators.SIMULATED_PREFIX.strip()}\n\n{simulators.EDUCATION_PLAIN}"})
    check("issues_journalisees", guidance_log()[logged + 6:] == [("empty", "None", 1), ("unavailable", "TaskClassifierCallError", 1)] * 2,
          journal=guidance_log()[logged + 6:])

    # 4. Accès -------------------------------------------------------------------------
    alice, bruno = browsers["alice"], browsers["bruno"]
    body = turn_body(OPERATING)
    refusals = {
        "generation_dautrui": alice.request("POST", TURNS, body=body, extra={"x-oryx-generation-id": bruno.generation_id}),
        "sans_cookie": alice.request("POST", TURNS, body=body, cookies=False),
        "sans_csrf": alice.request("POST", TURNS, body=body, csrf=False),
        "sans_origine": alice.request("POST", TURNS, body=body, origin=False, extra={"sec-fetch-site": "cross-site"}),
        "identite_dans_le_corps": alice.request("POST", TURNS, body={**body, "user_id": users["bruno"]}),
        "lecture": alice.request("GET", TURNS)}
    statuses = {name: status for name, (status, _) in refusals.items()}
    check("acces_refuses", statuses == {"generation_dautrui": 401, "sans_cookie": 403, "sans_csrf": 403,
                                        "sans_origine": 403, "identite_dans_le_corps": 400, "lecture": 405}, statuts=statuses)
    check("aucune_ecriture_hors_livraisons", changed(before, everything(engine)) <= DELIVERIES,
          tables=sorted(changed(before, everything(engine))))

    # 5. Déconnexion réelle, puis nouvelle connexion OTP ------------------------------------
    for browser in browsers.values():
        generation = browser.generation_id
        kept = browser.export_cookies()
        status, _ = browser.request("POST", AUTH + "/logout", body={"generation_id": generation})
        browser.import_cookies(kept)  # justificatif rejoué après la déconnexion
        refused, _ = browser.request("POST", TURNS, body=body)
        check(f"{browser.label}_session_fermee", (status, refused) == (200, 401), statuts=[status, refused])
    old = list(browsers.values())
    browsers = {label: sign_in(label, invitations[label]["email"]) for label in users}
    check("personnalisation_apres_reconnexion", {k: ask(browsers[k], OPERATING) for k in users} == replies
          and all(browsers[k].generation_id != b.generation_id for k, b in zip(users, old)))

    # 6. Rien d'interne ne sort, aucun profil touché -------------------------------------------
    observed = [text for u in users.values() for o in observations_of(engine, u) for text in (o["id"], o["observation_text"])]
    internal = ["CONSIGNES", "ARTICULATION", "Points d'appui", "Points à expliciter", "safe_stages", "C4_B", "C6_C",
                "@r1", "tes acquis", "ton niveau", *observed]
    visible = [*replies.values(), *reserved.values(), *plain]
    check("aucune_donnee_interne_dans_les_reponses", not any(i in v for i in internal for v in visible),
          valeurs_controlees=len(internal))
    lines = [line for line in server_log().splitlines() if "education_f2" in line or "education.turns" in line]
    check("journal_sans_contenu_ni_utilisateur", lines and not any(
        i in line for line in lines for i in (*internal, *users.values(), OPERATING, UNKNOWN)), lignes=len(lines))
    stored = everything(engine)
    check("consignes_et_questions_jamais_enregistrees", not any(mark in row for table in stored.values() for row in table for mark in (
        "CONSIGNES D'ACCOMPAGNEMENT", "ARTICULATION AVEC", "SUIVI DES EXERCICES", OPERATING)), tables=len(stored))
    check("profils_et_preuves_inchanges", profiles(sessions, users) == snapshots and not any(
        t for t in changed(before, stored) - DELIVERIES if not t.startswith(("oryx_", "auth_", "email_"))),
        tables=sorted(changed(before, stored)))
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    document = comparison(replies)
    report = json.dumps({"results": smoke.RESULTS, "guidance_log": guidance_log()[logged:]}, ensure_ascii=False, indent=2)
    secrets = [s for b in (*browsers.values(), *old) for s in b.secret_values()] + config.secret_strings(config.load_keys())
    if any(s in report + document for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "education_report.json", report)
    config.write_private(config.state_dir() / "education_comparison.md", document)
    for browser in (*browsers.values(), *old):
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
