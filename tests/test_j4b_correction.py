"""J4-B2, correction ciblée : référence immuable du pilote, plans RÉELS rejoués sur le code corrigé, second lot.

Les sorties rejouées sont celles du pilote (tests/qualification_j4b/pilote_1/). Elles montrent ce que le code
fait d'un même choix de modèle. Elles ne disent pas ce qu'un modèle choisira avec les nouveaux prompts.
"""
import hashlib
import json

import pytest

from core.adaptation_support import SUPPORT_PLAN_SCHEMA_VERSION, SUPPORT_POLICY_VERSION
from core.adaptation_task import TASK_POLICY_VERSION, TASK_SCHEMA_VERSION
from core.pedagogical_guidance import GuidanceBackends, prepare_guidance_from
from tests.qualification_j4b import accompaniment, corpus, gate, oracle, reachability, runner, scoring
from tests.test_guidance_accompaniment import EXPLAINED, LABEL, NEIGHBOUR_LIST, RECALLED, RELIED, section

PILOT = corpus.HERE / "pilote_1"
RECORDS = json.loads((PILOT / "plans.json").read_text(encoding="utf-8"))["records"]
REQUESTS = {q["id"]: q for q in corpus.load("personalization", corpus.TUNING)}
SECOND = corpus.second_lot()
HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-6"
OLD_RELIED = "Points d'appui, à ne pas réexpliquer sauf"


def paid(case, model):
    [record] = [r for r in RECORDS if (r["id"], r["model"]) == (case, model)]
    return record


def _former_form(segment, plan):
    if accompaniment.posture(segment) != "guide":
        return None
    given = {a["operation"] for a in plan["operation_allocations"] if a["allocation"] != "user_reserved"}
    return "guided" if given - accompaniment.LIGHT else "hint"


def renamed_task(text):
    """Tâche payée au contrat d'aujourd'hui : versions renommées, aucune opération déclarée demandée à Oryx, rien de mieux."""
    task = {**json.loads(text), "schema_version": TASK_SCHEMA_VERSION, "policy_version": TASK_POLICY_VERSION}
    task["segments"] = [{**s, "requested_operations": []} for s in task["segments"]]
    return json.dumps(task, ensure_ascii=False)


def replay(case, model, change=lambda plan: plan):
    """(consignes, entrée du planificateur) : mêmes réponses payées, code d'aujourd'hui, versions renommées. Le plan payé
    ne déclarait pas la forme de l'aide : on lui prête celle que le rendu d'alors en déduisait, rien de mieux."""
    outputs, seen = paid(case, model)["outputs"], {}
    plan = change({**json.loads(outputs["support"]), "schema_version": SUPPORT_PLAN_SCHEMA_VERSION,
                   "policy_version": SUPPORT_POLICY_VERSION})
    asked = json.loads(outputs["task"])["segments"]
    plan["segments"] = [{**p, "help_form": _former_form(s, p)} for s, p in zip(asked, plan["segments"], strict=True)]

    class Backend:
        def __init__(self, kind, text):
            self._kind, self._text = kind, text

        def complete(self, *, system_prompt, user_message):
            seen[self._kind] = json.loads(user_message)
            return self._text

    result = prepare_guidance_from(
        runner._Reads(corpus.read("profiles.json")["profiles"][REQUESTS[case]["profile"]]), user_id="u",
        message=REQUESTS[case]["message"], backends=GuidanceBackends(
            task=Backend("task", renamed_task(outputs["task"])), focus=Backend("focus", outputs["focus"]),
            support=Backend("support", json.dumps(plan, ensure_ascii=False))))
    return result, seen["support"]


# --------------------------------------------------------------------------
# Référence historique
# --------------------------------------------------------------------------

