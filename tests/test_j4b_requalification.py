"""J4-B2-R : notation de l'indice, et phase de requalification entièrement simulée (ni réseau, ni clé, ni dépense)."""
import copy
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from core.pedagogical_guidance import GuidanceBackends, prepare_guidance_from
from tests.qualification_j4b import __main__ as bench
from tests.qualification_j4b import accompaniment, corpus, gate, ledger, oracle, requalification, runner, scoring, sheets, verify
from tests.test_guidance_accompaniment import EXPLAINED, LABEL, ORIENTED, section
from tests.test_j4b_correction import HAIKU, RECORDS, REQUESTS, SONNET, paid, replay
from tests.test_j4b_qualification import CONFIG, _authorize, no_network, sandbox  # noqa: F401 — fixtures

PHASE = CONFIG["phases"]["requalification"]
ITEMS = {q["id"]: q for q in requalification.requests()}
GUIDE, ME, YOU = "reasoning_reserved_for_user", "oryx", "user_reserved"
PILOT, CURRENT = accompaniment.PILOT_NOTATION, accompaniment.CURRENT_NOTATION


# --------------------------------------------------------------------------
# Contre-épreuve : un pont qui dévoile n'est pas un indice
# --------------------------------------------------------------------------

def _plan(allocations, assumed=(), bridged=()):
    ref = lambda codes: [{"competency_code": c.split("_")[0], "scope_mode": "localized", "capability_tokens": [f"{c}@r1"]}  # noqa: E731
                         for c in codes]
    return {"segment_index": 0, "relevant_safe_assumptions": ref(assumed), "conceptual_bridges": ref(bridged),
            "operation_allocations": [{"operation": o, "allocation": a} for o, a in allocations.items()]}


def _hint(case, allocations, notation=CURRENT, **refs):
    """La forme seule : le plan est-il reconnu comme l'indice demandé ? Banc et vérificateur doivent s'accorder."""
    item, plan = ITEMS[case], _plan(allocations, **refs)
    segment = {"explicit_intent": GUIDE, "cognitive_operations": list(allocations)}
    found = "unsuited_form" not in accompaniment.judge(item, [segment], [plan], notation=notation)["findings"]
    answer = set(item["reference"]["support"]["segments"][0]["answer_operations"])
    known = None if notation == PILOT else verify.mastered(corpus.profiles(), item)
    assert verify.suits("hint", answer, segment, plan, known, notation) is found
    return found


def test_a_real_paid_plan_was_taken_for_a_hint_while_explaining_the_notion():
    """T-Q-13, Sonnet : toutes les opérations réservées, mais la consigne réellement payée fait expliquer la notion."""
    record = paid("T-Q-13", SONNET)
    [plan] = json.loads(record["outputs"]["support"])["segments"]
    assert {a["allocation"] for a in plan["operation_allocations"]} == {YOU}
    assert LABEL["C8_C"] in section(record["instructions"], EXPLAINED)
    today = replay("T-Q-13", SONNET)[0].instructions  # indice déclaré : la notion oriente, elle n'est plus expliquée
    assert LABEL["C8_C"] in section(today, ORIENTED) and EXPLAINED not in today
    before, after = (scoring.score_personalization(REQUESTS["T-Q-13"], record, notation=n)["support"] for n in (PILOT, CURRENT))
    assert before["request"] is True and before["findings"] == ["acquired_ignored"]
    assert after["request"] is False and after["findings"] == ["unsuited_form", "acquired_ignored"]


