"""J4-B2, correction ciblée : acquis voisins, notion à appliquer / rappeler / expliquer, indice / accompagnement /
réponse directe, neutralité de Coach.

Chaîne réelle de l'étape 6 (préflights, validateurs, rendu) sur des états
synthétiques, sans base. Les classificateurs sont écrits à la main : ces tests
disent ce que le serveur PERMET et transmet, jamais ce qu'un modèle choisira.
"""
import dataclasses
import json

import pytest

from core import pedagogical_guidance as guidance
from core.adaptation_context import build_pedagogical_response_context
from core.adaptation_assumptions import build_assumption_baseline
from core.adaptation_safety import build_safe_assumption_plan
from core.adaptation_state import StaleAdaptationState
from core.adaptation_support import (
    IncompatibleSupportPlanInputs,
    InvalidSupportPlanArgument,
    InvalidSupportPlanProposal,
    PlannedOperationAllocation,
    SegmentSupportProjection,
    SupportGenerationProjection,
    prepare_support_planning,
    project_support_plan,
    validate_support_plan_proposal,
)
from core.authz_f2.coach_generation import COACH
from core.coach_engine import build_system_prompt
from core.pedagogical_guidance import GuidanceBackends, GuidanceUnavailable, prepare_guidance_from
from tests.test_adaptation_assumptions import cap, cf, d, focus, snap, state, uid
from tests.test_adaptation_safety import M, T, ctx
from tests.test_adaptation_support import (
    DCA,
    DCAM,
    TAXONOMY,
    D,
    context,
    inputs,
    part,
    proposal,
    ref,
    sp,
)

EXPLAIN, GUIDE = "unspecified", "reasoning_reserved_for_user"
NEIGHBOUR_LIST = "Acquis voisins, hors du sujet demandé"
RELIED, RECALLED, EXPLAINED, ORIENTED = ("Points d'appui", "Points à reprendre", "Points à expliciter",
                                         "Points vers lesquels orienter")
A, B, C, DD = (d(f"C8_{x}") for x in "ABCD")


def ladder(**stages):
    """{C8_A: "application"} -> échelle de claims Step 5 (chaque stade inférieur compris)."""
    return {stage: (tuple(d(code) for code, top in sorted(stages.items()) if DCAM.index(top) >= i), False)
            for i, stage in enumerate(DCAM) if any(DCAM.index(top) >= i for top in stages.values())}


def known(code="C8", *, tensions=(), revision=None, **stages):
    return snap(code, max(stages.values(), key=DCAM.index), ladder(**stages), tensions=tuple(tensions),
                context=revision, tension_state="open" if tensions else "none",
                capabilities=tuple(cap(c.capability_code) for c in TAXONOMY.capabilities if c.competency_code == code))


class Reads:
    def __init__(self, *snapshots, stale=False):
        self.snapshots, self.stale, self.calls = snapshots, stale, []

    def taxonomy(self):
        return TAXONOMY

    def state(self, codes):
        self.calls.append(codes)
        if self.stale:
            raise StaleAdaptationState("périmé")
        return state(*(s for s in self.snapshots if s.competency_code in codes))


def reference(*tokens):
    return [{"competency_code": code, "scope_mode": "localized",
             "capability_tokens": [f"{t}@r1" for t in tokens if t.split("_")[0] == code]}
            for code in dict.fromkeys(t.split("_")[0] for t in tokens)]


