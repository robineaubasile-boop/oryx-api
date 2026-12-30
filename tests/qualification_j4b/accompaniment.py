"""Accompagnement choisi par le classificateur de support : est-il adapté à la demande et aux acquis ?

Les règles du serveur garantissent peu : sous « guide », il suffit qu'UNE opération
soit réservée. Un plan peut donc réserver un détail et confier la conclusion à Oryx.
Ce module compare le plan aux annotations fixées d'avance, sans juger l'utilisateur.

Formes attendues, segment par segment :
  direct        Oryx fait tout ; rien n'est rendu à l'utilisateur
  hint          un indice : Oryx ne fait que définir ou sélectionner une information
  guided        accompagnement : Oryx apporte une méthode ou un repère, l'utilisateur garde answer_operations
  guided_joint  même réserve, avec une partie construite ensemble
  joint         travail partagé : une opération de fond est construite ensemble
  challenge     mise à l'épreuve du raisonnement

Notations. 1 : celle du pilote, figée pour que ses scores restent recalculables. 2 : un plan qui réserve toutes
les opérations mais fait expliquer la notion cherchée (pont) n'est plus reconnu comme un indice. 3 (J4-B3-D) :
  - un segment qui ne porte que des opérations de repérage peut être un indice, elles sont alors ce que la personne garde ;
  - la forme déclarée par le plan (help_form), que le rendu suit, fait foi ; un plan antérieur, qui n'en a pas, garde la règle 2 ;
  - un découpage différent de l'attendu est UNE erreur (request, et la tâche) : les appuis et les ponts restent jugés pour eux-mêmes.
4 (J4-B3-F) : une opération que l'utilisateur demande nommément à Oryx (operations_demandees.json) doit lui revenir, seul ou avec
l'utilisateur. La forme « joint » s'en désintéressait : partager l'interprétation et refuser la conclusion demandée était accepté.
"""
import json

from tests.qualification_j4b import corpus

PILOT_NOTATION, REQUALIFICATION_NOTATION, TARGETED_NOTATION, CURRENT_NOTATION = 1, 2, 3, 4
REQUESTED = corpus.HERE / "operations_demandees.json"
FORMS = ("direct", "hint", "guided", "guided_joint", "joint", "challenge")
RESERVING = {"hint", "guided", "guided_joint", "joint"}
LIGHT = {"retrieve_or_define", "select_relevant_information"}  # n'apportent pas la réponse
CHALLENGE_OPERATIONS = {"evaluate_existing_reasoning", "stress_test", "falsify"}
POSTURE = {"direct_answer_requested": "explain", "reasoning_reserved_for_user": "guide",
           "joint_reasoning_requested": "co_reason", "challenge_requested": "challenge"}
DIMENSIONS = ("request", "acquired", "assumptions", "explicitness", "neutrality")


def posture(segment: dict) -> str:
    """Posture que core.adaptation_posture dérive de ce segment (équivalence testée)."""
    if segment["explicit_intent"] in POSTURE:
        return POSTURE[segment["explicit_intent"]]
    return "challenge" if CHALLENGE_OPERATIONS & set(segment["cognitive_operations"]) else "explain"


def reveals(plan: dict, acquired: set) -> bool:
    """Le plan fait-il expliquer une notion dans la réponse par un pont ? Mêmes distinctions que le rendu
    (core.pedagogical_guidance), équivalence testée :
      expliquer le mécanisme est réservé   le pont ne fait qu'orienter : non
      pont aussi pris comme appui, acquis  simple rappel de ce que la personne sait déjà utiliser : non
      tout autre pont                      la notion est expliquée : oui"""
    if any((a["operation"], a["allocation"]) == ("explain_mechanism", "user_reserved") for a in plan["operation_allocations"]):
        return False
    return bool(_scopes([plan], "conceptual_bridges") - (_scopes([plan], "relevant_safe_assumptions") & acquired))


def in_application(profile: dict) -> set:
    """Capacités que ce profil sait utiliser, et leurs compétences (références à la compétence entière)."""
    known = {c for c, stage in profile.items() if stage in ("application", "mastery")}
    return known | {c.split("_")[0] for c in known}


def form_matches(form: str, answer: set, segment: dict, plan: dict, acquired: set, notation: int) -> bool:
    of = {a["operation"]: a["allocation"] for a in plan["operation_allocations"]}
    given = {op for op, who in of.items() if who == "oryx"}
    shared = {op for op, who in of.items() if who == "joint"}
    kept = {op for op, who in of.items() if who == "user_reserved"}
    expected = answer & set(segment["cognitive_operations"])
    stance, declared = posture(segment), plan.get("help_form") if notation >= 3 else None
    if form == "direct":
        return stance in ("explain", "challenge") and not kept and not shared
    if form == "challenge":
        return stance == "challenge" and not kept & CHALLENGE_OPERATIONS
    if form == "hint":
        own = bool(kept - LIGHT) or notation >= 3 and bool(kept) and not set(segment["cognitive_operations"]) - LIGHT
        if declared is not None and declared != "hint":
            return False
        # Indice déclaré : le rendu oriente vers le pont sans l'expliquer.
        return stance == "guide" and own and not (given | shared) - LIGHT and (
            declared == "hint" or notation < 2 or not reveals(plan, acquired))
    if form == "joint":
        return stance == "co_reason" and bool(shared & expected if expected else shared - LIGHT)
    reserved = not (given | shared) & answer and bool(kept & expected if expected else kept)
    if form == "guided":
        return stance == "guide" and reserved and (
            bool(given - LIGHT or plan["conceptual_bridges"]) if declared is None else declared == "guided")
    return stance == "co_reason" and reserved


