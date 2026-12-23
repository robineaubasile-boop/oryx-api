"""V0-T08 Lot 2C — traçabilité du correctif de clôture B1 (complément de
preuves post-audit indépendant de la PR #260, docs/v0_t08_2c_pr5.md § 33.11).

Rend VÉRIFIABLES dans le journal de la CI (GitHub Actions, PostgreSQL 16 et
18) les deux démonstrations dont l'audit indépendant n'a pas pu attester
l'exécution :

- B1-AUDIT-01 : reproduction sur le SHA INITIAL EXACT
  877ae1cd1d7bffaec6aa8ed40b85a409fe5f9626 (copie `git worktree` isolée,
  vérifiée par son SHA et par le prédicat de son module de diagnostics), puis
  mêmes scénarios sur la tête testée : contre-épreuves B1 et sonde de
  supervision SANS assertion diagnostique (tests/b1_evidence_probe.py), dont
  les rapports SQL réels sont transmis au superviseur réel ;
- B1-AUDIT-02 : mutations M1 à M5 appliquées à une copie `git worktree` de la
  tête testée (patch exact publié), contre-épreuves B1 exécutées, sortie brute
  publiée, assertion discriminante extraite.

Aucune modification fonctionnelle : copies isolées hors du dépôt, retirées
après usage ; même base PostgreSQL jetable que la suite (garde-fous
historiques de tests/pg_guard.py), schéma recréé par chaque exécution
imbriquée. Sorties publiées ligne à ligne avec le préfixe « B1-EVIDENCE| »,
qui ne peut jamais être pris pour la ligne de résumé de la suite
(ci/check_test_report.py). Données exclusivement synthétiques.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from tests.test_migration_0002_analysis_sessions import REPO_ROOT

INITIAL = "877ae1cd1d7bffaec6aa8ed40b85a409fe5f9626"
DIAGNOSTICS = "core/_activity_lifecycle_diagnostics.py"
B1_TESTS = "tests/test_activity_orchestrator_closure_b1.py"
PROBE = "tests/b1_evidence_probe.py"
SCOPE = "diagnostic_campaign_proof_purge"
HEAD_PREDICATE = "    unreliable = _unreliable(*_campaign_unreliable(c, now), _future(now, p.created_at))\n"
FIX_PREDICATE = ("    unreliable = _unreliable(*_campaign_unreliable(c, now), _future(now, p.created_at, p.certified_at, "
                 "p.resolved_at))\n")
# Seuls fichiers dont la tête testée peut différer du SHA initial (aucun autre code de production).
ALLOWED_DIFF = {DIAGNOSTICS, B1_TESTS, PROBE, "tests/test_activity_orchestrator_closure_b1_evidence.py",
                "docs/v0_t08_2c_pr5.md"}
ALLOWED_DIFF_PREFIX = "docs/evidence/v0_t08_2c_b1/"
# V0-T08/A1 (nominatif) : le référentiel B1 ci-dessus se rapporte à l'arbre mergé de la PR #260 (base de la PR A1) ;
# il y reste vérifié À L'IDENTIQUE. Après lui, la tête ne peut différer que par l'inventaire EXACT de la PR A1, dont
# trois fichiers de production nommés (docs/v0_t08_a1.md § 2).
B1_MERGED = "e5cab93cf905096ee53be72a3e201b7f9a07e288"
A1_PRODUCTION = ["core/_activity_event_finalization.py", "core/_activity_proof_bridge.py",
                 "core/_activity_transactions.py"]
A1_DIFF = set(A1_PRODUCTION) | {
    "docs/v0_t08_a1.md", "tests/test_activity_a1_bridge.py", "tests/test_activity_a1_transactions.py",
    "tests/test_activity_event_finalization_chain.py", "tests/test_activity_event_lifecycle.py",
    "tests/test_activity_orchestrator_closure_b1_evidence.py", "tests/test_activity_participation_lifecycle_stress.py",
    "tests/test_activity_proof_bridge.py", "tests/test_activity_proof_lifecycle.py"}
# V0-T08/A2 (nominatif) : l'inventaire A1 ci-dessus reste vérifié À L'IDENTIQUE sur l'intervalle B1 mergé → A1 mergé
# (PR #261) ; après l'arbre A1 mergé, la tête ne peut différer que par l'inventaire EXACT de la PR A2, dont quatre
# fichiers de production nommés (docs/v0_t08_a2.md § 2).
A1_MERGED = "81a406df5a65d178b56c5abfaf257e0d7bd3577b"
A2_PRODUCTION = ["core/_activity_proof_bridge.py", "core/_activity_temporal.py", "core/product_analytics/proofs.py",
                 "core/product_analytics/sessions.py"]
A2_DIFF = set(A2_PRODUCTION) | {
    "docs/v0_t08_a2.md", "tests/test_activity_a1_bridge.py", "tests/test_activity_a2_bridge.py",
    "tests/test_activity_a2_temporal.py", "tests/test_activity_orchestrator_closure_b1_evidence.py",
    "tests/test_activity_proof_bridge.py", "tests/test_product_analytics_dormancy.py"}
A2_DIFF_PREFIX = "docs/evidence/v0_t08_a2/"
# V0-T08/A3 (nominatif, extension de mandat accordée par le fondateur pour le correctif B01 de la PR #263) :
# l'inventaire A2 ci-dessus reste vérifié À L'IDENTIQUE sur l'intervalle A1 mergé → A2 mergé (PR #262) ; après
# l'arbre A2 mergé, la tête ne peut différer que par l'inventaire EXACT de la PR A3, sans aucun fichier de
# production (docs/v0_t08_a3.md § B).
A2_MERGED = "cc9ecb97c7a4ec78116d415293988e94289d7f54"
A3_PRODUCTION = []
A3_DIFF = {"docs/v0_t08_a3.md", "tests/test_activity_orchestrator_closure_b1_evidence.py", "tests/test_v0_t08_a3.py"}
# Borne de l'intervalle A3 : commit de fusion de la PR #263 (identité vérifiée par le test : fusion à deux parents,
# premier parent A2_MERGED, second parent la tête A3_HEAD de la PR, arbre A3_MERGED_TREE, ancêtre de la tête testée).
# L'inventaire A3 ci-dessus reste vérifié À L'IDENTIQUE sur l'intervalle A2 mergé → A3 mergé ; les chantiers
# postérieurs à cette fusion relèvent de leurs propres contrôles, pas du référentiel historique B1/A1/A2/A3.
A3_MERGED = "5c6aa591ad6954a7104727827920b525036cc9e1"
A3_HEAD = "2ef33b285b76157d0f7b41f1e3c21957ef08ae97"
A3_MERGED_TREE = "ba6cb6c47d300c78049b794aad3b03d1647f53dd"
PREFIX = "B1-EVIDENCE| "
LINE = re.compile(r"^(PASSED|FAILED|ERROR) tests/test_activity_orchestrator_closure_b1\.py::(\S+)")
SUMMARY = re.compile(r"^(?:=+ )?(?P<body>[0-9]+ [a-z]+(?:, [0-9]+ [a-z]+)*) in [0-9.]+s")
ASSERTION = re.compile(r"^E\s+(assert |AssertionError)", re.M)
TECHNICAL = re.compile(r"^E\s+(?!AssertionError)[A-Za-z_.]*(Error|Exception)\b", re.M)

# Mutations LOCALES au prédicat de _campaign_proof_probes ; M4 ne modifie jamais _future().
MUTANTS = {
    "M1": ("omission de certified_at",
           "    unreliable = _unreliable(*_campaign_unreliable(c, now), _future(now, p.created_at, p.resolved_at))\n"),
    "M2": ("omission de resolved_at",
           "    unreliable = _unreliable(*_campaign_unreliable(c, now), _future(now, p.created_at, p.certified_at))\n"),
    "M3": ("nouveaux instants vérifiés seulement si la campagne est échue",
           "    unreliable = _unreliable(*_campaign_unreliable(c, now), _future(now, p.created_at),\n"
           "                             and_(c.status != common.PLANNED, _deadline_reached(deadline, now),\n"
           "                                  _future(now, p.certified_at, p.resolved_at)))\n"),
    "M4": (">= au lieu de > pour les seuls nouveaux instants",
           "    unreliable = _unreliable(*_campaign_unreliable(c, now), _future(now, p.created_at),\n"
           "                             *(and_(i.is_not(None), i >= now) for i in (p.certified_at, p.resolved_at)))\n"),
    "M5": ("purge_after_at traité comme instant historique",
           "    unreliable = _unreliable(*_campaign_unreliable(c, now),\n"
           "                             _future(now, p.created_at, p.certified_at, p.resolved_at, p.purge_after_at))\n"),
}
# Nombre d'échecs mesuré avant ce harnais (§ 33.4) et contre-épreuve discriminante attendue, avec le
# motif de l'assertion qui doit échouer pour la raison attendue.
EXPECTED = {
    "M1": (20, "test_t02_a_future_certification_on_an_active_campaign_is_indeterminate",
           r"\{'indeterminate': 0\} != \{'indeterminate': 1\}"),
    "M2": (17, "test_t01_a_future_resolution_on_an_expired_terminal_campaign_is_indeterminate",
           r"\{'overdue': 1\} != \{'overdue': 0\}"),
    "M3": (22, "test_t02_a_future_certification_on_an_active_campaign_is_indeterminate",
           r"\{'indeterminate': 0\} != \{'indeterminate': 1\}"),
    "M4": (3, "test_t10_certified_at_equal_to_the_clock_is_not_future_one_microsecond_later_it_is",
           r"\{'indeterminate': 1\} != \{'indeterminate': 0\}"),
    "M5": (10, "test_t09_legitimately_future_contractual_deadlines_are_never_historical_instants",
           r"\{'indeterminate': [1-9]\} != \{'indeterminate': 0\}"),
}
# Contre-épreuves de comportement HISTORIQUE : seules réussites attendues sur le SHA initial (36).
HISTORICAL = re.compile(r"^(test_t03_t04_the_same_proof_with_a_coherent_chronology_keeps_its_historical_observations"
                        r"|test_t04_the_pr4_primitive_alone_decides_and_never_deletes_an_indeterminable_proof"
                        r"|test_t09_legitimately_future_contractual_deadlines_are_never_historical_instants"
                        r"|test_t11_an_empty_registry_is_a_conclusive_absence"
                        r"|test_t11_every_registry_state_on_an_expired_campaign\[(pending|certified_past|"
                        r"rejected_uncertified|rejected_certified|indeterminate_coherent)\]"
                        r"|test_t05_10_4_the_supervision_matrix_with_real_reports\[[0-9a-z]+-conclusive\])")


def _git(*args, cwd=REPO_ROOT, check=True):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} : {done.stderr.strip()}")
    return done.stdout


def _publish(capsys, title, text):
    with capsys.disabled():
        print(f"\n{PREFIX}===== BEGIN {title} =====")
        for line in text.splitlines():
            print(PREFIX + line)
        print(f"{PREFIX}===== END {title} =====", flush=True)


@pytest.fixture
def worktrees(tmp_path):
    """Copies `git worktree` isolées, hors du dépôt, toujours retirées."""
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{INITIAL}^{{commit}}"], cwd=REPO_ROOT,
                      capture_output=True).returncode != 0:
        pytest.skip("historique git indisponible")
    created = []

    def add(revision, name):
        path = tmp_path / name
        _git("worktree", "add", "--detach", str(path), revision)
        created.append(path)
        return path
    yield add
    for path in created:
        _git("worktree", "remove", "--force", str(path), check=False)
    _git("worktree", "prune", check=False)


def _pytest(cwd, *args, out=None):
    env = dict(os.environ)
    env.pop("B1_EVIDENCE_OUT", None)
    if out is not None:
        env["B1_EVIDENCE_OUT"] = str(out)
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-o", "addopts=", *args]
    done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=900)
    return done, "$ (cwd=<copie>) " + " ".join(["python"] + command[1:]) + "\n" + done.stdout + done.stderr


def _outcomes(output):
    results = {}
    for line in output.splitlines():
        match = LINE.match(line)
        if match:
            results[match.group(2)] = match.group(1)
    summary = [SUMMARY.match(line) for line in output.splitlines()]
    counts = {}
    for match in [m for m in summary if m][-1:]:
        for part in match.group("body").split(", "):
            number, label = part.split(" ")
            counts[label] = int(number)
    return results, counts


def _scenarios(path):
    return {record.pop("scenario"): record for record in map(json.loads, path.read_text().splitlines())}


def _step(record, label):
    [found] = [step for step in record["steps"] if step["step"] == label]
    return found


def _tested_revision():
    return _git("rev-parse", "HEAD").strip(), _git("rev-parse", "HEAD^{tree}").strip()


def test_the_tested_tree_differs_from_the_initial_sha_only_by_the_b1_files(capsys):
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{INITIAL}^{{commit}}"], cwd=REPO_ROOT,
                      capture_output=True).returncode != 0:
        pytest.skip("historique git indisponible")
    revision, tree = _tested_revision()
    names = _git("diff", "--name-only", INITIAL, B1_MERGED).split()
    stat = _git("diff", "--stat", INITIAL, B1_MERGED, "--", "core", "alembic", "api.py", "ci", ".github")
    after = _git("diff", "--name-only", B1_MERGED, A1_MERGED).split()
    a2 = _git("diff", "--name-only", A1_MERGED, A2_MERGED).split()
    # Identité du commit de fusion A3 (PR #263) avant tout usage comme borne.
    assert _git("rev-parse", f"{A3_MERGED}^{{commit}}").strip() == A3_MERGED
    assert _git("rev-list", "--parents", "-n", "1", A3_MERGED).split() == [A3_MERGED, A2_MERGED, A3_HEAD]
    assert _git("rev-parse", f"{A3_MERGED}^{{tree}}").strip() == A3_MERGED_TREE
    a3 = _git("diff", "--name-only", A2_MERGED, A3_MERGED).split()
    _publish(capsys, "REFERENTIAL", f"tested commit {revision}\ntested tree {tree}\ninitial {INITIAL}\n"
             f"B1 merged tree {B1_MERGED}\nA1 merged tree {A1_MERGED}\nA2 merged tree {A2_MERGED}\n"
             f"A3 merged commit {A3_MERGED} (PR #263, parents {A2_MERGED} {A3_HEAD}, tree {A3_MERGED_TREE})\n"
             "files changed from initial to the B1 merged tree:\n" + "\n".join(names) + "\nproduction/CI diff stat:\n"
             + stat + "\nfiles changed from the B1 merged tree to the A1 merged tree (V0-T08/A1):\n" + "\n".join(after)
             + "\nfiles changed from the A1 merged tree to the A2 merged tree (V0-T08/A2):\n" + "\n".join(a2)
             + "\nfiles changed from the A2 merged tree to the A3 merged commit (V0-T08/A3):\n" + "\n".join(a3))
    assert names and all(name in ALLOWED_DIFF or name.startswith(ALLOWED_DIFF_PREFIX) for name in names), names
    assert [name for name in names if name.startswith(("core/", "alembic/", "ci/", ".github/"))] == [DIAGNOSTICS]
    assert set(after) <= A1_DIFF, sorted(set(after) - A1_DIFF)
    assert [name for name in after if not name.startswith(("tests/", "docs/"))] == A1_PRODUCTION, after
    assert all(name in A2_DIFF or name.startswith(A2_DIFF_PREFIX) for name in a2), sorted(set(a2) - A2_DIFF)
    assert [name for name in a2 if not name.startswith(("tests/", "docs/"))] == A2_PRODUCTION, a2
    assert subprocess.run(["git", "merge-base", "--is-ancestor", A2_MERGED, "HEAD"], cwd=REPO_ROOT).returncode == 0
    assert subprocess.run(["git", "merge-base", "--is-ancestor", A3_MERGED, "HEAD"], cwd=REPO_ROOT).returncode == 0
    assert set(a3) <= A3_DIFF, sorted(set(a3) - A3_DIFF)
    assert [name for name in a3 if not name.startswith(("tests/", "docs/"))] == A3_PRODUCTION, a3


def test_b1_audit_01_reproduction_on_the_exact_initial_sha_then_on_the_tested_head(capsys, worktrees, tmp_path):
    initial = worktrees(INITIAL, "initial")
    assert _git("rev-parse", "HEAD", cwd=initial).strip() == INITIAL
    source = (initial / DIAGNOSTICS).read_text(encoding="utf-8")
    assert source.count(HEAD_PREDICATE) == 1 and FIX_PREDICATE not in source
    for name in (B1_TESTS, PROBE):  # seules additions à la copie : les contre-épreuves et la sonde
        shutil.copyfile(REPO_ROOT / name, initial / name)
    status = _git("status", "--porcelain", cwd=initial)
    _publish(capsys, f"INITIAL WORKTREE {INITIAL}", f"HEAD {INITIAL}\nstatus --porcelain:\n{status}"
             f"predicate in {DIAGNOSTICS}:\n{HEAD_PREDICATE}")
    assert sorted(status.split()) == sorted(["??", B1_TESTS, "??", PROBE])

    # 1. Sonde de supervision (aucune assertion diagnostique) sur le SHA initial.
    head_out = tmp_path / "probe-initial.jsonl"
    done, text = _pytest(initial, "-q", "-rA", PROBE, out=head_out)
    _publish(capsys, f"PROBE ON INITIAL {INITIAL}", text + "\n--- JSON ---\n" + head_out.read_text())
    assert done.returncode == 0
    initial_runs = _scenarios(head_out)
    assert initial_runs["code_identity"]["diagnostics_file"] == DIAGNOSTICS
    assert initial_runs["code_identity"]["predicate"] == [HEAD_PREDICATE.strip()]
    a, b = initial_runs["B1-A"], initial_runs["B1-B"]
    assert (a["report"]["overdue"], a["report"]["max_overdue_seconds"], a["report"]["individual_not_due"],
            a["report"]["indeterminate"], a["report"]["conclusive"]) == (1, 5_184_000, 1, 0, True)
    assert (a["purge_campaign_proof"], a["mutated"], a["control"]) == ("unknown/clock_incoherent", False, "purged/None")
    assert (b["report"]["overdue"], b["report"]["indeterminate"], b["report"]["conclusive"],
            b["report"]["absence_established_overdue"], b["selected_by_page"]) == (0, 0, True, True, False)
    assert (b["purge_campaign_proof"], b["mutated"], b["control"]) == ("unknown/clock_incoherent", False, "not_due/None")
    # Transitions recovered INJUSTIFIÉES effectivement émises par le superviseur (SHA initial).
    s1 = _step(initial_runs["S1"], "2_reliable_purged_indeterminate_remains")
    assert f"{SCOPE}:retention_overdue:recovered" in s1["emitted"]
    s2 = _step(initial_runs["S2"], "2_overdue_zero_indeterminate_remains")
    assert {f"{SCOPE}:retention_overdue:recovered", f"{SCOPE}:retention_overdue_severe:recovered"} <= set(
        s2["emitted"])
    s3 = _step(initial_runs["S3"], "2_reliable_300s_and_indeterminate")
    assert (s3["report"]["overdue"], s3["report"]["max_overdue_seconds"]) == (1, 300)
    assert f"{SCOPE}:retention_overdue_severe:recovered" in s3["emitted"]
    assert f"{SCOPE}:retention_overdue" in s3["active"]

    # 2. Contre-épreuves B1 sur le SHA initial : échecs d'assertion seulement, réussites = comportements historiques.
    done, text = _pytest(initial, "-q", "-rA", "--tb=line", B1_TESTS)
    _publish(capsys, f"B1 COUNTER-PROOFS ON INITIAL {INITIAL}", text)
    results, counts = _outcomes(text)
    assert {k: v for k, v in counts.items() if not k.startswith("warning")} == {"failed": 39, "passed": 36}, counts
    assert "ERROR" not in results.values()
    assert {name for name, state in results.items() if state == "PASSED"} == {
        name for name in results if HISTORICAL.match(name)}

    # 3. Mêmes scénarios de supervision sur la tête testée.
    fixed_out = tmp_path / "probe-tested.jsonl"
    revision, _ = _tested_revision()
    done, text = _pytest(REPO_ROOT, "-q", "-rA", PROBE, out=fixed_out)
    _publish(capsys, f"PROBE ON TESTED HEAD {revision}", text + "\n--- JSON ---\n" + fixed_out.read_text())
    assert done.returncode == 0
    fixed = _scenarios(fixed_out)
    assert fixed["code_identity"]["predicate"] == [FIX_PREDICATE.strip()]
    assert (fixed["B1-A"]["report"]["indeterminate"], fixed["B1-A"]["report"]["conclusive"]) == (1, False)
    assert (fixed["B1-B"]["report"]["indeterminate"], fixed["B1-B"]["report"]["conclusive"]) == (1, False)
    for scenario, label, kept in (
            ("S1", "2_reliable_purged_indeterminate_remains", {"retention_overdue"}),
            ("S2", "2_overdue_zero_indeterminate_remains", {"retention_overdue", "retention_overdue_severe"}),
            ("S3", "2_reliable_300s_and_indeterminate", {"retention_overdue", "retention_overdue_severe"})):
        step = _step(fixed[scenario], label)
        assert not [t for t in step["emitted"] if t.endswith(":recovered")], (scenario, step)
        assert {f"{SCOPE}:{code}" for code in kept | {"integrity_anomaly"}} <= set(step["active"]), (scenario, step)
    # Récupération LÉGITIME après une observation conclusive.
    assert {f"{SCOPE}:retention_overdue:recovered", f"{SCOPE}:integrity_anomaly:recovered"} <= set(
        _step(fixed["S1"], "3_conclusive_after_2h")["emitted"])
    assert {f"{SCOPE}:retention_overdue:recovered", f"{SCOPE}:retention_overdue_severe:recovered"} <= set(
        _step(fixed["S2"], "3_conclusive_after_2h")["emitted"])
    legit = _step(fixed["S3"], "3_conclusive_reliable_300s")
    assert f"{SCOPE}:retention_overdue_severe:recovered" in legit["emitted"]
    assert f"{SCOPE}:retention_overdue" in legit["active"]  # le retard fiable de 300 s demeure


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_b1_audit_02_each_mutant_is_detected_by_the_b1_counter_proofs(capsys, worktrees, mutant):
    label, replacement = MUTANTS[mutant]
    revision, tree = _tested_revision()
    copy = worktrees("HEAD", f"mutant-{mutant}")
    path = copy / DIAGNOSTICS
    source = path.read_text(encoding="utf-8")
    assert source.count(FIX_PREDICATE) == 1
    path.write_text(source.replace(FIX_PREDICATE, replacement), encoding="utf-8")
    patch = _git("diff", cwd=copy)
    assert _git("diff", "--name-only", cwd=copy).split() == [DIAGNOSTICS]
    done, text = _pytest(copy, "-q", "-rA", "--tb=short", B1_TESTS)
    expected, discriminating, fragment = EXPECTED[mutant]
    results, counts = _outcomes(text)
    block = _failure_block(text, discriminating)
    _publish(capsys, f"MUTANT {mutant} ({label}) FROM {revision} (tree {tree})",
             f"--- patch ---\n{patch}--- run ---\n{text}--- discriminating assertion ({discriminating}) ---\n{block}")
    assert "ERROR" not in results.values() and "error" not in counts and "errors" not in counts
    assert counts.get("failed") == expected and counts.get("passed") == 75 - expected, counts
    assert results.get(discriminating) == "FAILED"
    assert ASSERTION.search(block) and re.search(fragment, block), block
    # Aucun échec technique (fixture, contrainte, syntaxe, connexion) n'est compté comme une détection.
    assert not [n for n, s in results.items() if s == "FAILED" and TECHNICAL.search(_failure_block(text, n))]
    # La copie de travail du dépôt n'est jamais touchée.
    assert _git("diff", "--name-only", "--", DIAGNOSTICS) == ""


def _failure_block(output, name):
    """Section de traceback d'une contre-épreuve en échec (--tb=short)."""
    lines, block, inside = output.splitlines(), [], False
    header = re.compile(r"^_+ (\S+) _+$")
    for line in lines:
        match = header.match(line)
        if match:
            inside = match.group(1) == name
            continue
        if inside and (line.startswith("=") or line.startswith("----")):
            inside = False
        if inside:
            block.append(line)
    return "\n".join(block)

