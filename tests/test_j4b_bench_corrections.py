"""J4-B3-D : notation 3 du banc et fiches de lecture complètes. Hors ligne, plans SIMULÉS sur les demandes déjà passées."""
import json

import pytest

from tests.qualification_j4b import accompaniment, corpus, requalification, runner, scoring, verify
from tests.qualification_j4b.final import lot, phase_1a

CASES, ASKED = lot.load()
ITEMS, PLAN = {q["id"]: q for q in ASKED}, lot.draft()
FACTS = lot.portfolio(CASES, PLAN)
GUIDE, ME, YOU, BOTH = "reasoning_reserved_for_user", "oryx", "user_reserved", "joint"
BEFORE, NOW = accompaniment.REQUALIFICATION_NOTATION, accompaniment.CURRENT_NOTATION


def plan(allocations, form=None, assumed=(), bridged=()):
    ref = lambda codes: [{"competency_code": c.split("_")[0], "scope_mode": "localized", "capability_tokens": [f"{c}@r1"]}  # noqa: E731
                         for c in codes]
    made = {"segment_index": 0, "relevant_safe_assumptions": ref(assumed), "conceptual_bridges": ref(bridged),
            "operation_allocations": [{"operation": o, "allocation": a} for o, a in allocations.items()]}
    return made if form is None else {**made, "help_form": form}


def judged(case, *plans, notation=NOW, intents=None):
    """Banc et vérificateur indépendant, qui doivent s'accorder sur chaque dimension."""
    item = ITEMS[case]
    segments = [{"explicit_intent": i, "cognitive_operations": [a["operation"] for a in p["operation_allocations"]]}
                for p, i in zip(plans, intents or [GUIDE] * len(plans), strict=True)]
    found = accompaniment.judge(item, segments, list(plans), notation=notation)
    again = verify.accompanied(item["reference"]["support"], item["profile"] != "neutre", item["reference"]["personalized"] is False,
                               {"task": json.dumps({"segments": segments}), "support": json.dumps({"segments": plans})},
                               verify.mastered(corpus.profiles(), item), notation)
    assert again == {k: found[k] for k in again} and {k for k in accompaniment.DIMENSIONS if found[k] is not None} <= set(again)
    return found


# --------------------------------------------------------------------------
# F-Q-38, F-Q-47 : une opération de repérage peut être ce que la personne garde
# --------------------------------------------------------------------------

@pytest.mark.parametrize("case", ["F-Q-38", "F-Q-47"])
def test_a_hint_made_of_orientation_only_is_accepted(case):
    kept = {"select_relevant_information": YOU}
    assert judged(case, plan(kept), notation=BEFORE)["request"] is False  # le défaut : aucune répartition n'était acceptable
    assert judged(case, plan(kept))["request"] is True
    assert judged(case, plan(kept, "hint"))["request"] is True


@pytest.mark.parametrize("case", ["F-Q-38", "F-Q-47"])
@pytest.mark.parametrize("allocations, form, extra", [
    ({"select_relevant_information": ME}, None, {}),                                # rien n'est laissé
    ({"select_relevant_information": YOU, "explain_mechanism": ME}, None, {}),      # la réponse est livrée
    ({"select_relevant_information": YOU, "construct_reasoning": BOTH}, "hint", {}),
    ({"construct_reasoning": YOU}, "guided", {})])                                  # accompagnement quand un indice est demandé
def test_a_plan_that_is_not_a_hint_stays_refused(case, allocations, form, extra):
    assert judged(case, plan(allocations, form, **extra))["request"] is False


# --------------------------------------------------------------------------
# F-Q-45, F-Q-48 : la forme déclarée fait foi, un ancien plan ne gagne rien
# --------------------------------------------------------------------------

@pytest.mark.parametrize("case", ["F-Q-45", "F-Q-48"])
def test_guided_help_must_be_declared_as_such(case):
    kept = {"interpret_evidence": YOU, "form_conclusion": YOU}
    assert [judged(case, plan(kept, form))["request"] for form in (None, "hint", "guided")] == [False, False, True]
    assert judged(case, plan({**kept, "form_conclusion": ME}, "guided"))["request"] is False  # conclusion livrée


# --------------------------------------------------------------------------
# F-Q-43 : un découpage différent est une erreur, pas cinq
# --------------------------------------------------------------------------

def test_a_different_segmentation_is_one_error_and_the_rest_is_judged_for_itself():
    ref = ITEMS["F-Q-43"]["reference"]["support"]
    needed = next(c for c in ref["assumptions"]["required_any"] if "_" in c)
    first, last = plan({"construct_reasoning": BOTH}, assumed=[needed]), plan({"form_conclusion": YOU}, "hint")
    split = dict(intents=["joint_reasoning_requested", GUIDE])
    before = judged("F-Q-43", first, last, notation=BEFORE, **split)
    assert before["findings"] == ["no_usable_plan"] and before["acquired"] is before["assumptions"] is False
    now = judged("F-Q-43", first, last, **split)
    assert now["findings"] == ["segmentation"] and now["request"] is now["support"] is now["strict"] is False  # aucune indulgence
    assert now["acquired"] is now["assumptions"] is True
    # Une vraie faute reste vue malgré le découpage.
    ignored = judged("F-Q-43", plan({"construct_reasoning": BOTH}), last, **split)
    assert ignored["findings"] == ["segmentation", "acquired_ignored"] and ignored["acquired"] is False


