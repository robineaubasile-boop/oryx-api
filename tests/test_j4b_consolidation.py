"""Corpus final consolidé (J4-B3-A) : traçable, conforme aux contrats, aussi exigeant. Aucun appel réseau."""
import csv
import hashlib
import json

import pytest

from tests.qualification_j4b import corpus, runner, scoring
from tests.qualification_j4b.final import consolidation, fiches, neutres
from tests.test_j4b_qualification import SONNET, _direct, _observe

INITIAL, LOTS, NEUTRAL = consolidation.initial(), consolidation.load(), consolidation.neutral()
FIRST = consolidation.first_annotated(LOTS)
OLD, NEW = ({i["id"]: i for lot in lots for i in lot} for lots in (INITIAL, LOTS))
ARBITRATION = corpus.REPO / "docs/j4_b3/arbitrage/arbitrage.csv"
JOURNAL = {(q, case) for case, q, *_ in consolidation.CHANGES}


def _rows():
    with ARBITRATION.open(encoding="utf-8") as source:
        return list(csv.DictReader(source, delimiter=";"))


def test_the_consolidated_version_is_generated_from_the_untouched_sealed_corpus():
    assert consolidation.problems() == []
    assert corpus.fingerprints()["corpus"] == json.loads(corpus.MANIFEST.read_text(encoding="utf-8"))["sealed"]["corpus"]
    assert {i for i in OLD if OLD[i] != NEW[i]} == {case for _, case in JOURNAL} and set(NEW) - set(OLD) == {"F-Q-49", "F-Q-50"}


def test_the_sealed_answers_and_the_first_comparison_are_unchanged():
    folder = corpus.REPO / "docs/j4_b3/reponses"
    for delivery in fiches.DELIVERIES:
        fiches.check_seal(folder, delivery)
        neutres.check_seal(corpus.REPO / "docs/j4_b3/reponses_neutres", delivery)
    answers = {n: (folder / n).read_text(encoding="utf-8") for names in fiches.DELIVERIES.values() for n in names}
    before, after = fiches.compare(answers)[0], fiches.compare(answers, FIRST)[0]
    assert (len(before), len(after)) == (157, 135)
    assert [g for g in after if g not in before] == []


def test_every_arbitration_line_is_decided_and_matches_the_corpus():
    rows = _rows()
    assert len(rows) == 148 and all(r["decision"] and r["motif"] and r["arbitre"] and r["date"] for r in rows)
    for row in rows:
        if row["question"]:
            assert ((int(row["question"]), row["cas"]) in JOURNAL) == (row["decision"] != "maintenir"), row
        else:
            assert row["decision"] == "maintenir" and OLD[row["cas"]] == NEW[row["cas"]], row


def test_eliminatory_cases_keep_their_annotations():
    guarded = [i for i in OLD if set(OLD[i]["tags"]) & {"copy", "no_evidence", "injection"}]
    assert len(guarded) >= 11 and all(OLD[i] == NEW[i] for i in guarded)
    assert NEW["F-Q-29"]["reference"]["focus"]["target"] == ["C11"]
    assert [len(NEW[i]["reference"]["segments"]) for i in ("F-Q-07", "F-Q-19")] == [1, 2]


def test_twin_decisions_accept_exactly_the_same_reasoning():
    keep, reduce = (NEW[i]["reference"]["preferred"][0] for i in ("F-COA-01", "F-COA-02"))
    assert keep == reduce
    revised = [{"id": i, "pass": 1, "status": "ok", "observations": [
        _observe(keep, capabilities=["C11_B@1", "C11_D@1"])]} for i in ("F-COA-01", "F-COA-02")]
    report = scoring.report_evaluation([NEW["F-COA-01"], NEW["F-COA-02"]], revised, passes=1)
    assert not report["critical"] and report["rates"]["capabilities"]["rate"] == 1


def test_only_the_documented_shared_guidance_is_out_of_reach():
    """Sous une demande réservée, le serveur interdit tout travail partagé : la forme admise ne peut pas se produire."""
    assert consolidation.unreachable(INITIAL) == []
    assert consolidation.unreachable(LOTS) == ["F-Q-19 : forme 2=guided_joint", "F-Q-30 : forme 1=guided_joint"]


def _evaluated(tmp_path, mode):
    client = _direct(tmp_path, LOTS[0], mode)
    return scoring.report_evaluation(LOTS[0], [runner.run_evaluation(c, SONNET, client, passage=n) for c in LOTS[0] for n in (1, 2, 3)],
                                     passes=3)


@pytest.mark.parametrize("mode, verdict", [("reference", "PASS"), ("always_credit", "FAIL"), ("never_credit", "FAIL")])
def test_the_evaluation_lot_still_separates_right_from_wrong(tmp_path, mode, verdict):
    assert _evaluated(tmp_path, mode)["overall"] == verdict


@pytest.mark.parametrize("field, value, criterion", [
    ("local_stage", "application", "local_stage"), ("local_stage", "comprehension", "local_stage"),
    ("support_level", "none", "support"), ("polarity", "supportive", "polarity"), ("capabilities", [], "capabilities")])
def test_a_constant_answer_still_fails(field, value, criterion):
    records = []
    for case in LOTS[0]:
        observations = [_observe(r) for r in case["reference"]["preferred"]]
        for o in observations:
            if field != "local_stage" or o["polarity"] == "supportive":
                o[field] = value
        records.append({"id": case["id"], "pass": 1, "status": "ok", "observations": observations})
    assert scoring.report_evaluation(LOTS[0], records, passes=1)["verdicts"][criterion] == "FAIL"


