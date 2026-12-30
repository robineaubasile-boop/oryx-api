"""J4-B3-F — réponses RÉELLES déjà payées, relues avant et après les corrections. Hors ligne, aucun envoi.

    python3 docs/j4_b3_f/contre_epreuves.py CIBLE FINALE_1A REQUALIFICATION

Dossiers des artefacts (export.json, rapport.json) : cible-1 (run GitHub n°196, 52557928685), finale-1A-1, requalification-1.

Aucun modèle n'est rappelé : ces réponses ont été données aux ANCIENS prompts. Rien ici ne mesure l'effet des nouveaux.
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from core import evaluation_runtime as rt, local_evaluator as le  # noqa: E402
from core.adaptation_support import PlannedOperationAllocation, SupportSegmentInput, _requested_violation  # noqa: E402
from tests.qualification_j4b import accompaniment, corpus, scoring, verify  # noqa: E402
from tests.qualification_j4b.final import lot  # noqa: E402
from tests.qualification_j4b.lot_2 import cible  # noqa: E402

ecarts = []


def exige(titre, vrai, detail=""):
    print(f"  [{'OK' if vrai else 'ÉCART'}] {titre}{f' — {detail}' if detail != '' else ''}")
    if not vrai:
        ecarts.append(titre)


def lire(dossier, nom):
    [chemin] = Path(dossier).rglob(nom)
    return json.loads(chemin.read_text(encoding="utf-8"))


def simple(valeur):
    return json.loads(json.dumps(valeur))


def historique(export, rapport):
    print("\n1. CAMPAGNE cible-1, recalculée par le code corrigé dans sa notation (3)")
    refait = simple(cible.report(export["records"], export["calls"], stopped=export["stopped"], notation=cible.PUBLISHED))
    for bloc in ("decision", "complete", "critical", "failures", "blocking", "unwritten", "secondaires_legitimes", "costs"):
        exige(f"{bloc} identique", refait[bloc] == rapport[bloc], refait[bloc] if bloc in ("decision", "critical", "blocking") else "")
    exige("vérificateur indépendant sans écart", verify.check_cible(export, rapport) == [])


def notation_4(export, rapport):
    print("\n2. MÊMES PLANS, notation 3 puis 4 (INDICATIF : ne remplace aucun verdict)")
    vu = simple(cible.report(export["records"], export["calls"], stopped=export["stopped"]))
    avant = {(c, p): f for c, passes in rapport["failures"].items() for p, f in passes.items()}
    apres = {(c, p): f for c, passes in vu["failures"].items() for p, f in passes.items()}
    for cle in sorted(set(avant) | set(apres)):
        if avant.get(cle) != apres.get(cle):
            print(f"  {'/'.join(cle)} : {avant.get(cle, 'accepté')} -> {apres.get(cle, 'accepté')}")
    exige("seule la conclusion refusée sur Alpha change", {c for c in set(avant) | set(apres) if avant.get(c) != apres.get(c)} == {("T-Q-01", "1")})
    exige("vérificateur indépendant d'accord", verify.check_cible({**export, "notation": 4}, {**rapport, **vu}) == [])


def autres_plans(nom, export):
    connus = [*corpus.load("personalization", corpus.TUNING), *corpus.second_lot()["items"], *lot.load()[1]]
    items, change, lus = {i["id"]: i for i in connus}, set(), 0
    for r in (r for r in export["records"] if r["kind"] == "personalization" and r["id"] in items):
        trois, quatre = (scoring.score_personalization(items[r["id"]], r, notation=n)["support"] for n in (3, 4))
        lus += 1
        if trois != quatre:
            change.add(r["id"])
    exige(f"{nom} : {lus} plans relus, aucun autre message touché", not change, sorted(change) or "aucun changement")


def attribution(nom, export):
    """Sorties D1B réelles : ce que la nouvelle validation refuse, alors que la précédente l'admettait."""
    lus, refus = 0, []
    for call in (c for c in export["calls"] if c["status"] == "settled" and "/d1b/" in c["label"]):
        try:
            sortie = le.parse_json_object("".join(json.loads(call["response"])["texts"]))
        except le.EvaluationOutputInvalid:
            continue
        for index, seen in enumerate(sortie.get("observations") or ()):
            if not isinstance(seen, dict) or seen.get("polarity") != "supportive" or not isinstance(seen.get("stage_basis"), dict):
                continue
            lus += 1
            stage = le.derive_local_stage(seen["stage_basis"])
            try:
                le._check_restitution(index, {**seen, "local_stage": stage})
            except le.EvaluationOutputInvalid:
                refus.append(f"{call['label']} {seen['competency_code']} {stage}")
    print(f"  {nom} : {lus} observations favorables relues, refusées : {refus or 'aucune'}")
    return refus


def plans_refuses(export):
    print("\n4. CONCLUSION DEMANDÉE À ORYX, plans réels de T-Q-01 sous le nouveau contrat du plan")
    for r in sorted((r for r in export["records"] if r["id"] == "T-Q-01"), key=lambda r: r["pass"]):
        tache, plan = (json.loads(r["outputs"][k])["segments"][0] for k in ("task", "support"))
        segment = SupportSegmentInput(segment_index=0, source_excerpt="x", explicit_intent=tache["explicit_intent"],
                                      cognitive_operations=tuple(tache["cognitive_operations"]), task_characteristics=(),
                                      posture=accompaniment.posture(tache), requested_operations=("form_conclusion",))
        found = _requested_violation(segment, tuple(PlannedOperationAllocation(**a) for a in plan["operation_allocations"]))
        print(f"  passage {r['pass']} ({tache['explicit_intent']}) : {found or 'conclusion bien confiée à Oryx'}")
        if str(r["pass"]) == "1":
            exige("le plan du passage 1 serait refusé", found is not None)


def main(chemins):
    export, rapport, finale, requal = lire(chemins[0], "export.json"), lire(chemins[0], "rapport.json"), lire(chemins[1], "export.json"), lire(chemins[2], "export.json")
    historique(export, rapport)
    notation_4(export, rapport)
    autres_plans("finale-1A-1", finale)
    autres_plans("requalification-1", requal)
    print("\n3. REFORMULATION D'UNE RÉPONSE FOURNIE, sorties réelles sous la nouvelle validation")
    refus = {nom: attribution(nom, e) for nom, e in (("cible-1", export), ("finale-1A-1", finale), ("requalification-1", requal))}
    exige("cible-1 : seul le crédit fautif de F-EDU-05 est refusé", len(refus["cible-1"]) == 1 and refus["cible-1"][0].startswith("F-EDU-05/d1b/5"))
    plans_refuses(export)
    print("\n5. CONTRATS HISTORIQUES")
    exige("les contrats de cible-1 restent servis", all(b in rt.SUPPORTED_BUNDLES for b in (
        rt.LEGACY_V5_BUNDLE, rt.EDUCATION_V2_BUNDLE, rt.COACH_V2_BUNDLE, rt.PORTFOLIO_V2_BUNDLE)))
    print(f"\n{'AUCUN ÉCART' if not ecarts else f'{len(ecarts)} ÉCART(S) : {ecarts}'}")
    return 1 if ecarts else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
