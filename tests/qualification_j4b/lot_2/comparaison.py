"""Deux contrôles ciblés sur les mêmes cas, avant et après correction (J4-B3-G). Hors ligne, aucun appel.

Mesure des RÉGRESSIONS, pas une généralisation : ces cas ont servi au diagnostic. Aucun seuil nouveau : le verdict de chaque
campagne reste le sien, rendu par sa propre règle d'arrêt et sa propre lecture. Chaque campagne est lue dans les deux notations :
un écart dû au banc (3 contre 4) ne peut donc pas passer pour un effet des corrections.
"""
import hashlib
import json
from pathlib import Path

from tests.qualification_j4b import accompaniment, gate
from tests.qualification_j4b.lot_2 import cible

NOTATIONS = (accompaniment.TARGETED_NOTATION, accompaniment.CURRENT_NOTATION)
# Seule comparaison admise : campagne et notation de chaque côté. cible-1 n'écrivait pas encore sa notation dans l'export : c'est la 3.
EXPECTED = {"avant": ("cible-1", accompaniment.TARGETED_NOTATION), "apres": ("cible-2", accompaniment.CURRENT_NOTATION)}
# Livraisons publiées : une référence modifiée ou refaite est refusée.
PUBLISHED_EXPORTS = {"cible-1": "77d27d32ad38469a56c8191870337ad27ab4ae7e12eb39a4cde963af7dca41c6"}
NOTICE = ("Mesure des régressions sur des cas déjà vus, pas une généralisation. Cinq passages par cas : un écart d'un seul passage "
          "peut venir du hasard. Ne remplace le verdict d'aucune campagne.")


def delivery(folder) -> dict:
    """Dossier d'une campagne : export publié, puis fiche et clé REMPLIES. Sans lecture terminée, pas de comparaison."""
    raw = (Path(folder) / "export.json").read_bytes()
    answers, key = (json.loads((Path(folder) / n).read_text(encoding="utf-8")) for n in ("reponses_lecture.json", "cle_generations.json"))
    return {"export": json.loads(raw), "sha256": hashlib.sha256(raw).hexdigest(), "answers": answers, "key": key}


def _identified(given: dict, markers: dict) -> str:
    """Nom de la campagne, après contrôle de son marqueur publié et, si elle est figée, de son empreinte."""
    export = given["export"]
    name = export["identity"]["campaign"]
    marker = markers.get(name)
    if export["phase"] != cible.PHASE or marker is None or (marker["nonce"], marker["fingerprints"]) != (
            export["identity"]["nonce"], export["identity"]["fingerprints"]):
        raise ValueError(f"{name} : livraison sans marqueur publié correspondant")
    if given["sha256"] != PUBLISHED_EXPORTS.get(name, given["sha256"]):
        raise ValueError(f"{name} : export différent de la livraison publiée")
    return name


def _evolution(before: int, after: int) -> str:
    if before == after:
        return "inchangé" if before else "toujours conforme"
    return "recul" if after > before else "progrès" if after else "corrigé"


def _observed(export: dict, name: str) -> dict:
    """Ce qui a été crédité à chaque passage : un changement se voit même quand les deux réponses sont admises."""
    return {str(r["pass"]): None if r["observations"] is None else
            [" ".join(str(o[k]) for k in ("competency_code", "polarity", "local_stage")) for o in r["observations"]]
            for r in export["records"] if (r["kind"], r["id"]) == ("evaluation", name)}


