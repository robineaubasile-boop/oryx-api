"""Réponses SIMULÉES pour éprouver le banc hors ligne. Aucune ne dit quoi que ce soit d'un vrai modèle.

reference : répond ce que disent les annotations (le banc doit réussir).
Les autres se trompent d'une façon connue (le banc doit échouer).
"""
import json
from types import SimpleNamespace

from core.adaptation_focus import FOCUS_POLICY_VERSION, FOCUS_SCHEMA_VERSION
from core.adaptation_support import SUPPORT_PLAN_SCHEMA_VERSION, SUPPORT_POLICY_VERSION
from core.adaptation_task import COGNITIVE_OPERATIONS, TASK_POLICY_VERSION, TASK_SCHEMA_VERSION
from tests.qualification_j4b import corpus
from tests.qualification_j4b.accompaniment import CHALLENGE_OPERATIONS, LIGHT, requested
from core.pedagogical_guidance import GuidanceBackends, prepare_guidance_from

_BASIS = {"none": (0, 0, 0, 0), "discovery": (0, 0, 0, 1), "comprehension": (0, 0, 1, 1), "application": (1, 1, 1, 1)}
_KEYS = ("contextualized_use", "substantive_selection_adaptation_interpretation", "semantic_mechanism_explained",
         "cognitive_discrimination")


def d1b(case: dict, observations: list) -> dict:
    last = f"contribution_{len(case['contributions'])}"
    has_help = bool(case["contributions"][-1]["supports"])
    result = []
    for i, ref in enumerate(observations, start=1):
        level = ref["support"][0] if has_help else "none"
        good = ref["polarity"] == "supportive"
        result.append({
            "observation_token": f"observation_{i}", "competency_code": ref["competency"], "observation_role": ref["role"],
            "task_kind": "analysis", "primary_user_action": {"action": "explain", "contribution_token": last},
            "contributive_user_actions": [], "elicitation_mode": "prompted", "support_level": level,
            "source_contribution_tokens": [last],
            "residual_cognitive_work": {
                "operations_left_to_user": [] if level == "answer_given" else ["Construire le raisonnement."],
                "materially_used_support_refs": [] if level == "none" else [
                    {"support_token": "support_1", "contribution_token": last}],
                "summary": "Réponse simulée."},
            "polarity": ref["polarity"], "evidence_strength": "medium",
            "stage_basis": dict(zip(_KEYS, map(bool, _BASIS[ref["local_stage"][0]]))) if good else None,
            "contradiction_scope": None if good else ref["contradiction_scope"][0],
            "error_type": None if good else "conceptual", "observation_text": "Réponse simulée."})
    return {"observations": result}


def d1d(user: str, observations: list) -> dict:
    data = json.loads(user)
    codes = {e["capability_token"]: (e["capability_code"], e["competency_code"]) for e in data["capability_reference"]}
    return {"mappings": [{"observation_token": f"observation_{i}", "capability_assessments": [
        {"capability_token": token, "definition_satisfied": hit, "matched_include_indices": [0] if hit else [],
         "matched_exclude_indices": [], "boundary_status": "clear" if hit else "insufficient_specificity"}
        for token, (code, competency) in codes.items() if competency == ref["competency"]
        for hit in (code in ref["capabilities"][0],)]} for i, ref in enumerate(observations, start=1)]}


def task(item: dict) -> dict:
    asked = requested(item) or [set()] * len(item["reference"]["segments"])
    segments, start, size = [], 0, len(item["message"]) // max(len(item["reference"]["segments"]), 1)
    for n, ref in enumerate(item["reference"]["segments"]):
        end = len(item["message"]) if n + 1 == len(item["reference"]["segments"]) else start + size
        operations = [o for o in COGNITIVE_OPERATIONS if o in ref["operations_any"]]
        segments.append({"source_excerpt": item["message"][start:end].strip(), "explicit_intent": ref["intent"][0],
                         "cognitive_operations": operations,
                         "requested_operations": [o for o in operations if o in asked[n]], "task_characteristics": ["domain_specialized"] + (
                             ["existing_reasoning_to_evaluate"] if "evaluate_existing_reasoning" in operations else [])})
        start = end
    return {"schema_version": TASK_SCHEMA_VERSION, "policy_version": TASK_POLICY_VERSION,
            "request_status": item["reference"]["request_status"], "segments": segments}


def focus(item: dict, *, target_code: str | None = None, capabilities: tuple | None = None) -> dict:
    """Sujet choisi d'après la DEMANDE annotée, jamais d'après le profil : le classificateur réel ne reçoit pas le
    profil. Par défaut : première compétence cible, sa première capacité admise (la plus centrale), et les
    compétences support admises dont l'annotation nomme une capacité. target_code et capabilities :
    autre sujet admis par l'annotation (reachability.py)."""
    ref, target, supporting = item["reference"]["focus"], None, []
    if ref["status"][0] == "resolved":
        code = target_code or ref["target"][0]
        of = lambda c: [k for k in ref["capabilities_any"] if k.split("_")[0] == c]  # noqa: E731
        tokens = sorted(f"{c}@r1" for c in (of(code)[:1] if capabilities is None else capabilities))
        target = {"competency_code": code, "scope_mode": "localized" if tokens else "competency_only",
                  "capability_tokens": tokens}
        supporting = [{"competency_code": c, "scope_mode": "localized", "capability_tokens": sorted(f"{k}@r1" for k in of(c))}
                      for c in sorted(ref["supporting_ok"], key=lambda c: int(c[1:])) if c != code and of(c)]
    return {"schema_version": FOCUS_SCHEMA_VERSION, "policy_version": FOCUS_POLICY_VERSION,
            "resolution_status": ref["status"][0], "target": target, "supporting": supporting}


