"""Démonstration J4-A : la chaîne pédagogique avance seule.

    tests/demo_f2/demo.sh up-automatic && tests/demo_f2/demo.sh automatic

Ce programme joue des utilisateurs (HTTPS) et observe. Il n'appelle ni le worker,
ni l'orchestrateur : il attend que Profil change. Le traitement est fait par le
processus tests.demo_f2.automation, démarré avec l'environnement.

Cas A. Alice raisonne dans Éducation ; Profil change, puis Décrypter s'adapte.
Cas B. Même chose depuis Coach et Portefeuille. Cas C. Chloé recopie, navigue,
demande une décision, et une évaluation est refusée : aucun acquis. Cas D. Le
processus est tué (SIGKILL) à quatre moments, puis relancé : même résultat que
sans panne. Cas E. Deux processus, deux personnes en même temps ; rejeu, lecture,
redémarrage, repos ; un profil périmé est refusé puis recalculé tout seul.

Interventions, sur le processus seulement : le cas D l'arrête, le tue et le
relance ; le cas E en ajoute un second et relance le premier. Une seule écriture
directe : le retrait d'une preuve par le service existant (profil périmé).
Fournisseurs, générateur, classificateurs et évaluateur sont simulés : rien ici
ne mesure un modèle réel ni une charge.

Sorties (répertoire d'état) : automatic_report.json, automatic_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import atexit  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import statistics  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402

from core.evaluation_runtime import discover_new_events  # noqa: E402
from core.pedagogical_automation import discover_pending_competencies  # noqa: E402
from tests.demo_f2 import automation, config, education, process, seed, smoke  # noqa: E402
from tests.demo_f2.bidirectional import COPIES, Lesson, decrypt, shape  # noqa: E402
from tests.demo_f2.client import Browser  # noqa: E402
from tests.demo_f2.coach import NEWS, THESIS, Talk  # noqa: E402
from tests.demo_f2.coach import shape as notions  # noqa: E402
from tests.demo_f2.decrypter import COSTS, REVENUE  # noqa: E402
from tests.demo_f2.guidance_classifiers import NEWS_THESIS, OPERATING  # noqa: E402
from tests.demo_f2.pedagogy import (  # noqa: E402
    EVIDENCE_TABLES,
    STATE_TABLES,
    answer,
    dump,
    known_users,
    observations_of,
    rows,
    session_factory,
)
from tests.demo_f2.pedagogy_evaluator import (  # noqa: E402
    ALICE,
    ALICE_CASE,
    ALICE_KEEPS,
    ALICE_LINKS,
    ALICE_REWORD,
    BRUNO_CASE,
    BRUNO_REDUCES,
    BRUNO_WRONG,
    CHLOE_REFUSED,
    FIRST_QUESTION,
)
from tests.demo_f2.portfolio import COMMON, SCENARIO, demand, fill, write_theses  # noqa: E402
from tests.demo_f2.progression import CODES, COMPETENCIES, REFUSED, cards, held, logout, projected, read, told  # noqa: E402
from tests.demo_f2.progression import withdraw_evidence  # noqa: E402
from tests.demo_f2.simulators import (  # noqa: E402
    COACH_APPROVAL,
    COACH_ASK,
    COACH_DIRECT,
    COACH_NEXT,
    COACH_POINTS,
    DEFINITION,
    EDUCATION_POINTS,
    EXERCISE_NEW_CASE,
    EXERCISE_REVENUE,
    EXERCISE_REWORD,
    PORTFOLIO_REPORT,
    UNDERSTOOD,
)

check = smoke.check
EVERYTHING = EVIDENCE_TABLES + STATE_TABLES
TIMEOUT_S = 60
PANNES = {  # point d'arrêt : (personne, libellé)
    automation.BEFORE_PERSISTENCE: ("daphne", "Avant la persistance des observations"),
    automation.AFTER_PERSISTENCE: ("emile", "Après la persistance, avant l'inférence"),
    automation.BETWEEN: ("farida", "Entre la mise à jour longitudinale et l'inférence"),
    automation.DURING_INFERENCE: ("gilles", "Pendant l'inférence"),
}


# --------------------------------------------------------------------------
# Le processus automatique
# --------------------------------------------------------------------------

def start_automation(**extra) -> subprocess.Popen:
    with open(config.state_dir() / "automation.log", "a", encoding="utf-8") as log:
        child = subprocess.Popen([sys.executable, "-m", process.AUTOMATION_MODULE], stdout=log, stderr=log,
                                 env={**os.environ, **extra}, start_new_session=True,
                                 cwd=Path(__file__).resolve().parents[2])
    if not extra:
        wait_for(lambda: process.active_automation(config.state_dir()), "démarrage du traitement automatique")
    return child


def stop_automation() -> dict:
    """Arrêt normal ; compte rendu du processus."""
    if automation.stop_running() != 0:
        raise RuntimeError("le traitement automatique ne s'est pas arrêté")
    return json.loads(config.read_private(config.state_dir() / automation.REPORT))


def wait_for(ready, what: str) -> float:
    """Attend sans rien déclencher ; durée observée."""
    started = time.monotonic()
    while not ready():
        if time.monotonic() - started > TIMEOUT_S:
            raise RuntimeError(f"délai dépassé : {what}")
        time.sleep(0.05)
    return round(time.monotonic() - started, 2)


# --------------------------------------------------------------------------
# Observation
# --------------------------------------------------------------------------

def join(label: str, invitation: dict) -> Browser:
    browser = Browser(label)
    smoke.activate(browser, invitation)
    smoke.resolve(browser)
    if smoke.link_email(browser, invitation["email"])[0] != 200:
        raise RuntimeError(f"liaison refusée : {label}")
    return browser


def at_rest(sessions) -> bool:
    """Plus rien à évaluer, à reprendre ni à inférer (lectures seules).

    Les trois lectures partagent UN instantané (REPEATABLE READ). Le travail
    avance dans l'ordre où elles le cherchent : avec un instantané par lecture,
    un run terminé entre la deuxième et la troisième échappait aux deux, et ses
    observations encore à inférer passaient pour du repos."""
    since = automation.cutoff()
    with sessions() as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        return not (discover_new_events(db, cutoff=since, limit=1)
                    or discover_pending_competencies(db, cutoff=since, limit=1)
                    or db.execute(sa.text("SELECT count(*) FROM observation_evaluation_runs "
                                          "WHERE execution_status = 'running'")).scalar())


def events_of(engine, user_id, text) -> list:
    """Évaluations de l'épisode qui contient ce message."""
    return rows(engine, """
        SELECT e.id::text AS event, e.event_origin AS origin, r.id::text AS run, r.execution_status AS status,
               r.failure_code AS failure,
               (SELECT count(*) FROM pedagogical_observations o WHERE o.evaluation_run_id = r.id) AS observations
        FROM cognitive_events e LEFT JOIN observation_evaluation_runs r ON r.event_id = e.id
        WHERE e.user_id = :u AND EXISTS (SELECT 1 FROM jsonb_array_elements(e.user_work_snapshot::jsonb) w
                                         WHERE w->>'text' = :t)""", u=user_id, t=text)


