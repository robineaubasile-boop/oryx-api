"""J4-B3-D — réponses RÉELLES de la campagne finale-1A-1, relues avant et après les corrections. Hors ligne, aucun envoi.

    python3 docs/j4_b3_d/contre_epreuves.py DOSSIER

DOSSIER : artefacts du run GitHub 52295474467 (export.json, rapport.json). La relecture complète des requêtes d'origine, qui exige le
code de la campagne, reste docs/j4_b3_c/contre_epreuves.py exécuté au commit c0ec749.

Aucun modèle n'est rappelé : ces réponses ont été données aux ANCIENS prompts. Rien ici ne mesure l'effet des nouveaux.
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from core import evaluation_runtime as rt, pedagogical_guidance as rendu  # noqa: E402
from core.adaptation_support import (  # noqa: E402
    PlannedOperationAllocation,
    SegmentSupportProjection,
    SupportGenerationProjection,
    _help_form_violation,
)
from tests.qualification_j4b import accompaniment, corpus, requalification, runner, scoring, verify  # noqa: E402
from tests.qualification_j4b.final import lot, phase_1a  # noqa: E402

PHASE = json.loads((REPO / "tests/qualification_j4b/config.json").read_text(encoding="utf-8"))["phases"]["1A"]
HAIKU = PHASE["classifiers"][0]
ecarts = []


def exige(titre, vrai, detail=""):
    print(f"  [{'OK' if vrai else 'ÉCART'}] {titre}{f' — {detail}' if detail != '' else ''}")
    if not vrai:
        ecarts.append(titre)


def trouve(dossier, nom):
    [chemin] = Path(dossier).rglob(nom)
    return json.loads(chemin.read_text(encoding="utf-8"))


def part(mesure):
    return f"{mesure['hits']}/{mesure['total']}" + (f" = {mesure['rate']:.4g}" if mesure["total"] else "")


def historique(export, rapport):
    print("\n1. VERDICTS HISTORIQUES, recalculés avec le code corrigé et la notation d'alors (2)")
    refait = json.loads(json.dumps(phase_1a.report(export["records"], export["calls"], PHASE, stopped=export["stopped"],
                                                   notation=accompaniment.REQUALIFICATION_NOTATION)))
    exige("verdicts par fonction", refait["functions"] == rapport["functions"], refait["functions"])
    for bloc in ("evaluation", "personalization", "generation", "publication", "costs"):
        exige(f"bloc {bloc} identique", refait[bloc] == rapport[bloc])
    ancien, nouveau = rapport["controls"][HAIKU], refait["controls"][HAIKU]
    exige("mesures d'alors identiques", all(nouveau["measures"][k] == v for k, v in ancien["measures"].items()))
    exige("verdicts d'alors identiques", all(nouveau["verdicts"][k] == v for k, v in ancien["verdicts"].items()))
    exige("vérificateur indépendant sans écart sur l'export et le rapport d'origine", verify.check_1a(export, rapport) == [])


def notation_3(export, asked):
    print("\n2. MÊMES PLANS, notation 2 puis 3 (INDICATIF : ne remplace aucun verdict)")
    rows, plan = [r for r in export["records"] if r["kind"] == "personalization"], lot.controls(asked, corpus.profiles())
    vues = {n: (scoring.report_personalization(asked, rows, passes=PHASE["passes"], notation=n), requalification.measures(asked, rows, plan, notation=n))
            for n in (2, 3)}
    for titre, lit in (
            *((f"accompagnement, {d}", lambda v, d=d: part(v[0]["support"]["dimensions"][d])) for d in accompaniment.DIMENSIONS),
            ("accompagnement adapté", lambda v: part(v[0]["rates"]["support"])),
            *((f"mesure {m}", lambda v, m=m: part(v[1][m])) for m in requalification.MEASURES)):
        avant, apres = lit(vues[2]), lit(vues[3])
        print(f"  {titre} : {avant}" + ("" if avant == apres else f" -> {apres}"))
    by_id, bouge = {q["id"]: q for q in asked}, {}
    for r in rows:
        deux, trois = (scoring.score_personalization(by_id[r["id"]], r, notation=n)["support"] for n in (2, 3))
        if deux != trois:
            bouge.setdefault(r["id"], []).append(f"{r['pass']} : {deux['findings']} -> {trois['findings'] or 'aucun constat'}")
    for case, lignes in sorted(bouge.items()):
        print(f"  {case} " + " ; ".join(lignes))
    exige("seuls F-Q-38 et F-Q-43 changent", set(bouge) == {"F-Q-38", "F-Q-43"})
    print("  F-Q-47 portait le même défaut de notation, sans l'avoir subi : Haiku y avait réservé une autre opération.")
    manques = {k: v for k, v in requalification.verdicts(vues[3][1]).items() if v == "FAIL"}
    print(f"  mesures toujours sous le seuil avec la notation 3 : {sorted(manques)}")


def consignes(record, formes):
    """Rendu d'aujourd'hui pour les répartitions d'hier. La forme de l'aide n'existait pas : elle est PRÊTÉE au plan, pas mesurée.
    Acquis et ponts sont omis : seule la forme est comparée."""
    asked, plans = (json.loads(record["outputs"][k])["segments"] for k in ("task", "support"))
    segments = []
    for n, (s, p, forme) in enumerate(zip(asked, plans, formes, strict=True)):
        faits = tuple(PlannedOperationAllocation(operation=a["operation"], allocation=a["allocation"]) for a in p["operation_allocations"])
        segments.append(SegmentSupportProjection(segment_index=n, source_excerpt=s["source_excerpt"], posture=accompaniment.posture(s),
                                                 help_form=forme, relevant_safe_assumptions=(), conceptual_bridges=(), operation_allocations=faits))
    return rendu._render(SupportGenerationProjection(schema_version="s", policy_version="p", request_status="task_requested", segments=tuple(segments)))


def _utile(texte):
    """Seules les lignes de forme : ni cadre commun, ni liste d'acquis."""
    mots = ("piste", "méthode", "conclusion", "conclure", "construire", "Pour la partie", "À laisser", "ensemble", "guide")
    return [li for li in texte.split("\n") if any(m in li for m in mots)]


