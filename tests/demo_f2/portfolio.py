"""Démonstration isolée F2 (J3-F) — Portefeuille et le profil commun.

    tests/demo_f2/demo.sh up && tests/demo_f2/demo.sh pedagogy
    tests/demo_f2/demo.sh portfolio

Par HTTPS, sur les profils réellement inférés en J3-B :
- cas A : trois personnes au MÊME portefeuille fictif demandent le même
  rapport ; les faits sont identiques, les explications suivent le profil ;
- cas B : Alice répond à la question posée après le rapport ; sa réponse passe
  par la capture, l'évaluation, l'inférence, puis change Coach, Éducation et
  Décrypter, sur des demandes identiques avant et après ;
- cas C : contre-épreuves (lecture seule, positions modifiées, copie, erreurs,
  aide d'une autre surface, répétition, isolation, rejeu, donnée manquante,
  affichage non confirmé).

Positions et thèses sont créées par les routes F2 ordinaires. Aucune observation,
aucun profil n'est inséré : seul l'opérateur exécute le vrai worker et le vrai
calcul des états. Cours, générateur, classificateurs et évaluateur sont SIMULÉS :
rien ici ne prouve la qualité d'un modèle réel.

Sorties (répertoire d'état) : portfolio_report.json, portfolio_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import uuid  # noqa: E402

from core.evaluation_input import build_evaluation_input  # noqa: E402
from tests.demo_f2 import config, decrypter, education, simulators, smoke  # noqa: E402
from tests.demo_f2.bidirectional import cutoff_of, join_chloe, new_events, ready, supports_used  # noqa: E402
from tests.demo_f2.client import AUTH, V2, new_operation_id  # noqa: E402
from tests.demo_f2.coach import LABELS, SURFACES, Talk, shape  # noqa: E402
from tests.demo_f2.decrypter import COSTS, REVENUE, sign_in  # noqa: E402
from tests.demo_f2.guidance_classifiers import COMMON_COACH, COMMON_DECRYPTER, COMMON_EDUCATION  # noqa: E402
from tests.demo_f2.pedagogy import (  # noqa: E402
    AIDS,
    EVIDENCE_TABLES,
    RELATION_TABLES,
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
    ALICE_LINKS,
    ALICE_SECTORS,
    BRUNO_LINKS,
    BRUNO_WEIGHT,
    CHLOE_FUND,
    CHLOE_REPORT_COPY,
    SimulatedEvaluator,
)
from tests.demo_f2.simulators import (  # noqa: E402
    COACH_POINTS,
    EDUCATION_POINTS,
    FUND,
    POINTS,
    PORTFOLIO_ASK_WEIGHT,
    PORTFOLIO_OPINION,
    PORTFOLIO_POINTS,
    PORTFOLIO_REPORT,
    PORTFOLIO_TASKS,
)

check = smoke.check
SURFACES = {**SURFACES, "portfolio": "Portefeuille"}
COMMON, SCENARIO = "Dépendances & hypothèses communes", "Interaction des thèses & stress test portefeuille"
GUIDANCE_LOG = re.compile(r"portfolio_f2 guidance status=(\S+) error=(\S+) classifier_calls=(\d+)")
READ_AT = re.compile(r"Relevé le [^(]+\(UTC\)")
# Mêmes lignes pour tous, choisies pour la démonstration : trois secteurs, un fonds
# qui recoupe deux lignes, une hypothèse commune que le rapport ne nomme pas.
HOLDINGS = (("ORXA.PA", "20"), ("VELU.PA", "30"), ("KAMB.AS", "8"), (FUND, "8"))
UNQUOTED = "SANS.PA"  # titre fictif inconnu du marché synthétique
THESES = {
    "ORXA.PA": "J'achète Orexia parce que les usines tournent et s'équipent. Si elles tournaient au ralenti, je n'aurais "
               "plus de raison de la garder.",
    "VELU.PA": "J'achète Velunor parce que ses clients industriels consomment beaucoup. Si les usines s'arrêtaient, "
               "je me serais trompé."}
STEPS = ("Elle vend à des usines.", "Changer de fournisseur leur coûte du temps.", "Les ventes montent chaque année.",
         "Le prix me paraît correct.")
DEMANDS = {"decryptage": (COMMON_DECRYPTER, POINTS), "education": (COMMON_EDUCATION, EDUCATION_POINTS),
           "coach": (COMMON_COACH, COACH_POINTS)}
LOST = "Orexia et Velunor tomberaient ensemble si les usines s'arrêtaient, et Kambrel tiendrait."


def write_theses(browser) -> None:
    """Deux thèses, par le parcours ordinaire de Décrypter : la dernière réponse de
    l'utilisateur est le texte enregistré."""
    for ticker, thesis in THESES.items():
        key = f"conv-j3f-{browser.label}-these-{ticker}"
        for text in (f"Je voudrais comprendre {ticker}.", *STEPS, thesis):
            status, data = smoke.turn(browser, key, ticker, text)
            if status != 200 or smoke.ack(browser, key, data)[0] != 200:
                raise RuntimeError(f"thèse non construite : {status}")
    listed = browser.request("GET", V2 + "/me/theses")[1]["theses"]
    read = [browser.request("GET", f"{V2}/me/theses/{t['thesis_id']}")[1] for t in sorted(listed, key=lambda t: int(t["thesis_id"]))]
    known = {t["ticker"]: t["thesis_text"] for t in read}  # la dernière enregistrée
    if any(known.get(ticker) != text for ticker, text in THESES.items()):
        raise RuntimeError("thèse enregistrée inattendue")