def ask(*snapshots, stale=False, on=("C8_C",), intent=EXPLAIN, operations=("explain_mechanism",), relied=(), bridged=(),
        allocations=None, help_form=None):
    """(GuidanceResult, entrée reçue par le classificateur de support, lectures, nombre d'appels)."""
    seen, reads = [], Reads(*snapshots, stale=stale)

    def backend(answer):
        def complete(*, system_prompt, user_message):
            seen.append(json.loads(user_message))
            return json.dumps(answer, ensure_ascii=False)
        return type("Backend", (), {"complete": staticmethod(complete)})()

    who = allocations or dict.fromkeys(operations, "oryx")
    result = prepare_guidance_from(reads, user_id="u", message="Demande synthétique.", backends=GuidanceBackends(
        task=backend({"schema_version": "interaction-task-profile-v2", "policy_version": "task-policy-2",
                      "request_status": "task_requested",
                      "segments": [{"source_excerpt": "Demande synthétique.", "explicit_intent": intent,
                                    "cognitive_operations": list(operations), "requested_operations": [], "task_characteristics": []}]}),
        focus=backend({"schema_version": "interaction-focus-v1", "policy_version": "focus-policy-1",
                       "resolution_status": "resolved", "target": reference(*on)[0], "supporting": reference(*on)[1:]}),
        support=backend({"schema_version": "interaction-support-plan-v2", "policy_version": "support-policy-4",
                         "segments": [{"segment_index": 0, "help_form": help_form,
                                       "relevant_safe_assumptions": reference(*relied),
                                       "conceptual_bridges": reference(*bridged),
                                       "operation_allocations": [{"operation": o, "allocation": a}
                                                                 for o, a in who.items()]}]})))
    return result, seen[-1], reads.calls, len(seen)


def offered(payload):
    return {n["capability_token"]: n["safe_stages"] for c in payload["catalogue"]["competencies"]
            for n in c.get("acquired_neighbours", ())}


def section(text, title):
    """Lignes de la liste ouverte par title (vide si absente)."""
    found, reading = [], False
    for line in text.splitlines():
        if line.startswith("- "):
            reading = line.startswith(f"- {title}")
        elif reading and line.startswith("  - "):
            found.append(line[4:].split(" — ")[0])
    return found


LABEL = {c.capability_code: c.label for c in TAXONOMY.capabilities}


# --------------------------------------------------------------------------
# A. Acquis voisins
# --------------------------------------------------------------------------

def test_an_acquired_neighbour_is_offered_apart_and_can_be_used():
    """C8-A acquis, demande sur C8-C : voisin proposé, jamais mêlé aux capacités de la demande."""
    result, payload, reads, calls = ask(known(C8_A="application"), relied=("C8_A",), bridged=("C8_C",))
    [target] = payload["catalogue"]["competencies"]
    assert offered(payload) == {"C8_A@r1": list(DCA)}
    assert [(c["capability_token"], c["safe_stages"]) for c in target["capabilities"]] == [("C8_C@r1", [])]
    assert result.personalized and section(result.instructions, NEIGHBOUR_LIST) == [LABEL["C8_A"]]
    assert section(result.instructions, EXPLAINED) == [LABEL["C8_C"]] and not section(result.instructions, RELIED)
    # Aucune lecture ni aucun appel de plus.
    assert (reads, calls) == ([("C8",)], 3)


def test_an_irrelevant_neighbour_that_is_not_selected_reaches_nobody():
    result, payload, _, _ = ask(known(C8_A="application", C8_D="application"), bridged=("C8_C",))
    assert set(offered(payload)) == {"C8_A@r1", "C8_D@r1"}
    assert not result.personalized and result.neutral_reason == guidance.NO_USEFUL_ASSUMPTION
    assert NEIGHBOUR_LIST not in result.instructions
    assert LABEL["C8_A"] not in result.instructions and LABEL["C8_D"] not in result.instructions


@pytest.mark.parametrize("stages", [{"C8_A": "discovery"}, {"C8_A": "comprehension"}, {"C8_D": "comprehension"}])
def test_a_neighbour_not_yet_used_on_a_real_case_is_not_offered(stages):
    _, payload, _, _ = ask(known(**stages))
    assert offered(payload) == {} and "acquired_neighbours" not in json.dumps(payload)
    with pytest.raises(GuidanceUnavailable, match="InvalidSupportClassifierOutput"):
        ask(known(**stages), relied=tuple(stages))


@pytest.mark.parametrize("change, offers", [
    (dict(tensions=[T("application", "localized", A)]), False),
    (dict(tensions=[T("application", "whole_competency")]), False),
    (dict(revision=ctx(M("application", "localized", A))), False),
    (dict(tensions=[T("mastery", "localized", A)]), True),       # l'application elle-même n'est pas contredite
    (dict(tensions=[T("application", "localized", DD)]), True)])  # fragilité d'une autre capacité
