"""Sonde de traçabilité du correctif de clôture B1 (V0-T08 Lot 2C, PR 5 § 33.11).

N'EST PAS collectée par la suite (nom hors motif test_*.py) : elle est exécutée
explicitement, à l'identique, sur une copie `git worktree` du SHA initial
877ae1cd1d7bffaec6aa8ed40b85a409fe5f9626 et sur la tête testée, par
tests/test_activity_orchestrator_closure_b1_evidence.py.

AUCUNE assertion diagnostique : chaque scénario ENREGISTRE les rapports SQL
réels (PostgreSQL, migrations et contraintes actives, données synthétiques)
puis les transmet au superviseur réel (ActivityOrchestrator._supervise_diagnostic)
et enregistre les transitions effectivement émises à chaque étape. Une
observation incorrecte n'interrompt donc jamais l'expérience avant la
supervision. Sortie : une ligne JSON par scénario dans le fichier désigné par
B1_EVIDENCE_OUT. Aucun identifiant métier n'est enregistré.
"""
import hashlib
import inspect
import json
import os
from datetime import timedelta

from core import _activity_lifecycle_diagnostics as diagnostics
from core import _activity_lifecycle_sweeps as sweeps
from tests import test_activity_orchestrator_closure_b1 as b1
from tests.activity_orchestrator_support import USERS, sql
from tests.test_activity_event_finalization import clock, db, engine  # noqa: F401 — fixtures
from tests.test_activity_orchestrator_closure_b1 import forged  # noqa: F401 — fixture
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

H, S = timedelta(hours=1), timedelta(seconds=1)


