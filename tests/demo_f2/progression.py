"""Démonstration J3-G : chacun consulte sa progression réelle dans Profil.

    python -m tests.demo_f2.progression            # après demo.sh pedagogy, serveur démarré
    python -m tests.demo_f2.progression prepare    # utilisés par demo.sh progression-browser
    python -m tests.demo_f2.progression evaluate

Cas A. Alice et Bruno (J3-B) lisent chacun leurs douze compétences. Cas B. Alice
raisonne dans Coach ; la chaîne existante évalue puis infère ; son Profil change.
Chloé, partie du même profil, recopie Oryx. Cas C. Daphné vient d'arriver : rien
n'a été observé. Cas D. Rechargement, déconnexion, reconnexion. Cas E. Isolation,
session invalide ou révoquée, niveau déclaré, lectures répétées, profils périmé
et incohérent.

Tout passe par les VRAIES routes HTTP, la capture, le worker d'évaluation et
l'orchestrateur J3-B. Ce programme n'insère ni observation ni état. Pour les
SEULS deux derniers contrôles, il provoque une panne sur cette base jetable :
retrait d'une preuve par le service existant (profil périmé), puis altération
d'un stade enregistré (profil incohérent), remis en place aussitôt. Seuls
doubles : fournisseurs externes, générateur, classificateurs et évaluateur. Les
stades affichés sont ceux que le moteur déduit ; ils ne prouvent ni la qualité
d'un modèle, ni un apprentissage réel.

Sorties (répertoire d'état) : progression_report.json, progression_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import sys  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402

import sqlalchemy as sa  # noqa: E402

from core import observation_service  # noqa: E402
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1  # noqa: E402
from core.progress_projection import project_current_progress  # noqa: E402
from tests.demo_f2 import bidirectional, config, education, seed, smoke  # noqa: E402
from tests.demo_f2.bidirectional import cutoff_of, join_chloe, new_events, ready  # noqa: E402
from tests.demo_f2.client import AUTH, V2, Browser  # noqa: E402
from tests.demo_f2.coach import Talk, decrypt  # noqa: E402
from tests.demo_f2.decrypter import reopened, sign_in  # noqa: E402
from tests.demo_f2.pedagogy import (  # noqa: E402
    EVIDENCE_TABLES,
    STATE_TABLES,
    dump,
    evaluate,
    known_users,
    observations_of,
    profiles,
    refresh,
    session_factory,
)
from tests.demo_f2.pedagogy_evaluator import ALICE_KEEPS, CHLOE_COPY, SimulatedEvaluator  # noqa: E402
from tests.demo_f2.simulators import COACH_ASK  # noqa: E402

check = smoke.check
PATH = V2 + "/me/progression"
SPEC, _ = load_taxonomy_v1()
CODES = [c["competency_code"] for c in SPEC["competencies"]]
COMPETENCIES = [c["label"] for c in SPEC["competencies"]]
LABELS = {"alice": "Alice", "bruno": "Bruno", "chloe": "Chloé", "daphne": "Daphné"}
REFUSED = (503, {"error": "temporarily_unavailable"})
OPEN = (401, {"error": "session_invalid"})


def read(browser, **kwargs) -> tuple:
    return browser.request("GET", PATH, **kwargs)


def cards(browser) -> dict:
    """{code: carte}, dans l'ordre reçu."""
    status, data = read(browser)
    if status != 200 or [c["label"] for c in data["competencies"]] != COMPETENCIES:
        raise RuntimeError(f"progression refusée ou hors ordre : {status}")
    return dict(zip(CODES, data["competencies"]))


def held(found) -> dict:
    """Compétences dont quelque chose a été observé : ce que la carte affirme."""
    return {code: (card["stage_label"], card["capabilities"]) for code, card in found.items()
            if card["status"] != "not_observed"}


def projected(sessions, user_id) -> list:
    """Ce que dit 6.4A, lu directement : la page ne doit rien dire d'autre."""
    current = project_current_progress(state=profiles(sessions, {"x": user_id})["x"])
    return [(c.competency_label, c.stage_label, c.coverage_mode, [r.label for r in c.represented_capabilities])
            for c in current.competencies]