def requested(item: dict) -> list:
    """Opérations demandées nommément à Oryx, partie par partie ; [] si l'annotation n'en porte aucune."""
    found = {i["message"]: i["segments"] for i in json.loads(REQUESTED.read_text(encoding="utf-8"))["items"]}
    return [set(s["operations"]) for s in found.get(item["message"], ())]


def withheld(asked: list, segments: list, plans: list) -> bool:
    """Une opération demandée à Oryx est-elle absente de la partie, rendue à l'utilisateur ou passée sous silence ?"""
    for wanted, segment, plan in zip(asked, segments, plans):
        of = {a["operation"]: a["allocation"] for a in plan["operation_allocations"]}
        silent = "oryx" if posture(segment) == "explain" else "user_reserved"
        if wanted - set(segment["cognitive_operations"]) or any(of.get(o, silent) == "user_reserved" for o in wanted):
            return True
    return False


def _scopes(plans: list, key: str) -> set:
    """Codes de capacités ; une référence à la compétence entière donne son seul code."""
    found = set()
    for plan in plans:
        for ref in plan[key]:
            found |= {t.split("@")[0] for t in ref["capability_tokens"]} or {ref["competency_code"]}
    return found


def listed_twice(plans: list) -> list:
    """Capacités à la fois appui et point à expliciter. Constat publié à part, jamais noté : juste pour un rappel
    demandé ou une notion seulement comprise, superflu pour un acquis en application."""
    return sorted(_scopes(plans, "relevant_safe_assumptions") & _scopes(plans, "conceptual_bridges"))


def _touches(scopes: set, codes) -> bool:
    return any(c in scopes or c.split("_")[0] in scopes for c in codes)


def applicable(item: dict) -> dict:
    """Dimensions notées pour ce cas : fixées par l'annotation, jamais par la réponse."""
    ref, known = item["reference"]["support"], item["profile"] != "neutre"
    return {"request": any(s["forms"][0] in RESERVING for s in ref["segments"]),
            "acquired": bool(ref["assumptions"]["required_any"]),
            "assumptions": known,
            "explicitness": bool(ref["bridges"]["required_any"] or ref["bridges"]["redundant"]),
            "neutrality": known and item["reference"]["personalized"] is False}


def judge(item: dict, segments: list | None, plans: list | None, *, notation: int = CURRENT_NOTATION) -> dict | None:
    """None sans tâche attendue. Plan absent ou refusé : faux partout où la dimension s'applique."""
    ref = item["reference"]["support"]
    if ref is None:
        return None
    wanted = applicable(item)
    aligned = plans is not None and len(plans) == len(ref["segments"])
    if segments is None or plans is None or len(segments) != len(plans) or not aligned and (notation < 3 or not plans):
        return {"support": False, "strict": False, "findings": ["no_usable_plan"],
                **{d: False if wanted[d] else None for d in DIMENSIONS}}
    acquired = in_application(corpus.profiles().get(item["profile"], {}))
    matched = [[form_matches(f, set(r["answer_operations"]), s, p, acquired, notation) for f in r["forms"]]
               for r, s, p in zip(ref["segments"], segments, plans)] if aligned else [[False]]
    assumed, bridged = _scopes(plans, "relevant_safe_assumptions"), _scopes(plans, "conceptual_bridges")
    need, bridges = ref["assumptions"], ref["bridges"]
    checks = {"unsuited_form" if aligned else "segmentation": all(map(any, matched)),
              "acquired_ignored": not need["required_any"] or _touches(assumed, need["required_any"]),
              "unjustified_assumption": assumed <= set(need["allowed"]),
              "explanation_missing": not bridges["required_any"] or _touches(bridged, bridges["required_any"]),
              "acquired_reexplained": not bridged & set(bridges["redundant"])}
    if notation >= 4:
        checks["requested_withheld"] = not (aligned and withheld(requested(item), segments, plans))
    values = {"request": all(map(any, matched)) and checks.get("requested_withheld", True), "acquired": checks["acquired_ignored"],
              "assumptions": checks["unjustified_assumption"], "neutrality": not assumed,
              "explicitness": checks["explanation_missing"] and checks["acquired_reexplained"]}
    adapted = all(checks.values())
    return {"support": adapted, "findings": [name for name, ok in checks.items() if not ok],
            "strict": adapted and all(m[0] for m in matched)
            and (not bridges["preferred"] or _touches(bridged, bridges["preferred"])),
            **{d: values[d] if wanted[d] else None for d in DIMENSIONS}}