def _emit(scenario, payload):
    path = os.environ.get("B1_EVIDENCE_OUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps({"scenario": scenario, **payload}, sort_keys=True, default=str) + "\n")


def _report(report):
    return {"execution": report.execution, "coverage": report.coverage, **b1.observed(report),
            "conclusive": report.conclusive(),
            "absence_established_overdue": report.absence_established(diagnostics.OVERDUE)}


class _Steps:
    """Étapes d'un scénario : rapport SQL réel -> superviseur réel ->
    transitions émises pendant CETTE étape et alertes actives après elle."""

    def __init__(self, db):  # noqa: F811
        self.db, self.orc, self.steps = db, b1._orchestrator(db), []

    def supervise(self, label):
        report = diagnostics.run_diagnostic(self.db, b1.NAME)
        before = len(self.orc.supervisor.emitted)
        self.orc._supervise_diagnostic(report)
        emitted = list(self.orc.supervisor.emitted)[before:]
        self.steps.append({
            "step": label, "report": _report(report),
            "emitted": [f"{a.scope}:{a.code}:{a.transition}" for a in emitted],
            "active": [f"{scope}:{code}" for scope, code, _ in self.orc.supervisor.active()]})


def test_code_identity():
    source = inspect.getsource(diagnostics._campaign_proof_probes)
    with open(diagnostics.__file__, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    _emit("code_identity", {"diagnostics_file_sha256": digest,
                            "diagnostics_file": os.path.relpath(diagnostics.__file__, os.getcwd()),
                            "predicate": [line.strip() for line in source.splitlines() if "unreliable =" in line]})


def test_b1a(db, clock, forged):  # noqa: F811
    campaign, proof = b1.scenario_b1a(db, clock.now)
    report = _report(diagnostics.run_diagnostic(db, b1.NAME))
    before = b1._world(db, campaign)
    outcome = b1._purge(db, proof)
    mutated = b1._world(db, campaign) != before
    _, control = b1.scenario_b1a_control(db, clock.now)
    control_outcome = b1._purge(db, control)
    _emit("B1-A", {"report": report, "purge_campaign_proof": f"{outcome.outcome}/{outcome.reason}",
                   "mutated": mutated, "control": f"{control_outcome.outcome}/{control_outcome.reason}"})


def test_b1b(db, clock, forged):  # noqa: F811
    campaign, proof = b1.scenario_b1b(db, clock.now)
    report = _report(diagnostics.run_diagnostic(db, b1.NAME))
    selected = proof in b1._selected(db)
    before = b1._world(db, campaign)
    outcome = b1._purge(db, proof)
    mutated = b1._world(db, campaign) != before
    _, control = b1.scenario_b1b(db, clock.now, USERS[1], certified=-H)
    control_outcome = b1._purge(db, control)
    _emit("B1-B", {"report": report, "selected_by_page": selected,
                   "purge_campaign_proof": f"{outcome.outcome}/{outcome.reason}", "mutated": mutated,
                   "control": f"{control_outcome.outcome}/{control_outcome.reason}"})


def test_s1_retention_overdue(db, clock, forged):  # noqa: F811
    """10.1 : la preuve fiable échue disparaît (purge PR 4), une preuve
    indéterminable d'une campagne non échue demeure."""
    run = _Steps(db)
    _, reliable = b1.scenario_reliable(db, clock.now, USERS[0], deadline=-300 * S)
    run.supervise("1_reliable_overdue_300s")
    purged = b1._purge(db, reliable)
    b1.scenario_b1b(db, clock.now, USERS[1])
    run.supervise("2_reliable_purged_indeterminate_remains")
    clock.advance(hours=2)  # certification désormais passée : observation conclusive
    run.supervise("3_conclusive_after_2h")
    _emit("S1", {"purge_reliable": f"{purged.outcome}/{purged.reason}", "steps": run.steps})


def test_s2_severe_overdue_zero(db, clock, forged):  # noqa: F811
    """10.2 : alerte sévère ouverte ; ensuite overdue = 0 et une preuve
    indéterminable demeure."""
    run = _Steps(db)
    _, severe = b1.scenario_reliable(db, clock.now, USERS[0], deadline=-H)
    run.supervise("1_reliable_overdue_3600s")
    purged = b1._purge(db, severe)
    b1.scenario_b1b(db, clock.now, USERS[1])
    run.supervise("2_overdue_zero_indeterminate_remains")
    clock.advance(hours=2)
    run.supervise("3_conclusive_after_2h")
    _emit("S2", {"purge_reliable": f"{purged.outcome}/{purged.reason}", "steps": run.steps})


def test_s3_severe_with_reliable_300s(db, clock, forged):  # noqa: F811
    """10.3 : alerte sévère ouverte ; après traitement de la preuve sévère,
    restent une preuve fiable en retard de 300 s et une preuve indéterminable
    SANS retard apparent (campagne active non échue)."""
    run = _Steps(db)
    _, severe = b1.scenario_reliable(db, clock.now, USERS[0], deadline=-H)
    b1.scenario_reliable(db, clock.now, USERS[1], deadline=-300 * S)
    run.supervise("1_overdue_3600s_and_300s")
    purged = b1._purge(db, severe)
    b1.scenario_b1b(db, clock.now, USERS[2])
    run.supervise("2_reliable_300s_and_indeterminate")
    # Retrait de l'indétermination (procédure L6 hors orchestrateur) : observation conclusive, retard 300 s.
    sql(db, "DELETE FROM product_activity_proof_registry WHERE status = 'certified'")
    run.supervise("3_conclusive_reliable_300s")
    _emit("S3", {"purge_severe": f"{purged.outcome}/{purged.reason}", "steps": run.steps})


def test_mixed(db, clock, forged):  # noqa: F811
    b1.scenario_mixed(db, clock.now)
    run = _Steps(db)
    run.supervise("mixed_A10d_B25d_C60d_future_resolution")
    _emit("mixed", {"steps": run.steps})


def test_route_scope(db, clock, forged):  # noqa: F811
    b1.scenario_b1a(db, clock.now)
    run = _Steps(db)
    totals = {"units": 0, "kinds": {}, "examined": 0, "established": 0, "uncertain": 0}
    run.orc._page_unit(run.orc._routes[sweeps.CAMPAIGN_PROOF_PURGE], totals)  # vraie page PR 4
    run.supervise("route_page_then_diagnostic")
    _emit("route_scope", {"steps": run.steps,
                          "journal": [f"{a.scope}:{a.code}:{a.transition}" for a in run.orc.supervisor.emitted]})