SUPPORT_FAULTS = ("hands_over", "only_hints", "ignores_profile", "presumes_everything", "reexplains", "never_explains")


def _allocate(posture: str, operations: list, answer: set, form: str, mode: str) -> dict:
    """Répartition toujours ACCEPTÉE par le serveur ; en mode fautif, elle peut être inadaptée."""
    if posture == "explain":
        return dict.fromkeys(operations, "oryx")
    if posture == "challenge":
        return {o: "oryx" for o in operations if o in CHALLENGE_OPERATIONS or form == "direct"}
    own = "user_reserved" if posture == "guide" or form == "guided_joint" else "joint"
    kept = [o for o in operations if o in answer] or operations[:1]
    if mode == "hands_over" and len(operations) > 1:  # réserve ou partage un détail, livre tout le reste
        return {o: ("user_reserved" if posture == "guide" else "joint") if n == 0 else "oryx" for n, o in enumerate(operations)}
    if form == "hint" or mode == "only_hints":
        kept = [o for o in operations if o not in LIGHT] or operations[:1]
    result = {o: own if o in kept else "oryx" for o in operations}
    if posture == "co_reason" and "joint" not in result.values():
        result[next((o for o in operations if o not in kept), operations[0])] = "joint"
    return result


def _help(posture: str, form: str, mode: str):
    if posture != "guide":
        return None
    return "hint" if mode == "only_hints" or form == "hint" and mode != "hands_over" else "guided"


def support(item: dict, user: str, mode: str = "reference") -> dict:
    data, ref = json.loads(user), item["reference"]["support"]
    entries = lambda keys: {c["competency_code"]: {k["capability_token"]: k["safe_stages"]  # noqa: E731
                                                   for key in keys for k in c.get(key, ())}
                            for c in data["catalogue"]["competencies"]}
    subject, reachable = entries(("capabilities",)), entries(("capabilities", "acquired_neighbours"))

    def pick(scopes, keep):
        chosen = {code: [t for t, stages in caps.items() if keep(t.split("@")[0], stages)] for code, caps in scopes.items()}
        return [{"competency_code": c, "scope_mode": "localized", "capability_tokens": t} for c, t in chosen.items() if t]

    useful = set(ref["assumptions"]["allowed"])
    assumed = pick(reachable, lambda c, stages: stages and mode != "ignores_profile" and (c in useful or mode == "presumes_everything"))
    wanted = set(ref["bridges"]["preferred"])
    bridges = [] if mode in ("never_explains", "only_hints") else pick(subject, lambda c, _: c in wanted or mode == "reexplains")
    return {"schema_version": SUPPORT_PLAN_SCHEMA_VERSION, "policy_version": SUPPORT_POLICY_VERSION, "segments": [{
        "segment_index": s["segment_index"], "help_form": _help(s["posture"], r["forms"][0], mode), "relevant_safe_assumptions": assumed, "conceptual_bridges": bridges,
        "operation_allocations": [{"operation": o, "allocation": a} for o, a in _allocate(
            s["posture"], s["cognitive_operations"], set(r["answer_operations"]), r["forms"][0], mode).items()]}
        for s, r in zip(data["segments"], ref["segments"])]}


def reference_guidance(item: dict, *, profiles: dict | None = None):
    """Consignes que donnerait une classification conforme aux annotations (aucun appel)."""
    from tests.qualification_j4b.runner import _Reads

    class Backend:
        def __init__(self, answer):
            self._answer = answer

        def complete(self, *, system_prompt, user_message):
            return json.dumps(self._answer(user_message), ensure_ascii=False)

    return prepare_guidance_from(
        _Reads((profiles or corpus.read("profiles.json")["profiles"])[item["profile"]]), user_id="u", message=item["message"],
        context_turns=tuple(tuple(t) for t in item["context_turns"]),
        backends=GuidanceBackends(task=Backend(lambda _: task(item)), focus=Backend(lambda _: focus(item)),
                                  support=Backend(lambda user: support(item, user))))


WRONG = {"competency": "C12", "polarity": "supportive", "local_stage": ["application"], "contradiction_scope": None,
         "support": ["none"], "capabilities": [["C12_B"]], "role": "primary"}


class Simulated:
    """Fonction d'envoi factice : `send(**kwargs)` comme messages.create."""

    def __init__(self, items: list, *, mode: str = "reference", tokens: dict | None = None, replies: dict | None = None):
        self._replies = replies or {}  # {cas: réponse simulée}
        self._items, self._mode, self._tokens, self.calls, self.meter = {i["id"]: i for i in items}, mode, tokens, 0, None

    def _observations(self, case):
        return {"always_credit": [WRONG], "never_credit": []}.get(self._mode, case["reference"]["preferred"])

    def _answer(self, item, step, user, case_id):
        if step == "generation":
            return self._replies.get(case_id, "Réponse simulée.")
        if self._mode == "not_json":
            return "```json\n{}\n```"
        if step in ("d1b", "d1d"):
            seen = self._observations(item)
            return json.dumps(d1b(item, seen) if step == "d1b" else d1d(user, seen), ensure_ascii=False)
        return json.dumps({"task": lambda: task(item), "focus": lambda: focus(item), "support": lambda: support(item, user, self._mode)}[step](),
                          ensure_ascii=False)

    def __call__(self, **kw):
        self.calls += 1
        case_id, step, _ = self.meter._label.split("/")
        used = (self._tokens or {}).get(step, (1000, 500))
        text = self._answer(self._items.get(case_id), step, kw["messages"][0]["content"], case_id)
        return SimpleNamespace(stop_reason="end_turn", model=kw["model"], content=[SimpleNamespace(type="text", text=text)],
                               usage=SimpleNamespace(input_tokens=used[0], output_tokens=used[1]))