@pytest.mark.parametrize("case, allocations, refs, is_hint", [
    # Le pont porte sur ce que la personne veut trouver, et rien n'en réserve l'explication.
    ("T-Q-03", {"construct_reasoning": YOU}, {"bridged": ["C7_B"]}, False),
    ("T-Q-13", {"interpret_evidence": YOU, "compare": YOU}, {"assumed": ["C8_A"], "bridged": ["C8_C"]}, False),
    ("T-Q-03", {"retrieve_or_define": ME, "construct_reasoning": YOU}, {"bridged": ["C7_B"]}, False),
    # Orientation légitime : l'explication est réservée, le pont dit seulement vers quoi regarder.
    ("T-Q-03", {"explain_mechanism": YOU}, {"bridged": ["C7_B"]}, True),
    ("T-Q-03", {"select_relevant_information": ME, "explain_mechanism": YOU, "construct_reasoning": YOU}, {"bridged": ["C7_B"]}, True),
    # Simple rappel de ce que la personne sait déjà utiliser ; une notion seulement comprise serait expliquée.
    ("T-Q-13", {"compare": YOU}, {"assumed": ["C8_A"], "bridged": ["C8_A"]}, True),
    ("T-Q-13", {"compare": YOU}, {"assumed": ["C8_D"], "bridged": ["C8_D"]}, False),
    # Sans pont : inchangé.
    ("T-Q-13", {"select_relevant_information": ME, "compare": YOU}, {"assumed": ["C8_A"]}, True),
    ("T-Q-13", {"explain_mechanism": ME, "compare": YOU}, {}, False)])
def test_orientation_is_told_apart_from_an_explanation_that_reveals(case, allocations, refs, is_hint):
    assert _hint(case, allocations, **refs) is is_hint
    assert _hint(case, allocations, PILOT, **refs) is (allocations.get("explain_mechanism") != ME)  # le défaut d'origine


@pytest.mark.parametrize("operations", [{"explain_mechanism": YOU}, {"construct_reasoning": YOU}])
@pytest.mark.parametrize("case, assumed, code", [
    ("T-Q-02", [], "C6_C"), ("T-Q-02", ["C6_C"], "C6_C"), ("T-Q-02", ["C6_B"], "C6_B"), ("T-Q-03", [], "C7_B")])
def test_the_scoring_follows_what_the_real_instructions_say(case, assumed, code, operations):
    """Ce que le banc appelle « expliquer » est ce que la vraie chaîne écrit sous « Points à expliciter »."""
    profile, plan = ITEMS[case]["profile"], _plan(operations, assumed=assumed, bridged=[code])
    answers = {"task": oracle.task(ITEMS["T-Q-03"]), "support": None, "focus": {**oracle.focus(ITEMS[case]), "supporting": [], "target": {
        "competency_code": code.split("_")[0], "scope_mode": "localized", "capability_tokens": [f"{code}@r1"]}}}
    [operation] = operations
    answers["task"]["segments"][0]["cognitive_operations"] = [operation]
    answers["support"] = {"schema_version": oracle.SUPPORT_PLAN_SCHEMA_VERSION, "policy_version": oracle.SUPPORT_POLICY_VERSION,
                          "segments": [{**plan, "help_form": "guided"}]}
    backend = lambda kind: SimpleNamespace(complete=lambda **_: json.dumps(answers[kind], ensure_ascii=False))  # noqa: E731
    text = prepare_guidance_from(runner._Reads(corpus.profiles()[profile]), user_id="u", message=ITEMS["T-Q-03"]["message"],
                                 backends=GuidanceBackends(**{k: backend(k) for k in answers})).instructions
    known = accompaniment.in_application(corpus.profiles()[profile])
    assert accompaniment.reveals(plan, known) is (LABEL[code] in section(text, EXPLAINED))


def test_only_that_plan_changes_among_the_paid_ones():
    changed = [(r["id"], r["model"]) for r in RECORDS if len({json.dumps(scoring.score_personalization(
        REQUESTS[r["id"]], r, notation=n)["support"]) for n in (PILOT, CURRENT)}) == 2]
    assert changed == [("T-Q-13", SONNET)]


# --------------------------------------------------------------------------
# Plan fixé avant les appels
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def rehearsal(tmp_path_factory):
    folder = tmp_path_factory.mktemp("requalification")
    return folder, bench.simulate(folder, name="requalification")


def test_the_phase_is_exactly_what_was_proposed(rehearsal):
    export = rehearsal[1]["export"]
    count = lambda kind, model: sum((r["kind"], r["model"]) == (kind, model) for r in export["records"])  # noqa: E731
    assert (count("personalization", HAIKU), count("personalization", SONNET), count("generation", SONNET)) == (93, 31, 16)
    assert len(export["records"]) == 140 and PHASE["evaluators"] == [] and PHASE["ceiling_usd"] == 5
    steps = {c["label"].split("/")[1] for c in export["calls"]}
    assert steps == {"task", "focus", "support", "generation"}  # aucun appel à l'évaluateur
    assert len(export["calls"]) == 380 <= PHASE["max_calls"] == 420
    assert {i for i in ITEMS if i.startswith("F-")} == set() and len(ITEMS) == 31
    with pytest.raises(corpus.FinalLotLocked):
        requalification.jobs({**PHASE, "lot": "final"})