def test_a_weakened_neighbour_is_withdrawn_by_the_existing_safety_rules(change, offers):
    _, payload, _, _ = ask(known(C8_A="application", **change))
    assert (list(offered(payload)) == ["C8_A@r1"]) is offers


def test_a_stale_profile_offers_no_neighbour():
    result, payload, _, _ = ask(known(C8_A="application"), stale=True)
    assert offered(payload) == {} and result.neutral_reason == guidance.STALE_PROFILE


def test_without_neighbour_the_model_receives_exactly_what_it_received_before():
    unknown = ask()[1]
    assert unknown == ask(known("C6", C6_C="application"))[1]
    assert [set(c) for c in unknown["catalogue"]["competencies"]] == [
        {"role", "competency_code", "label", "central_question", "scope_mode", "capabilities"}]


def test_a_neighbour_says_nothing_about_the_requested_capability():
    with pytest.raises(GuidanceUnavailable, match="InvalidSupportClassifierOutput"):
        ask(known(C8_A="mastery"), relied=("C8_A", "C8_C"))


def test_only_the_target_competency_has_neighbours():
    """Ni la compétence support, ni une compétence hors demande, ni le profil complet."""
    _, payload, reads, _ = ask(known("C6", C6_A="application", C6_C="application"), known(C8_A="application"),
                               known("C12", C12_B="application"), on=("C8_C", "C6_C"))
    assert offered(payload) == {"C8_A@r1": list(DCA)} and reads == [("C8", "C6")]
    assert "C6_A" not in json.dumps(payload) and "C12_B" not in json.dumps(payload)


def test_a_neighbour_is_never_a_bridge():
    with pytest.raises(GuidanceUnavailable, match="InvalidSupportClassifierOutput"):
        ask(known(C8_A="application"), bridged=("C8_A",))


def test_a_capability_of_the_request_is_never_its_own_neighbour():
    _, payload, _, _ = ask(known(C8_A="application", C8_B="application"), on=("C8_A", "C8_C"))
    assert offered(payload) == {"C8_B@r1": list(DCA)}


def _neighbour_context(st, *ids, code="C8"):
    chosen = focus(cf(code, *ids))
    baseline = build_assumption_baseline(state=st, focus=chosen)
    return build_pedagogical_response_context(focus=chosen, plan=build_safe_assumption_plan(baseline=baseline, state=st))


def test_the_preflight_refuses_a_neighbour_context_that_does_not_match_the_request():
    st = state(known(C8_A="application"))
    base = {**inputs(), "context": _neighbour_context(st, C)}
    accepted = prepare_support_planning(**base, neighbours=_neighbour_context(st, A, B, DD))
    assert [n.definition_id for n in accepted.catalogue.competencies[0].neighbours] == [A]
    other_run = state(dataclasses.replace(known(C8_A="application"), active_inference_run_id=uid("autre")))
    for wrong in (_neighbour_context(st, A, C), _neighbour_context(other_run, A), _neighbour_context(st),
                  _neighbour_context(state(known("C6", C6_A="application")), d("C6_A"), code="C6"),
                  context(status="neutral"), context(part("target", "C8", ("C8_A", DCA)), [part("supporting", "C9", stages=D)])):
        with pytest.raises(IncompatibleSupportPlanInputs, match="neighbours"):
            prepare_support_planning(**base, neighbours=wrong)
    with pytest.raises(InvalidSupportPlanArgument):
        prepare_support_planning(**base, neighbours="C8_A")


def test_the_focus_the_context_and_the_bridges_are_untouched_by_neighbours():
    st = state(known(C8_A="application"))
    base = {**inputs(), "context": _neighbour_context(st, C)}
    extra = {"neighbours": _neighbour_context(st, A, B, DD)}
    without, with_ = prepare_support_planning(**base), prepare_support_planning(**base, **extra)
    [left], [right] = without.catalogue.competencies, with_.catalogue.competencies
    assert dataclasses.replace(right, neighbours=()) == left and without.segments == with_.segments
    with pytest.raises(InvalidSupportPlanProposal, match="jamais un pont"):
        validate_support_plan_proposal(proposal(sp(bridges=[ref("C8", "C8_A@r1")])), **base, **extra)
    plan = validate_support_plan_proposal(proposal(sp(assumptions=[ref("C8", "C8_A@r1")])), **base, **extra)
    [assumption] = project_support_plan(plan, catalogue=with_.catalogue).segments[0].relevant_safe_assumptions
    assert assumption.neighbour is True
    with pytest.raises(IncompatibleSupportPlanInputs):  # jamais projeté contre un catalogue sans voisin
        project_support_plan(plan, catalogue=without.catalogue)