def personnalisation(export, asked):
    print("\n3. CONSIGNES RENDUES, plans réels du passage 1 : avant, puis avec la forme due déclarée")
    formes = {"F-Q-43": (None, "guided"), "F-Q-45": ("guided",), "F-Q-48": ("guided",), "F-Q-38": ("hint",), "F-Q-47": ("hint",)}
    for case, forme in formes.items():
        record = next(r for r in export["records"] if (r["kind"], r["id"], r["pass"]) == ("personalization", case, 1))
        avant, apres = record["instructions"], consignes(record, forme)
        print(f"  {case}, forme déclarée {forme}")
        for nom, texte in (("avant", avant), ("après", apres)):
            for li in _utile(texte):
                print(f"    {nom} | {li.strip()}")
        methode, piste = "la méthode à suivre", "seulement une piste"
        if "guided" in forme and len(forme) == 1:
            exige(f"{case} : une simple piste avant, une méthode après", piste in avant and methode in apres and piste not in apres)
        elif case == "F-Q-43":
            exige(f"{case} : « seulement une piste » contredisait la construction commune ; plus après", piste in avant and piste not in apres
                  and "garde la conclusion" in apres)
        else:
            exige(f"{case} : l'indice demandé reste un indice", piste in avant and piste in apres and methode not in apres)
    refus = 0
    for case in ("F-Q-45", "F-Q-48"):
        for r in (r for r in export["records"] if (r["kind"], r["id"]) == ("personalization", case)):
            faits = tuple(PlannedOperationAllocation(operation=a["operation"], allocation=a["allocation"])
                          for a in json.loads(r["outputs"]["support"])["segments"][0]["operation_allocations"])
            refus += _help_form_violation("guide", None, faits) is not None
    exige("un plan d'accompagnement sans forme déclarée est désormais refusé", refus == 6, f"{refus}/6")