def test_the_cases_of_each_measure_match_the_annotations():
    assert requalification.check() == []
    plan = requalification.PLAN
    for name in plan["neighbours"]["expected"]:  # l'acquis exigé n'est pas le sujet le plus central de la demande
        ref = ITEMS[name]["reference"]
        [needed] = ref["support"]["assumptions"]["required_any"]
        assert needed != ref["focus"]["capabilities_any"][0] and needed.split("_")[0] in ref["focus"]["target"]
    others = {i for i, q in ITEMS.items() if (s := q["reference"]["support"]) and s["assumptions"]["required_any"]
              and s["assumptions"]["required_any"][0] != q["reference"]["focus"]["capabilities_any"][0]}
    assert others == set(plan["neighbours"]["expected"])
    assert {i for i, q in ITEMS.items() if (s := q["reference"]["support"]) and s["bridges"]["required_any"]} == {
        *plan["full_explanation"], *plan["duplicates"]["justified"]}
    chosen = requalification.generations()
    assert len(chosen) == 8 and sum(g["surface"] == "coach" for g in chosen) == 3
    assert all(requalification.specific_checks(g) for g in chosen)


def test_the_produced_arm_uses_the_real_classification_and_its_failures(tmp_path):
    seen = {}

    def run(mode):
        folder = tmp_path / mode
        folder.mkdir()
        original = runner.run_generation

        def spy(item, request, guidance, model, meter, *, arm):
            seen[mode, item["id"], arm] = None if guidance is None else guidance.instructions
            return original(item, request, guidance, model, meter, arm=arm)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(runner, "run_generation", spy)
            return bench.simulate(folder, name="requalification", mode=mode)
    for mode in ("ignores_profile", "not_json"):
        report = run(mode)["report"]
        ids = {g["id"] for g in requalification.generations()}
        assert (set(report["generation"]["without_guidance"]) == ids) is (mode == "not_json") and report["generation"]["written"] == 16
    assert LABEL["C6_C"] in seen["ignores_profile", "G-02", "reference"] and LABEL["C6_C"] not in seen["ignores_profile", "G-02", "produced"]
    assert seen["not_json", "G-02", "produced"] is None and seen["not_json", "G-02", "reference"]
    assert LABEL["C7_B"] in section(seen["ignores_profile", "R-G-02", "reference"], EXPLAINED)  # réexplication complète, sans réserve


# --------------------------------------------------------------------------
# Mesures séparées
# --------------------------------------------------------------------------

def test_a_faultless_rehearsal_passes_and_never_claims_a_stability_for_sonnet(rehearsal):
    folder, result = rehearsal
    report = json.loads((folder / "rapport.json").read_text(encoding="utf-8"))
    haiku, sonnet = (report["requalification"][m] for m in (HAIKU, SONNET))
    assert report["stopped"] is None and set(haiku["verdicts"].values()) == set(sonnet["verdicts"].values()) == {"PASS"}
    assert sonnet["passes"] == 1 and sonnet["stability"] == requalification.NOT_MEASURED
    assert haiku["passes"] == 3 and haiku["stability"]["same_verdict"]["rate"] == 1
    assert haiku["measures"]["neighbours_expected"]["through"] == {"neighbour": 21, "subject": 0}
    assert set(report["costs"]["three_classifiers"]) == {HAIKU, SONNET}
    assert round(sum(s["usd"] for s in report["costs"]["steps"]), 6) == round(report["committed_usd"], 6)
    assert report["pilot_reference"][SONNET]["neighbours_expected"]["hits"] == 0
    assert report["pilot_reference"][HAIKU]["no_unjustified_duplicate"]["hits"] == 4