# --------------------------------------------------------------------------
# B et D. Appliquer, rappeler, expliquer
# --------------------------------------------------------------------------

def _case(top, relied, bridged):
    return ask(known("C6", C6_C=top), on=("C6_C",), relied=relied, bridged=bridged)[0].instructions


def test_an_acquired_notion_is_applied_not_taught_again():
    text = _case("application", ("C6_C",), ())
    assert section(text, RELIED) == [LABEL["C6_C"]] and EXPLAINED not in text and RECALLED not in text
    assert "montrer comment le mécanisme déjà acquis joue dans ce cas, sans le réenseigner" in text
    assert "expliquer le mécanisme" not in text  # la contradiction relevée sur G-02


def test_an_acquired_notion_also_declared_as_a_bridge_is_only_recalled():
    """T-Q-02, T-Q-05, T-Q-07 : le doublon ne produit plus deux ordres contraires."""
    text = _case("application", ("C6_C",), ("C6_C",))
    assert section(text, RECALLED) == [LABEL["C6_C"]] and RELIED not in text and EXPLAINED not in text
    assert "reprendre le mécanisme depuis le début si l'utilisateur le demande, sinon le rappeler brièvement" in text


def test_an_explicit_request_to_start_again_is_a_full_explanation():
    text = _case("application", (), ("C6_C",))
    assert section(text, EXPLAINED) == [LABEL["C6_C"]] and RELIED not in text and RECALLED not in text
    assert "À faire dans la réponse : expliquer le mécanisme." in text


def test_a_notion_only_understood_is_never_shortened():
    for relied, bridged in ((("C6_C",), ("C6_C",)), ((), ("C6_C",))):
        text = _case("comprehension", relied, bridged)
        assert section(text, EXPLAINED) == [LABEL["C6_C"]] and RECALLED not in text
        assert "À faire dans la réponse : expliquer le mécanisme." in text
    assert "À faire dans la réponse : expliquer le mécanisme." in _case("comprehension", ("C6_C",), ())


def test_a_notion_is_listed_once_whatever_the_plan():
    st = known("C6", C6_B="application", C6_C="application")
    for relied in ((), ("C6_B",), ("C6_C",), ("C6_B", "C6_C")):
        for bridged in ((), ("C6_B",), ("C6_C",), ("C6_B", "C6_C")):
            text = ask(st, on=("C6_B", "C6_C"), relied=relied, bridged=bridged)[0].instructions
            listed = [label for title in (RELIED, RECALLED, EXPLAINED, NEIGHBOUR_LIST) for label in section(text, title)]
            assert sorted(listed) == sorted(LABEL[c] for c in {*relied, *bridged}), (relied, bridged)


# --------------------------------------------------------------------------
# C. Indice, accompagnement guidé, réponse directe
# --------------------------------------------------------------------------

WORK = ("explain_mechanism", "interpret_evidence", "form_conclusion")
HINT, METHOD, DIRECT = "donne un indice bref", "présente ou construis avec lui la méthode", "Réponds directement et complètement"


def _guided(allocations, bridged=(), help_form="guided"):
    return ask(intent=GUIDE, operations=tuple(allocations), allocations=allocations, bridged=bridged,
               help_form=help_form)[0].instructions


