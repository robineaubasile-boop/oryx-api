"""cible-2 (J4-B3-G) : un budget distinct et unique, les mêmes cas et seuils que cible-1, puis une comparaison exacte. Aucun appel réel."""
import copy
import hashlib
import json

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
    assert CONFIG["phases"]["cible"]["extra_campaigns"] == {"cible-2": {"ceiling_usd": 3.5, "after": "cible-1"}}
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


@pytest.mark.parametrize("change", [dict(cap_usd=3.51), dict(console_limit_usd=3.51), dict(cap_usd=7)])
def test_the_second_campaign_never_exceeds_its_own_cap(second, change):
    second.auth.update(change)
    with pytest.raises(gate.Blocked, match="plafond"):
        _authorize(second)
    if "cap_usd" in change:  # même si l'autorisation était contournée
        with pytest.raises(gate.Blocked, match="propre à la campagne"):
            gate.open_campaign(second.auth, CONFIG, second.remote)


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
    for extra, name in (([], "cible-1"), (["cible-2"], "cible-2")):
        assert bench.main(["template", "b", "cible", *extra], {}) == 0
        assert json.loads(capsys.readouterr().out)["campaign_id"] == name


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
    return side("avant-1", 3), side("apres-1", 4)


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
    with pytest.raises(ValueError, match="deux campagnes différentes"):
        comparaison.compare(before, before)
    for change, reason in ((lambda a: a["export"].update(complete=False), "incomplète"), (lambda a: a["answers"].update(reader=""), "lecteur"),
                           (lambda a: a["export"]["identity"].update(nonce="x"), "sans marqueur"),
                           (lambda a: a["key"]["replies"]["R01"].update(text_sha256="x"), "autre campagne")):
        changed = copy.deepcopy(after)
        change(changed)
        with pytest.raises(ValueError, match=reason):
            comparaison.compare(before, changed)
    monkeypatch.setattr(comparaison, "PUBLISHED_EXPORTS", {"avant-1": "autre"})
    with pytest.raises(ValueError, match="différent de la livraison publiée"):
        comparaison.compare(before, after)
    monkeypatch.setattr(comparaison, "PUBLISHED_EXPORTS", {})
    for side in (after["export"]["identity"], gate.local_markers()["apres-1"]):
        side["fingerprints"] = {**side["fingerprints"], "criteria": "autre"}
    with pytest.raises(ValueError, match="criteria différents"):
        comparaison.compare(before, after)