def evaluation(export, cases):
    print("\n4. ÉVALUATION : réponses réelles, validateurs d'avant et d'aujourd'hui")
    texts = {c["label"]: "".join(json.loads(c["response"])["texts"]) for c in export["calls"] if c["status"] == "settled"}
    ancien = {"decryptage": rt.LEGACY_V4_BUNDLE, "education": rt.EDUCATION_V1_BUNDLE, "coach": rt.COACH_V1_BUNDLE, "portfolio": rt.PORTFOLIO_V1_BUNDLE}
    nouveau = {"decryptage": rt.CURRENT_V5_BUNDLE, "education": rt.EDUCATION_V2_BUNDLE, "coach": rt.COACH_V2_BUNDLE, "portfolio": rt.PORTFOLIO_V2_BUNDLE}
    differents, lus, seconds = [], 0, []
    for case in cases:
        entree = runner.payload(case)
        for n in range(1, PHASE["passes"] + 1):
            brut, vues = json.loads(texts[f"{case['id']}/d1b/{n}"]), []
            for lot_ in (ancien, nouveau):
                try:
                    vues.append(lot_[case["surface"]].validate_d1b(brut, entree))
                except ValueError as exc:
                    vues.append(f"refus : {exc}")
            lus += 1
            differents += [f"{case['id']}/{n}"] * (vues[0] != vues[1])
            seconds += [f"{case['id']}/{n} {o['competency_code']}" for o in brut["observations"] if o["observation_role"] == "secondary"]
    exige("stades et refus inchangés sur les réponses réelles : la règle d'inférence n'a pas bougé", not differents, f"{lus} réponses, {differents or 'aucune différence'}")
    print(f"  compétences secondaires données par le modèle : {seconds}")
    print("  F-DEC-08/1, F-DEC-08/2 et F-DEC-01/1, /3 restent donc des erreurs du modèle : le code ne les masque pas, seul le prompt les vise.")
    for surface in nouveau:
        avant, apres = (b[surface].build_d1b_request({}, []).system for b in (ancien, nouveau))
        print(f"  prompt {surface} : {len(avant)} -> {len(apres)} caractères ; « l'utilisateur doit réellement sélectionner » "
              f"{avant.count('doit réellement sélectionner')} -> {apres.count('doit réellement sélectionner')}")


def fiches(export, cases):
    print("\n5. FICHE DE LECTURE : données transmises au générateur")
    plan = lot.draft()
    faits = lot.portfolio(cases, plan)
    demandes = {q["id"]: q for q in lot.load()[1]}
    vus = {}
    for g in plan["generation"]:
        donnees = plan["contexts"]["decryptage"].get(g.get("company"))
        bloc = runner.transmitted(g, demandes[g["request"]], facts=faits, data=donnees)
        vus.setdefault(g["surface"], []).append(len([li for li in bloc.split("\n") if li.strip()]))
    for surface, lignes in vus.items():
        print(f"  {surface} : {len(lignes)} demandes, {sorted(set(lignes))} lignes montrées")
    fiche = phase_1a.reading(export["records"], complete=True)["lecture_aveugle.md"]
    for attendu in ("10 × 300,00 €", "Relevé le 24/12/2026", "Croissance CA (CAGR)", "SIGNAUX QUALITÉ COMPTABLE (3 ans)", "ROIC                 : N/D"):
        exige(f"« {attendu} » visible", attendu in fiche)


def main(dossier):
    export, rapport = trouve(dossier, "export.json"), trouve(dossier, "rapport.json")
    cases, asked = lot.load()
    historique(export, rapport)
    notation_3(export, asked)
    personnalisation(export, asked)
    evaluation(export, cases)
    fiches(export, cases)
    print(f"\n{'AUCUN ÉCART' if not ecarts else 'ÉCARTS : ' + ', '.join(ecarts)}")
    return bool(ecarts)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