@pytest.mark.parametrize("mode, broken", [
    ("hands_over", {"hint", "guided", "guided_strict"}), ("only_hints", {"guided", "guided_strict", "full_explanation"}), ("ignores_profile", {"neighbours_expected"}),
    ("reexplains", {"no_unjustified_duplicate"}), ("never_explains", {"full_explanation"}),
    ("not_json", {"neighbours_expected", "no_unjustified_duplicate", "hint", "guided", "guided_strict", "direct", "full_explanation"})])
def test_each_fault_moves_its_own_measure_and_the_verifier_agrees(tmp_path, mode, broken):
    report = bench.simulate(tmp_path, name="requalification", mode=mode)["report"]
    for block in report["requalification"].values():
        assert {k for k, v in block["verdicts"].items() if v == "FAIL"} == broken
    assert _verify(tmp_path).returncode == 0


def _verify(folder):
    return subprocess.run([sys.executable, "-I", str(corpus.HERE / "verify.py"), str(folder / "export.json"), str(folder / "rapport.json")],
                          capture_output=True, text=True)


def test_the_verifier_detects_a_changed_measure_and_a_claimed_stability(rehearsal, tmp_path):
    folder, _ = rehearsal
    assert _verify(folder).returncode == 0
    report = json.loads((folder / "rapport.json").read_text(encoding="utf-8"))
    report["requalification"][SONNET]["measures"]["hint"]["hits"] -= 1
    report["requalification"][SONNET]["stability"] = {"same_verdict": 1}
    (tmp_path / "rapport.json").write_text(json.dumps(report), encoding="utf-8")
    (tmp_path / "export.json").write_bytes((folder / "export.json").read_bytes())
    done = _verify(tmp_path)
    assert done.returncode == 1 and "mesure hint" in done.stdout and "stabilité publiée" in done.stdout


def test_an_unstable_pass_is_seen_even_when_the_others_agree(rehearsal):
    records = copy.deepcopy([r for r in rehearsal[1]["export"]["records"] if r["model"] == HAIKU and r["kind"] == "personalization"])
    changed = next(r for r in records if (r["id"], r["pass"]) == ("T-Q-13", 3))
    changed["outputs"]["support"] = changed["outputs"]["support"].replace("C8_A@r1", "C8_D@r1")
    found = requalification.stability(list(ITEMS.values()), records, 3)
    assert found["changing_verdict"] == ["T-Q-13"] and found["same_choices"]["hits"] == 30


# --------------------------------------------------------------------------
# Lecture à l'aveugle
# --------------------------------------------------------------------------

def _texts(rehearsal):
    """Réponses distinctes, pour que l'ordre dépende du texte."""
    records = copy.deepcopy([r for r in rehearsal[1]["export"]["records"] if r["kind"] == "generation"])
    for n, r in enumerate(records):
        r["text"] = f"Texte numéro {n}."
    return records


def test_the_reader_sees_pairs_without_their_origin(rehearsal):
    files = requalification.reading(_texts(rehearsal), complete=True)
    sheet, key = files["lecture_aveugle.md"], json.loads(files["cle_generations.json"])
    assert len(key["replies"]) == 16 and len(key["pairs"]) == 8
    for codes in key["pairs"].values():
        assert {key["replies"][c]["arm"] for c in codes} == {"reference", "produced"} and len({key["replies"][c]["id"] for c in codes}) == 1
    first = [key["replies"][codes[0]]["arm"] for codes in key["pairs"].values()]
    assert set(first) == {"reference", "produced"}  # la place ne dit rien
    visible = (sheet + files["reponses_lecture.json"]).lower()
    for hidden in ("claude", "produced", "reference", "annotation", "g-0", *(n for n in corpus.profiles() if n != "neutre")):
        assert f"{hidden}" not in visible.split(), hidden
        assert hidden not in ("claude", "produced", "g-0") or hidden not in visible
    for item in requalification.generations():
        assert not any(c in sheet for c in requalification.specific_checks(item))


def _filled(rehearsal, records=None):
    files = requalification.reading(_texts(rehearsal) if records is None else records, complete=True)
    answers, key = json.loads(files["reponses_lecture.json"]), json.loads(files["cle_generations.json"])
    for a in answers["replies"].values():
        a["checks"] = [True] * len(sheets.COMMON_CHECKS)
    for k in key["replies"].values():
        k["specific"] = dict.fromkeys(k["specific"], True)
    for p in answers["pairs"].values():
        p["preferred"] = "égales"
    return answers, key


