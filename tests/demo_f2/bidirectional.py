"""Démonstration J3-D3 : apprendre dans Éducation, en bénéficier dans Décrypter.

    python -m tests.demo_f2.bidirectional            # après demo.sh pedagogy, serveur démarré
    python -m tests.demo_f2.bidirectional prepare    # utilisés par demo.sh bidirectional-browser
    python -m tests.demo_f2.bidirectional evaluate

Alice maîtrise déjà le modèle économique (J3-B, dans Décrypter), pas encore
l'effet des coûts sur le résultat. Elle travaille ce sujet dans Éducation, puis
repose à Décrypter EXACTEMENT la même demande. Chloé, utilisatrice fictive
créée ici, a donné dans Décrypter les mêmes réponses qu'Alice : même point de
départ. Elle reçoit les mêmes explications et les mêmes exercices, mais
recopie Oryx. Bruno, qui connaît les coûts, montre l'aide venue de l'autre
surface, l'erreur et l'affichage non confirmé.

Tout passe par les VRAIES routes HTTP, la capture, le worker d'évaluation et
l'orchestrateur J3-B. Ce programme n'insère ni observation, ni profil. Seuls
doubles : fournisseurs externes, générateur, classificateurs et évaluateur
(jugements écrits à la main, pedagogy_evaluator.py). Les stades affichés sont
ceux que le moteur déduit ; ils ne prouvent ni la qualité d'un modèle, ni un
apprentissage réel, ni un transfert autonome.

Sorties (répertoire d'état) : bidirectional_report.json,
bidirectional_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import sys  # noqa: E402

from core.pedagogical_guidance import prepare_guidance  # noqa: E402
from tests.demo_f2 import config, decrypter, education, seed, simulators, smoke  # noqa: E402
from tests.demo_f2.client import AUTH, V2, Browser  # noqa: E402
from tests.demo_f2.decrypter import COSTS, REVENUE, sign_in  # noqa: E402
from tests.demo_f2.guidance_classifiers import OPERATING, VELUNOR, simulated_backends  # noqa: E402
from tests.demo_f2.pedagogy import (  # noqa: E402
    EVIDENCE_TABLES,
    STAGES,
    STATE_TABLES,
    AIDS,
    answer,
    dump,
    evaluate,
    known_users,
    observations_of,
    profiles,
    refresh,
    rows,
    session_factory,
    stages,
)
from tests.demo_f2.pedagogy_evaluator import (  # noqa: E402
    ALICE,
    ALICE_CASE,
    ALICE_REWORD,
    BRUNO_CASE,
    BRUNO_ERROR,
    BRUNO_UNCONFIRMED,
    FIRST_QUESTION,
    SimulatedEvaluator,
)
from tests.demo_f2.simulators import (  # noqa: E402
    DEFINITION,
    EDUCATION_POINTS,
    EXERCISE_NEW_CASE,
    EXERCISE_REVENUE,
    EXERCISE_REWORD,
    UNDERSTOOD,
)

check = smoke.check
STATE = "bidirectional_state.json"
LABELS = {"alice": "Alice", "bruno": "Bruno", "chloe": "Chloé"}
COPIES = ("Les coûts variables suivent l'activité (matières, livraisons) ; les coûts fixes restent (loyers, équipes, "
          "machines).",
          "Si l'activité baisse de 10 % : 90 − 27 − 60 = 3. Les ventes ont perdu 10 %, le résultat 70 %.")


class Lesson:
    """Conversation Éducation d'une personne, comme le navigateur la tient."""

    def __init__(self, browser, name: str):
        self.browser, self.key, self.history = browser, f"conv-j3d3-{browser.label}-{name}", []

    def say(self, message: str, *, shown: bool = True) -> str:
        context = "\n".join(f"[{role}] {text}" for role, text in reversed(self.history))
        self.body = education.turn_body(message, context, self.key)
        self.data = education.send(self.browser, self.body)
        if shown and education.ack(self.browser, self.key, self.data)[0] != 200:
            raise RuntimeError("ACK Éducation refusé")
        self.history += [("USER", message), ("ASSISTANT", self.data["response"])]
        return self.data["response"]


def cutoff_of(engine):
    return smoke.scalar(engine, "SELECT clock_timestamp()")


def instructions(sessions, user_id: str) -> str:
    """Consignes d'accompagnement que le moteur produit pour cette demande."""
    return prepare_guidance(sessions, user_id=user_id, message=VELUNOR, backends=simulated_backends()).instructions


