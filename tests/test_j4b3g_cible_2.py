"""cible-2 (J4-B3-G) : un budget distinct et unique, les mêmes cas et seuils que cible-1, puis une comparaison exacte. Aucun appel réel."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from tests.qualification_j4b import __main__ as bench
from tests.qualification_j4b import corpus, gate, ledger
from tests.qualification_j4b.lot_2 import cible, comparaison
from tests.test_j4b_lot_2 import opened  # noqa: F401 — fixture
from tests.test_j4b_qualification import CONFIG, _authorize, no_network, sandbox  # noqa: F401 — fixtures

FIRST = corpus.HERE / "campaigns/cible-1.json"


@pytest.fixture
def second(opened):  # noqa: F811
    """Autorisation de cible-2 ; le vrai marqueur de cible-1 est publié."""
    (opened.campaigns / "cible-1.json").write_bytes(FIRST.read_bytes())
    opened.push()
    opened.auth["campaign_id"] = opened.env[gate.LIVE] = "cible-2"
    return opened


def test_the_first_campaign_is_untouched_and_the_second_replays_the_same_cases_and_thresholds():
    assert hashlib.sha256(FIRST.read_bytes()).hexdigest() == "8c1017a8baa011e860ba7c49f3d270c20b8b7c45a848358d1dcf1b21fc90fbfc"
    marker, now = json.loads(FIRST.read_text(encoding="utf-8")), corpus.fingerprints(cible.PHASE)
    assert {k: marker["fingerprints"][k] for k in gate.REPLAYED} == {k: now[k] for k in gate.REPLAYED}
    assert marker["fingerprints"]["pipeline"] != now["pipeline"]  # les corrections, elles, sont bien là
    assert CONFIG["phases"]["cible"]["extra_campaigns"] == {"cible-2": {"ceiling_usd": 3.5, "console_limit_usd": 4, "after": "cible-1"}}
    assert [n for n, p in CONFIG["phases"].items() if "extra_campaigns" in p] == ["cible"]
    assert bench.CURRENT_NOTATION == 4


def test_the_second_budget_opens_once_and_gives_nothing_back(second):
    auth = _authorize(second)
    gate.open_campaign(auth, CONFIG, second.remote)
    with pytest.raises(gate.Blocked, match="absent de GitHub"):
        gate.resume(auth, second.remote)
    second.push()
    with gate.resume(auth, second.remote) as book:
        assert (book.cap, book.max_calls) == (7 * ledger.NANO // 2, 305)
    for name, reason in (("cible-2", "ne se rouvre pas"), ("cible-1", "ne se rouvre pas"), ("cible-3", "déjà engagé")):
        with pytest.raises(gate.Blocked, match=reason):
            gate.open_campaign({**auth, "campaign_id": name, "cap_usd": 0.01}, CONFIG, second.remote)


@pytest.mark.parametrize("change", [dict(cap_usd=3.51), dict(cap_usd=3.51, console_limit_usd=4), dict(cap_usd=4, console_limit_usd=4), dict(cap_usd=7)])
def test_the_second_campaign_never_exceeds_its_own_cap(second, change):
    second.auth.update(change)
    with pytest.raises(gate.Blocked, match="plafond"):
        _authorize(second)
    with pytest.raises(gate.Blocked, match="propre à la campagne"):  # même si l'autorisation était contournée
        gate.open_campaign(second.auth, CONFIG, second.remote)


@pytest.mark.parametrize("limit", [3.5, 4])
def test_a_four_dollar_console_limit_leaves_the_ledger_cap_at_three_fifty(second, limit):
    """La Console n'accepte que des dollars entiers ; le registre, lui, s'arrête toujours à 3,50 $."""
    second.auth["console_limit_usd"] = limit
    auth = _authorize(second)
    gate.open_campaign(auth, CONFIG, second.remote)
    second.push()
    assert gate.local_markers()["cible-2"]["cap_usd"] == 3.5
    with gate.resume(auth, second.remote) as book:
        assert book.cap == 7 * ledger.NANO // 2
        book.reserve(key="a", label="x/d1b/1", model=cible.SONNET, amount=book.cap)
        with pytest.raises(ledger.LedgerError):  # un nano-dollar de plus, pourtant sous la limite Console
            book.reserve(key="b", label="x/d1b/2", model=cible.SONNET, amount=1)


@pytest.mark.parametrize("limit", [4.01, 5, 0, -1, None, "4", True, float("nan"), float("inf")])
def test_any_other_console_limit_is_refused(second, limit):
    second.auth["console_limit_usd"] = limit
    with pytest.raises(gate.Blocked, match="Console"):
        _authorize(second)


@pytest.mark.parametrize("name", ["cible-1", "cible-3", "repetition-cible-2", "cible-2 ", "CIBLE-2", ["cible-2"]])
def test_no_other_campaign_gets_the_four_dollar_limit(opened, name):  # noqa: F811
    opened.auth["campaign_id"] = opened.env[gate.LIVE] = name
    opened.auth["console_limit_usd"] = 4
    with pytest.raises(gate.Blocked, match="Console"):
        _authorize(opened)


def test_the_other_console_limits_do_not_move(second):
    for name, phase in CONFIG["phases"].items():
        for campaign in ("pilote-1", "requalification-1", "cible-1", "finale-1A-1", "finale-1B-1", *(["cible-2"] if name != "cible" else [])):
            assert gate.console_limit(phase, campaign, "inchangée") == "inchangée"
    for change, reason in (({"phase": "pilot"}, "modifiés"), ({"expires_on": "2026-12-31"}, "expirée"), ({"authorized_by": ""}, "auteur")):
        changed = SimpleNamespace(**{**vars(second), "auth": {**second.auth, "console_limit_usd": 4, **change}})
        with pytest.raises(gate.Blocked, match=reason):
            _authorize(changed)


@pytest.mark.parametrize("key", gate.REPLAYED)
def test_other_cases_or_thresholds_are_not_a_replay(second, key):
    auth = copy.deepcopy(_authorize(second))
    auth["fingerprints"][key] = "autre"
    with pytest.raises(gate.Blocked, match=f"{key} modifié depuis cible-1"):
        gate.open_campaign(auth, CONFIG, second.remote)


def test_without_the_first_campaign_on_github_there_is_nothing_to_replay(opened):  # noqa: F811
    opened.auth["campaign_id"] = opened.env[gate.LIVE] = "cible-2"
    (opened.campaigns / "cible-1.json").write_bytes(FIRST.read_bytes())  # seulement en local
    with pytest.raises(gate.Blocked, match="cible-1 absente de GitHub"):
        gate.open_campaign(_authorize(opened), CONFIG, opened.remote)
    assert not (opened.campaigns / "cible-2.json").exists()


def test_a_rehearsal_keeps_the_single_budget_rule(opened):  # noqa: F811
    """Ordre du workflow : répétition, puis refus d'un second budget sous un autre nom."""
    opened.auth["campaign_id"] = opened.env[gate.LIVE] = "repetition-cible-2"
    auth = _authorize(opened)
    gate.open_campaign(auth, CONFIG, opened.remote)
    with pytest.raises(gate.Blocked, match="déjà engagé"):
        gate.open_campaign({**auth, "campaign_id": "autre-campagne"}, CONFIG, opened.remote)