def generations(engine, user_id, code) -> dict:
    """Dossiers T5 et inférences T6 de ce couple, par statut."""
    return {table: {r["s"]: r["n"] for r in rows(
        engine, f"SELECT interpretation_status AS s, count(*) AS n FROM {table} "
                "WHERE user_id = :u AND competency_code = :c GROUP BY 1", u=user_id, c=code)}
            for table in ("longitudinal_assessment_runs", "competency_inference_runs")}


def once(count: int) -> dict:
    expected = {"active": 1, **({"superseded": count - 1} if count > 1 else {})}
    return {"longitudinal_assessment_runs": expected, "competency_inference_runs": expected}


def delays(engine, interrupted) -> list:
    """Par observation : secondes entre la fin de l'épisode et l'inférence qui
    l'utilise pour la première fois (horodatages persistés). Les épisodes
    interrompus par une panne provoquée sont exclus."""
    return rows(engine, """
        SELECT extract(epoch FROM r.completed_at - e.closed_at)::float AS evaluation,
               extract(epoch FROM min(i.completed_at) - e.closed_at)::float AS total
        FROM pedagogical_observations o JOIN observation_evaluation_runs r ON r.id = o.evaluation_run_id
        JOIN cognitive_events e ON e.id = r.event_id
        JOIN longitudinal_assessment_inputs x ON x.observation_id = o.id
        JOIN competency_inference_runs i ON i.longitudinal_assessment_run_id = x.run_id
        WHERE e.id::text <> ALL(:x) GROUP BY o.id, r.completed_at, e.closed_at""", x=interrupted)