def test_hint_guided_help_and_direct_answer_give_three_different_instructions():
    hint = _guided({"select_relevant_information": "oryx", **dict.fromkeys(WORK, "user_reserved")}, help_form="hint")
    guided = _guided({"explain_mechanism": "oryx", "interpret_evidence": "user_reserved", "form_conclusion": "user_reserved"},
                     ("C8_C",))
    direct = ask(operations=WORK, bridged=("C8_C",))[0].instructions
    for text, wanted in ((hint, HINT), (guided, METHOD), (direct, DIRECT)):
        assert [m for m in (HINT, METHOD, DIRECT) if m in text] == [wanted]
    assert "expliquer le mécanisme" in guided.split("À faire dans la réponse")[1].split("\n")[0]
    assert "sans dérouler la méthode, sans résoudre" in hint and "À laisser à l'utilisateur" not in direct
    for text in (hint, guided):  # jamais une aide retenue
        assert "la réponse, donne-la" in text


def test_a_hint_never_asks_to_explain_what_the_user_wants_to_find():
    text = _guided({"explain_mechanism": "user_reserved", "form_conclusion": "user_reserved"}, ("C8_C",), "hint")
    assert HINT in text and section(text, ORIENTED) == [LABEL["C8_C"]] and EXPLAINED not in text


def test_an_acquired_notion_never_reduces_a_guided_request_to_a_hint():
    """F-Q-45, F-Q-48 : tout est réservé, la notion est acquise, donc sans pont. Le rendu déduisait un indice."""
    allocations = {"compare": "user_reserved", "form_conclusion": "user_reserved"}
    acquired = dict(relied=("C6_C",), on=("C6_C",), intent=GUIDE, operations=tuple(allocations), allocations=allocations,
                    help_form="guided")
    for stage in ("application", "comprehension"):
        text = ask(known("C6", C6_C=stage), **acquired)[0].instructions
        assert METHOD in text and "seulement une piste" not in text and "sans dérouler la méthode" not in text
        assert section(text, RELIED) == [LABEL["C6_C"]] and EXPLAINED not in text and RECALLED not in text
        assert "À laisser à l'utilisateur, sans le faire à sa place : comparer ; conclure." in text
    # Même plan, notion acquise ou non, avec ou sans pont : seule la forme déclarée change l'aide.
    for bridged in ((), ("C8_C",)):
        assert METHOD in _guided(allocations, bridged) and HINT in _guided(allocations, bridged, help_form="hint")


def test_a_hint_orients_towards_a_bridge_without_explaining_it():
    text = _guided({"calculate": "user_reserved", "form_conclusion": "user_reserved"}, ("C8_C",), help_form="hint")
    assert HINT in text and section(text, ORIENTED) == [LABEL["C8_C"]] and EXPLAINED not in text


@pytest.mark.parametrize("allocations", [
    {"apply_procedure": "oryx", "form_conclusion": "user_reserved"},
    {"explain_mechanism": "oryx", "form_conclusion": "user_reserved"}])
def test_a_hint_that_hands_over_the_method_contradicts_itself_and_is_refused(allocations):
    with pytest.raises(GuidanceUnavailable, match="InvalidSupportClassifierOutput"):
        _guided(allocations, help_form="hint")
    assert METHOD in _guided(allocations)


@pytest.mark.parametrize("intent, help_form", [(GUIDE, None), (GUIDE, "indice"), (GUIDE, True), ("unspecified", "guided"),
                                               ("direct_answer_requested", "hint")])
def test_the_form_of_the_help_is_due_when_guiding_and_only_then(intent, help_form):
    who = {"form_conclusion": "user_reserved" if intent == GUIDE else "oryx"}
    with pytest.raises(GuidanceUnavailable, match="InvalidSupportClassifierOutput"):
        ask(intent=intent, operations=tuple(who), allocations=who, help_form=help_form)


def test_a_conclusion_given_to_oryx_is_not_forbidden_two_lines_above():
    text = _guided({"calculate": "user_reserved", "form_conclusion": "oryx"})
    assert METHOD in text and "sans livrer la conclusion" not in text and "dégager ce que l'analyse établit" in text
    assert "sans livrer la conclusion" in _guided({"calculate": "user_reserved"})


def _parts(*parts):
    """Consignes de plusieurs parties : (posture, forme, répartition)."""
    return guidance._render(SupportGenerationProjection(
        schema_version="s", policy_version="p", request_status="task_requested", segments=tuple(SegmentSupportProjection(
            segment_index=i, source_excerpt="x", posture=posture, help_form=form, relevant_safe_assumptions=(),
            conceptual_bridges=(), operation_allocations=tuple(
                PlannedOperationAllocation(operation=o, allocation=a) for o, a in who.items()))
            for i, (posture, form, who) in enumerate(parts))))