def test_an_absent_or_empty_plan_is_still_wrong_everywhere():
    for segments, plans in ((None, None), ([], [])):
        found = accompaniment.judge(ITEMS["F-Q-43"], segments, plans)
        assert found["findings"] == ["no_usable_plan"] and not any(found[d] for d in accompaniment.DIMENSIONS)


# --------------------------------------------------------------------------
# Guidage strict, et demandes où un indice convient aussi
# --------------------------------------------------------------------------

def _records(form):
    made = []
    for q in ASKED:
        ref = q["reference"]["support"]
        if ref is None or ref["segments"][0]["forms"][0] != "guided" or len(ref["segments"]) != 1:
            continue
        kept = {o: YOU for o in ref["segments"][0]["answer_operations"]}
        outputs = {"task": {"request_status": "task_requested", "segments": [{"explicit_intent": GUIDE, "cognitive_operations": list(kept)}]},
                   "focus": {"resolution_status": "unresolved", "target": None, "supporting": []}, "support": {"segments": [plan(kept, form)]}}
        made.append({"kind": "personalization", "id": q["id"], "pass": 1, "status": "ok", "personalized": False, "seconds": 1,
                     "outputs": {k: json.dumps(v) for k, v in outputs.items()}})
    return made


def test_strict_guidance_is_measured_apart_from_requests_that_admit_a_hint():
    plan_of = lot.controls(ASKED, corpus.profiles())
    rows = {form: requalification.measures(ASKED, _records(form), plan_of) for form in ("guided", "hint")}
    strict, either = (set(rows["guided"][k]["cases"]) for k in ("guided_strict", "guided_or_hint"))
    assert not strict & either and strict | either == set(rows["guided"]["guided"]["cases"]) and either == {"F-Q-13", "F-Q-30"}
    assert {k: rows["guided"][k]["rate"] for k in ("guided_strict", "guided_or_hint")} == {"guided_strict": 1, "guided_or_hint": 1}
    # Répondre partout par un indice : la mesure stricte tombe à zéro, l'autre ne dit rien.
    assert {k: rows["hint"][k]["rate"] for k in ("guided_strict", "guided_or_hint")} == {"guided_strict": 0, "guided_or_hint": 1}
    assert [rows[f]["guided_or_hint"]["through"] for f in rows] == [{"guided": 2, "hint": 0}, {"guided": 0, "hint": 2}]


def test_no_threshold_is_lowered():
    limits = requalification.PLAN["thresholds"]
    assert (limits["hint"], limits["guided"], limits["neighbours_expected"], limits["direct"]) == (0.80, 0.80, 0.80, 0.80)
    marker = json.loads((corpus.HERE / "campaigns/finale-1A-1.json").read_text(encoding="utf-8"))["fingerprints"]
    today = corpus.fingerprints("1A")
    assert {k: today[k] == marker[k] for k in ("corpus", "criteria", "final")} == {"corpus": True, "criteria": True, "final": True}
    just_below = {**dict.fromkeys(requalification.MEASURES, scoring.rate([True])), "guided_strict": scoring.rate([True] * 7 + [False] * 3)}
    assert requalification.verdicts(just_below)["guided_strict"] == "FAIL"


# --------------------------------------------------------------------------
# Fiches de lecture : tout ce que le générateur a reçu
# --------------------------------------------------------------------------

def _made(item):
    return dict(facts=FACTS, data=PLAN["contexts"]["decryptage"].get(item.get("company")))


def test_the_sheet_shows_every_datum_sent_to_the_generator():
    sheet = phase_1a.reading([], complete=False)["lecture_aveugle.md"]
    for expected in ("10 × 300,00 € = 3 000,00 €", "Valeur totale : 10 000,00 €", "(ALBR)", "Source : Cours synthétiques. Relevé le 24/12/2026 à 09:00 (UTC).",
                     "Aucun historique de poids n'est disponible.", "Croissance CA (CAGR) : 10.0%", "SIGNAUX QUALITÉ COMPTABLE (3 ans)",
                     "FCF vs Résultat net  : divergence négative", "ROIC                 : N/D", "Actif(s) mentionné(s) dans la question : aucun"):
        assert expected in sheet, expected
    for item in PLAN["generation"]:
        system, user = runner.generation_prompt(item, ITEMS[item["request"]], None, **_made(item))
        shown = runner.transmitted(item, ITEMS[item["request"]], **_made(item))
        assert runner.shown(shown) in sheet
        if item["surface"] in ("decryptage", "portfolio"):
            assert shown in system + user and len(shown) > 400  # recopié mot pour mot
            values = PLAN["contexts"]["decryptage"][item["company"]].values() if item["surface"] == "decryptage" else [
                *(v for p in FACTS["positions"] for v in (p["name"], p["sector"], p["ticker"])), *(t["text"] for t in FACTS["theses"])]
            assert all(str(v) in shown for v in values)


def test_a_moved_landmark_is_an_error_not_an_incomplete_sheet(monkeypatch):
    item = next(g for g in PLAN["generation"] if g["surface"] == "decryptage")
    monkeypatch.setattr(runner, "generation_prompt", lambda *a, **k: ("prompt sans repère", "message"))
    with pytest.raises(ValueError):
        runner.transmitted(item, ITEMS[item["request"]], **_made(item))