def told(found) -> list:
    return [(c["label"], c["stage_label"], c["coverage"], c["capabilities"]) for c in found.values()]


def join_daphne() -> None:
    """Daphné : vraie invitation, liaison réelle, et rien d'autre."""
    invitation = seed.add_user("daphne")
    browser = Browser("daphne")
    smoke.activate(browser, invitation)
    smoke.resolve(browser)
    smoke.link_email(browser, invitation["email"])
    browser.request("POST", AUTH + "/logout", body={"generation_id": browser.generation_id})
    browser.close()


def logout(browser) -> int:
    return browser.request("POST", AUTH + "/logout", body={"generation_id": browser.generation_id})[0]


def withdraw_evidence(sessions, engine, user_id, code) -> None:
    """Panne provoquée : preuve d'un acquis retirée, profil non recalculé."""
    found = next(o for o in observations_of(engine, user_id) if o["polarity"] == "supportive"
                 and o["competency_code"] == code)
    with sessions() as session:
        observation_service.invalidate_observation(session, observation_id=uuid.UUID(found["id"]),
                                                   reason="démonstration J3-G : preuve retirée")
        session.commit()


def set_stage(engine, user_id, code, stage) -> str:
    """Panne provoquée : stade enregistré altéré ; rend l'ancien."""
    with engine.begin() as conn:
        key = {"u": user_id, "c": code}
        old = conn.execute(sa.text("SELECT current_stage FROM user_competency_states "
                                   "WHERE user_id = :u AND competency_code = :c"), key).scalar_one()
        conn.execute(sa.text("UPDATE user_competency_states SET current_stage = :s "
                             "WHERE user_id = :u AND competency_code = :c"), {**key, "s": stage})
    return old


