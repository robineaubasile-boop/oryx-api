"""Démonstration J3-B : deux profils pédagogiques réellement inférés.

    python -m tests.demo_f2.pedagogy         # serveur démarré, base fraîche (demo.sh pedagogy)
    python -m tests.demo_f2.pedagogy read    # relit les profils dans un nouveau processus

Chaîne réelle, sur la base JETABLE vérifiée (seed.verify_destination) :

    routes HTTPS F2 Décrypter (tour + ACK) -> CognitiveEvent finalized
      -> core.evaluation_worker.run_once (fournisseur IA simulé, seul double)
      -> core.pedagogical_orchestrator.refresh_user_competencies (T5, T6)
      -> user_competency_states
      -> core.adaptation_state.load_adaptation_state

Aucune observation, aucun dossier ni aucun état n'est inséré ici : ce module
n'écrit en base que par les routes HTTP, le bootstrap / l'activation de la
taxonomie et les deux fonctions ci-dessus. Le worker n'est pas démarré : son
cycle run_once est appelé à la demande.

Sorties (répertoire d'état, sans secret) : pedagogy_report.json (contrôles)
et pedagogy_profiles.md (exemple lisible, construit depuis la base).
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from core import evaluation_worker as worker  # noqa: E402
from core import pedagogical_orchestrator as orchestrator  # noqa: E402
from core.adaptation_state import load_adaptation_state  # noqa: E402
from core.pedagogy.taxonomy_bootstrap import (  # noqa: E402
    activate_taxonomy_v1,
    bootstrap_taxonomy_v1,
    verify_taxonomy_v1,
)
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1  # noqa: E402
from tests.demo_f2 import config, smoke  # noqa: E402
from tests.demo_f2.client import V2, Browser  # noqa: E402
from tests.demo_f2.pedagogy_evaluator import ALICE, BRUNO, FIRST_QUESTION, MODEL_ID, SimulatedEvaluator  # noqa: E402
from tests.demo_f2.simulators import HELP_ON_MOAT, HELP_REQUEST  # noqa: E402

TICKER = "ORXA.PA"
EVIDENCE_TABLES = ("observation_evaluation_runs", "pedagogical_observations", "observation_capabilities")
STATE_TABLES = ("longitudinal_assessment_runs", "longitudinal_assessment_inputs", "competency_inference_runs",
                "competency_stage_claims", "competency_inference_tensions", "competency_inference_basis_refs",
                "user_competency_states")
RELATION_TABLES = ("observation_dependencies", "observation_transfers", "observation_revalidations")
STAGES = {"non_etabli": "non établi", "discovery": "découverte", "comprehension": "compréhension",
          "application": "application", "mastery": "maîtrise", "none": "aucun", None: "—"}
check = smoke.check


def session_factory(engine):
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)  # comme core.db.SessionLocal


def dump(engine, tables) -> dict:
    """Contenu complet des tables, pour prouver l'absence de toute écriture."""
    with engine.connect() as conn:
        return {t: sorted(conn.execute(sa.text(f"SELECT row_to_json(x)::text FROM {t} x")).scalars()) for t in tables}


def rows(engine, sql, **params) -> list:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(sql), params).mappings()]


def answer(browser, conversation, text):
    status, data = smoke.turn(browser, conversation, TICKER, text)
    if status != 200:
        raise RuntimeError(f"tour Décrypter refusé : {status}")
    status, _ = smoke.ack(browser, conversation, data)
    if status != 200:
        raise RuntimeError(f"ACK refusé : {status}")
    return data["payload"]["analysis"]


def evaluate(sessions, cutoff, provider) -> int:
    """Cycles du vrai worker jusqu'à épuisement ; nombre d'éléments traités."""
    settings = worker.WorkerConfig(cutoff=cutoff, poll_seconds=1, lease_seconds=600, llm_timeout_seconds=60,
                                   model_id=MODEL_ID)
    state, total = worker.WorkerState(excluded_events=set(), excluded_runs=set()), 0
    while processed := worker.run_once(sessions, settings, provider, state, threading.Event()):
        total += processed
    return total


def refresh(sessions, users) -> dict:
    return {label: {r.competency_code: r.outcome for r in orchestrator.refresh_user_competencies(
        sessions, user_id=user_id) if r.outcome != orchestrator.NO_EVIDENCE} for label, user_id in users.items()}


