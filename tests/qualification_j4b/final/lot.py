"""Lecture du corpus DÉFINITIVEMENT scellé par les phases 1A et 1B. Seule porte d'entrée : tout écart au scellé est refusé.

L'empreinte validée par le fondateur est écrite ici en dur : refaire un manifeste cohérent après une retouche ne suffit pas.
"""
import json

from tests.qualification_j4b import requalification
from tests.qualification_j4b.final import consolidation, fiches, scellement

EMPREINTE = "8f66dc7bf78c6cf982921babc05b0594884c935c068f7a0325c1b1165e4ed70d"
PHASE_A, PHASE_B = "1A", "1B"
PHASES = (PHASE_A, PHASE_B)
PUBLISHED = ("F-Q-49", "F-Q-50")  # publiés passage par passage : champ « publication » du corpus scellé
SealError = scellement.SealError


def seal() -> dict:
    """Manifeste vérifié fichier par fichier, et identique à celui que le fondateur a validé."""
    try:
        data = scellement.verify()
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise SealError(f"scellé absent ou illisible ({type(exc).__name__})") from None
    if data["empreinte"] != EMPREINTE:
        raise SealError("scellé différent de celui validé par le fondateur")
    return data


def load() -> tuple:
    """(40 cas d'évaluation, 50 demandes), après contrôle du scellé."""
    seal()
    return consolidation.load()


def reserves() -> list:
    return seal()["reserves"]


def draft() -> dict:
    seal()
    return fiches.draft()


def replies() -> list:
    """Les 24 réponses attendues : (demande de réponse, numéro)."""
    return [(g, n) for g in draft()["generation"] for n in range(1, g["drafts"] + 1)]


def portfolio(cases: list, plan: dict) -> dict:
    return next(c for c in cases if c["id"] == plan["contexts"]["portfolio"])["stimulus"]["portfolio_context"]


def controls(requests: list, profiles: dict) -> dict:
    """Cas des contrôles repris de J4-B2-R, déduits des annotations scellées par les règles du lot de réglage. Rien n'est choisi à la main."""
    ref = {q["id"]: q["reference"] for q in requests if q["reference"]["support"]}
    need = lambda r: r["support"]["assumptions"]["required_any"]  # noqa: E731
    full = [i for i, r in ref.items() if r["support"]["bridges"]["required_any"]]
    strict = [q["id"] for q in requests if q["id"] in ref and profiles[q["profile"]] and q["reference"]["personalized"] is False]
    return {"neighbours": {"expected": [i for i, r in ref.items() if need(r) and need(r)[0] != r["focus"]["capabilities_any"][0]],
                           "to_leave": strict},
            "duplicates": {"justified": [], "tolerated": full}, "full_explanation": full, "thresholds": requalification.PLAN["thresholds"]}


def check() -> list:
    """Problèmes qui interdisent toute phase finale ; vide = conforme."""
    try:
        cases, requests = load()
    except SealError as exc:
        return [f"corpus final : {exc}"]
    found = [] if (len(cases), len(requests), len(replies())) == (40, 50, 24) else ["corpus final : effectifs inattendus"]
    if set(PUBLISHED) - {q["id"] for q in requests}:
        found.append("corpus final : cas à publier absents")
    return found + [f"corpus final : {p}" for p in consolidation.problems()]