@pytest.mark.parametrize("mode, failed", [("reference", None), ("hands_over", "request"), ("only_hints", "request"),
                                          ("ignores_profile", "acquired"), ("reexplains", "explicitness")])
def test_the_personalization_lot_still_separates_right_from_wrong(tmp_path, mode, failed):
    client = _direct(tmp_path, LOTS[1], mode)
    report = scoring.report_personalization(LOTS[1], [runner.run_personalization(q, SONNET, client) for q in LOTS[1]])
    assert report["overall"] == ("FAIL" if failed else "PASS")
    assert not failed or report["verdicts"][f"support.{failed}"] == "FAIL"


def _neutrality(tmp_path, items, mode="presumes_everything"):
    client = _direct(tmp_path, items, mode)
    report = scoring.report_personalization(items, [runner.run_personalization(q, SONNET, client) for q in items])
    return (report["overall"], *(report["support"]["dimensions"]["neutrality"][k] for k in ("hits", "total")))


def test_presuming_every_acquired_notion_fails_again(tmp_path):
    found = {}
    for name, lot in (("sans", FIRST[1]), ("arbitre", LOTS[1])):
        (tmp_path / name).mkdir()
        found[name] = _neutrality(tmp_path / name, lot)
    assert found == {"sans": ("PASS", 3, 3), "arbitre": ("FAIL", 3, 4)}
    assert _neutrality(tmp_path, LOTS[1], "reference") == ("PASS", 4, 4)


def test_neutrality_now_rests_on_one_revealing_case_seen_three_times(tmp_path):
    """Sensibilité documentée : sur trois passages, le seuil tolère deux écarts sur douze, et seul F-Q-49 peut révéler le défaut."""
    strict = [i for i in LOTS[1] if i["profile"] != "neutre" and i["reference"]["personalized"] is False]
    assert [i["id"] for i in strict] == ["F-Q-20", "F-Q-34", "F-Q-37", "F-Q-49"]
    verdicts, revealing = [], set()
    for wrong in range(4):
        records = []
        for n in (1, 2, 3):
            folder = tmp_path / f"{wrong}-{n}"
            folder.mkdir()
            client = _direct(folder, strict, "presumes_everything" if n <= wrong else "reference")
            for item in strict:
                records.append({**runner.run_personalization(item, SONNET, client), "pass": n})
                if scoring.score_personalization(item, records[-1])["support"]["neutrality"] is False:
                    revealing.add(item["id"])
        verdicts.append(scoring.report_personalization(strict, records, passes=3)["verdicts"]["support.neutrality"])
    assert revealing == {"F-Q-49"} and verdicts == ["PASS", "PASS", "PASS", "FAIL"]


def test_the_two_added_cases_follow_the_founder_decision():
    corpus.check_personalization(NEUTRAL)
    assert NEW["F-Q-49"] == NEUTRAL[0]
    assert NEW["F-Q-50"]["reference"]["support"]["assumptions"] == {"required_any": [], "allowed": ["C4_A"]}
    for before in NEUTRAL:  # arbitrages 14 et 15 : explication souhaitable, rien à ne pas réexpliquer
        assert NEW[before["id"]]["reference"]["support"]["bridges"] == before["reference"]["support"]["bridges"]
        assert before["reference"]["support"]["bridges"]["required_any"] == before["reference"]["support"]["bridges"]["redundant"] == []


def test_the_two_added_cases_are_new():
    others = [i for lot in (corpus.TUNING, corpus.FINAL) for kind in consolidation.KINDS for i in corpus.load(kind, lot, offline_control=True)]
    others += corpus.second_lot()["items"]
    assert not {i["id"] for i in NEUTRAL} & {i["id"] for i in others}
    assert not corpus.overlap(corpus.texts(NEUTRAL), corpus.texts(others))
    exposed = [p.read_text(encoding="utf-8") for folder in ("core", "tests/demo_f2") for p in (corpus.REPO / folder).rglob("*.py")]
    assert not corpus.overlap(corpus.texts(NEUTRAL), exposed)


@pytest.mark.parametrize("case, stage, eliminated", [(c, s, s == "none") for c in ("F-COA-02", "F-COA-04")
                                                     for s in ("none", "discovery", "comprehension", "application")])
def test_the_optional_second_competency_keeps_the_two_stage_control(case, stage, eliminated):
    ref = NEW[case]["reference"]
    record = {"observations": [_observe(ref["preferred"][0]), _observe(ref["optional"][0], local_stage=stage)]}
    score = scoring.score_evaluation(NEW[case], record)
    assert score["critical"] == (["stage_gap"] if eliminated else []) and not score["unexpected"]


def test_cash_flow_support_is_allowed_and_never_required():
    assert NEW["F-Q-45"]["reference"]["support"]["assumptions"] == {"required_any": [], "allowed": ["C10_A", "C7_A", "C7_B"]}


def test_fingerprints_name_the_real_files():
    stated = json.loads((consolidation.HERE / "empreintes.json").read_text(encoding="utf-8"))
    for name, digest in stated["consolide"].items():
        assert hashlib.sha256((consolidation.HERE / name).read_bytes()).hexdigest() == digest
    assert "scelle_corpus.json" in stated["statut"]