def new_events(engine, since) -> list:
    """Événements ouverts depuis `since`, avec leur évaluation éventuelle."""
    return rows(engine, """
        SELECT e.id::text, e.user_id, e.event_origin AS origin, e.status, e.user_work_snapshot AS work,
               e.stimulus_snapshot->>'visible_content' AS stimulus,
               (SELECT count(*) FROM observation_evaluation_runs r WHERE r.event_id = e.id) AS runs,
               (SELECT count(*) FROM observation_evaluation_runs r WHERE r.event_id = e.id
                AND r.execution_status = 'completed') AS completed
        FROM cognitive_events e WHERE e.started_at >= :t ORDER BY e.started_at""", t=since)


def supports_used(engine, observation_id) -> list:
    """Surfaces des aides que l'observation déclare avoir réellement servi."""
    return [r["surface"] for r in rows(engine, """
        SELECT DISTINCT coalesce(t.support_payload->>'surface', 'decryptage') AS surface
        FROM pedagogical_observations o JOIN observation_evaluation_runs r ON r.id = o.evaluation_run_id
        JOIN support_traces t ON t.cognitive_event_id = r.event_id
        WHERE o.id = CAST(:o AS uuid) AND strpos(o.residual_cognitive_work::text, t.id::text) > 0 ORDER BY 1""",
                                           o=observation_id)]


def join_chloe(engine, sessions) -> None:
    """Chloé : vraie invitation, puis les réponses d'Alice (J3-B) dans Décrypter."""
    since = cutoff_of(engine)
    invitation = seed.add_user("chloe")
    browser = Browser("chloe")
    smoke.activate(browser, invitation)
    smoke.resolve(browser)
    smoke.link_email(browser, invitation["email"])
    answer(browser, "conv-j3b-chloe", FIRST_QUESTION)
    for step in ("business", "moat", "chiffres", "valorisation", "risques"):
        answer(browser, "conv-j3b-chloe", ALICE[step])
    evaluate(sessions, since, SimulatedEvaluator())
    refresh(sessions, {"chloe": known_users(engine)["chloe"]})
    browser.request("POST", AUTH + "/logout", body={"generation_id": browser.generation_id})
    browser.close()


def ready(engine, sessions) -> bool:
    users = known_users(engine)
    if set(users) != {"alice", "bruno"} or not all(s.competencies for s in profiles(sessions, users).values()):
        print("base attendue : demo.sh up puis pedagogy, sans démonstration J3-D3 déjà jouée", file=sys.stderr)
        return False
    return True


def decrypt(browser, name: str) -> dict:
    """Même demande, mêmes données : seuls les identifiants de tour changent."""
    body = decrypter.request_body(f"conv-j3d3-{browser.label}-{name}", VELUNOR)
    data = decrypter.ask(browser, body)
    if smoke.ack(browser, body["conversation_key"], data)[0] != 200:
        raise RuntimeError("ACK Décrypter refusé")
    return data["payload"]


def shape(text: str) -> tuple:
    return decrypter.recalled(text), decrypter.explained(text)


def comparison(users, start, middle, end, plans, replies, cases) -> str:
    def cells(render, labels=("alice", "chloe")) -> str:
        return " | ".join(render(label, when) for label in labels for when in ("avant", "apres"))

    def state(label, when) -> str:
        found = stages({"avant": start, "milieu": middle, "apres": end}[when][label])
        return " ; ".join(f"{code} {STAGES[stage]}" for code, stage in found.items())

    lines = ["# Apprendre dans Éducation, en bénéficier dans Décrypter",
             "", "Données synthétiques ; générateur, classificateurs et évaluateur simulés.", "",
             f"Demande Décrypter identique avant et après : « {VELUNOR} »", "",
             "| | Alice avant | Alice après | Chloé avant | Chloé après |", "|---|---|---|---|---|",
             f"| Profil relu | {cells(state)} |",
             f"| Rappelé en une phrase | {cells(lambda k, w: ', '.join(shape(replies[w][k])[0]) or '—')} |",
             f"| Expliqué | {cells(lambda k, w: ', '.join(shape(replies[w][k])[1]) or '—')} |", "",
             "## Les sept cas", "", "| Cas | Personne | Message | Ce que le moteur a enregistré |", "|---|---|---|---|",
             *(f"| {name} | {LABELS[label]} | « {text} » | {result} |" for name, label, text, result in cases), "",
             "## Profils de tous, avant et après", ""]
    lines += [f"- {LABELS[label]} : {state(label, 'avant')} → {state(label, 'apres')}" for label in users]
    lines += ["", f"Alice après la seule reformulation (premier exercice) : {state('alice', 'milieu')}."]
    for label in ("alice", "chloe"):
        for when, title in (("avant", "avant"), ("apres", "après")):
            lines += ["", f"## {LABELS[label]}, {title}", "", "Consignes produites par le moteur :", "", "```text",
                      plans[when][label], "```", "", "Réponse affichée par Décrypter :", "",
                      *(f"> {line}".rstrip() for line in replies[when][label].splitlines())]
    return "\n".join([*lines, ""])


