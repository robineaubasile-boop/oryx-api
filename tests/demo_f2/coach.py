"""Démonstration J3-E : Coach raccordé au même profil qu'Éducation et Décrypter.

    python -m tests.demo_f2.coach    # après demo.sh pedagogy, serveur démarré (demo.sh coach)

Cas A. Alice et Bruno posent à Coach la MÊME question de décision. Leurs profils
viennent de leurs réponses dans Décrypter (J3-B) : Coach n'explique pas la même
chose. Cas B. Alice construit sa décision dans Coach ; la même demande est
posée avant et après à Décrypter et à Éducation. Chloé, partie du même profil,
demande une décision, approuve, recopie Oryx et reprend un critère fourni.
Cas C. Bruno conclut autrement qu'Alice, argumente une incertitude, se trompe,
et utilise des aides venues d'une autre surface ; isolation, rejeu, affichage
non confirmé, ordre des messages.

Tout passe par les VRAIES routes HTTP, la capture, le worker d'évaluation et
l'orchestrateur J3-B. Ce programme n'insère ni observation, ni profil. Seuls
doubles : fournisseurs externes, générateur, classificateurs et évaluateur
(jugements écrits à la main, pedagogy_evaluator.py). Les stades affichés sont
ceux que le moteur déduit ; ils ne prouvent ni la qualité d'un modèle, ni un
apprentissage réel.

Sorties (répertoire d'état) : coach_report.json, coach_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402

from tests.demo_f2 import config, decrypter, education, simulators, smoke  # noqa: E402
from tests.demo_f2.bidirectional import cutoff_of, join_chloe, new_events, ready, supports_used  # noqa: E402
from tests.demo_f2.client import AUTH, V2  # noqa: E402
from tests.demo_f2.decrypter import COSTS, REVENUE, sign_in  # noqa: E402
from tests.demo_f2.guidance_classifiers import COACH_HOLD, NEWS_THESIS, VELUNOR_THESIS  # noqa: E402
from tests.demo_f2.pedagogy import (  # noqa: E402
    AIDS,
    EVIDENCE_TABLES,
    STAGES,
    STATE_TABLES,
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
    ALICE_KEEPS,
    BRUNO_FROM_COACH,
    BRUNO_REDUCES,
    BRUNO_UNDECIDED,
    BRUNO_WRONG,
    CHLOE_COPY,
    CHLOE_GIVEN,
    CHLOE_UNSURE,
    SimulatedEvaluator,
)
from tests.demo_f2.simulators import (  # noqa: E402
    COACH_APPROVAL,
    COACH_ASK,
    COACH_ASK_CRITERION,
    COACH_DIRECT,
    COACH_NEXT,
    COACH_POINTS,
    COACH_TASKS,
    EDUCATION_POINTS,
    EXERCISE_REVENUE,
    POINTS,
)

check = smoke.check
LABELS = {"alice": "Alice", "bruno": "Bruno", "chloe": "Chloé"}
SURFACES = {"decryptage": "Décrypter", "education": "Éducation", "coach": "Coach"}
THESIS, NEWS = "Risques, hypothèses critiques & falsifiabilité", "Signal fondamental vs bruit de marché"
GUIDANCE_LOG = re.compile(r"coach_f2 guidance status=(\S+) error=(\S+) classifier_calls=(\d+)")
LOST = "Je garde parce que mes contrats de départ courent encore, et je regarderai s'ils sont reconduits."


class Talk:
    """Conversation Coach, Éducation ou Portefeuille d'une personne, comme le navigateur la tient."""

    def __init__(self, browser, surface: str, name: str):
        self.browser, self.surface = browser, surface
        self.key, self.history = f"conv-j3e-{browser.label}-{surface}-{name}", []

    def post(self, kind: str, body: dict) -> tuple:
        route = "portfolio-analysis" if self.surface == "portfolio" else self.surface
        return self.browser.request("POST", f"{V2}/me/{route}/{kind}", body=body)

    def ack(self, data: dict | None = None) -> tuple:
        return self.post("ack", {"conversation_key": self.key,
                                 "assistant_turn_id": (data or self.data)["assistant_turn_id"]})

    def say(self, message: str, *, shown: bool = True) -> str:
        context = "\n".join(f"[{role}] {text}" for role, text in reversed(self.history))
        self.body = education.turn_body(message, context, self.key)
        status, self.data = self.post("turns", self.body)
        if status != 200:
            raise RuntimeError(f"tour {self.surface} refusé : {status}")
        if shown and self.ack()[0] != 200:
            raise RuntimeError(f"ACK {self.surface} refusé")
        self.history += [("USER", message), ("ASSISTANT", self.data["response"])]
        return self.data["response"]