def windows(engine, excluded) -> list:
    """Secondes entre un dossier remplacé et son inférence : Profil est alors
    refusé (503). Première inférence exclue, ainsi que les personnes dont le recalcul a été tué."""
    return [r["s"] for r in rows(engine, """
        SELECT extract(epoch FROM i.completed_at - l.completed_at)::float AS s, i.user_id FROM competency_inference_runs i
        JOIN longitudinal_assessment_runs l ON l.id = i.longitudinal_assessment_run_id
        WHERE i.predecessor_inference_run_id IS NOT NULL""") if r["user_id"] not in excluded]


def spread(values) -> dict:
    return {"min": round(min(values), 2), "mediane": round(statistics.median(values), 2), "max": round(max(values), 2),
            "nombre": len(values)}


def automation_log() -> str:
    return (config.state_dir() / "automation.log").read_text(encoding="utf-8")


def comparison(stages_shown, faults, measures) -> str:
    def cell(card) -> str:
        return card["stage_label"] + (f" ({' ; '.join(card['capabilities'])})" if card["capabilities"] else "")

    lines = ["# La chaîne pédagogique avance seule (données synthétiques, évaluateur simulé)", "",
             "Profil lu par HTTPS. Aucun appel au worker ni à l'orchestrateur entre deux colonnes.", ""]
    for person, shown in stages_shown.items():
        steps = list(shown)
        kept = [c for c in CODES if any(shown[s][c]["status"] != "not_observed" for s in steps)]
        lines += [f"## {person}", "", "| Compétence | " + " | ".join(steps) + " |", "|---|" + "---|" * len(steps)]
        for code in kept:
            row, previous = [], None
            for step in steps:
                text = cell(shown[step][code])
                row.append(text if previous is None or text == previous else f"**{text}**")
                previous = text
            lines.append(f"| {COMPETENCIES[CODES.index(code)]} | " + " | ".join(row) + " |")
        lines += [f"| Les {12 - len(kept)} autres | " + " | ".join(["Pas encore observé par Oryx"] * len(steps)) + " |", ""]
    lines += ["## Pannes", "", "| Arrêt brutal | Profil pendant la panne | Après relance |", "|---|---|---|",
              *(f"| {f['quand']} | {f['pendant']} | {f['apres']} |" for f in faults), "",
              "## Mesures de cette exécution", "", "```json", json.dumps(measures, ensure_ascii=False, indent=2), "```", ""]
    return "\n".join(lines)