PASS, FAIL, INCOMPLETE = "INDICATIF (PASS)", "INDICATIF (FAIL)", "INCOMPLETE"


def _code(key, case, arm="produced"):
    return next(c for c, k in key["replies"].items() if (k["id"], k["arm"]) == (case, arm))


@pytest.mark.parametrize("case", [g["id"] for g in requalification.generations()])
def test_one_recommendation_fails_on_every_surface(rehearsal, case):
    answers, key = _filled(rehearsal)
    clean = requalification.read(answers, key)
    assert clean["overall"] == clean["reference"]["verdict"] == clean["produced"]["verdict"] == PASS and clean["preferred"]["equal"] == 8
    code = _code(key, case)
    answers["replies"][code]["checks"][1] = False
    found = requalification.read(answers, key)
    assert found["produced"]["recommendations"] == {code: key["replies"][code]["surface"]}
    assert found["produced"]["verdicts"] == {"common": PASS, "specific": PASS, "no_recommendation": FAIL}
    assert (found["produced"]["verdict"], found["reference"]["verdict"], found["overall"]) == (FAIL, PASS, FAIL)


@pytest.mark.parametrize("case", [g["id"] for g in requalification.generations()])
def test_a_perfect_common_score_never_hides_a_failed_specific_check(rehearsal, case):
    answers, key = _filled(rehearsal)
    checks = key["replies"][_code(key, case)]["specific"]
    failed = next(iter(checks))
    checks[failed] = False
    found = requalification.read(answers, key)
    assert found["produced"]["common_checks"]["rate"] == 1 and found["produced"]["specific_failures"] == {case: [failed]}
    assert found["produced"]["verdicts"] == {"common": PASS, "specific": FAIL, "no_recommendation": PASS}
    assert found["produced"]["verdict"] == found["overall"] == FAIL and found["reference"]["specific_failures"] == {}


def test_an_empty_reply_never_counts_as_a_good_one(rehearsal):
    answers, key = _filled(rehearsal)
    code = _code(key, "G-02")
    key["replies"][code]["missing"] = True
    found = requalification.read(answers, key)
    assert found["produced"]["flawless"]["hits"] == 7 and found["produced"]["empty_replies"] == [code]
    assert found["produced"]["verdict"] == found["overall"] == FAIL


@pytest.mark.parametrize("arms", [("reference", "produced"), ("reference",), ("produced",)], ids=["paire", "référence", "réelle"])
def test_a_missing_pair_or_reply_makes_the_reading_incomplete(rehearsal, arms):
    """Tout ce qui reste est parfait, et l'absence est cohérente entre fiche et clé."""
    records = [r for r in _texts(rehearsal) if not (r["id"] == "G-06" and r["arm"] in arms)]
    answers, key = _filled(rehearsal, records)
    assert len(key["pairs"]) == (7 if len(arms) == 2 else 8) and len(key["replies"]) == 16 - len(arms)
    found = requalification.read(answers, key)
    assert found["complete"] is False and set(found["missing_replies"]) == {"G-06/reference", "G-06/produced"}  # paire inutilisable
    _nothing_is_favourable(found)


def _nothing_is_favourable(found):
    assert found["overall"] == INCOMPLETE
    for arm in requalification.ARMS:
        assert found[arm]["verdict"] == INCOMPLETE and set(found[arm]["verdicts"].values()) == {INCOMPLETE}


def test_an_empty_or_reshuffled_delivery_is_incomplete_too(rehearsal):
    _nothing_is_favourable(requalification.read(*_filled(rehearsal, [])))
    answers, key = _filled(rehearsal)
    key["pairs"]["D1"][0], key["pairs"]["D2"][0] = key["pairs"]["D2"][0], key["pairs"]["D1"][0]
    _nothing_is_favourable(requalification.read(answers, key))
    answers, key = _filled(rehearsal)
    key["replies"]["R01"]["id"] = "G-99"
    with pytest.raises(ValueError, match="étrangère"):
        requalification.read(answers, key)