KEPT = {"form_conclusion": "user_reserved"}
SCOPE = "L'utilisateur garde la conclusion demandée dans cette partie."
OPENINGS = {"hint": HINT, "guided": METHOD}


def _split(text):
    return text.split("Pour la partie ")[1:]


@pytest.mark.parametrize("first", [("co_reason", None, {"calculate": "joint", "construct_reasoning": "joint"}),
                                   ("guide", "guided", {"apply_procedure": "oryx", "calculate": "user_reserved"})])
def test_a_reserved_conclusion_split_from_its_task_still_applies_to_the_same_object(first):
    """F-Q-43 : même coupée en deux, la démarche reste due, sans « seulement une piste », et la conclusion reste à l'utilisateur."""
    text = _parts(first, ("guide", "guided", KEPT))
    before, last = _split(text)
    assert before == _split(_parts(first, ("explain", None, {})))[0]  # l'aide de la première partie n'est pas touchée
    assert SCOPE in last and "L'aide prévue pour la partie 1 reste entière" in last and HINT not in text
    assert "Si la partie 1 porte sur le même objet, n'y formule pas non plus cette conclusion" in last
    assert "À laisser à l'utilisateur, sans le faire à sa place : conclure." in last


@pytest.mark.parametrize("form", ["hint", "guided"])
@pytest.mark.parametrize("posture, who", [("co_reason", {"interpret_evidence": "joint", "form_conclusion": "oryx"}),
                                         ("co_reason", {"form_conclusion": "joint"}),
                                         ("guide", {"interpret_evidence": "user_reserved", "form_conclusion": "oryx"})])
def test_a_conclusion_given_on_alpha_survives_the_one_kept_on_beta(posture, who, form):
    """Contre-épreuve de l'audit : conclusion demandée sur Alpha, aide pour conclure seul sur Beta."""
    alpha, beta = _split(_parts((posture, "guided" if posture == "guide" else None, who), ("guide", form, KEPT)))
    assert "dégager ce que l'analyse établit" in alpha and "sans livrer la conclusion" not in alpha
    assert OPENINGS[form] in beta and SCOPE not in beta and "partie 1" not in beta and "parties précédentes" not in beta


@pytest.mark.parametrize("form", ["hint", "guided"])
@pytest.mark.parametrize("first", [("co_reason", None, {"interpret_evidence": "joint"}), ("guide", "guided", {"interpret_evidence": "user_reserved"})])
def test_two_objects_keep_their_own_help_even_when_nobody_was_told_to_conclude_on_the_first(first, form):
    """Le plan ne dit pas si l'objet est le même : la forme demandée reste, et la réserve exclut elle-même un autre objet."""
    _, beta = _split(_parts(first, ("guide", form, KEPT)))
    assert OPENINGS[form] in beta and OPENINGS["guided" if form == "hint" else "hint"] not in beta
    assert "si elle porte sur un autre objet, cette réserve ne la concerne pas" in beta


def _two_requests(*segments):
    """Consignes de deux demandes, toute la chaîne comprise : (extrait, intention, posture, forme, répartition)."""
    def backend(answer):
        return type("Backend", (), {"complete": staticmethod(lambda **_: json.dumps(answer, ensure_ascii=False))})()

    result = prepare_guidance_from(Reads(), user_id="u", message=" ".join(s[0] for s in segments), backends=GuidanceBackends(
        task=backend({"schema_version": "interaction-task-profile-v2", "policy_version": "task-policy-2", "request_status": "task_requested",
                      "segments": [{"source_excerpt": excerpt, "explicit_intent": intent, "cognitive_operations": list(who),
                                    "requested_operations": [], "task_characteristics": []} for excerpt, intent, _, who in segments]}),
        focus=backend({"schema_version": "interaction-focus-v1", "policy_version": "focus-policy-1", "resolution_status": "resolved",
                       "target": reference("C8_C")[0], "supporting": []}),
        support=backend({"schema_version": "interaction-support-plan-v2", "policy_version": "support-policy-4",
                         "segments": [{"segment_index": i, "help_form": form, "relevant_safe_assumptions": [], "conceptual_bridges": [],
                                       "operation_allocations": [{"operation": o, "allocation": a} for o, a in who.items()]}
                                      for i, (_, _, form, who) in enumerate(segments)]})))
    return _split(result.instructions)