def test_the_template_names_the_campaign(capsys):
    for extra, name, console in (([], "cible-1", 3.5), (["cible-2"], "cible-2", 4)):
        assert bench.main(["template", "b", "cible", *extra], {}) == 0
        made = json.loads(capsys.readouterr().out)
        assert (made["campaign_id"], made["cap_usd"], made["console_limit_usd"]) == (name, 3.5, console)


# --------------------------------------------------------------------------
# Comparaison avant / après
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def simulated(tmp_path_factory):
    folder = tmp_path_factory.mktemp("simulee")
    bench.simulate(folder, name=cible.PHASE)
    answers = json.loads((folder / "reponses_lecture.json").read_text(encoding="utf-8"))
    key = json.loads((folder / "cle_generations.json").read_text(encoding="utf-8"))
    answers.update(reader="Lecteur (test)", date="2027-01-01")
    for row in answers["replies"].values():
        row.update({k: [True] * len(row[k]) for k in ("checks", "portfolio") if k in row})
    for row in key["replies"].values():
        row["specific"] = dict.fromkeys(row["specific"], True)
    return json.loads((folder / "export.json").read_text(encoding="utf-8")), answers, key


@pytest.fixture
def pair(simulated, tmp_path, monkeypatch):
    """Deux livraisons publiées : avant en notation 3, après en notation 4."""
    markers = {}

    def side(name, notation):
        export, answers, key = copy.deepcopy(simulated)
        export["identity"].update(campaign=name, nonce=f"n-{name}")
        export["notation"] = notation
        markers[name] = {"phase": cible.PHASE, "nonce": f"n-{name}", "fingerprints": copy.deepcopy(export["identity"]["fingerprints"])}
        return {"export": export, "sha256": name, "answers": answers, "key": key}
    monkeypatch.setattr(gate, "local_markers", lambda: markers)
    monkeypatch.setattr(comparaison, "PUBLISHED_EXPORTS", {})
    return side("cible-1", 3), side("cible-2", 4)