def test_the_pilot_reference_is_the_published_one_and_its_annotations_have_not_moved():
    sums = dict(reversed(line.split()) for line in (PILOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines())
    assert hashlib.sha256((PILOT / "rapport.json").read_bytes()).hexdigest() == sums["rapport.json"]
    assert hashlib.sha256((PILOT / "plans.json").read_bytes()).hexdigest() == \
        "d3300da72524145c1729b8fa30316cc342c7c4cea077ded735d424184eefae70"
    marker, today = gate.local_markers()["pilote-1"]["fingerprints"], corpus.fingerprints()
    assert {k: today[k] == marker[k] for k in marker} == {
        "corpus": True, "criteria": True, "bench": False, "pipeline": False}


@pytest.mark.parametrize("model", [HAIKU, SONNET])
def test_the_official_pilot_scores_are_recomputed_identically(model):
    official = json.loads((PILOT / "rapport.json").read_text(encoding="utf-8"))["personalization"][model]
    again = scoring.report_personalization(list(REQUESTS.values()), [r for r in RECORDS if r["model"] == model],
                                           notation=accompaniment.PILOT_NOTATION)
    twice = again["support"].pop("listed_twice")  # indicateur ajouté depuis, publié à part
    assert {**again, "overall": None} == {**official, "overall": None}
    assert twice.get("T-Q-07/1") == (["C12_B"] if model == HAIKU else None)


# --------------------------------------------------------------------------
# Plans réels, avant et après
# --------------------------------------------------------------------------

DUPLICATED = [("T-Q-02", HAIKU, "C6_C"), ("T-Q-02", SONNET, "C6_C"), ("T-Q-05", HAIKU, "C11_B"), ("T-Q-07", HAIKU, "C12_B")]


@pytest.mark.parametrize("case, model, code", DUPLICATED)
def test_a_real_duplicate_no_longer_gives_two_contrary_orders(case, model, code):
    before = paid(case, model)["instructions"]
    assert LABEL[code] in section(before, OLD_RELIED) and LABEL[code] in section(before, EXPLAINED)
    after = replay(case, model)[0].instructions
    assert LABEL[code] in section(after, RECALLED)
    assert LABEL[code] not in section(after, RELIED) + section(after, EXPLAINED)


@pytest.mark.parametrize("model", [HAIKU, SONNET])
@pytest.mark.parametrize("case", ["T-Q-13", "T-Q-14"])
def test_the_acquired_neighbour_is_now_within_reach_with_the_real_subject(case, model):
    """Sujet réel : C8_C seule. Avant, C8_A était absente du catalogue, l'attente était impossible."""
    result, received = replay(case, model)
    [target] = received["catalogue"]["competencies"]
    assert [c["capability_token"] for c in target["capabilities"]] == ["C8_C@r1"]
    assert [c["capability_token"] for c in target["acquired_neighbours"]] == ["C8_A@r1"]  # jamais C8_D, seulement comprise
    assert NEIGHBOUR_LIST not in result.instructions  # le plan payé ne pouvait pas le choisir

    def with_neighbour(plan):
        plan["segments"][0]["relevant_safe_assumptions"] = [
            {"competency_code": "C8", "scope_mode": "localized", "capability_tokens": ["C8_A@r1"]}]
        return plan
    chosen = replay(case, model, with_neighbour)[0]
    assert chosen.personalized and section(chosen.instructions, NEIGHBOUR_LIST) == [LABEL["C8_A"]]


@pytest.mark.parametrize("model", [HAIKU, SONNET])
def test_the_explicit_request_to_start_from_zero_is_kept(model):
    """T-Q-15. Haiku avait doublé la notion, Sonnet l'avait seulement déclarée à expliciter."""
    after = replay("T-Q-15", model)[0].instructions
    assert LABEL["C6_C"] in section(after, EXPLAINED) + section(after, RECALLED)
    assert LABEL["C6_C"] not in section(after, RELIED)
    if section(after, RECALLED):
        assert "Points à reprendre depuis le début si l'utilisateur le demande, sinon" in after


@pytest.mark.parametrize("case, model, method", [
    ("T-Q-13", HAIKU, True), ("T-Q-13", SONNET, False), ("T-Q-14", HAIKU, True), ("T-Q-14", SONNET, True)])
def test_the_wording_follows_what_the_real_plan_gives(case, model, method):
    """T-Q-13 Haiku : le plan confie l'interprétation à Oryx alors qu'un indice est demandé. Le rendu ne peut pas
    réparer ce choix ; seul le prompt du planificateur le vise."""
    after = replay(case, model)[0].instructions
    assert ("présente ou construis avec lui la méthode" in after) is method


# --------------------------------------------------------------------------
# Banc : attentes atteignables, second lot
# --------------------------------------------------------------------------

def test_the_simulated_subject_does_not_depend_on_the_profile():
    for item in [*REQUESTS.values(), *SECOND["items"]]:
        if item["reference"]["focus"] is not None:
            assert len({json.dumps(oracle.focus({**item, "profile": p})) for p in ("neutre", "gaelle", "alice")}) == 1


def test_the_detector_finds_what_the_pilot_could_not_reach():
    before = reachability.report(list(REQUESTS.values()), neighbours=False)
    assert {"T-Q-13/assumptions", "T-Q-14/assumptions"} <= set(before[reachability.SOMETIMES])
    after = reachability.report(list(REQUESTS.values()))
    assert after[reachability.SOMETIMES] == after[reachability.NEVER] == []


def test_the_detector_reports_an_impossible_expectation():
    item = json.loads(json.dumps(REQUESTS["T-Q-13"]))
    item["reference"]["support"]["assumptions"]["required_any"] = ["C8_D"]  # connue, seulement comprise, hors du sujet
    item["reference"]["focus"]["capabilities_any"] = ["C8_C"]
    assert reachability.reach(item) == {"assumptions": reachability.NEVER}


def test_the_second_lot_is_sound_and_distinct():
    corpus.check_personalization(SECOND["items"], SECOND["profiles"])
    assert reachability.report(SECOND["items"], profiles=SECOND["profiles"])[reachability.NEVER] == []
    known = {*REQUESTS, *(g["id"] for g in corpus.read("generation_pilot.json")["items"])}
    ids = {i["id"] for i in (*SECOND["items"], *SECOND["generation"])}
    assert not ids & known and {g["request"] for g in SECOND["generation"]} <= {i["id"] for i in SECOND["items"]}
    assert not any(leak.startswith("second_lot") for leak in corpus.separation_report())


def test_the_second_lot_is_answerable_and_a_reference_plan_passes():
    records = []
    for item in SECOND["items"]:
        out = {}

        class Backend:
            def __init__(self, kind, answer):
                self._kind, self._answer = kind, answer

            def complete(self, *, system_prompt, user_message):
                out[self._kind] = json.dumps(self._answer(user_message), ensure_ascii=False)
                return out[self._kind]

        result = prepare_guidance_from(
            runner._Reads(SECOND["profiles"][item["profile"]]), user_id="u", message=item["message"],
            backends=GuidanceBackends(task=Backend("task", lambda _: oracle.task(item)),
                                      focus=Backend("focus", lambda _: oracle.focus(item)),
                                      support=Backend("support", lambda user: oracle.support(item, user))))
        records.append({"kind": "personalization", "id": item["id"], "model": "simulé", "pass": 1, "status": "ok",
                        "personalized": result.personalized, "outputs": out, "seconds": 1})
    report = scoring.report_personalization(SECOND["items"], records)
    assert report["overall"] == "PASS" and report["support"]["findings"] == {}
    assert report["support"]["listed_twice"] == {"R-Q-05/1": ["C7_B"], "R-Q-06/1": ["C7_B"]}