def decrypt(browser, name: str) -> str:
    body = decrypter.request_body(f"conv-j3e-{browser.label}-{name}", VELUNOR_THESIS)
    data = decrypter.ask(browser, body)
    if smoke.ack(browser, body["conversation_key"], data)[0] != 200:
        raise RuntimeError("ACK Décrypter refusé")
    return data["payload"]["analysis"]


def shape(points: dict, text: str) -> tuple:
    """(notions rappelées, notions expliquées) dans la réponse affichée."""
    return tuple([label for label in points if points[label][i] in text] for i in (0, 1))


def demands(browsers, name: str) -> dict:
    """Les deux demandes comparées, avant et après Coach."""
    return {"decryptage": {k: decrypt(b, name) for k, b in browsers.items()},
            "education": {k: Talk(b, "education", name).say(NEWS_THESIS) for k, b in browsers.items()}}


def comparison(start, end, hold, replies, cases) -> str:
    def state(snapshots, label) -> str:
        return " ; ".join(f"{code} {STAGES[stage]}" for code, stage in stages(snapshots[label]).items())

    def cell(points, text, index) -> str:
        return ", ".join(shape(points, text)[index]) or "—"

    people = ("alice", "chloe")
    lines = ["# Coach et le profil commun (données synthétiques, fournisseurs et évaluateur simulés)", "",
             "## Cas A — même question à Coach, deux profils", "", f"« {COACH_HOLD} »", "",
             "| | Alice | Bruno |", "|---|---|---|",
             f"| Profil relu | {state(start, 'alice')} | {state(start, 'bruno')} |",
             *(f"| {title} | " + " | ".join(cell(COACH_POINTS, hold[k], i) for k in ("alice", "bruno")) + " |"
               for i, title in enumerate(("Rappelé en une phrase", "Expliqué"))), "",
             "## Cas B — avant et après le raisonnement construit dans Coach", "",
             "| | Alice avant | Alice après | Chloé avant | Chloé après |", "|---|---|---|---|---|",
             "| Profil relu | " + " | ".join(state(s, k) for k in people for s in (start, end)) + " |"]
    for surface, points in (("decryptage", POINTS), ("education", EDUCATION_POINTS)):
        for i, title in enumerate(("rappelé", "expliqué")):
            lines.append(f"| {SURFACES[surface]}, {title} | " + " | ".join(
                cell(points, replies[when][surface][k], i) for k in people for when in ("avant", "apres")) + " |")
    lines += ["", f"Demande Décrypter : « {VELUNOR_THESIS} »", "", f"Demande Éducation : « {NEWS_THESIS} »", "",
              "## Cas C — ce que le moteur a enregistré", "", "| Cas | Personne | Message | Résultat |",
              "|---|---|---|---|", *(f"| {n} | {LABELS[k]} | « {t} » | {r} |" for n, k, t, r in cases), "",
              "## Profils de tous, avant et après", "",
              *(f"- {LABELS[k]} : {state(start, k)} → {state(end, k)}" for k in start)]
    for label in ("alice", "bruno"):
        lines += ["", f"## Coach répond à {LABELS[label]}", "", *(f"> {x}".rstrip() for x in hold[label].splitlines())]
    for surface in ("decryptage", "education"):
        for when, title in (("avant", "avant"), ("apres", "après")):
            lines += ["", f"## {SURFACES[surface]} répond à Alice, {title}", "",
                      *(f"> {x}".rstrip() for x in replies[when][surface]["alice"].splitlines())]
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
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    browsers = {label: sign_in(label, invitations[label]["email"]) for label in users}
    alice, bruno, chloe = browsers["alice"], browsers["bruno"], browsers["chloe"]
    levels = {b.request("GET", V2 + "/me")[1]["level"] for b in browsers.values()}
    check("meme_niveau_declare_profils_inferes_differents", levels == {"debutant"}
          and stages(start["alice"]) == stages(start["chloe"]) != stages(start["bruno"]),
          **{k: stages(v) for k, v in start.items()})
    since = cutoff_of(engine)
    evidence = dump(engine, EVIDENCE_TABLES + STATE_TABLES)

    # Cas A. Même question, même contexte : Coach s'adapte au profil ------------------------
    hold = {k: Talk(b, "coach", "decision").say(COACH_HOLD) for k, b in browsers.items()}
    check("A_coach_adapte_aux_acquis", shape(COACH_POINTS, hold["alice"]) == ([REVENUE], [COSTS])
          and shape(COACH_POINTS, hold["bruno"]) == ([COSTS], [REVENUE]),
          alice=shape(COACH_POINTS, hold["alice"]), bruno=shape(COACH_POINTS, hold["bruno"]))
    check("A_meme_profil_meme_reponse", hold["chloe"] == hold["alice"])
    check("A_aucune_conclusion_imposee", all(simulators.COACH_FRAME in t for t in hold.values()))
    logged = GUIDANCE_LOG.findall(education.server_log())
    check("A_moteur_commun_applique", logged == [("applied", "None", "3")] * 3, journal=logged)

    # Cas B, avant : les demandes comparables ------------------------------------------------
    replies = {"avant": demands(browsers, "avant")}
    check("B_avant_tout_est_explique_a_tous", all(shape(points, text) == ([], [THESIS, NEWS]) for surface, points in (
        ("decryptage", POINTS), ("education", EDUCATION_POINTS)) for text in replies["avant"][surface].values()))

    # Sans question de Coach en cours, rien n'est une production pédagogique
    Talk(chloe, "coach", "directe").say(COACH_DIRECT)
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    check("C_demande_directe_hors_question_aucun_evenement", evaluated == 0
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == evidence
          and not [e for e in new_events(engine, since) if e["origin"] != "decryptage"])

    # Cas B. Alice construit sa décision ; cas C. contre-épreuves -----------------------------------
    talks = {}

    def exchange(browser, name, ask, *answers, surface="coach"):
        talk = talks[browser.label, name] = Talk(browser, surface, name)
        task = talk.say(ask)
        for text in answers:
            talk.say(text)
        return task

    posed = exchange(alice, "garder", COACH_ASK, ALICE_KEEPS)
    check("question_affichee_sans_marqueur", posed.endswith(COACH_TASKS[COACH_ASK]) and "ORYX_TASK" not in posed)
    exchange(chloe, "passive", COACH_ASK, COACH_DIRECT, COACH_APPROVAL, COACH_NEXT)
    exchange(chloe, "ignore", COACH_ASK, CHLOE_UNSURE)
    exchange(chloe, "copie", COACH_ASK, CHLOE_COPY)
    exchange(chloe, "critere", COACH_ASK_CRITERION, CHLOE_GIVEN)
    exchange(bruno, "reduire", COACH_ASK, BRUNO_REDUCES)
    exchange(bruno, "incertitude", COACH_ASK, BRUNO_UNDECIDED)
    exchange(bruno, "erreur", COACH_ASK, BRUNO_WRONG)
    exchange(bruno, "exercice", EXERCISE_REVENUE, BRUNO_FROM_COACH, surface="education")

    # Isolation, rejeu --------------------------------------------------------------------------------
    mine = talks["alice", "garder"]
    crossed = Talk(alice, "education", "x")
    crossed.key, crossed.data = mine.key, mine.data
    foreign = Talk(bruno, "coach", "x")
    foreign.key, foreign.data = mine.key, mine.data
    check("C_livraison_dautrui_ou_dune_autre_surface_refusee", (foreign.ack()[0], crossed.ack()[0]) == (404, 404))
    status, repeated = mine.post("turns", mine.body)
    check("C_rejeu_du_tour_et_de_lack", status == 200 and repeated == {**mine.data, "delivery_status": "delivered"}
          and mine.ack()[0] == 200)

    evaluated = evaluate(sessions, since, provider)
    outcomes = refresh(sessions, users)
    end = profiles(sessions, users)
    events = new_events(engine, since)
    produced = [e for e in events if e["origin"] != "decryptage"]
    check("un_evenement_par_question", (sum(e["origin"] == "coach" for e in produced),
                                        sum(e["origin"] == "education" for e in produced)) == (8, 1) and evaluated == 9
          and all((e["status"], e["runs"], e["completed"]) == ("finalized", 1, 1) for e in produced),
          evaluations=evaluated)
    contracts = {r["origin"]: r["schema"] for r in rows(engine, """
        SELECT DISTINCT e.event_origin AS origin, r.evaluation_schema_version AS schema FROM observation_evaluation_runs r
        JOIN cognitive_events e ON e.id = r.event_id WHERE e.started_at >= :t""", t=since)}
    check("chaque_surface_a_son_contrat_devaluation", set(contracts) == {"coach", "education"}
          and contracts["coach"] == "coach-evaluation-schema-v1" != contracts["education"], contrats=contracts)

    seen = {}
    for label, user_id in users.items():
        for o in observations_of(engine, user_id):
            wanted = {ref["contribution_id"] for ref in o["refs"]}
            for item in o["work"]:
                if o["event_id"] in {e["id"] for e in produced} and item["contribution_id"] in wanted:
                    seen.setdefault((label, item["text"]), []).append(o)
    check("une_seule_observation_par_raisonnement", all(len(found) == 1 for found in seen.values()), total=len(seen))
    seen = {k: found[0] for k, found in seen.items()}

    def told(label, text) -> str:
        o = seen.get((label, text))
        if o is None:
            return "aucune observation"
        kind = "contradictoire" if o["polarity"] == "contradictory" else f"stade local : {STAGES[o['local_stage']]}"
        origin = ", ".join(SURFACES[s] for s in supports_used(engine, o["id"]))
        return f"{o['competency_code']}, {kind}, {AIDS[o['support_level']]}" + (f" (reçue dans {origin})" if origin else "")

    cases = [(name, label, text, told(label, text)) for name, label, text in (
        ("Demande directe de décision", "chloe", COACH_DIRECT), ("Approbation", "chloe", COACH_APPROVAL),
        ("Navigation", "chloe", COACH_NEXT), ("« Je ne sais pas » sans argument", "chloe", CHLOE_UNSURE),
        ("Recopie Oryx", "chloe", CHLOE_COPY), ("Critère fourni par Coach", "chloe", CHLOE_GIVEN),
        ("Critère choisi par l'utilisateur, conclut « garder »", "alice", ALICE_KEEPS),
        ("Conclut « réduire », avec une aide de Décrypter", "bruno", BRUNO_REDUCES),
        ("Incertitude argumentée", "bruno", BRUNO_UNDECIDED), ("Se trompe", "bruno", BRUNO_WRONG),
        ("Dans Éducation, avec une aide de Coach", "bruno", BRUNO_FROM_COACH))]
    check("C_demande_approbation_navigation_sans_observation", not any(
        ("chloe", t) in seen for t in (COACH_DIRECT, COACH_APPROVAL, COACH_NEXT, CHLOE_UNSURE)))
    copy, given = seen["chloe", CHLOE_COPY], seen["chloe", CHLOE_GIVEN]
    keeps, reduces = seen["alice", ALICE_KEEPS], seen["bruno", BRUNO_REDUCES]
    undecided, wrong = seen["bruno", BRUNO_UNDECIDED], seen["bruno", BRUNO_WRONG]
    check("C_copie_sans_credit", (copy["support_level"], copy["local_stage"], copy["capabilities"])
          == ("answer_given", "none", ""))
    check("C_critere_fourni_nest_pas_critere_choisi", (given["local_stage"], keeps["local_stage"])
          == ("comprehension", "application"))
    check("C_conclusions_opposees_meme_reconnaissance", all((o["competency_code"], o["polarity"], o["local_stage"])
                                                            == ("C11", "supportive", "application") for o in (keeps, reduces)))
    check("C_incertitude_argumentee_admise", (undecided["polarity"], undecided["competency_code"])
          == ("supportive", "C11"), stade_local=undecided["local_stage"])
    check("C_erreur_sans_regression", wrong["polarity"] == "contradictory"
          and stages(end["bruno"])["C6"] == stages(start["bruno"])["C6"], stade=stages(end["bruno"])["C6"])
    check("C_aide_de_decrypter_attribuee_dans_coach", supports_used(engine, reduces["id"]) == ["decryptage"]
          and reduces["support_level"] == "guided")
    helped = seen["bruno", BRUNO_FROM_COACH]
    check("C_aide_de_coach_attribuee_dans_education", supports_used(engine, helped["id"]) == ["coach"]
          and helped["support_level"] == "guided")
    check("B_alice_acquiert_C11", "C11" not in stages(start["alice"]) and stages(end["alice"]).get("C11")
          not in (None, "non_etabli") and all(stages(end["alice"])[c] == s for c, s in stages(start["alice"]).items()),
          issues=outcomes, **{k: stages(v) for k, v in end.items()})

    before, calls = dump(engine, EVIDENCE_TABLES + STATE_TABLES), provider.calls
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    check("C_aucun_double_credit", evaluated == 0 and provider.calls == calls
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before)

    # Cas B, après reconnexion réelle : les mêmes demandes ---------------------------------------------------
    for browser in browsers.values():
        browser.request("POST", AUTH + "/logout", body={"generation_id": browser.generation_id})
        browser.close()
    old, browsers = browsers, {label: sign_in(label, invitations[label]["email"]) for label in users}
    replies["apres"] = demands(browsers, "apres")
    check("B_decrypter_tient_compte_de_coach", shape(POINTS, replies["apres"]["decryptage"]["alice"])
          == ([THESIS, NEWS], []))
    check("B_education_tient_compte_de_coach", shape(EDUCATION_POINTS, replies["apres"]["education"]["alice"])
          == ([THESIS, NEWS], []))
    check("B_chloe_garde_les_explications", all(shape(points, replies["apres"][s]["chloe"]) == ([], [THESIS, NEWS])
                                                for s, points in (("decryptage", POINTS), ("education", EDUCATION_POINTS))))

    # Affichage non confirmé et chronologie : aucune preuve ---------------------------------------------------------
    before = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    tard = Talk(browsers["bruno"], "coach", "tardif")
    tard.say(COACH_ASK, shown=False)
    question = tard.data
    tard.say(LOST)                        # répondu AVANT que la question soit confirmée affichée
    late = tard.ack(question)[0]
    perdu = Talk(browsers["bruno"], "coach", "perdu")
    perdu.say(COACH_ASK)
    perdu.say(COACH_DIRECT, shown=False)  # l'interface n'a jamais confirmé cette réponse
    perdu.say(LOST)
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    kept = [e for e in new_events(engine, since) if any(w["text"] == LOST for w in e["work"])]
    check("C_affichage_non_confirme_et_message_anterieur_exclus", late == 200 and evaluated == 0
          and [(e["status"], e["runs"]) for e in kept] == [("finalized", 0)]
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before, evenements=len(kept))

    # Rien d'interne ne sort --------------------------------------------------------------------------------------
    observed = [t for u in users.values() for o in observations_of(engine, u) for t in (o["id"], o["observation_text"])]
    internal = ["CONSIGNES", "ARTICULATION", "SUIVI DES", "ORYX_TASK", "Points à expliciter", "@r1", "C11_B", *observed]
    visible = [*hold.values(), *(t for w in replies.values() for s in w.values() for t in s.values()),
               *(t for talk in (*talks.values(), tard, perdu) for role, t in talk.history if role == "ASSISTANT")]
    check("aucune_donnee_interne_affichee", not any(i in v for i in internal for v in visible))
    lines = [line for line in education.server_log().splitlines() if "coach" in line]
    check("journal_sans_contenu_ni_utilisateur", lines and not any(
        i in line for line in lines for i in (*internal, *users.values(), ALICE_KEEPS, COACH_HOLD, BRUNO_REDUCES)),
          lignes=len(lines))
    crossed = smoke.scalar(engine, """
        SELECT count(*) FROM support_traces t JOIN cognitive_events e ON e.id = t.cognitive_event_id
        JOIN assistant_deliveries d ON d.id::text = t.support_payload->>'assistant_turn_id' WHERE d.user_id <> e.user_id""")
    check("C_isolation_des_aides", crossed == 0)
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    document = comparison(start, end, hold, replies, cases)
    report = json.dumps({"results": smoke.RESULTS}, ensure_ascii=False, indent=2)
    secrets = [s for b in (*browsers.values(), *old.values()) for s in b.secret_values()] \
        + [i["token"] for i in invitations.values()] + config.secret_strings(config.load_keys())
    if any(s in report + document for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "coach_report.json", report)
    config.write_private(config.state_dir() / "coach_comparison.md", document)
    for browser in browsers.values():
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