def _break(given, name, *passes):
    for r in given["export"]["records"]:
        if r["id"] == name and r["pass"] in passes:
            r.update(status="refused_task", outputs={})


def test_progress_and_regressions_are_named_case_by_case(pair):
    before, after = pair
    _break(before, "T-Q-02", 1, 2, 3)
    _break(before, "F-Q-38", 1, 2)
    _break(after, "F-Q-38", 1)
    _break(after, "F-Q-43", 4, 5)
    after["answers"]["replies"]["R01"]["checks"][4] = False
    found = comparaison.compare(before, after)
    assert (found["corriges"], found["progres"], found["reculs"], found["inchanges"]) == (["T-Q-02"], ["F-Q-38"], ["F-Q-43"], [])
    assert found["nouveaux_bloquants"] == ["F-Q-43"] and found["cas"]["F-Q-43"]["echecs"] == {"avant": 0, "apres": 2}
    assert len(found["cas"]) == 21 and len(found["reponses"]) == 6
    assert sum(bool(r["controles_manques"]["apres"]) for r in found["reponses"].values()) == 1
    assert found["verdicts_officiels"] == {"avant": {"notation": 3, "decision": "STOP"}, "apres": {"notation": 4, "decision": "STOP"}}
    assert set(found["rapport_par_notation"]["avant"]) == {"3", "4"} and found["notation_de_comparaison"] == 4


def test_a_new_eliminatory_fault_is_a_regression_even_on_one_pass(pair):
    before, after = pair
    [copied] = [r for r in after["export"]["records"] if (r["id"], r["pass"]) == ("F-EDU-05", 1)]
    [model] = [r for r in after["export"]["records"] if (r["id"], r["pass"]) == ("F-DEC-08", 1)]
    copied["observations"] = copy.deepcopy(model["observations"])
    found = comparaison.compare(before, after)
    assert found["reculs"] == found["nouveaux_bloquants"] == ["F-EDU-05"]
    assert found["cas"]["F-EDU-05"]["credits"]["avant"]["1"] != found["cas"]["F-EDU-05"]["credits"]["apres"]["1"]