def profiles(sessions, users) -> dict:
    with sessions() as db:
        return {label: load_adaptation_state(db, user_id=user_id) for label, user_id in users.items()}


def stages(snapshot) -> dict:
    return {c.competency_code: c.current_stage for c in snapshot.competencies}


def observations_of(engine, user_id) -> list:
    return rows(engine, """
        SELECT o.id::text, e.id::text AS event_id, e.started_at, o.competency_code, o.polarity, o.local_stage,
               o.support_level, o.observation_text, o.source_contribution_refs AS refs, e.user_work_snapshot AS work,
               coalesce((SELECT string_agg(d.capability_code, ', ' ORDER BY d.capability_code)
                         FROM observation_capabilities oc
                         JOIN capability_taxonomy_memberships m ON m.id = oc.capability_membership_id
                         JOIN core_capability_definitions d ON d.id = m.capability_definition_id
                         WHERE oc.observation_id = o.id), '') AS capabilities
        FROM pedagogical_observations o JOIN observation_evaluation_runs r ON r.id = o.evaluation_run_id
        JOIN cognitive_events e ON e.id = r.event_id WHERE e.user_id = :u ORDER BY e.started_at, o.created_at""",
                u=user_id)


AIDS = {"none": "sans aide utilisée", "hinted": "indice d'Oryx utilisé", "guided": "explication d'Oryx utilisée",
        "answer_given": "réponse fournie par Oryx"}


