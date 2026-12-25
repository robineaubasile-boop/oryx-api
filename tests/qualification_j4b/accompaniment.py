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
"""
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


def form_matches(form: str, answer: set, segment: dict, plan: dict) -> bool:
    of = {a["operation"]: a["allocation"] for a in plan["operation_allocations"]}
    given = {op for op, who in of.items() if who == "oryx"}
    shared = {op for op, who in of.items() if who == "joint"}
    kept = {op for op, who in of.items() if who == "user_reserved"}
    expected = answer & set(segment["cognitive_operations"])
    stance = posture(segment)
    if form == "direct":
        return stance in ("explain", "challenge") and not kept and not shared
    if form == "challenge":
        return stance == "challenge" and not kept & CHALLENGE_OPERATIONS
    if form == "hint":
        return stance == "guide" and bool(kept - LIGHT) and not (given | shared) - LIGHT
    if form == "joint":
        return stance == "co_reason" and bool(shared & expected if expected else shared - LIGHT)
    reserved = not (given | shared) & answer and bool(kept & expected if expected else kept)
    if form == "guided":
        return stance == "guide" and reserved and bool(given - LIGHT or plan["conceptual_bridges"])
    return stance == "co_reason" and reserved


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


def judge(item: dict, segments: list | None, plans: list | None) -> dict | None:
    """None sans tâche attendue. Plan absent ou refusé : faux partout où la dimension s'applique."""
    ref = item["reference"]["support"]
    if ref is None:
        return None
    wanted = applicable(item)
    if segments is None or plans is None or len(plans) != len(ref["segments"]) != 0 or len(segments) != len(plans):
        return {"support": False, "strict": False, "findings": ["no_usable_plan"],
                **{d: False if wanted[d] else None for d in DIMENSIONS}}
    matched = [[form_matches(f, set(r["answer_operations"]), s, p) for f in r["forms"]]
               for r, s, p in zip(ref["segments"], segments, plans)]
    assumed, bridged = _scopes(plans, "relevant_safe_assumptions"), _scopes(plans, "conceptual_bridges")
    need, bridges = ref["assumptions"], ref["bridges"]
    checks = {"unsuited_form": all(map(any, matched)),
              "acquired_ignored": not need["required_any"] or _touches(assumed, need["required_any"]),
              "unjustified_assumption": assumed <= set(need["allowed"]),
              "explanation_missing": not bridges["required_any"] or _touches(bridged, bridges["required_any"]),
              "acquired_reexplained": not bridged & set(bridges["redundant"])}
    values = {"request": checks["unsuited_form"], "acquired": checks["acquired_ignored"],
              "assumptions": checks["unjustified_assumption"], "neutrality": not assumed,
              "explicitness": checks["explanation_missing"] and checks["acquired_reexplained"]}
    adapted = all(checks.values())
    return {"support": adapted, "findings": [name for name, ok in checks.items() if not ok],
            "strict": adapted and all(m[0] for m in matched)
            and (not bridges["preferred"] or _touches(bridged, bridges["preferred"])),
            **{d: values[d] if wanted[d] else None for d in DIMENSIONS}}
