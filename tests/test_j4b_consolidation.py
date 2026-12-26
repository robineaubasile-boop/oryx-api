"""Corpus final consolidé (J4-B3-A) : traçable, conforme aux contrats, aussi exigeant. Aucun appel réseau."""
import csv
import hashlib
import json

import pytest

from tests.qualification_j4b import corpus, runner, scoring
from tests.qualification_j4b.final import consolidation, fiches
from tests.test_j4b_qualification import SONNET, _direct, _observe

INITIAL, LOTS = consolidation.initial(), consolidation.load()
OLD, NEW = ({i["id"]: i for lot in lots for i in lot} for lots in (INITIAL, LOTS))
ARBITRATION = corpus.REPO / "docs/j4_b3/arbitrage/arbitrage.csv"
JOURNAL = {(q, case) for case, q, *_ in consolidation.CHANGES}


def _rows():
    with ARBITRATION.open(encoding="utf-8") as source:
        return list(csv.DictReader(source, delimiter=";"))


def test_the_consolidated_version_is_generated_from_the_untouched_sealed_corpus():
    assert consolidation.problems() == []
    assert corpus.fingerprints()["corpus"] == json.loads(corpus.MANIFEST.read_text(encoding="utf-8"))["sealed"]["corpus"]
    assert {i for i in OLD if OLD[i] != NEW[i]} == {case for _, case in JOURNAL}


def test_the_sealed_answers_and_the_first_comparison_are_unchanged():
    folder = corpus.REPO / "docs/j4_b3/reponses"
    for delivery in fiches.DELIVERIES:
        fiches.check_seal(folder, delivery)
    answers = {n: (folder / n).read_text(encoding="utf-8") for names in fiches.DELIVERIES.values() for n in names}
    before, after = fiches.compare(answers)[0], fiches.compare(answers, LOTS)[0]
    assert (len(before), len(after)) == (157, 136)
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


def test_only_the_shared_guidance_awaiting_a_decision_is_out_of_reach():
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


def test_presuming_every_acquired_notion_is_no_longer_caught_until_the_founder_decides(tmp_path):
    """Effet mesuré de la décision 16, pas un but : F-Q-11 et F-Q-46 étaient les seuls cas capables de recaler ce défaut.
    À remplacer par une exigence d'échec dès que le fondateur aura choisi comment rétablir la détection."""
    dimension = []
    for name, lot in (("initial", INITIAL[1]), ("consolide", LOTS[1])):
        (tmp_path / name).mkdir()
        client = _direct(tmp_path / name, lot, "presumes_everything")
        report = scoring.report_personalization(lot, [runner.run_personalization(q, SONNET, client) for q in lot])
        dimension.append((report["overall"], *(report["support"]["dimensions"]["neutrality"][k] for k in ("hits", "total"))))
    assert dimension == [("FAIL", 3, 5), ("PASS", 3, 3)]


def test_fingerprints_name_the_real_files():
    stated = json.loads((consolidation.HERE / "empreintes.json").read_text(encoding="utf-8"))
    for name, digest in stated["consolide"].items():
        assert hashlib.sha256((consolidation.HERE / name).read_bytes()).hexdigest() == digest
    assert stated["statut"].startswith("PROJET")