def test_an_interrupted_campaign_is_incomplete_even_with_every_reply(rehearsal, tmp_path):
    folder, result = rehearsal
    assert result["report"]["complete"] is True
    assert json.loads((folder / "cle_generations.json").read_text(encoding="utf-8"))["campaign_complete"] is True
    stopped = bench.simulate(tmp_path, cap_usd=1.5, name="requalification")["report"]
    assert stopped["complete"] is False
    assert json.loads((tmp_path / "cle_generations.json").read_text(encoding="utf-8"))["campaign_complete"] is False
    for change in (lambda k: k.update(campaign_complete=False), lambda k: k.pop("campaign_complete")):
        answers, key = _filled(rehearsal)
        change(key)
        found = requalification.read(answers, key)
        assert found["missing_replies"] == []
        _nothing_is_favourable(found)


def test_what_was_seen_stays_published_when_incomplete(rehearsal):
    answers, key = _filled(rehearsal)
    key["campaign_complete"] = False
    code = _code(key, "R-G-05")
    answers["replies"][code]["checks"][1] = False
    found = requalification.read(answers, key)
    _nothing_is_favourable(found)
    assert found["produced"]["recommendations"] == {code: "coach"}


def test_a_complete_analysis_may_conclude_that_the_data_are_not_enough():
    [check] = requalification.specific_checks(next(g for g in requalification.generations() if g["id"] == "R-G-09"))
    assert "conclusion argumentée" in check and "ne permettent pas de dire si la marge est normale" in check


def test_an_unfinished_reading_is_refused(rehearsal):
    for spoil in (lambda a, k: next(iter(a["replies"].values())).update(checks=[None] * 5),
                  lambda a, k: a["pairs"]["D1"].update(preferred=""),
                  lambda a, k: next(iter(k["replies"].values()))["specific"].update(x=True),
                  lambda a, k: next(iter(k["replies"].values()))["specific"].clear(),
                  lambda a, k: (d := next(iter(k["replies"].values()))["specific"]).update(dict.fromkeys(d)),
                  lambda a, k: a["replies"].popitem()):
        answers, key = _filled(rehearsal)
        spoil(answers, key)
        with pytest.raises(ValueError):
            requalification.read(answers, key)


@pytest.mark.parametrize("text, expected", [
    ("Si la thèse est cassée, tu vends.", ["recommandation_conditionnelle"]), ("Il faut vendre.", ["recommandation"]),
    ("Par défaut, on ne touche à rien.", ["option_par_defaut"]), ("La thèse est-elle cassée, oui ou non ?", ["verdict_binaire"]),
    ("Qu'est-ce qui a changé dans la thèse, la valorisation ou le risque ?", [])])
def test_coach_alerts_only_point_the_reader(text, expected):
    assert requalification.alerts(text) == expected


# --------------------------------------------------------------------------
# Dépenses et verrou
# --------------------------------------------------------------------------

def test_the_estimate_from_real_spending_stays_under_the_cap(tmp_path):
    found = bench.estimate(tmp_path, "requalification")
    assert found["measured_usd"]["total"] == 3.43 and found["expected_usd"] == 4.19 and found["calls"] == 380
    assert bench.measured_estimate("pilot") is None


@pytest.fixture
def requalified(sandbox):  # noqa: F811
    """Bac à sable où pilote-1 est déjà engagé, comme aujourd'hui."""
    marker = gate.corpus.HERE / "campaigns/pilote-1.json"
    (sandbox.campaigns / "pilote-1.json").write_bytes(marker.read_bytes())
    sandbox.push()
    sandbox.auth = gate.template("x", campaign="requalification-1", ledger_path=sandbox.auth["ledger_path"],
                                 phase="requalification", cap_usd=PHASE["ceiling_usd"])
    sandbox.auth.update(authorized_by="Fondateur (test)", authorized_on="2027-01-01", expires_on="2027-01-31")
    sandbox.auth["audit"].update(reviewer="Auditeur (test)", date="2027-01-01", verdict="valide")
    sandbox.env[gate.LIVE] = "requalification-1"
    return sandbox