def change(browser, method: str, view: dict | None = None, **fields) -> dict:
    """Vraie mutation F2 d'une position ; vue renvoyée par le serveur."""
    extra = {"x-oryx-operation-id": new_operation_id()}
    path = V2 + "/me/portfolio"
    body = {"ticker": None, "quantity": None, "purchase_price": None, "target_percent": None, "envelope": None}
    if view is not None:
        extra["x-oryx-expected-revision"] = view["position_revision"]
        path += f"/{view['position_id']}"
        body = {k: view[k] for k in body}
    status, data = browser.request(method, path, body=None if method == "DELETE" else {**body, **fields}, extra=extra)
    if status not in (200, 201):
        raise RuntimeError(f"position : {method} refusé : {status}")
    return data.get("position")


def fill(browser) -> dict:
    return {ticker: change(browser, "POST", ticker=ticker, quantity=quantity) for ticker, quantity in HOLDINGS}


def facts_of(report: str) -> str:
    """Sections SITUATION et COMPOSITION, sans l'heure du relevé."""
    return READ_AT.sub("Relevé", report.partition("\n-----\nRÔLES")[0].partition(simulators.SIMULATED_PREFIX.strip())[0])


def demand(browser, surface: str, name: str) -> str:
    message = DEMANDS[surface][0]
    if surface != "decryptage":
        return Talk(browser, surface, f"j3f-{name}").say(message)
    body = decrypter.request_body(f"conv-j3f-{browser.label}-{name}", message)
    data = decrypter.ask(browser, body)
    if smoke.ack(browser, body["conversation_key"], data)[0] != 200:
        raise RuntimeError("ACK Décrypter refusé")
    return data["payload"]["analysis"]


def demands(browsers, name: str) -> dict:
    return {s: {k: demand(browsers[k], s, name) for k in ("alice", "chloe")} for s in DEMANDS}