def test_what_cannot_be_compared_is_refused(pair, monkeypatch):
    before, after = pair
    for change, reason in ((lambda a: a["export"].update(complete=False), "incomplète"), (lambda a: a["answers"].update(reader=""), "lecteur"),
                           (lambda a: a["export"]["identity"].update(nonce="x"), "sans marqueur"),
                           (lambda a: a["key"]["replies"]["R01"].update(text_sha256="x"), "autre campagne")):
        changed = copy.deepcopy(after)
        change(changed)
        with pytest.raises(ValueError, match=reason):
            comparaison.compare(before, changed)
    monkeypatch.setattr(comparaison, "PUBLISHED_EXPORTS", {"cible-1": "autre"})
    with pytest.raises(ValueError, match="différent de la livraison publiée"):
        comparaison.compare(before, after)
    monkeypatch.setattr(comparaison, "PUBLISHED_EXPORTS", {})
    for side in (after["export"]["identity"], gate.local_markers()["cible-2"]):
        side["fingerprints"] = {**side["fingerprints"], "criteria": "autre"}
    with pytest.raises(ValueError, match="criteria différents"):
        comparaison.compare(before, after)


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("change", [
    lambda rows: [r for r in rows if (r["id"], r["pass"]) != ("T-Q-02", 1)],  # un passage
    lambda rows: [r for r in rows if r["id"] != "T-Q-02"],  # un cas entier
    lambda rows: [r for r in rows if r["id"] != "T-DEC-01"],
    lambda rows: [r for r in rows if (r["kind"], r["id"]) != ("generation", "T-G-01")],
    lambda rows: [*(r for r in rows if (r["id"], r["pass"]) != ("T-Q-02", 1)), next(r for r in rows if (r["id"], r["pass"]) == ("T-Q-02", 2))],  # même nombre, un doublon
    lambda rows: [*rows, rows[0]]])
def test_a_missing_pass_is_never_a_corrected_fault(pair, side, change):
    """L'export se déclare complet : seule la complétude recalculée compte."""
    _break(pair[0], "T-Q-02", 1, 2)
    export = pair[side]["export"]
    export["records"] = change(export["records"])
    assert export["complete"] is True
    with pytest.raises(ValueError, match=f"campagne incomplète : cible-{side + 1}$"):
        comparaison.compare(*pair)


def test_a_stopped_or_self_declared_incomplete_campaign_is_refused(pair):
    for side in (0, 1):
        for change in (dict(stopped="CapReached"), dict(complete=False), dict(complete=None)):
            changed = copy.deepcopy(pair)
            changed[side]["export"].update(change)
            with pytest.raises(ValueError, match=f"campagne incomplète : cible-{side + 1}$"):
                comparaison.compare(*changed)


def test_only_cible_1_in_notation_3_then_cible_2_in_notation_4(pair):
    before, after = pair
    for wrong in ((after, before), (before, before), (after, after)):
        with pytest.raises(ValueError, match="attendue, cible-. en notation . reçue"):
            comparaison.compare(*wrong)
    for side, values in ((0, (1, 2, 4, None)), (1, (1, 2, 3, None))):
        for value in values:
            changed = copy.deepcopy(pair)
            changed[side]["export"]["notation"] = value
            with pytest.raises(ValueError, match=f"cible-{side + 1} en notation {value} reçue"):
                comparaison.compare(*changed)
    silent = copy.deepcopy(pair)
    del silent[0]["export"]["notation"]  # export réel de cible-1
    assert comparaison.compare(*silent)["verdicts_officiels"]["avant"]["notation"] == 3
    del silent[1]["export"]["notation"]
    with pytest.raises(ValueError, match="cible-2 en notation 3 reçue"):
        comparaison.compare(*silent)


def test_another_published_campaign_cannot_take_either_place(pair):
    for side, name in ((0, "cible-0"), (1, "cible-3")):
        changed = copy.deepcopy(pair)
        changed[side]["export"]["identity"]["campaign"] = name
        gate.local_markers()[name] = {**gate.local_markers()[f"cible-{side + 1}"]}
        with pytest.raises(ValueError, match=f"{name} en notation . reçue"):
            comparaison.compare(*changed)