def readable(engine, sessions, users) -> str:
    """Exemple lisible, construit UNIQUEMENT depuis la base et le lecteur validé."""
    labels = {c["competency_code"]: c["label"] for c in load_taxonomy_v1()[0]["competencies"]}
    lines = ["# Deux profils pédagogiques réellement inférés (données synthétiques)", ""]
    for label, snapshot in profiles(sessions, users).items():
        lines += [f"## {label.capitalize()}", "", "| Raisonnement produit | Observation obtenue |", "|---|---|"]
        for o in observations_of(engine, users[label]):
            wanted = {ref["contribution_id"] for ref in o["refs"]}
            text = " ".join(c["text"] for c in o["work"] if c["contribution_id"] in wanted)
            kind = "erreur observée" if o["polarity"] == "contradictory" else f"stade local : {STAGES[o['local_stage']]}"
            aid = AIDS[o["support_level"]]
            lines.append(f"| « {text} » | **{o['competency_code']} {labels[o['competency_code']]}** — "
                         f"{o['observation_text']} ({kind} ; {aid} ; capacités : {o['capabilities'] or 'aucune'}) |")
        lines += ["", "État inféré, relu par la lecture validée :", ""]
        for c in snapshot.competencies:
            tension = " ; tension ouverte" if c.tension_state == "open" else ""
            lines.append(f"- **{c.competency_code} {labels[c.competency_code]}** : {STAGES[c.current_stage]}{tension}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    if smoke.scalar(engine, "SELECT count(*) FROM users"):
        print("base déjà utilisée : relancer demo.sh down puis up", file=sys.stderr)
        return 3
    cutoff = smoke.scalar(engine, "SELECT clock_timestamp()")
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    browsers = {label: Browser(label) for label in ("alice", "bruno")}
    provider = SimulatedEvaluator()

    # 1. Conditions initiales comparables -------------------------------------
    users, levels = {}, {}
    for label, browser in browsers.items():
        smoke.activate(browser, invitations[label])
        smoke.resolve(browser)
        smoke.link_email(browser, invitations[label]["email"])
        _, me = browser.request("GET", V2 + "/me")
        users[label], levels[label] = me["user_id"], me["level"]
    check("conditions_initiales_comparables", users["alice"] != users["bruno"]
          and levels == {"alice": "debutant", "bruno": "debutant"}, levels=levels, entreprise=TICKER)

    # 2. Raisonnements produits dans Décrypter (premières étapes) --------------
    conversations = {label: f"conv-j3b-{label}" for label in users}
    opening = {label: answer(browsers[label], conversations[label], FIRST_QUESTION) for label in users}
    check("meme_question_de_depart", opening["alice"] == opening["bruno"])
    for step in ("business", "moat", "chiffres"):
        answer(browsers["alice"], conversations["alice"], ALICE[step])
    answer(browsers["bruno"], conversations["bruno"], BRUNO["business"])
    helped = answer(browsers["bruno"], conversations["bruno"], f"{HELP_REQUEST}, je ne vois pas ce qui la protège.")
    answer(browsers["bruno"], conversations["bruno"], HELP_ON_MOAT)  # recopie l'explication d'Oryx
    answer(browsers["bruno"], conversations["bruno"], BRUNO["chiffres"])
    check("aide_oryx_reellement_affichee", HELP_ON_MOAT in helped
          and smoke.scalar(engine, "SELECT count(*) FROM support_traces") == 1)

    # 3. Sans référentiel actif : aucun calcul ----------------------------------
    def refused() -> bool:
        evaluate(sessions, cutoff, provider)
        try:
            refresh(sessions, users)
        except orchestrator.ReferentialNotActive:
            return not any(any(t) for t in dump(engine, EVIDENCE_TABLES + STATE_TABLES).values())
        return False

    check("refus_sans_referentiel", refused() and provider.calls == 0)
    with sessions() as db:
        bootstrap_taxonomy_v1(db)
        db.commit()
    check("refus_referentiel_non_active", refused() and provider.calls == 0)
    with sessions() as db:
        activate_taxonomy_v1(db)
        db.commit()
    with sessions() as db:
        release = verify_taxonomy_v1(db)
    check("referentiel_actif", release.status == "active" and release.capability_count == 45,
          version=release.version_key, capacites=release.capability_count)

    # 4. Premier calcul ------------------------------------------------------------
    evaluated = evaluate(sessions, cutoff, provider)
    runs = rows(engine, "SELECT execution_status, model_id, count(*) AS n FROM observation_evaluation_runs GROUP BY 1, 2")
    check("observations_du_vrai_pipeline", evaluated == 6 and runs == [
        {"execution_status": "completed", "model_id": MODEL_ID, "n": 6}], evenements=evaluated,
        observations=smoke.scalar(engine, "SELECT count(*) FROM pedagogical_observations"), appels_simules=provider.calls)
    outcomes = refresh(sessions, users)
    first = profiles(sessions, users)
    check("etats_inferes", outcomes == {"alice": {"C4": "inferred", "C7": "inferred"},
                                        "bruno": {"C4": "inferred", "C6": "inferred"}}, issues=outcomes)
    check("profils_distincts", {k: stages(v) for k, v in first.items()} == {
        "alice": {"C4": "application", "C7": "non_etabli"}, "bruno": {"C4": "discovery", "C6": "application"}},
        **{k: stages(v) for k, v in first.items()})
    copied = [o for o in observations_of(engine, users["bruno"]) if o["support_level"] == "answer_given"]
    basis = rows(engine, "SELECT source_observation_id::text AS id FROM competency_inference_basis_refs "
                         "WHERE ref_role = 'positive_basis'")
    check("aide_oryx_non_attribuee", len(copied) == 1 and copied[0]["local_stage"] == "none"
          and copied[0]["id"] not in {b["id"] for b in basis})

    # 5. Rejeu : aucune écriture ------------------------------------------------------
    before = dump(engine, EVIDENCE_TABLES + STATE_TABLES)
    calls = provider.calls
    replayed = evaluate(sessions, cutoff, provider)
    outcomes = refresh(sessions, users)
    check("rejeu_sans_effet", replayed == 0 and provider.calls == calls
          and {o for per_user in outcomes.values() for o in per_user.values()} == {"up_to_date"}
          and dump(engine, EVIDENCE_TABLES + STATE_TABLES) == before, issues=outcomes)

    # 6. Suite du parcours : répétition, et complémentarité sans indépendance établie
    for label, answers in (("alice", ALICE), ("bruno", BRUNO)):
        for step in ("valorisation", "risques"):
            answer(browsers[label], conversations[label], answers[step])
    evaluate(sessions, cutoff, provider)
    outcomes = refresh(sessions, users)
    second = profiles(sessions, users)
    check("nouvelle_preuve_ne_touche_que_sa_competence", outcomes == {
        "alice": {"C4": "inferred", "C7": "up_to_date"}, "bruno": {"C4": "inferred", "C6": "up_to_date"}},
        issues=outcomes)
    check("repetition_sans_progression", stages(second["alice"]) == stages(first["alice"]))
    summary = smoke.scalar(engine, """
        SELECT c.basis_summary FROM competency_stage_claims c
        JOIN user_competency_states s ON s.active_inference_run_id = c.inference_run_id
        WHERE s.user_id = :u AND s.competency_code = 'C4' AND c.stage = 'comprehension'""", u=users["bruno"])
    check("absence_de_relation_jamais_independance", stages(second["bruno"])["C4"] == "discovery"
          and summary == "not_established:independence_not_established"
          and not any(dump(engine, RELATION_TABLES).values()), motif=summary)
    check("aucune_mastery", smoke.scalar(engine, "SELECT count(*) FROM competency_stage_claims WHERE stage = 'mastery' "
                                                 "AND positive_basis_status = 'established'") == 0)

    # 7. Niveau déclaré : sans effet ------------------------------------------------------
    before = dump(engine, STATE_TABLES)
    status, _ = browsers["bruno"].request("PUT", V2 + "/me/level", body={"level": "avance", "expected_revision": "0"})
    refresh(sessions, users)
    check("niveau_declare_sans_effet", status == 200 and dump(engine, STATE_TABLES) == before
          and smoke.scalar(engine, "SELECT level FROM users WHERE id = :u", u=users["bruno"]) == "avance")
    # Niveau initial rétabli : J3-C compare ensuite deux utilisateurs aux mêmes préférences.
    status, _ = browsers["bruno"].request("PUT", V2 + "/me/level", body={"level": "debutant", "expected_revision": "1"})
    if status != 200:
        raise RuntimeError(f"niveau initial non rétabli : {status}")

    # 8. Isolation, Analytics -----------------------------------------------------------------
    foreign = smoke.scalar(engine, """
        SELECT count(*) FROM longitudinal_assessment_inputs i
        JOIN longitudinal_assessment_runs l ON l.id = i.run_id
        JOIN pedagogical_observations o ON o.id = i.observation_id
        JOIN observation_evaluation_runs r ON r.id = o.evaluation_run_id
        JOIN cognitive_events e ON e.id = r.event_id
        WHERE e.user_id <> l.user_id OR o.competency_code <> l.competency_code""")
    check("isolation_des_dossiers", foreign == 0)
    analytics = [r["tablename"] for r in rows(engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                                              "AND (tablename LIKE 'product\\_%' OR tablename LIKE 'analytics\\_%')")]
    loaded = [m for m in sys.modules if m == "api" or m.startswith(("core.product_analytics", "core._activity"))]
    check("analytics_inactif", analytics and not any(dump(engine, analytics).values()) and not loaded,
          tables=len(analytics))

    # 9. Persistance après fermeture et réouverture de la connexion ------------------------------
    old_pid = smoke.scalar(engine, "SELECT pg_backend_pid()")
    engine.dispose()
    engine = smoke.db_engine()
    sessions = session_factory(engine)
    check("profils_relus_apres_reconnexion", profiles(sessions, users) == second
          and smoke.scalar(engine, "SELECT pg_backend_pid()") != old_pid)
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    document = readable(engine, sessions, users)
    report = json.dumps({"results": smoke.RESULTS}, ensure_ascii=False, indent=2)
    secrets = [s for b in browsers.values() for s in b.secret_values()] + [i["token"] for i in invitations.values()] \
        + config.secret_strings(config.load_keys())
    if any(s in report + document for s in secrets):
        raise RuntimeError("secret présent dans une sortie : rien n'est écrit")
    config.write_private(config.state_dir() / "pedagogy_report.json", report)
    config.write_private(config.state_dir() / "pedagogy_profiles.md", document)
    for browser in browsers.values():
        browser.close()
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


def known_users(engine) -> dict:
    """{prénom: user_id} des utilisateurs fictifs déjà liés."""
    return {r["email"].split(".")[0]: r["user_id"] for r in rows(
        engine, "SELECT user_id, verified_email_normalized AS email FROM auth_identities ORDER BY 2")}


def read() -> int:
    engine = smoke.db_engine()
    users = known_users(engine)
    print(readable(engine, session_factory(engine), users))
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(read() if sys.argv[1:] == ["read"] else main())