def main() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    if smoke.scalar(engine, "SELECT count(*) FROM users") or not process.active_automation(config.state_dir()):
        print("environnement attendu : demo.sh up-automatic, base fraîche", file=sys.stderr)
        return 3
    path = config.state_dir() / "invitations.json"
    for label in ("chloe", *(person for person, _ in PANNES.values())):
        seed.add_user(label)
    invitations = json.loads(config.read_private(path))
    browsers = {label: join(label, invitation) for label, invitation in invitations.items()}
    users = known_users(engine)
    alice, bruno, chloe = (browsers[k] for k in ("alice", "bruno", "chloe"))
    seen_after, refusals = {}, []

    def until(browser, code, status="stage") -> dict:
        """Consulte Profil jusqu'à ce que cette compétence atteigne ce statut."""
        found = {}

        def there() -> bool:
            answered, data = read(browser)
            if answered == REFUSED[0]:  # recalcul en cours : entre les deux transactions d'une compétence
                refusals.append(browser.label)
                return False
            found.update(zip(CODES, data["competencies"]))
            return found[code]["status"] == status
        seen_after[f"{browser.label} {code}"] = wait_for(there, f"{browser.label} {code}")
        return found

    def rest() -> float:
        return wait_for(lambda: at_rest(sessions), "fin du traitement")

    check("A_profils_vides_au_depart", all(held(cards(b)) == {} for b in browsers.values()), personnes=len(browsers))

    write_theses(alice)  # serviront au cas B ; aucun raisonnement reconnu par l'évaluateur simulé
    rest()
    check("A_theses_evaluees_sans_observation", held(cards(alice)) == {} and smoke.scalar(
        engine, "SELECT count(*) FROM pedagogical_observations") == 0, evaluations=smoke.scalar(
        engine, "SELECT count(*) FROM observation_evaluation_runs"))

    # Cas A. Décrypter une première fois, puis Éducation ------------------------------------------------
    for browser in (alice, chloe):
        answer(browser, f"conv-j4a-{browser.label}", FIRST_QUESTION)
        answer(browser, f"conv-j4a-{browser.label}", ALICE["business"])
    start = until(alice, "C4")
    check("A_premier_raisonnement_profil_actualise_seul", list(held(start)) == ["C4"], carte=start["C4"])
    until(chloe, "C4")
    before = {b.label: decrypt(b, "avant")["analysis"] for b in (alice, chloe)}
    check("A_decrypter_avant", all(shape(t) == ([REVENUE], [COSTS]) for t in before.values()))
    lesson = Lesson(alice, "couts")
    lesson.say(OPERATING)
    lesson.say(EXERCISE_REWORD)
    lesson.say(ALICE_REWORD)
    lesson.say(EXERCISE_NEW_CASE)
    lesson.say(ALICE_CASE)
    until(alice, "C6")
    rest()
    learned = cards(alice)
    check("A_episodes_evalues_et_observes", all([(e["origin"], e["status"], e["observations"]) for e in events_of(
        engine, users["alice"], t)] == [("education", "completed", 1)] for t in (ALICE_REWORD, ALICE_CASE)))
    check("A_progression_apparait_dans_profil", learned["C6"]["status"] == "stage" and learned["C6"]["capabilities"]
          and {**learned, "C6": None} == {**start, "C6": None}, avant=start["C6"], apres=learned["C6"])
    check("A_exactement_le_moteur", told(learned) == projected(sessions, users["alice"]))
    after = decrypt(alice, "apres")["analysis"]
    check("A_decrypter_utilise_le_nouveau_profil", shape(after) == ([REVENUE, COSTS], []),
          rappele=shape(after)[0], explique=shape(after)[1])

    # Cas B. Coach, puis Portefeuille ---------------------------------------------------------------------
    news = notions(EDUCATION_POINTS, Talk(alice, "education", "avant").say(NEWS_THESIS))
    talk = Talk(alice, "coach", "garder")
    talk.say(COACH_ASK)
    talk.say(ALICE_KEEPS)
    until(alice, "C11")
    coached = cards(alice)
    check("B_coach_actualise_le_profil", coached["C11"]["status"] == "stage" and {**coached, "C11": None}
          == {**learned, "C11": None}, carte=coached["C11"])
    check("B_education_tient_compte_de_coach", news == ([], [THESIS, NEWS]) and notions(
        EDUCATION_POINTS, Talk(alice, "education", "apres").say(NEWS_THESIS)) == ([THESIS, NEWS], []))
    fill(alice)
    common = notions(COACH_POINTS, demand(alice, "coach", "avant"))
    report = Talk(alice, "portfolio", "rapport")
    report.say(PORTFOLIO_REPORT)
    report.say(ALICE_LINKS)
    until(alice, "C12")
    rest()
    final = cards(alice)
    check("B_portefeuille_actualise_le_profil", final["C12"]["status"] == "stage" and {**final, "C12": None}
          == {**coached, "C12": None}, carte=final["C12"])
    check("B_coach_tient_compte_de_portefeuille", common == ([], [COMMON, SCENARIO]) and notions(
        COACH_POINTS, demand(alice, "coach", "apres")) == ([COMMON, SCENARIO], []))
    origins = {r["origin"] for r in rows(engine, """
        SELECT DISTINCT e.event_origin AS origin FROM pedagogical_observations o
        JOIN observation_evaluation_runs r ON r.id = o.evaluation_run_id JOIN cognitive_events e ON e.id = r.event_id
        WHERE e.user_id = :u""", u=users["alice"])}
    check("B_quatre_surfaces_un_seul_traitement", origins == {"decryptage", "education", "coach", "portfolio"}
          and automation_log().count("automation_started") == 1, surfaces=sorted(origins))

    # Cas C. Aucun crédit artificiel ------------------------------------------------------------------------
    begin = cards(chloe)
    lesson = Lesson(chloe, "couts")
    for text in (OPERATING, DEFINITION, UNDERSTOOD, EXERCISE_REWORD, COPIES[0]):
        lesson.say(text)
    passive = Talk(chloe, "coach", "passive")
    for text in (COACH_ASK, COACH_DIRECT, COACH_APPROVAL, COACH_NEXT):
        passive.say(text)
    refused = Lesson(chloe, "refus")
    for text in (OPERATING, EXERCISE_NEW_CASE, CHLOE_REFUSED):
        refused.say(text)
    rest()
    copied = [o for o in observations_of(engine, users["chloe"]) if o["competency_code"] == "C6"]
    check("C_copie_observee_sans_credit", [(o["support_level"], o["local_stage"], o["capabilities"]) for o in copied]
          == [("answer_given", "none", "")])
    passed = [e for t in (COACH_DIRECT, COACH_APPROVAL, COACH_NEXT) for e in events_of(engine, users["chloe"], t)]
    check("C_demande_et_navigation_sans_observation", all(e["observations"] == 0 for e in passed) and {
        o["competency_code"] for o in observations_of(engine, users["chloe"])} == {"C4", "C6"}, episodes=len(passed))
    [rejected] = events_of(engine, users["chloe"], CHLOE_REFUSED)
    check("C_evaluation_refusee", (rejected["status"], rejected["failure"], rejected["observations"])
          == ("failed", "invalid_d1b_output", 0), motif=rejected["failure"])
    unearned = cards(chloe)
    check("C_aucun_acquis_artificiel", unearned["C6"]["status"] == "without_stage" and unearned["C6"]["capabilities"] == []
          and {**unearned, "C6": None} == {**begin, "C6": None}, carte=unearned["C6"])
    check("C_decrypter_inchange_pour_chloe", decrypt(chloe, "apres")["analysis"] == before["chloe"])

    # Cas D. Arrêts brutaux ----------------------------------------------------------------------------------
    lessons = {}
    for person, _ in PANNES.values():  # même parcours qu'Alice, jusqu'à la première réponse
        lessons[person] = Lesson(browsers[person], "couts")
        for text in (OPERATING, EXERCISE_REWORD, ALICE_REWORD, EXERCISE_NEW_CASE):
            lessons[person].say(text)
    rest()
    faults = []
    for fault, (person, when) in PANNES.items():
        browser, user = browsers[person], users[person]
        prior = cards(browser)
        stop_automation()
        lessons[person].say(ALICE_CASE)
        deaths = [start_automation(ORYX_DEMO_FAULT=fault).wait(timeout=TIMEOUT_S)]
        [interrupted] = events_of(engine, user, ALICE_CASE)
        status, data = during = read(browser)
        if fault == automation.BEFORE_PERSISTENCE:
            # Second arrêt au redémarrage, pendant la reprise du même run (après expiration de sa lease).
            deaths.append(start_automation(ORYX_DEMO_FAULT=fault).wait(timeout=TIMEOUT_S))
        check(f"D_{fault}_processus_tue", deaths == [-9] * len(deaths), arrets=len(deaths))
        kept = generations(engine, user, "C6")
        expected = {automation.BEFORE_PERSISTENCE: ("running", 0, 1, 1), automation.AFTER_PERSISTENCE: ("completed", 1, 1, 1),
                    automation.BETWEEN: ("completed", 1, 2, 1), automation.DURING_INFERENCE: ("completed", 1, 2, 1)}[fault]
        check(f"D_{fault}_etat_laisse", (interrupted["status"], interrupted["observations"],
                                         *(sum(kept[t].values()) for t in kept)) == expected, etat=kept)
        stale = fault in (automation.BETWEEN, automation.DURING_INFERENCE)
        check(f"D_{fault}_jamais_un_profil_vide", during == REFUSED if stale else
              status == 200 and dict(zip(CODES, data["competencies"])) == prior and held(prior) != {}, statut=status)
        start_automation()
        rest()  # C6 a déjà un stade depuis la première réponse : attendre « un stade » ne prouverait rien ici
        [resumed] = events_of(engine, user, ALICE_CASE)
        check(f"D_{fault}_repris_sans_doublon", (resumed["run"], resumed["status"], resumed["observations"])
              == (interrupted["run"], "completed", 1) and generations(engine, user, "C6") == once(2)
              and cards(browser)["C6"] == learned["C6"], carte=cards(browser)["C6"]["stage_label"])
        faults.append({"quand": when, "pendant": "refusé (503), recalcul en attente" if stale else "dernier profil validé",
                       "apres": "identique à Alice, sans panne"})

    # Cas E. Deux processus, deux personnes, plusieurs observations -----------------------------------------------
    second = start_automation(ORYX_DEMO_AUTOMATION="second")
    atexit.register(second.terminate)  # sans automation.pid : `down` ne la connaît pas, même si le scénario échoue
    wait_for(lambda: "second_instance" in automation_log(), "second processus")
    pair, errors = ("bruno", "emile"), []

    def work(browser) -> None:
        try:
            for name, ask, text, surface in (("reduire", COACH_ASK, BRUNO_REDUCES, "coach"),
                                             ("ventes", EXERCISE_REVENUE, BRUNO_CASE, "education"),
                                             ("erreur", COACH_ASK, BRUNO_WRONG, "coach")):
                one = Talk(browser, surface, name)
                one.say(ask)
                one.say(text)
        except Exception as exc:  # noqa: BLE001 — rapporté par le contrôle
            errors.append(repr(exc))

    others = {k: cards(b) for k, b in browsers.items() if k not in pair}
    threads = [threading.Thread(target=work, args=(browsers[k],)) for k in pair]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=TIMEOUT_S)
    for k in pair:
        until(browsers[k], "C11")
        until(browsers[k], "C4")
    rest()
    twin = {k: cards(browsers[k]) for k in pair}
    check("E_deux_personnes_en_parallele", not errors and all(twin["bruno"][c] == twin["emile"][c] for c in ("C4", "C11"))
          and twin["bruno"]["C6"]["status"] == "without_stage" and twin["emile"]["C6"]["status"] == "stage",
          bruno=held(twin["bruno"]), erreurs=errors)
    check("E_les_autres_inchanges", {k: cards(browsers[k]) for k in others} == others)
    duplicated = smoke.scalar(engine, "SELECT count(*) FROM (SELECT event_id FROM observation_evaluation_runs "
                                      "GROUP BY event_id HAVING count(*) > 1) d")
    crossed = smoke.scalar(engine, """
        SELECT count(*) FROM longitudinal_assessment_inputs i JOIN longitudinal_assessment_runs l ON l.id = i.run_id
        JOIN pedagogical_observations o ON o.id = i.observation_id JOIN observation_evaluation_runs r
        ON r.id = o.evaluation_run_id JOIN cognitive_events e ON e.id = r.event_id WHERE e.user_id <> l.user_id""")
    unfinished = smoke.scalar(engine, "SELECT count(*) FROM competency_inference_runs WHERE execution_status <> 'completed'")
    check("E_aucun_doublon_aucun_croisement", (duplicated, crossed, unfinished) == (0, 0, 0))
    observed = smoke.scalar(engine, "SELECT count(*) FROM pedagogical_observations")
    inferred = smoke.scalar(engine, "SELECT count(*) FROM competency_inference_runs")
    check("E_jamais_plus_dinferences_que_dobservations", inferred <= observed, observations=observed, inferences=inferred)

    # Rejeu, consultation, repos : aucune écriture pédagogique
    stable = dump(engine, EVERYTHING)
    mine = report.post("turns", report.body)
    check("E_rejeu_du_tour", mine[0] == 200 and mine[1]["assistant_turn_id"] == report.data["assistant_turn_id"]
          and report.ack()[0] == 200)
    everything = education.everything(engine)
    for _ in range(10):
        for browser in browsers.values():
            cards(browser)
    check("E_consulter_ne_change_rien", education.changed(everything, education.everything(engine)) <= {"oryx_sessions"})
    second.terminate()
    stop_automation()
    start_automation()
    time.sleep(5)  # repos observé : le processus tourne, sans travail
    check("E_rejeu_redemarrage_repos_sans_effet", second.wait(timeout=TIMEOUT_S) == 0
          and dump(engine, EVERYTHING) == stable and at_rest(sessions))
    idle = stop_automation()
    check("E_au_repos_aucune_boucle_active", idle["cycles"] == idle["cycles_sans_travail"]
          <= idle["duree_s"] / idle["pause_s"] + 1 and idle["appels_evaluateur_simule"] == 0,
          cycles=idle["cycles"], duree_s=idle["duree_s"])

    # Mesures, avant le retrait volontaire d'une preuve
    crashed = [events_of(engine, users[person], ALICE_CASE)[0]["event"] for person, _ in PANNES.values()]
    timings = delays(engine, crashed)
    alone, together = automation_log().split("second_instance", 1)
    alone, together = ([o for o in re.findall(r"refreshed competency=\S+ outcome=(\S+)", part)] for part in (alone, together))
    measures = {
        "pause_entre_cycles_s": automation.POLL_SECONDS, "observations": observed, "inferences": inferred,
        "recalculs_un_seul_processus": {"lances": len(alone), "sans_effet": sum(o != "inferred" for o in alone)},
        "recalculs_deux_processus": {"lances": len(together), "sans_effet": sum(o != "inferred" for o in together)},
        "fin_episode_a_evaluation_s": spread([t["evaluation"] for t in timings]),
        "fin_episode_a_profil_s": spread([t["total"] for t in timings]),
        "episodes_interrompus_exclus": len(crashed),
        "profil_refuse_pendant_un_recalcul_s": spread(windows(engine, {
            users[PANNES[f][0]] for f in (automation.BETWEEN, automation.DURING_INFERENCE)})),
        "attente_vue_dans_profil_s": seen_after, "lectures_refusees_pendant_ces_attentes": len(refusals),
        "repos": {k: idle[k] for k in ("duree_s", "cycles", "cycles_sans_travail", "appels_evaluateur_simule")}}
    check("E_aucun_recalcul_inutile_avec_un_seul_processus", set(alone) == {"inferred"}, **{
        k: measures[k] for k in ("recalculs_un_seul_processus", "recalculs_deux_processus", "fin_episode_a_profil_s")})

    # Profil périmé : refusé, puis recalculé tout seul
    withdraw_evidence(sessions, engine, users["alice"], "C11")
    stale = read(alice)
    start_automation()
    wait_for(lambda: read(alice)[0] == 200, "recalcul du profil périmé")
    renewed = cards(alice)
    check("E_profil_perime_refuse_puis_recalcule_seul", stale == REFUSED and renewed["C11"]["status"] == "without_stage"
          and {**renewed, "C11": None} == {**final, "C11": None}, carte=renewed["C11"]["stage_label"])

    # Rien d'interne ne sort -------------------------------------------------------------------------------------
    log = automation_log()
    texts = [t for u in users.values() for o in observations_of(engine, u) for t in (o["observation_text"],)]
    check("journal_sans_contenu_ni_utilisateur", not any(i in log for i in (*users.values(), *texts, ALICE_CASE, ALICE_KEEPS,
                                                                            ALICE_LINKS, CHLOE_REFUSED)))
    check("aucune_connexion_externe", not any(network_guard.blocked().values())
          and not any(idle["network_guard_blocked"].values()))

    document = comparison({"Alice": {"Départ": start, "Après Éducation": learned, "Après Coach": coached,
                                     "Après Portefeuille": final},
                           "Chloé": {"Départ": begin, "Après copie, navigation, demande et refus": unearned}},
                          faults, measures)
    result = json.dumps({"results": smoke.RESULTS, "measures": measures}, ensure_ascii=False, indent=2)
    secrets = [s for b in browsers.values() for s in b.secret_values()] + [i["token"] for i in invitations.values()] \
        + config.secret_strings(config.load_keys())
    if any(s in result + document + log for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "automatic_report.json", result)
    config.write_private(config.state_dir() / "automatic_comparison.md", document)
    for browser in browsers.values():
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


def prepare_browser() -> int:
    """Pour demo.sh automatic-browser : Alice et Chloé répondent une fois dans
    Décrypter ; le traitement automatique fait le reste."""
    engine = smoke.db_engine()
    if smoke.scalar(engine, "SELECT count(*) FROM users") or not process.active_automation(config.state_dir()):
        print("environnement attendu : demo.sh up-automatic, base fraîche", file=sys.stderr)
        return 3
    seed.add_user("chloe")
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    for label in ("alice", "chloe"):
        browser = join(label, invitations[label])
        answer(browser, f"conv-j4a-{label}", FIRST_QUESTION)
        answer(browser, f"conv-j4a-{label}", ALICE["business"])
        wait_for(lambda: read(browser)[0] == 200 and held(cards(browser)), "premier profil")
        logout(browser)
        browser.close()
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit({(): main, ("prepare",): prepare_browser}[tuple(sys.argv[1:])]())