def comparison(start, end) -> str:
    def cell(card) -> str:
        return card["stage_label"] + (f" ({' ; '.join(card['capabilities'])})" if card["capabilities"] else "")

    people = ("alice", "bruno", "chloe", "daphne")
    lines = ["# Progression affichée dans Profil (données synthétiques, évaluateur simulé)", "",
             "Avant et après la réponse d'Alice et la recopie de Chloé dans Coach. « → » : ce qui a changé.", "",
             "| Compétence | " + " | ".join(LABELS[p] for p in people) + " |", "|---|" + "---|" * len(people)]
    for code, label in zip(CODES, COMPETENCIES):
        row = []
        for person in people:
            before, after = cell(start[person][code]), cell(end[person][code])
            row.append(before if before == after else f"{before} → **{after}**")
        lines.append(f"| {label} | " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def main() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    if not ready(engine, sessions):
        return 3
    provider = SimulatedEvaluator()
    join_chloe(engine, sessions)
    join_daphne()
    users = known_users(engine)
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    browsers = {label: sign_in(label, invitations[label]["email"]) for label in users}
    alice, bruno, chloe, daphne = (browsers[k] for k in LABELS)
    since = cutoff_of(engine)

    # Cas A. Profils distincts, exactement ceux du moteur ; cas C. utilisatrice nouvelle ----------------
    start = {label: cards(browser) for label, browser in browsers.items()}
    check("A_douze_competences_dans_lordre", all(list(found) == CODES for found in start.values()), nombre=len(CODES))
    check("A_exactement_le_moteur", all(told(start[k]) == projected(sessions, users[k]) for k in users))
    check("A_profils_distincts", held(start["alice"]) != held(start["bruno"]) and held(start["alice"])
          and held(start["bruno"]), alice=held(start["alice"]), bruno=held(start["bruno"]))
    check("A_evalue_sans_acquis_distinct_de_non_observe", (start["alice"]["C7"]["status"], start["bruno"]["C7"]["status"])
          == ("without_stage", "not_observed") and start["alice"]["C7"]["capabilities"] == [], carte=start["alice"]["C7"])
    check("A_meme_travail_meme_profil", start["chloe"] == start["alice"])
    check("C_nouvelle_utilisatrice_douze_non_observees", held(start["daphne"]) == {} and {
        (c["status"], c["stage_label"], c["coverage"], tuple(c["capabilities"])) for c in start["daphne"].values()}
        == {("not_observed", "Pas encore observé par Oryx", "none", ())})

    # Cas B. Un raisonnement dans Coach, puis la chaîne existante ---------------------------------------
    shown = decrypt(chloe, "explication")  # Chloé lit d'abord l'explication qu'elle recopiera
    check("E_la_copie_est_un_extrait_affiche", CHLOE_COPY in shown)
    for browser, text in ((alice, ALICE_KEEPS), (chloe, CHLOE_COPY)):
        talk = Talk(browser, "coach", "progression")
        talk.say(COACH_ASK)
        talk.say(text)
    check("B_discuter_ne_change_rien", {k: cards(b) for k, b in browsers.items()} == start)
    evaluated = evaluate(sessions, since, provider)
    waiting = {k: cards(b) for k, b in browsers.items()}
    check("B_evaluer_ne_suffit_pas", evaluated == 2 and waiting == start, evaluations=evaluated)
    refresh(sessions, users)
    end = {k: cards(b) for k, b in browsers.items()}
    changes = {k: [c for c in CODES if start[k][c] != end[k][c]] for k in users}
    check("B_alice_progresse_sur_C11_seulement", changes["alice"] == ["C11"] and end["alice"]["C11"]["status"] == "stage"
          and start["alice"]["C11"]["status"] == "not_observed", carte=end["alice"]["C11"])
    check("B_exactement_le_moteur", all(told(end[k]) == projected(sessions, users[k]) for k in users))
    copies = [o for o in observations_of(engine, users["chloe"]) if o["competency_code"] == "C11"]
    check("E_recopier_nest_pas_progresser", [o["support_level"] for o in copies] == ["answer_given"]
          and end["chloe"]["C11"]["status"] != "stage" and end["chloe"]["C11"]["capabilities"] == []
          and set(changes["chloe"]) <= {"C11"}, carte=end["chloe"]["C11"])
    check("B_les_autres_inchanges", changes["bruno"] == changes["daphne"] == [])
    check("B_evenements_de_coach_seulement", {e["origin"] for e in new_events(engine, since) if e["runs"]} == {"coach"})

    # Cas D. Rechargement, déconnexion, reconnexion ------------------------------------------------------
    again = reopened(alice)
    check("D_rechargement", cards(again) == end["alice"])
    check("D_deconnexion", logout(alice) == 200 and read(alice) == OPEN and read(again) == OPEN)
    back = sign_in("alice", invitations["alice"]["email"])
    check("D_reconnexion", cards(back) == end["alice"])

    # Cas E. Isolation, sessions, niveau déclaré, lectures répétées ---------------------------------------
    check("E_session_dautrui", read(bruno, extra={"x-oryx-generation-id": back.generation_id}) == OPEN)
    check("E_identite_client_refusee", bruno.request("GET", PATH + "?user_id=" + users["alice"])
          == (400, {"error": "invalid_request"})
          and read(bruno, extra={"x-oryx-user-id": users["alice"]})[1]["competencies"] == list(end["bruno"].values()))
    check("E_sans_cookie_ou_cookie_altere", read(back, cookies=False) == OPEN and read(back, cookies=False, extra={
        "cookie": f"__Host-oryx-active-{back.generation_id}=" + "A" * 43}) == OPEN)
    check("E_lecture_seule", {back.request(m, PATH, body={})[0] for m in ("POST", "PUT", "DELETE")} == {405})

    before = education.everything(engine)
    calls = provider.calls
    same = all(cards(back) == end["alice"] and cards(daphne) == end["daphne"] for _ in range(10))
    written = education.changed(before, education.everything(engine))
    check("E_lectures_repetees_sans_effet", same and written <= {"oryx_sessions"} and provider.calls == calls
          and evaluate(sessions, since, provider) == 0, tables_modifiees=sorted(written))

    pedagogical = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    revision = bruno.request("GET", V2 + "/me")[1]["level_revision"]
    status, _ = bruno.request("PUT", V2 + "/me/level", body={"level": "avance", "expected_revision": revision})
    refresh(sessions, users)
    check("E_niveau_declare_sans_effet", status == 200 and bruno.request("GET", V2 + "/me")[1]["level"] == "avance"
          and cards(bruno) == end["bruno"] and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == pedagogical)

    # Rien d'interne ne sort --------------------------------------------------------------------------------
    observed = [t for u in users.values() for o in observations_of(engine, u) for t in (o["id"], o["observation_text"])]
    public = json.dumps([list(f.values()) for f in end.values()], ensure_ascii=False)
    check("aucune_donnee_interne_affichee", not any(i in public for i in (
        *observed, *users.values(), ALICE_KEEPS, CHLOE_COPY, *(f'"{c}"' for c in CODES), "C11_", "@r1", "tension",
        "confiden", "%")))
    lines = [line for line in education.server_log().splitlines() if "http progression" in line]
    check("journal_sans_contenu_ni_utilisateur", lines and not any(
        i in line for line in lines for i in (*users.values(), *COMPETENCIES, *observed)), lignes=len(lines))

    # Pannes provoquées, en dernier : un refus, jamais un profil vide -------------------------------------------
    withdraw_evidence(sessions, engine, users["alice"], "C11")
    stale = read(back)
    others = cards(bruno) == end["bruno"]
    refresh(sessions, users)
    recomputed = cards(back)
    check("E_profil_perime_refuse_puis_recalcule", stale == REFUSED and others
          and told(recomputed) == projected(sessions, users["alice"])
          and recomputed["C11"]["status"] != "stage" and {**recomputed, "C11": None} == {**end["alice"], "C11": None},
          carte=recomputed["C11"])
    code = next(iter(held(end["bruno"])))
    old = set_stage(engine, users["bruno"], code, "mastery")
    incoherent = read(bruno)
    set_stage(engine, users["bruno"], code, old)
    check("E_profil_incoherent_refuse", old != "mastery" and incoherent == REFUSED and cards(bruno) == end["bruno"])
    reasons = [line.rsplit("reason=", 1)[1] for line in education.server_log().splitlines()
               if "http progression refused reason=" in line]
    check("E_motif_journalise_seulement", len(reasons) == 2 and all(r.isidentifier() for r in reasons), motifs=reasons)
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    document = comparison(start, end)
    report = json.dumps({"results": smoke.RESULTS}, ensure_ascii=False, indent=2)
    secrets = [s for b in (*browsers.values(), again, back) for s in b.secret_values()] \
        + [i["token"] for i in invitations.values()] + config.secret_strings(config.load_keys())
    if any(s in report + document for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "progression_report.json", report)
    config.write_private(config.state_dir() / "progression_comparison.md", document)
    for browser in (*browsers.values(), again, back):
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


# --------------------------------------------------------------------------
# Étapes de l'opérateur pour demo.sh progression-browser
# --------------------------------------------------------------------------

def prepare() -> int:
    status = bidirectional.prepare()
    if status == 0:
        join_daphne()
    return status


def evaluate_browser_turns() -> int:
    """Chaîne existante, puis une preuve de Bruno retirée sans recalcul : son
    Profil est alors réellement périmé."""
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    since = datetime.fromisoformat(json.loads(config.read_private(config.state_dir() / bidirectional.STATE))["since"])
    users = known_users(engine)
    evaluated = evaluate(sessions, since, SimulatedEvaluator())
    refresh(sessions, users)
    withdraw_evidence(sessions, engine, users["bruno"], "C6")
    print(json.dumps({"evenements_evalues": evaluated, "profil_perime": "bruno"}, ensure_ascii=False))
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit({(): main, ("prepare",): prepare, ("evaluate",): evaluate_browser_turns}[tuple(sys.argv[1:])]())
