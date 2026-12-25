"""Démonstration J3-C : consignes d'accompagnement issues des profils J3-B.

    python -m tests.demo_f2.guidance    # après demo.sh pedagogy (demo.sh guidance)

Relit, dans un nouveau processus, les états inférés par J3-B pour Alice et
Bruno, puis soumet la MÊME demande au véritable moteur d'adaptation
(core/pedagogical_guidance.py). Seuls doubles : les trois classificateurs IA
(guidance_classifiers.py). Aucune réponse n'est générée : la démonstration
s'arrête aux consignes prêtes pour le générateur.

Sorties (répertoire d'état) : guidance_report.json et guidance_comparison.md.
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import sys  # noqa: E402

import sqlalchemy as sa  # noqa: E402

from core.decryptage_engine import build_system_prompt, build_user_message  # noqa: E402
from core.pedagogical_guidance import FOCUS_NOT_RESOLVED, NEUTRAL_REASONS, prepare_guidance, with_guidance  # noqa: E402
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1  # noqa: E402
from tests.demo_f2 import config, smoke  # noqa: E402
from tests.demo_f2.guidance_classifiers import (  # noqa: E402
    HORIZON,
    SHOCK,
    SHOCK_RESERVED,
    THANKS,
    simulated_backends,
)
from tests.demo_f2.pedagogy import STAGES, dump, known_users, observations_of, profiles, session_factory  # noqa: E402
from tests.demo_f2.simulators import BY_SYMBOL  # noqa: E402

COMPANY = BY_SYMBOL["ORXA.PA"]
check = smoke.check


def base_prompt(level: str) -> str:
    """Prompt système réel de Décrypter (données financières synthétiques,
    règles de sécurité et niveau déclaré), sans aucune consigne J3-C."""
    return build_system_prompt({"name": COMPANY["name"], "ticker": COMPANY["symbol"], "currency": "EUR",
                                "price": COMPANY["price"]}, None, level)


def points(result, kind: str) -> list:
    """Libellés des périmètres d'un genre (relevant_safe_assumptions ou
    conceptual_bridges) dans le support prévu."""
    (segment,) = result.planned_support.segments
    if kind == "relevant_safe_assumptions":
        return [a.capability.label for a in segment.relevant_safe_assumptions]
    return [c.label for b in segment.conceptual_bridges for c in b.capabilities]


def comparison(results, snapshots) -> str:
    labels = {c["competency_code"]: c["label"] for c in load_taxonomy_v1()[0]["competencies"]}

    def cells(render) -> str:
        return " | ".join(render(label) for label in results)

    def acquired(label) -> str:
        return " ; ".join(f"{labels[c.competency_code]} : {STAGES[c.current_stage]}"
                          for c in snapshots[label].competencies)

    lines = ["# Même demande, deux accompagnements (données synthétiques, classificateurs simulés)", "",
             f"Demande : « {SHOCK} »", "", f"| | {cells(str.capitalize)} |", "|---|---|---|",
             f"| État inféré par J3-B | {cells(acquired)} |",
             f"| Point d'appui | {cells(lambda k: ', '.join(points(results[k], 'relevant_safe_assumptions')))} |",
             f"| À expliciter | {cells(lambda k: ', '.join(points(results[k], 'conceptual_bridges')))} |",
             f"| Posture | {cells(lambda k: results[k].planned_support.segments[0].posture)} |", "",
             "Support PRÉVU par les consignes : ce qu'une réponse fournirait réellement n'est pas mesuré ici.", ""]
    for label, result in results.items():
        lines += [f"## Consignes transmises pour {label.capitalize()}", "", "```text", result.instructions, "```", ""]
    return "\n".join(lines)


def main() -> int:
    engine = smoke.db_engine()
    users = known_users(engine)
    sessions = session_factory(engine)
    if set(users) != {"alice", "bruno"} or not all(s.competencies for s in profiles(sessions, users).values()):
        print("profils J3-B absents : lancer d'abord demo.sh pedagogy", file=sys.stderr)
        return 3
    with engine.connect() as conn:
        tables = conn.execute(sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars().all()
        levels = {label: conn.execute(sa.text("SELECT level FROM users WHERE id = :u"), {"u": user_id}).scalar()
                  for label, user_id in users.items()}
    before, snapshots = dump(engine, tables), profiles(sessions, users)
    backends = {label: simulated_backends() for label in users}

    def ask(message) -> dict:
        return {label: prepare_guidance(sessions, user_id=user_id, message=message, backends=backends[label])
                for label, user_id in users.items()}

    prompts = {label: base_prompt(level) for label, level in levels.items()}
    check("memes_preferences_et_contexte_financier", len(set(levels.values())) == 1
          and prompts["alice"] == prompts["bruno"] and COMPANY["name"] in prompts["alice"], niveaux=levels)

    # 1. Même demande, consignes différentes ------------------------------------
    results = ask(SHOCK)
    alice, bruno = results["alice"], results["bruno"]
    check("consignes_differentes", alice.personalized and bruno.personalized
          and alice.instructions != bruno.instructions)
    revenue, costs = "Moteur de revenus", "Structure de coûts & levier opérationnel"
    check("differences_conformes_aux_acquis",
          (points(alice, "relevant_safe_assumptions"), points(alice, "conceptual_bridges")) == ([revenue], [costs])
          and (points(bruno, "relevant_safe_assumptions"), points(bruno, "conceptual_bridges")) == ([costs], [revenue]))
    check("meme_posture_issue_de_la_demande", {r.planned_support.segments[0].posture for r in results.values()}
          == {"explain"})

    # 2. D'où vient la différence --------------------------------------------------
    a, b = backends["alice"], backends["bruno"]
    check("demande_classee_sans_la_personne", a.task.received == b.task.received
          and a.focus.received == b.focus.received)

    def without_stages(text) -> str:
        data = json.loads(text[text.rindex('\n{\n "segments"'):])
        for competency in data["catalogue"]["competencies"]:
            shown = {capability["capability_token"] for capability in competency["capabilities"]}
            for capability in competency["capabilities"]:
                capability.pop("safe_stages")
            # Acquis voisins : eux aussi un acquis validé, hors du sujet demandé et déjà utilisé sur un cas.
            for neighbour in competency.pop("acquired_neighbours", ()):
                assert competency["role"] == "target" and neighbour["capability_token"] not in shown
                assert neighbour["capability_token"].split("_")[0] == competency["competency_code"]
                assert "application" in neighbour["safe_stages"]
        return json.dumps(data)

    check("seuls_les_acquis_valides_different", a.support.received != b.support.received
          and [without_stages(t) for t in a.support.received] == [without_stages(t) for t in b.support.received])

    # 3. Demande prioritaire, personnalisation inutile -------------------------------
    reserved = ask(SHOCK_RESERVED)
    check("demande_explicite_prioritaire", all(
        r.planned_support.segments[0].posture == "guide" and "sans livrer la conclusion" in r.instructions
        for r in reserved.values()))
    unrelated = ask(HORIZON)
    check("aucune_personnalisation_hors_acquis", unrelated["alice"] == unrelated["bruno"]
          and not unrelated["alice"].personalized and unrelated["alice"].neutral_reason in NEUTRAL_REASONS
          and unrelated["alice"].neutral_reason != FOCUS_NOT_RESOLVED, motif=unrelated["alice"].neutral_reason)
    thanks = ask(THANKS)
    check("rien_a_ajouter_sans_tache", all(with_guidance(prompts[k], r) == prompts[k] for k, r in thanks.items()))

    # 4. Ce que reçoit le générateur ---------------------------------------------------
    final = {label: with_guidance(prompts[label], result) for label, result in results.items()}
    check("contexte_financier_et_securite_conserves", all(
        text.startswith(prompts[label]) and text.removeprefix(prompts[label]).strip() == results[label].instructions
        for label, text in final.items()) and SHOCK in build_user_message(SHOCK, ""))
    transmitted = [r.instructions for group in (results, reserved, unrelated) for r in group.values()] \
        + [t for group in backends.values() for one in (group.task, group.focus, group.support) for t in one.received]
    private = [*users.values(), *(f"{label}.demo@" for label in users),
               *(str(value) for s in snapshots.values() for c in s.competencies
                 for value in (c.active_inference_run_id, c.longitudinal_assessment_run_id, c.taxonomy_release_id)),
               *(text for u in users.values() for o in observations_of(engine, u)
                 for text in (o["id"], o["observation_text"], *(w["text"] for w in o["work"])))]
    check("donnees_minimales", not any(p in t for p in private for t in transmitted), valeurs_controlees=len(private))
    check("erreur_dalice_hors_sujet_non_transmise", "Cash-flow" not in alice.instructions
          and "Résultat comptable" not in alice.instructions)

    # 5. Aucun effet sur les preuves ni les états ----------------------------------------
    check("rejeu_identique", ask(SHOCK) == results)
    check("aucune_ecriture", dump(engine, tables) == before and profiles(sessions, users) == snapshots,
          tables=len(tables))
    check("aucune_connexion_externe", not any(network_guard.blocked().values()))

    document = comparison(results, snapshots)
    config.write_private(config.state_dir() / "guidance_report.json",
                         json.dumps({"results": smoke.RESULTS}, ensure_ascii=False, indent=2))
    config.write_private(config.state_dir() / "guidance_comparison.md", document)
    engine.dispose()
    print("\n" + document)
    failed = [r["check"] for r in smoke.RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(smoke.RESULTS), "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