def comparison(start, end, reports, replies, cases, talk) -> str:
    def state(snapshots, label) -> str:
        return " ; ".join(f"{code} {STAGES[stage]}" for code, stage in stages(snapshots[label]).items())

    def cell(points, text, index) -> str:
        return ", ".join(shape(points, text)[index]) or "—"

    people = ("alice", "chloe")
    lines = ["# Portefeuille et le profil commun (données synthétiques, fournisseurs et évaluateur simulés)", "",
             "## Cas A — même portefeuille, même demande, deux profils", "", "| | Alice | Bruno |", "|---|---|---|",
             f"| Profil relu | {state(start, 'alice')} | {state(start, 'bruno')} |",
             "| Faits financiers | identiques | identiques |",
             *(f"| {title} | " + " | ".join(cell(PORTFOLIO_POINTS, reports[k], i) for k in ("alice", "bruno")) + " |"
               for i, title in enumerate(("Rappelé en une phrase", "Expliqué"))), "",
             "## Cas B — avant et après le raisonnement construit dans Portefeuille", "",
             "| | Alice avant | Alice après | Chloé avant | Chloé après |", "|---|---|---|---|---|",
             "| Profil relu | " + " | ".join(state(s, k) for k in people for s in (start, end)) + " |"]
    for surface, (_, points) in DEMANDS.items():
        for i, title in enumerate(("rappelé", "expliqué")):
            lines.append(f"| {SURFACES[surface]}, {title} | " + " | ".join(
                cell(points, replies[when][surface][k], i) for k in people for when in ("avant", "apres")) + " |")
    lines += ["", *(f"- Demande {SURFACES[s]} : « {m} »" for s, (m, _) in DEMANDS.items()), "",
              "## Cas C — ce que le moteur a enregistré", "", "| Cas | Personne | Message | Résultat |", "|---|---|---|---|",
              *(f"| {n} | {LABELS[k]} | « {t} » | {r} |" for n, k, t, r in cases), "",
              "## Profils de tous, avant et après", "",
              *(f"- {LABELS[k]} : {state(start, k)} → {state(end, k)}" for k in start)]
    for label in ("alice", "bruno"):
        lines += ["", f"## Rapport reçu par {LABELS[label]}", "", *(f"> {x}".rstrip() for x in reports[label].splitlines())]
    lines += ["", "## Échange qui suit le rapport d'Alice", ""]
    lines += [f"> **{'Alice' if role == 'USER' else 'Oryx'}** : {' '.join(text.split())}" + "\n" for role, text in talk[2:]]
    return "\n".join([*lines, ""])