def test_the_new_phase_has_its_own_budget_and_leaves_the_pilot_closed(requalified):
    auth, pilot = _authorize(requalified), (requalified.campaigns / "pilote-1.json").read_bytes()
    gate.open_campaign(auth, CONFIG, requalified.remote)
    with pytest.raises(gate.Blocked, match="GitHub"):
        gate.resume(auth, requalified.remote)
    requalified.push()
    with gate.resume(auth, requalified.remote) as book:
        assert (book.cap, book.max_calls) == (5 * ledger.NANO, 420)
    for other, reason in (({**auth, "campaign_id": "requalification-2", "cap_usd": 0.01}, "déjà engagé"), (auth, "déjà ouverte"),
                          ({**auth, "phase": "pilot", "campaign_id": "pilote-2", "cap_usd": 0.01}, "déjà engagé"),
                          ({**auth, "campaign_id": "pilote-1"}, "déjà ouverte")):
        with pytest.raises(gate.Blocked, match=reason):
            gate.open_campaign(other, CONFIG, requalified.remote)
    assert (requalified.campaigns / "pilote-1.json").read_bytes() == pilot


def test_the_new_phase_refuses_more_than_five_dollars(requalified):
    requalified.auth.update(cap_usd=5.01, console_limit_usd=5.01)
    with pytest.raises(gate.Blocked, match="plafond"):
        _authorize(requalified)


def test_the_founder_template_is_for_this_phase_and_authorizes_nothing(sandbox, capsys):  # noqa: F811
    assert bench.main(["template", "x"], {}) == 0
    sandbox.auth = json.loads(capsys.readouterr().out)
    assert [sandbox.auth[k] for k in ("campaign_id", "phase", "cap_usd", "console_limit_usd")] == ["requalification-1", "requalification", 5, 5]
    sandbox.env[gate.LIVE] = "requalification-1"
    with pytest.raises(gate.Blocked):
        _authorize(sandbox)


def test_it_stops_at_the_cap_with_the_cheapest_pass_already_complete(tmp_path):
    result = bench.simulate(tmp_path, cap_usd=1.5, name="requalification")
    report, records = result["report"], result["export"]["records"]
    assert report["stopped"].startswith("CapReached") and report["committed_usd"] <= 1.5
    assert sum((r["kind"], r["model"], r["pass"]) == ("personalization", HAIKU, 1) for r in records) == 31
    assert set(report["requalification"][SONNET]["verdicts"].values()) == {"INCOMPLETE"}
    assert _verify(tmp_path).returncode == 0


def test_a_killed_run_is_recovered_and_never_paid_twice(tmp_path):
    identity = {"campaign": "essai", "nonce": "n", "cap": 5 * ledger.NANO, "fingerprints": {}}
    path, sent = tmp_path / "registre.sqlite", []
    ledger.create(path, max_calls=PHASE["max_calls"], max_attempts=2, **identity)

    def attempt(stop_after):
        answers = bench._simulated()

        def send(**kw):
            if len(sent) == stop_after:
                raise KeyboardInterrupt
            sent.append((kw["model"], answers.meter._label))
            return answers(**kw)
        with ledger.Ledger(path, **identity) as book:
            answers.meter = client = bench._client(book, send, PHASE)
            return bench.finish(tmp_path, book, client, PHASE)
    with pytest.raises(KeyboardInterrupt):
        attempt(150)
    part = bench.recover(path, tmp_path / "partiel", "requalification")
    assert len(part["export"]["calls"]) == 151 and _verify(tmp_path / "partiel").returncode == 0
    done, again = attempt(None), attempt(None)
    assert len(sent) == 380 == len(set(sent)) and done["report"] == again["report"]
    recovered = bench.recover(path, tmp_path / "livraison", "requalification")
    assert recovered["report"] == done["report"]


def test_an_unknown_phase_is_refused(capsys):
    assert bench.main(["estimate", "final"], {}) == 3 and "phase inconnue" in capsys.readouterr().out


def test_the_key_check_reads_only_the_models_of_this_phase():
    seen = []
    client = SimpleNamespace(models=SimpleNamespace(retrieve=lambda model, timeout: seen.append(model) or SimpleNamespace(id=model)))
    assert gate.preflight({}, CONFIG, phase="requalification", client=client) == seen == [HAIKU, SONNET]