def main() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    if not ready(engine, sessions):
        return 3
    provider = SimulatedEvaluator()
    join_chloe(engine, sessions)
    users = known_users(engine)
    start = profiles(sessions, users)
    check("chloe_part_du_meme_profil_quAlice", stages(start["chloe"]) == stages(start["alice"])
          and "C6" not in stages(start["alice"]), **{k: stages(v) for k, v in start.items()})
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    browsers = {label: sign_in(label, invitations[label]["email"]) for label in users}
    since = cutoff_of(engine)
    pair = ("alice", "chloe")

    # 1. Avant : Décrypter ------------------------------------------------------------
    plans = {"avant": {k: instructions(sessions, users[k]) for k in pair}}
    payloads = {"avant": {k: decrypt(browsers[k], "avant") for k in users}}
    replies = {"avant": {k: p["analysis"] for k, p in payloads["avant"].items()}}
    check("avant_les_couts_sont_expliques_a_toutes_deux", plans["avant"]["alice"] == plans["avant"]["chloe"]
          and all(shape(replies["avant"][k]) == ([REVENUE], [COSTS]) for k in pair))

    # 2. Éducation bénéficie du profil commun ; lire une explication ne prouve rien ------
    lessons = {k: Lesson(browsers[k], "couts") for k in pair}
    explanations = {k: lesson.say(OPERATING) for k, lesson in lessons.items()}
    check("education_utilise_lacquis_de_decrypter", all(
        (education.recalled(t), education.explained(t)) == ([REVENUE], [COSTS]) for t in explanations.values()))
    for lesson in lessons.values():
        lesson.say(DEFINITION)
        lesson.say(UNDERSTOOD)
    evidence = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    check("aucune_preuve_sans_exercice", evaluated == 0 and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == evidence
          and not [e for e in new_events(engine, since) if e["origin"] == "education"], evaluations=evaluated)

    # 3. Deux exercices : Alice raisonne, Chloé recopie ------------------------------------
    posed = {k: lesson.say(EXERCISE_REWORD) for k, lesson in lessons.items()}
    check("exercice_affiche_sans_marqueur", all(t.endswith(simulators.TASKS[EXERCISE_REWORD]) and "ORYX_TASK" not in t
                                                for t in posed.values()))
    lessons["alice"].say(DEFINITION)      # demande une définition pendant l'exercice
    lessons["alice"].say(UNDERSTOOD)      # déclare avoir compris
    lessons["alice"].say(ALICE_REWORD)
    lessons["chloe"].say(COPIES[0])
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    middle = profiles(sessions, users)
    # Une reformulation ne couvre qu'une notion : le moteur ne la généralise pas à la compétence.
    check("reformulation_seule_sans_effet_sur_decrypter", evaluated == 2 and all(
        instructions(sessions, users[k]) == plans["avant"][k] for k in pair), **{k: stages(middle[k]) for k in pair})
    for lesson in lessons.values():
        lesson.say(EXERCISE_NEW_CASE)
    lessons["alice"].say(ALICE_CASE)
    lessons["chloe"].say(COPIES[1])
    check("exercices_clos", all(l.data["response"].endswith(simulators.NOTED) for l in lessons.values()))
    repeated = education.send(browsers["alice"], lessons["alice"].body)
    acked = education.ack(browsers["alice"], lessons["alice"].key, repeated)
    check("rejeu_du_tour_et_de_lack", repeated == {**lessons["alice"].data, "delivery_status": "delivered"}
          and acked[0] == 200)

    # 4. Bruno : aide de l'autre surface, erreur, affichage non confirmé ------------------------
    ventes = Lesson(browsers["bruno"], "ventes")
    ventes.say(EXERCISE_REVENUE)
    ventes.say(BRUNO_CASE)                # réutilise l'explication reçue dans Décrypter
    salle = Lesson(browsers["bruno"], "salle")
    salle.say(EXERCISE_NEW_CASE)
    salle.say(BRUNO_ERROR)
    foreign = education.ack(browsers["alice"], salle.key, salle.data)
    check("livraison_dautrui_refusee", foreign[0] == 404, statut=foreign[0])

    # 5. Le vrai worker, puis l'orchestrateur J3-B --------------------------------------------------
    evaluated = evaluate(sessions, since, provider)
    outcomes = refresh(sessions, users)
    end = profiles(sessions, users)
    events = new_events(engine, since)
    learned = [e for e in events if e["origin"] == "education"]
    check("un_evenement_education_par_exercice", len(learned) == 6 and evaluated == 4
          and all((e["status"], e["runs"], e["completed"]) == ("finalized", 1, 1) for e in learned), evaluations=evaluated)
    check("decrypter_personnalise_jamais_evalue", all(e["runs"] == 0 for e in events if e["origin"] == "decryptage"),
          evenements=len(events) - len(learned))
    fresh = {k: [o for o in observations_of(engine, users[k]) if o["event_id"] in {e["id"] for e in learned}] for k in users}
    by_text = {}
    for label, found in fresh.items():
        for o in found:
            wanted = {ref["contribution_id"] for ref in o["refs"]}
            for item in o["work"]:
                if item["contribution_id"] in wanted:
                    by_text[label, item["text"]] = o

    def seen(label, text) -> str:
        o = by_text.get((label, text))
        if o is None:
            return "aucune observation"
        kind = "contradictoire" if o["polarity"] == "contradictory" else f"stade local : {STAGES[o['local_stage']]}"
        origin = ", ".join({"decryptage": "Décrypter", "education": "Éducation"}[s] for s in supports_used(engine, o["id"]))
        return f"{o['competency_code']}, {kind}, {AIDS[o['support_level']]}" + (f" (reçue dans {origin})" if origin else "")

    cases = [(name, label, text, seen(label, text)) for name, label, text in (
        ("Demande une définition", "alice", DEFINITION), ("Dit « j'ai compris »", "alice", UNDERSTOOD),
        ("Recopie Oryx", "chloe", COPIES[0]), ("Recopie Oryx sur le cas nouveau", "chloe", COPIES[1]),
        ("Reformule avec ses mots", "alice", ALICE_REWORD),
        ("Applique à un cas nouveau", "alice", ALICE_CASE), ("Se trompe", "bruno", BRUNO_ERROR),
        ("Utilise une aide de l'autre surface", "bruno", BRUNO_CASE))]
    check("definition_et_jai_compris_sans_observation", ("alice", DEFINITION) not in by_text
          and ("alice", UNDERSTOOD) not in by_text)
    copies = [by_text["chloe", text] for text in COPIES]
    check("copie_sans_credit", all((o["support_level"], o["local_stage"], o["capabilities"]) == ("answer_given", "none", "")
                                   for o in copies))
    check("raisonnements_dalice_observes", all(by_text["alice", t]["polarity"] == "supportive"
                                               and by_text["alice", t]["competency_code"] == "C6"
                                               for t in (ALICE_REWORD, ALICE_CASE)),
          stades=[by_text["alice", t]["local_stage"] for t in (ALICE_REWORD, ALICE_CASE)])
    check("aide_de_decrypter_attribuee", supports_used(engine, by_text["bruno", BRUNO_CASE]["id"]) == ["decryptage"]
          and by_text["bruno", BRUNO_CASE]["support_level"] == "guided")
    check("erreur_contradictoire_sans_regression", by_text["bruno", BRUNO_ERROR]["polarity"] == "contradictory"
          and stages(end["bruno"])["C6"] == stages(start["bruno"])["C6"], stade=stages(end["bruno"])["C6"])
    check("alice_progresse_pas_chloe", stages(end["alice"]).get("C6") not in (None, "non_etabli")
          and stages(end["chloe"]).get("C6") in (None, "non_etabli")
          and all(stages(end[k])["C4"] == stages(start[k])["C4"] for k in pair),
          issues=outcomes, **{k: stages(v) for k, v in end.items()})

    # 6. Rejeu de l'évaluation -------------------------------------------------------------------------
    before, calls = dump(engine, EVIDENCE_TABLES + STATE_TABLES), provider.calls
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    check("aucun_double_credit", evaluated == 0 and provider.calls == calls
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before)

    # 7. Après reconnexion réelle : la même demande dans Décrypter -----------------------------------------
    for browser in browsers.values():
        browser.request("POST", AUTH + "/logout", body={"generation_id": browser.generation_id})
        browser.close()
    old, browsers = browsers, {label: sign_in(label, invitations[label]["email"]) for label in users}
    levels = {browser.request("GET", V2 + "/me")[1]["level"] for browser in browsers.values()}
    plans["apres"] = {k: instructions(sessions, users[k]) for k in pair}
    payloads["apres"] = {k: decrypt(browsers[k], "apres") for k in pair}
    replies["apres"] = {k: p["analysis"] for k, p in payloads["apres"].items()}
    check("alice_beneficie_de_son_apprentissage", shape(replies["apres"]["alice"]) == ([REVENUE, COSTS], []),
          rappele=shape(replies["apres"]["alice"])[0], explique=shape(replies["apres"]["alice"])[1])
    check("chloe_garde_la_meme_reponse", replies["apres"]["chloe"] == replies["avant"]["chloe"]
          and plans["apres"]["chloe"] == plans["avant"]["chloe"])
    check("consignes_dalice_differentes", plans["apres"]["alice"] != plans["avant"]["alice"])

    def common(payload) -> dict:
        figures = [line for line in payload["analysis"].splitlines() if line.startswith("Données fournies")]
        return {**{k: v for k, v in payload.items() if k != "analysis"}, "figures": figures}

    check("memes_donnees_et_preferences", levels == {"debutant"} and all(
        common(payloads["apres"][k]) == common(payloads["avant"][k]) for k in pair))

    # 8. Affichage non confirmé, puis réponse personnalisée : aucune preuve -----------------------------------
    before = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    perdue = Lesson(browsers["bruno"], "perdue")
    perdue.say(EXERCISE_NEW_CASE)
    perdue.say(DEFINITION, shown=False)   # l'interface n'a jamais confirmé cet indice
    perdue.say(BRUNO_UNCONFIRMED)
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    (excluded,) = [e for e in new_events(engine, since) if any(w["text"] == BRUNO_UNCONFIRMED for w in e["work"])]
    check("affichage_non_confirme_exclu", evaluated == 0 and (excluded["status"], excluded["runs"]) == ("finalized", 0)
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before)

    # 9. Rien d'interne ne sort ---------------------------------------------------------------------------------
    observed = [t for u in users.values() for o in observations_of(engine, u) for t in (o["id"], o["observation_text"])]
    internal = ["CONSIGNES", "ARTICULATION", "SUIVI DES EXERCICES", "ORYX_TASK", "Points à expliciter", "@r1", "C6_C",
                *observed]
    visible = [*(t for group in replies.values() for t in group.values()),
               *(t for l in (*lessons.values(), ventes, salle, perdue) for role, t in l.history if role == "ASSISTANT")]
    check("aucune_donnee_interne_affichee", not any(i in v for i in internal for v in visible))
    lines = [line for line in education.server_log().splitlines() if "education" in line or "J3-D3" in line]
    check("journal_sans_contenu_ni_utilisateur", lines and not any(
        i in line for line in lines for i in (*internal, *users.values(), ALICE_REWORD, ALICE_CASE, *COPIES)),
          lignes=len(lines))
    crossed = smoke.scalar(engine, """
        SELECT count(*) FROM support_traces t JOIN cognitive_events e ON e.id = t.cognitive_event_id
        JOIN assistant_deliveries d ON d.id::text = t.support_payload->>'assistant_turn_id' WHERE d.user_id <> e.user_id""")
    check("isolation_des_aides", crossed == 0)
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    document = comparison(users, start, middle, end, plans, replies, cases)
    report = json.dumps({"results": smoke.RESULTS}, ensure_ascii=False, indent=2)
    secrets = [s for b in (*browsers.values(), *old.values()) for s in b.secret_values()] \
        + [i["token"] for i in invitations.values()] + config.secret_strings(config.load_keys())
    if any(s in report + document for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "bidirectional_report.json", report)
    config.write_private(config.state_dir() / "bidirectional_comparison.md", document)
    for browser in browsers.values():
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


# --------------------------------------------------------------------------
# Étapes de l'opérateur pour demo.sh bidirectional-browser
# --------------------------------------------------------------------------

def prepare() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    if not ready(engine, sessions):
        return 3
    join_chloe(engine, sessions)
    config.write_private(config.state_dir() / STATE, json.dumps({"since": cutoff_of(engine).isoformat()}))
    engine.dispose()
    return 0


def evaluate_browser_turns() -> int:
    from datetime import datetime
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    since = datetime.fromisoformat(json.loads(config.read_private(config.state_dir() / STATE))["since"])
    users = known_users(engine)
    evaluated = evaluate(sessions, since, SimulatedEvaluator())
    refresh(sessions, users)
    print(json.dumps({"evenements_evalues": evaluated, "profils": {k: stages(v) for k, v in
                                                                    profiles(sessions, users).items()}}, ensure_ascii=False))
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit({(): main, ("prepare",): prepare, ("evaluate",): evaluate_browser_turns}[tuple(sys.argv[1:])]())