def main() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    if not ready(engine, sessions):
        return 3
    provider = SimulatedEvaluator()
    join_chloe(engine, sessions)
    users = known_users(engine)
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    browsers = {label: sign_in(label, invitations[label]["email"]) for label in users}
    alice, bruno, chloe = browsers["alice"], browsers["bruno"], browsers["chloe"]
    for browser in browsers.values():
        write_theses(browser)
    start = profiles(sessions, users)
    since = cutoff_of(engine)
    evidence = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    check("memes_theses_profils_differents", stages(start["alice"]) == stages(start["chloe"]) != stages(start["bruno"])
          and not any({"C3", "C12"} & set(stages(s)) for s in start.values()), **{k: stages(v) for k, v in start.items()})

    # Cas A. Portefeuille vide, puis même portefeuille ------------------------------------
    empty = Talk(alice, "portfolio", "vide").say(PORTFOLIO_REPORT)
    check("C_portefeuille_vide_dit_vide", empty.startswith("SITUATION\n\nAucune position enregistrée.")
          and PORTFOLIO_TASKS[PORTFOLIO_REPORT] not in empty and "0,00" not in empty)
    lines = {label: fill(browser) for label, browser in browsers.items()}
    talks, reports = {}, {}
    for label, browser in browsers.items():
        talks[label] = Talk(browser, "portfolio", "rapport")
        reports[label] = talks[label].say(PORTFOLIO_REPORT)
    check("A_memes_faits_pour_tous", len({facts_of(t) for t in reports.values()}) == 1
          and "Valeur totale : 3 141,30 €" in reports["alice"] and "53,6 % du total" in reports["alice"])
    check("A_donnees_synthetiques_annoncees", all(simulators.DemoMarket.label in t for t in reports.values()))
    check("A_explications_selon_le_profil", shape(PORTFOLIO_POINTS, reports["alice"]) == ([REVENUE], [COSTS, COMMON, SCENARIO])
          and shape(PORTFOLIO_POINTS, reports["bruno"]) == ([COSTS], [REVENUE, COMMON, SCENARIO]),
          alice=shape(PORTFOLIO_POINTS, reports["alice"]), bruno=shape(PORTFOLIO_POINTS, reports["bruno"]))
    check("A_meme_profil_meme_rapport", READ_AT.sub("", reports["chloe"]) == READ_AT.sub("", reports["alice"]))
    check("A_hypothese_commune_non_nommee", not re.search(r"usine|industri|% (max|seuil)|trop concentr|bien diversifi",
                                                         reports["alice"], re.I))
    logged = GUIDANCE_LOG.findall(education.server_log())
    check("A_moteur_commun_applique", logged == [("applied", "None", "3")] * 4, journal=logged)
    status, _ = alice.request("POST", f"{V2}/me/portfolio-analysis/turns", body={
        **education.turn_body(PORTFOLIO_REPORT, "", "conv-j3f-resume"), "portfolio_summary": "- ORXA.PA, 100% du total"})
    check("C_resume_du_navigateur_refuse", status == 400, status=status)

    # Lire, ajouter, modifier, supprimer : aucune preuve
    extra = change(chloe, "POST", ticker=FUND, quantity="1", envelope="PEA")
    change(chloe, "DELETE", extra)
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    opened = new_events(engine, since)  # la question posée attend, sans aucune production
    check("C_rapport_et_positions_sans_observation", evaluated == 0 and len(opened) == 3
          and not any(e["work"] or e["runs"] for e in opened)
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == evidence)

    # Cas B, avant : les demandes comparables dans les autres surfaces ---------------------
    replies = {"avant": demands(browsers, "avant")}
    check("B_avant_tout_est_explique", all(shape(DEMANDS[s][1], t) == ([], [COMMON, SCENARIO])
                                           for s, texts in replies["avant"].items() for t in texts.values()))

    # Réponses -------------------------------------------------------------------------------
    posed = PORTFOLIO_TASKS[PORTFOLIO_REPORT]
    check("question_affichee_sans_marqueur", reports["alice"].endswith(posed) and "ORYX_TASK" not in reports["alice"])
    talks["alice"].say(ALICE_LINKS)

    # Le portefeuille change APRÈS le rapport et AVANT la réponse : la preuve garde les faits lus.
    change(chloe, "PUT", lines["chloe"]["ORXA.PA"], quantity="1")
    talks["chloe"].say(CHLOE_FUND)
    copy = Talk(chloe, "portfolio", "copie")
    changed = copy.say(PORTFOLIO_REPORT)
    copy.say(CHLOE_REPORT_COPY)
    opinion = Talk(chloe, "portfolio", "avis")
    opinion.say(PORTFOLIO_REPORT)
    opinion.say(PORTFOLIO_OPINION)
    check("C_portefeuille_modifie_relu_au_rapport_suivant", "1 × 84,20 €" in changed and "1 × 84,20 €" not in reports["chloe"])

    demand(bruno, "coach", "aide")  # l'aide affichée par Coach servira dans Portefeuille
    helped = Talk(bruno, "portfolio", "aide")
    helped.say(PORTFOLIO_REPORT)
    helped.say(BRUNO_LINKS)
    weight = Talk(bruno, "portfolio", "poids")
    weight.say(PORTFOLIO_ASK_WEIGHT)
    weight.say(BRUNO_WEIGHT)

    # Isolation, rejeu
    mine = talks["alice"]
    foreign, crossed = Talk(bruno, "portfolio", "x"), Talk(alice, "coach", "x")
    for other in (foreign, crossed):
        other.key, other.data = mine.key, mine.data
    check("C_livraison_dautrui_ou_dune_autre_surface_refusee", (foreign.ack()[0], crossed.ack()[0]) == (404, 404))
    status, repeated = mine.post("turns", mine.body)
    check("C_rejeu_du_tour_et_de_lack", status == 200 and repeated == {**mine.data, "delivery_status": "delivered"}
          and mine.ack()[0] == 200)

    evaluated = evaluate(sessions, since, provider)
    outcomes = refresh(sessions, users)
    middle = profiles(sessions, users)
    events = new_events(engine, since)
    produced = [e for e in events if e["origin"] == "portfolio"]
    # Cinq réponses évaluées ; un rapport resté sans réponse et un avis demandé ne le sont pas.
    check("un_evenement_par_question", evaluated == 5 and sorted((e["status"], e["runs"], e["completed"]) for e in produced)
          == [("finalized", 1, 1)] * 5 + [("open", 0, 0)] * 2, evaluations=evaluated,
          etats=sorted((e["status"], e["runs"]) for e in produced))
    kept = next(e for e in produced if any(w["text"] == CHLOE_FUND for w in e["work"]))
    frozen = smoke.scalar(engine, "SELECT stimulus_snapshot->'portfolio_context' FROM cognitive_events WHERE id = :e", e=kept["id"])
    held = {p["ticker"]: p["quantity"] for p in frozen["positions"]}
    check("C_faits_figes_au_rapport", held == dict(HOLDINGS) and frozen["market"]["synthetic"] is True
          and frozen["history"] is None, quantites_de_la_preuve=held)
    contracts = {r["schema"] for r in rows(engine, """
        SELECT DISTINCT r.evaluation_schema_version AS schema FROM observation_evaluation_runs r
        JOIN cognitive_events e ON e.id = r.event_id WHERE e.started_at >= :t""", t=since)}
    check("portefeuille_a_son_contrat_devaluation", contracts == {"portfolio-evaluation-schema-v1"}, contrats=sorted(contracts))

    def seen() -> dict:
        found, ids = {}, {e["id"] for e in new_events(engine, since)}
        for label, user_id in users.items():
            for o in observations_of(engine, user_id):
                wanted = {ref["contribution_id"] for ref in o["refs"]}
                for item in o["work"]:
                    if o["event_id"] in ids and item["contribution_id"] in wanted:
                        found.setdefault((label, item["text"]), []).append(o)
        return found

    first = seen()
    check("une_seule_observation_par_raisonnement", all(len(o) == 1 for o in first.values()), total=len(first))

    def told(label, text) -> str:
        found = seen().get((label, text))
        if not found:
            return "aucune observation"
        o = found[0]
        kind = "contradictoire" if o["polarity"] == "contradictory" else f"stade local : {STAGES[o['local_stage']]}"
        origin = ", ".join(SURFACES[s] for s in supports_used(engine, o["id"]))
        times = f" ; {len(found)} observations" if len(found) > 1 else ""
        return f"{o['competency_code']}, {kind}, {AIDS[o['support_level']]}" + (f" (reçue dans {origin})" if origin else "") + times

    links, copied = first["alice", ALICE_LINKS][0], first["chloe", CHLOE_REPORT_COPY][0]
    aided, weighed, fund = first["bruno", BRUNO_LINKS][0], first["bruno", BRUNO_WEIGHT][0], first["chloe", CHLOE_FUND][0]
    check("B_raisonnement_sur_lensemble_reconnu", (links["competency_code"], links["polarity"], links["support_level"])
          == ("C12", "supportive", "none"), stade_local=links["local_stage"], capacites=links["capabilities"])
    check("C_avis_demande_sans_observation", ("chloe", PORTFOLIO_OPINION) not in first)
    check("C_copie_sans_credit", (copied["support_level"], copied["local_stage"], copied["capabilities"])
          == ("answer_given", "none", ""))
    check("C_aide_de_coach_attribuee", supports_used(engine, aided["id"]) == ["coach"] and aided["support_level"] == "guided")
    check("C_forte_concentration_jamais_une_contradiction", (weighed["competency_code"], weighed["polarity"])
          == ("C3", "supportive") and not [o for o in observations_of(engine, users["bruno"])
                                           if o["polarity"] == "contradictory" and o["competency_code"] in ("C3", "C12")])
    check("C_fonds_ou_nombre_de_secteurs_non_probants", (fund["competency_code"], fund["polarity"]) == ("C3", "contradictory")
          and stages(middle["chloe"]).get("C3") in (None, "non_etabli"))
    check("B_alice_acquiert_C12", stages(middle["alice"]).get("C12") not in (None, "non_etabli")
          and all(stages(middle["alice"])[c] == s for c, s in stages(start["alice"]).items()), issues=outcomes,
          **{k: stages(v) for k, v in middle.items()})

    before, calls = dump(engine, EVIDENCE_TABLES + STATE_TABLES), provider.calls
    change(alice, "DELETE", lines["alice"]["KAMB.AS"])
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    check("C_aucun_double_credit_ni_effet_dune_suppression", evaluated == 0 and provider.calls == calls
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before)

    # Cas B, après reconnexion réelle : les mêmes demandes ---------------------------------------------
    for browser in browsers.values():
        browser.request("POST", AUTH + "/logout", body={"generation_id": browser.generation_id})
        browser.close()
    old, browsers = browsers, {label: sign_in(label, invitations[label]["email"]) for label in users}
    alice, bruno = browsers["alice"], browsers["bruno"]
    replies["apres"] = demands(browsers, "apres")
    for surface, (_, points) in DEMANDS.items():
        check(f"B_{surface}_tient_compte_de_portefeuille", shape(points, replies["apres"][surface]["alice"])
              == ([COMMON, SCENARIO], []))
        check(f"B_{surface}_inchange_pour_chloe", shape(points, replies["apres"][surface]["chloe"])
              == ([], [COMMON, SCENARIO]))

    # Même raisonnement répété, dans Portefeuille puis en réponse à la même question : pas d'indépendance
    def snapshot() -> tuple:
        return (profiles(sessions, users), dump(engine, RELATION_TABLES))

    repeat = Talk(alice, "portfolio", "repete")
    repeat.say(PORTFOLIO_REPORT)
    repeat.say(ALICE_LINKS)
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    after, relations = snapshot()
    check("C_repetition_sans_independance", evaluated == 1 and len(seen()["alice", ALICE_LINKS]) == 2
          and stages(after["alice"]) == stages(middle["alice"]) and not any(relations.values()), stade=stages(after["alice"])["C12"])

    # Erreur réelle : contradiction conservée, aucun retrait automatique
    wrong = Talk(alice, "portfolio", "erreur")
    wrong.say(PORTFOLIO_REPORT)
    wrong.say(ALICE_SECTORS)
    evaluate(sessions, since, provider)
    refresh(sessions, users)
    end = profiles(sessions, users)
    check("C_erreur_contradictoire_sans_regression", seen()["alice", ALICE_SECTORS][0]["polarity"] == "contradictory"
          and stages(end["alice"])["C12"] == stages(middle["alice"])["C12"], stade=stages(end["alice"])["C12"],
          tension=next(c.tension_state for c in end["alice"].competencies if c.competency_code == "C12"))

    # Portefeuille modifié, puis NOUVELLE question dans la même conversation : elle montre ses propres faits
    later = Talk(alice, "portfolio", "suite")
    initial = later.say(PORTFOLIO_REPORT)
    later.say("J'y réfléchis.")
    change(alice, "PUT", lines["alice"]["ORXA.PA"], quantity="40")
    fresh = later.say(PORTFOLIO_ASK_WEIGHT)
    later.say("Je ne sais pas encore.")
    evaluate(sessions, since, provider)
    judged = []
    for event in [e for e in new_events(engine, since) if e["origin"] == "portfolio" and e["status"] == "finalized"][-2:]:
        with sessions() as db:
            stimulus = build_evaluation_input(db, event_id=uuid.UUID(event["id"])).evaluator_payload["stimulus"]
        judged.append({p["ticker"]: p["quantity"] for p in stimulus["portfolio_context"]["positions"]}["ORXA.PA"])
    check("C_nouvelle_question_affiche_les_faits_evalues", "20 × 84,20 €" in initial and "40 × 84,20 €" in fresh
          and "20 × 84,20 €" not in fresh and fresh.endswith(PORTFOLIO_TASKS[PORTFOLIO_ASK_WEIGHT]))
    check("C_chaque_question_evaluee_sur_ses_faits", judged == ["20", "40"], quantites_transmises=judged)

    # Donnée manquante, affichage non confirmé, message antérieur ----------------------------------------------
    change(bruno, "POST", ticker=UNQUOTED, quantity="5")
    missing = Talk(bruno, "portfolio", "manquante")
    unknown = missing.say(PORTFOLIO_REPORT)
    check("C_cours_absent_jamais_nul", f"Valeur totale et poids indisponibles : valeur inconnue pour {UNQUOTED}." in unknown
          and f"- {UNQUOTED} · secteur non fourni · 5 titres, valeur indisponible" in unknown
          and "% du total" not in unknown and not re.search(r"\b0,00", unknown))
    before = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    late = Talk(bruno, "portfolio", "tardif")
    late.say(PORTFOLIO_REPORT, shown=False)
    question = late.data
    late.say(LOST)  # répondu AVANT que la question soit confirmée affichée
    confirmed = late.ack(question)[0]
    evaluated = evaluate(sessions, since, provider)
    refresh(sessions, users)
    check("C_message_anterieur_a_laffichage_exclu", confirmed == 200 and evaluated == 0
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before)

    # Rien d'interne ne sort ---------------------------------------------------------------------------------------
    observed = [t for u in users.values() for o in observations_of(engine, u) for t in (o["id"], o["observation_text"])]
    internal = ["CONSIGNES", "ARTICULATION", "SUIVI DES", "ORYX_TASK", "Points à expliciter", "@r1", "C12_B", *observed]
    shown = [t for talk in (*talks.values(), copy, opinion, helped, weight, repeat, wrong, later, missing, late)
             for role, t in talk.history if role == "ASSISTANT"]
    shown += [t for w in replies.values() for s in w.values() for t in s.values()]
    check("aucune_donnee_interne_affichee", not any(i in v for i in internal for v in shown))
    log = [line for line in education.server_log().splitlines() if "portfolio" in line]
    check("journal_sans_contenu_ni_utilisateur", log and not any(
        i in line for line in log for i in (*internal, *users.values(), ALICE_LINKS, *THESES.values(), "84,20")), lignes=len(log))
    crossed = smoke.scalar(engine, """
        SELECT count(*) FROM support_traces t JOIN cognitive_events e ON e.id = t.cognitive_event_id
        JOIN assistant_deliveries d ON d.id::text = t.support_payload->>'assistant_turn_id' WHERE d.user_id <> e.user_id""")
    check("C_isolation_des_aides", crossed == 0)
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    cases = [(name, label, text, told(label, text)) for name, label, text in (
        ("Relie des lignes à une attente commune, suit un scénario", "alice", ALICE_LINKS),
        ("Se trompe : secteurs différents, donc aucun lien", "alice", ALICE_SECTORS),
        ("Avec une aide affichée dans Coach", "bruno", BRUNO_LINKS), ("Poids élevé, assumé et expliqué", "bruno", BRUNO_WEIGHT),
        ("« J'ai un fonds, donc je suis diversifiée »", "chloe", CHLOE_FUND), ("Recopie le rapport", "chloe", CHLOE_REPORT_COPY),
        ("Demande un avis", "chloe", PORTFOLIO_OPINION), ("Répond avant l'affichage confirmé", "bruno", LOST))]
    document = comparison(start, end, reports, replies, cases, talks["alice"].history)
    report = json.dumps({"results": smoke.RESULTS}, ensure_ascii=False, indent=2)
    secrets = [s for b in (*browsers.values(), *old.values()) for s in b.secret_values()] \
        + [i["token"] for i in invitations.values()] + config.secret_strings(config.load_keys())
    if any(s in report + document for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "portfolio_report.json", report)
    config.write_private(config.state_dir() / "portfolio_comparison.md", document)
    for browser in browsers.values():
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


def theses() -> int:
    """Étape de demo.sh portfolio-browser : thèses de tous, par Décrypter. Les
    positions, elles, sont saisies dans le navigateur."""
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    for label in ("alice", "bruno", "chloe"):
        browser = sign_in(label, invitations[label]["email"])
        write_theses(browser)
        browser.request("POST", AUTH + "/logout", body={"generation_id": browser.generation_id})
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit({(): main, ("theses",): theses}[tuple(sys.argv[1:])]())