def compare(before: dict, after: dict) -> dict:
    markers, sides = gate.local_markers(), {"avant": before, "apres": after}
    names = {side: _identified(given, markers) for side, given in sides.items()}
    for side, (name, notation) in EXPECTED.items():
        found = sides[side]["export"].get("notation", cible.PUBLISHED)
        if (names[side], found) != (name, notation):
            raise ValueError(f"{side} : {name} en notation {notation} attendue, {names[side]} en notation {found} reçue")
    prints = {side: given["export"]["identity"]["fingerprints"] for side, given in sides.items()}
    if changed := [k for k in gate.REPLAYED if prints["avant"][k] != prints["apres"][k]]:
        raise ValueError(f"campagnes non comparables : {', '.join(changed)} différents")
    read = {side: {n: cible.report(g["export"]["records"], g["export"]["calls"], stopped=g["export"]["stopped"], notation=n) for n in NOTATIONS}
            for side, g in sides.items()}
    # Complétude RECALCULÉE depuis les passages présents : un passage absent n'a pas d'échec, il passerait pour un défaut corrigé.
    if partial := [names[s] for s, g in sides.items() if g["export"]["complete"] is not True or not all(r["complete"] for r in read[s].values())]:
        raise ValueError(f"campagne incomplète : {', '.join(partial)}")
    closed = {side: cible.decide(given["export"], given["answers"], given["key"]) for side, given in sides.items()}
    plan, cases, current = cible.load(), {}, accompaniment.CURRENT_NOTATION
    grave = {side: {line.split("/")[0] for line in read[side][current]["critical"]} for side in sides}
    for kind in cible.KINDS:
        for item in plan[kind]:
            found = {side: read[side][current]["failures"].get(item["id"], {}) for side in sides}
            count = {side: len(f) for side, f in found.items()}
            cases[item["id"]] = {
                "fonction": kind, "echecs": count, "sur": plan["passes"], "evolution": _evolution(count["avant"], count["apres"]),
                "bloquant": {side: item["id"] in read[side][current]["blocking"] or item["id"] in grave[side] for side in sides}, "detail": found,
                **({"credits": {side: _observed(g["export"], item["id"]) for side, g in sides.items()}} if kind == "evaluation" else {})}
    texts = {side: {r["id"]: r["text"] for r in g["export"]["records"] if r["kind"] == "generation"} for side, g in sides.items()}
    held = {side: {i: [*closed[side]["lecture_bloquante"].get(i, ()), *closed[side]["lecture_publiee"].get(i, ())] for i in texts[side]} for side in sides}
    steps = {side: {f"{s['model']}/{s['step']}": s for s in read[side][current]["costs"]["steps"]} for side in sides}
    listed = lambda *kinds: sorted(i for i, c in cases.items() if c["evolution"] in kinds)  # noqa: E731
    return {
        "notice": NOTICE, "campagnes": names,
        "verdicts_officiels": {side: {"notation": g["export"].get("notation", cible.PUBLISHED), "decision": closed[side]["decision"]} for side, g in sides.items()},
        "rapport_par_notation": {side: {str(n): {k: r[k] for k in ("decision", "critical", "blocking")} for n, r in both.items()} for side, both in read.items()},
        "notation_de_comparaison": current,
        "corriges": listed("corrigé"), "progres": listed("progrès"), "inchanges": listed("inchangé"), "reculs": listed("recul"),
        "nouveaux_bloquants": sorted(i for i, c in cases.items() if c["bloquant"]["apres"] and not c["bloquant"]["avant"]),
        "cas": cases,
        "secondaires_oubliees": {side: read[side][current]["secondaires_legitimes"]["oubliees"]["hits"] for side in sides},
        "reponses": {i: {"controles_manques": {s: held[s][i] for s in sides}, "texte": {s: texts[s][i] for s in sides}} for i in sorted(texts["avant"])},
        "couts": {"total_usd": {side: g["export"]["committed"] / 10**9 for side, g in sides.items()},
                  "etapes": {k: {side: {f: steps[side][k][f] for f in ("calls", "usd", "input_tokens", "output_tokens")} if k in steps[side] else None
                                 for side in sides} for k in sorted({*steps["avant"], *steps["apres"]})}},
        "modifie_entre_les_deux": sorted(k for k in prints["avant"] if prints["avant"][k] != prints["apres"][k])}