def test_the_audit_message_through_the_whole_chain():
    alpha, beta = _two_requests(
        ("Analysons ensemble le cash-flow d'Alpha et donne-moi ta conclusion.", "joint_reasoning_requested", None,
         {"interpret_evidence": "joint", "form_conclusion": "oryx"}),
        ("Ensuite, donne-moi un simple indice pour que je conclue seul sur la dette de Beta.", "reasoning_reserved_for_user", "hint", KEPT))
    assert "dégager ce que l'analyse établit" in alpha and "À laisser à l'utilisateur" not in alpha
    assert HINT in beta and "À laisser à l'utilisateur, sans le faire à sa place : conclure." in beta
    assert SCOPE not in beta and "partie 1" not in beta


def test_the_scope_names_only_the_part_just_before():
    """Alpha conclue par Oryx, puis Beta construite ensemble, puis la conclusion sur Beta gardée."""
    alpha, beta, last = _split(_parts(("co_reason", None, {"compare": "joint", "form_conclusion": "oryx"}), ("co_reason", None, {"calculate": "joint"}),
                                      ("guide", "guided", KEPT)))
    assert "partie 2" in last and "partie 1" not in last and SCOPE not in alpha + beta


@pytest.mark.parametrize("first", [("explain", None, {"explain_mechanism": "oryx"}), ("challenge", None, {"stress_test": "oryx"}),
                                   ("guide", "hint", KEPT)])
def test_no_scope_after_a_direct_answer_a_challenge_or_another_kept_conclusion(first):
    text = _parts(first, ("guide", "hint", KEPT))
    assert HINT in _split(text)[1] and SCOPE not in text


def test_a_reserve_never_reaches_the_part_that_follows():
    assert SCOPE not in _parts(("guide", "hint", KEPT), ("co_reason", None, {"calculate": "joint", "form_conclusion": "joint"}))


# --------------------------------------------------------------------------
# E. Neutralité de Coach
# --------------------------------------------------------------------------

DECISIONS = ("acheter", "vendre", "réduire", "conserver", "renforcer")


def test_coach_no_longer_reduces_a_sale_to_yes_or_no():
    prompt = build_system_prompt("", "")
    assert "cassée, oui ou non" not in prompt
    assert ("qu'est-ce qui a changé dans la thèse, la valorisation, le risque ou le rôle de la position dans le "
            "portefeuille ?") in prompt


@pytest.mark.parametrize("level", ["debutant", "avance"])
def test_coach_is_neutral_on_every_decision_and_still_answers(level):
    prompt = COACH.build_system(None, level)
    [rule] = [line for line in prompt.splitlines() if line.startswith("DÉCISION SUR UNE POSITION")]
    [scope] = [line for line in prompt.splitlines() if line.startswith("Tu ne donnes aucune recommandation")]
    assert all(word in rule and word in scope for word in DECISIONS)
    for fragment in ("tu ne la détermines jamais", "pas de recommandation conditionnelle",
                     "y compris conserver ou ne rien faire", "Ne te contente pas de refuser",
                     "affaiblie, confirmée ou devenue incertaine"):
        assert fragment in prompt, fragment
    assert "« si…, vends / conserve / réduis »" in COACH.articulation and "n'est pas un refus" in COACH.articulation


def test_oryx_never_receives_the_order_to_conclude_but_the_user_may():
    text = ask(operations=("form_conclusion",))[0].instructions
    assert ("À faire dans la réponse : dégager ce que l'analyse établit et ce qui reste incertain, même quand des données "
            "manquent, sans trancher") in text
    assert "À laisser à l'utilisateur, sans le faire à sa place : conclure." in _guided({"form_conclusion": "user_reserved"})
