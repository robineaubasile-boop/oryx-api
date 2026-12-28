"""J4-B2 : exécution sur GitHub Actions. Aucun réseau, aucune clé, aucune dépense."""
import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.qualification_j4b import __main__ as bench
from tests.qualification_j4b import corpus, gate, ledger, oracle
from tests.test_j4b_qualification import CONFIG, IDENTITY, PHASE, _authorize, no_network, sandbox  # noqa: F401 — fixtures

BRANCH = "claude/hopeful-brahmagupta-tswuhl"
JOBS = yaml.safe_load((corpus.REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
REAL, REHEARSAL, LOCK = JOBS["j4b2-requalification"], JOBS["j4b2-repetition"], JOBS["j4b2-verrou"]
FINAL_BRANCH = "claude/hopeful-gates-spnczt"
FINAL_REAL, FINAL_REHEARSAL, FINAL_LOCK = JOBS["j4b3-reel"], JOBS["j4b3-repetition"], JOBS["j4b3-verrou"]
TARGETED_BRANCH = "claude/lucid-sagan-uxow35"
TARGETED_REAL, TARGETED_REHEARSAL, TARGETED_LOCK = JOBS["j4b3-cible-reel"], JOBS["j4b3-cible-repetition"], JOBS["j4b3-cible-verrou"]
PAID = ("j4b2-requalification", "j4b3-reel", "j4b3-cible-reel")
FINAL_MODES = "(inputs.mode == 'phase_1A' || inputs.mode == 'phase_1B')"


# --------------------------------------------------------------------------
# Workflow
# --------------------------------------------------------------------------

def test_the_pilot_jobs_only_start_by_hand_on_their_branch_and_on_the_first_attempt():
    for job, mode, branch in ((REAL, "inputs.mode == 'requalification'", BRANCH), (LOCK, "inputs.mode == 'requalification'", BRANCH),
                              (REHEARSAL, "inputs.mode == 'repetition'", BRANCH), (FINAL_REAL, FINAL_MODES, FINAL_BRANCH),
                              (FINAL_LOCK, FINAL_MODES, FINAL_BRANCH), (FINAL_REHEARSAL, "inputs.mode == 'repetition_finale'", FINAL_BRANCH),
                              (TARGETED_REAL, "inputs.mode == 'controle_cible'", TARGETED_BRANCH), (TARGETED_LOCK, "inputs.mode == 'controle_cible'", TARGETED_BRANCH),
                              (TARGETED_REHEARSAL, "inputs.mode == 'repetition_cible'", TARGETED_BRANCH)):
        assert job["if"].split(" && ") == [
            "github.event_name == 'workflow_dispatch'", mode,
            "github.repository == 'robineaubasile-boop/oryx-api'", f"github.ref == 'refs/heads/{branch}'",
            "github.run_attempt == 1"]
    workflow = yaml.safe_load((corpus.REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert workflow[True]["workflow_dispatch"]["inputs"]["mode"]["default"] == "ci"
    assert {n for n in JOBS if n.startswith("j4b2-")} == {"j4b2-repetition", "j4b2-verrou", "j4b2-requalification"}
    assert {n for n in JOBS if n.startswith("j4b3-")} == {"j4b3-repetition", "j4b3-verrou", "j4b3-reel", "j4b3-cible-repetition", "j4b3-cible-verrou", "j4b3-cible-reel"}
    assert workflow[True]["workflow_dispatch"]["inputs"]["mode"]["options"] == [
        "ci", "repetition", "requalification", "repetition_finale", "phase_1A", "phase_1B", "repetition_cible", "controle_cible"]


def test_only_the_locked_pilot_uses_the_environment_and_never_as_a_deployment():
    assert REAL["environment"] == {"name": gate.ENVIRONMENT, "deployment": False} and REAL["needs"] == ["j4b2-verrou"]
    assert FINAL_REAL["environment"] == {"name": gate.FINAL_ENVIRONMENT, "deployment": False} and FINAL_REAL["needs"] == ["j4b3-verrou"]
    assert gate.FINAL_ENVIRONMENT != gate.ENVIRONMENT and FINAL_LOCK["steps"][-1]["run"].count(gate.FINAL_ENVIRONMENT) == 3
    assert all("environment" not in job for name, job in JOBS.items() if name not in PAID)
    assert TARGETED_REAL["environment"] == {"name": gate.TARGETED_ENVIRONMENT, "deployment": False} and TARGETED_REAL["needs"] == ["j4b3-cible-verrou"]
    assert len({gate.ENVIRONMENT, gate.FINAL_ENVIRONMENT, gate.TARGETED_ENVIRONMENT}) == 3 and TARGETED_LOCK["steps"][-1]["run"].count(gate.TARGETED_ENVIRONMENT) == 3
    assert TARGETED_REAL["concurrency"] == TARGETED_REHEARSAL["concurrency"] == REAL["concurrency"]
    assert REAL["concurrency"] == REHEARSAL["concurrency"] == FINAL_REAL["concurrency"] == FINAL_REHEARSAL["concurrency"] == {"group": "j4b2-pilote", "cancel-in-progress": False}


def test_the_key_reaches_only_the_steps_that_need_it_and_never_the_step_holding_the_write_token():
    for job in (REAL, FINAL_REAL, TARGETED_REAL):
        holders = [s["run"].split("qualification_j4b ")[1].split()[0] for s in job["steps"] if "secrets." in json.dumps(s)]
        assert holders == ["preflight", "open", "run"]
    for name, job in JOBS.items():
        outside = {k: v for k, v in job.items() if k != "steps"}
        assert "secrets." not in json.dumps(outside), name
        if name not in PAID:
            assert "secrets." not in json.dumps(job), name
        for step in job["steps"]:
            assert not ("secrets." in json.dumps(step) and "github.token" in json.dumps(step))
            assert "uses" not in step or re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", step["uses"])
            assert "continue-on-error" not in step and "|| true" not in step.get("run", "")
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


def test_the_marker_is_pushed_before_the_paid_step_and_nothing_can_replay_it():
    for job in (REAL, REHEARSAL, TARGETED_REAL, TARGETED_REHEARSAL):
        runs = [s.get("run", "") for s in job["steps"]]
        order = [next(i for i, r in enumerate(runs) if text in r)
                 for text in ("preflight", "j4b open" if job in (REAL, TARGETED_REAL) else "repetition open", "git -c credential", '"$RUNNER_TEMP/brut"')]
        assert order == sorted(order) and len(set(order)) == 4
        assert sum('"$RUNNER_TEMP/brut"' in r for r in runs) == 1
        assert "--force" not in "".join(runs)
    runs = [s.get("run", "") for s in FINAL_REAL["steps"]]
    order = [next(i for i, r in enumerate(runs) if text in r) for text in ("j4b preflight", "j4b open", "git -c credential", "j4b run", "j4b recover")]
    assert order == sorted(order) and len(set(order)) == 5 and sum("j4b run" in r for r in runs) == 1 and "--force" not in "".join(runs)
    runs = [s.get("run", "") for s in FINAL_REHEARSAL["steps"]]
    order = [next(i for i, r in enumerate(runs) if text in r) for text in ('repetition run "$RUNNER_TEMP/brut-1A"', "repetition annotate", 'repetition run "$RUNNER_TEMP/brut-1B"')]
    pushes = [i for i, r in enumerate(runs) if "git -c credential" in r]
    assert pushes[0] < order[0] < order[1] < pushes[1] < order[2] and len(pushes) == 2 and "--force" not in "".join(runs)


def test_the_two_final_phases_are_separate_runs_and_the_keys_travel_apart():
    assert FINAL_REAL["env"]["J4B_PHASE"] == "${{ inputs.mode == 'phase_1A' && '1A' || '1B' }}"
    uploads = {s["with"]["name"]: s for s in FINAL_REAL["steps"] if "upload-artifact" in s.get("uses", "")}
    assert set(uploads) == {"j4b3-${{ inputs.mode }}-resultats", "j4b3-lecture", "j4b3-parcours-a-annoter", "j4b3-cles"}
    assert all("steps.scan.outcome == 'success'" in s["if"] for s in uploads.values())
    text = json.dumps(FINAL_REHEARSAL)
    assert "repetition-sans-cle" in text and "secrets." not in text


def test_the_rehearsal_follows_the_same_delivery_as_the_pilot():
    names = lambda job: [s["name"] for s in job["steps"]]  # noqa: E731
    shared = ["Ouverture", "Marqueur poussé AVANT tout appel (jeton GitHub, sans clé)",
              "Résultats et registre relus sans aucun appel", "Aucune clé dans la livraison", "Livraison pour l'audit",
              "Lecture à l'aveugle (à ouvrir en premier)", "Clé de la lecture en aveugle (à part)"]
    for job in (REAL, REHEARSAL):
        assert [n for n in names(job) if n in shared] == shared
        for step in job["steps"]:
            if step["name"] in shared[2:]:
                assert step["if"].startswith("always() && ")


# --------------------------------------------------------------------------
# Verrou sur le runner
# --------------------------------------------------------------------------

@pytest.fixture
def runner(sandbox):  # noqa: F811
    sandbox.auth["branch"] = BRANCH
    sandbox.env.update(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REPOSITORY=gate.REPOSITORY,
                       GITHUB_REF=f"refs/heads/{BRANCH}", GITHUB_RUN_ATTEMPT="1", J4B_PHASE="pilot",
                       RUNNER_TEMP=str(Path(sandbox.auth["ledger_path"]).parent))
    return sandbox


@pytest.mark.parametrize("name, value, reason", [
    ("GITHUB_EVENT_NAME", "push", "non manuel"), ("GITHUB_EVENT_NAME", "pull_request", "non manuel"),
    ("GITHUB_REF", "refs/heads/main", "branche"), ("GITHUB_RUN_ATTEMPT", "2", "relance"),
    ("GITHUB_REPOSITORY", "autre/oryx-api", "dépôt"), ("J4B_PHASE", "requalification", "phase"), ("RUNNER_TEMP", "/ailleurs", "runner")])
def test_the_runner_context_must_match_the_authorization(runner, name, value, reason):
    _authorize(runner)
    runner.env[name] = value
    with pytest.raises(gate.Blocked, match=reason):
        _authorize(runner)


def test_a_new_runner_cannot_reopen_nor_resume_a_lost_campaign(runner):
    auth = _authorize(runner)
    gate.open_campaign(auth, CONFIG, runner.remote)
    runner.push()
    Path(auth["ledger_path"]).unlink()  # le runner a disparu avec son disque
    for again in (lambda: gate.resume(auth, runner.remote), lambda: gate.open_campaign(auth, CONFIG, runner.remote),
                  lambda: gate.open_campaign({**auth, "campaign_id": "pilote-2", "cap_usd": 0.01}, CONFIG, runner.remote)):
        with pytest.raises(gate.Blocked):
            again()


SETTINGS = {"name": "j4b2-pilot", "protection_rules": [{"type": "required_reviewers"}, {"type": "branch_policy"}],
            "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}}
POLICIES = {"branch_policies": [{"name": BRANCH, "type": "branch"}]}


@pytest.mark.parametrize("settings, policies, reason", [
    ({**SETTINGS, "protection_rules": []}, POLICIES, "approbation"),
    ({**SETTINGS, "deployment_branch_policy": None}, POLICIES, "restriction"),
    (SETTINGS, {"branch_policies": []}, "seule la branche"),
    (SETTINGS, {"branch_policies": [{"name": "claude/*", "type": "branch"}]}, "seule la branche"),
    (SETTINGS, {"branch_policies": [*POLICIES["branch_policies"], {"name": "main", "type": "branch"}]}, "seule la branche"),
    ({"message": "Not Found"}, {}, "inattendu")])
def test_an_unprotected_environment_is_refused(settings, policies, reason, tmp_path, capsys):
    assert gate.environment_reasons(SETTINGS, POLICIES, BRANCH) == []
    for name, data in (("a.json", settings), ("b.json", policies)):
        (tmp_path / name).write_text(json.dumps(data), encoding="utf-8")
    assert bench.main(["environment", str(tmp_path / "a.json"), str(tmp_path / "b.json"), BRANCH], {}) == 3
    assert reason in capsys.readouterr().out


def test_a_bad_key_is_found_before_the_budget_is_engaged():
    seen = []

    def retrieve(model, timeout):
        seen.append(model)
        return SimpleNamespace(id=model)
    assert gate.preflight({}, CONFIG, client=SimpleNamespace(models=SimpleNamespace(retrieve=retrieve))) == seen
    assert set(seen) == {*PHASE["evaluators"], *PHASE["classifiers"], *PHASE["generators"]}

    def refuse(model, timeout):
        raise PermissionError("sk-ant-secret")
    with pytest.raises(gate.Blocked) as caught:
        gate.preflight({}, CONFIG, client=SimpleNamespace(models=SimpleNamespace(retrieve=refuse)))
    assert "sk-ant" not in str(caught.value) and caught.value.__suppress_context__


def test_the_template_alone_authorizes_nothing(sandbox):  # noqa: F811
    sandbox.auth = gate.template(BRANCH, campaign="pilote-1", ledger_path=sandbox.auth["ledger_path"])
    with pytest.raises(gate.Blocked):
        _authorize(sandbox)


def test_the_rehearsal_refuses_a_real_key_and_shares_nothing_with_the_real_budget(capsys, monkeypatch, tmp_path):
    assert bench.main(["repetition", "preflight"], {gate.KEY: "sk-ant-x"}) == 3
    assert "jamais de vraie clé" in capsys.readouterr().out
    assert gate.CAMPAIGNS == corpus.HERE / "campaigns" and gate.REHEARSALS.parent == gate.CAMPAIGNS
    monkeypatch.setattr(gate, "CAMPAIGNS", tmp_path)
    (tmp_path / "repetition").mkdir()
    (tmp_path / "repetition/repetition-1.json").write_text("{}", encoding="utf-8")
    assert gate.local_markers() == {}  # un marqueur de répétition n'est pas une campagne


def test_the_workflow_and_the_dependencies_are_part_of_what_is_authorized(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(corpus, "_digest", lambda paths: seen.extend(paths) or "x")
    corpus.fingerprints()
    assert {corpus.REPO / ".github/workflows/ci.yml", corpus.REPO / "ci/requirements-ci.txt"} <= set(seen)


# --------------------------------------------------------------------------
# Récupération
# --------------------------------------------------------------------------

@pytest.mark.parametrize("stop_after", [0, 1, 50, None])
def test_everything_already_paid_is_recovered_without_any_call(tmp_path, stop_after):
    identity = {**IDENTITY, "cap": 12 * ledger.NANO}
    path = tmp_path / "registre.sqlite"
    ledger.create(path, max_calls=PHASE["max_calls"], max_attempts=2, **identity)
    answers, sent = bench._simulated(), []

    def send(**kw):
        sent.append(1)
        if len(sent) - 1 == stop_after:
            raise KeyboardInterrupt
        if len(sent) == 4:
            raise ConnectionError  # échec ordinaire : la suite continue
        return answers(**kw)
    with ledger.Ledger(path, **identity) as book:
        answers.meter = bench._client(book, send)
        try:
            original = bench.finish(tmp_path, book, answers.meter, PHASE)
        except KeyboardInterrupt:
            original = None
        calls = book.export()
    if original is None:  # état exact laissé par un processus tué : la réservation est restée ouverte
        db = sqlite3.connect(path)
        db.executescript("DROP TRIGGER calls_final; UPDATE calls SET status='reserved', detail=NULL WHERE id=(SELECT MAX(id) FROM calls);")
        db.close()
    before = path.read_bytes()
    result = bench.recover(path, tmp_path / "livraison")
    assert path.read_bytes() == before
    assert len(result["export"]["calls"]) == len(calls) == len(sent)
    paid = [c["response"] for c in calls if c["status"] == "settled"]
    assert [c["response"] for c in result["export"]["calls"] if c["status"] == "settled"] == paid
    assert (tmp_path / "livraison/registre.sqlite").is_file()
    if original:
        assert result["report"] == original["report"] and result["export"] == original["export"]
    else:
        assert result["report"]["stopped"].startswith("ReplayEnded")
    with pytest.raises(FileExistsError):
        bench.recover(path, tmp_path / "livraison")


def test_the_simulated_sender_of_the_rehearsal_is_the_existing_oracle():
    assert isinstance(bench._simulated(), oracle.Simulated)
