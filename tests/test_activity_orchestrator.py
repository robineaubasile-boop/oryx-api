"""V0-T08 Lot 2C PR 5 — orchestrateur DORMANT du cycle de vie analytique :
contrats statiques et dormance, ordonnancement pur (horloge monotone
déterministe, coordination simulée), bornes hautes, comparaisons de
curseurs, rapports, diagnostics et supervision contre un VRAI PostgreSQL
(16 et 18 en CI).

La coordination simulée de ce fichier ne prouve JAMAIS la possession
PostgreSQL : voir tests/test_activity_orchestrator_concurrency.py.
"""
import ast
import json
import logging
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core import _activity_campaign_lifecycle as cb
from core import _activity_event_lifecycle as eb
from core import _activity_lifecycle_diagnostics as diagnostics
from core import _activity_lifecycle_sweeps as sweeps
from core import _activity_orchestrator as orchestrator
from core import _activity_orchestrator_lock as coordination
from core import _activity_orchestrator_observability as observability
from core import _activity_participation_lifecycle as sb
from core import _activity_proof_lifecycle as pb
from core.product_analytics import campaign_lifecycle as cl
from core.product_analytics import common
from core.product_analytics import event_lifecycle as el
from core.product_analytics import participation_lifecycle as sl
from core.product_analytics import proof_lifecycle as pl
from core.product_analytics import proofs
from tests.activity_orchestrator_support import (
    PAGE_FUNCTIONS,
    PR5_MODULES,
    USERS,
    FakeHandle,
    Harness,
    check_pr5_module,
    cleanup,
    cursor_for,
    forge_lifecycle_dataset,
    forge_users,
    quiet_report,
    report_for,
    sql,
)
from tests.test_activity_event_finalization import clock, db, engine  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import REPO_ROOT, _script_directory, pg_url  # noqa: F401

O = orchestrator
R = sweeps.ROUTES_BY_NAME


def _until_idle(orc, limit=300):
    """Cycles jusqu'à l'inactivité, BORNÉS : une régression échoue au lieu de boucler."""
    for _ in range(limit):
        if orc.run_cycle().outcome == O.IDLE:
            return
    raise AssertionError("aucune inactivité atteinte en %d cycles" % limit)


# ==========================================================================
# A. Dormance, contrats statiques et registre fermé (sans base)
# ==========================================================================

PROBE = r'''
import json, signal, socket, sys
socket.socket.connect = lambda self, address: (_ for _ in ()).throw(OSError("réseau interdit"))
handlers = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
import sqlalchemy as sa
from core import _activity_orchestrator as o
from core import _activity_orchestrator_lock as lock
before = {t.name for t in __import__("threading").enumerate()}
orc = o.ActivityOrchestrator(sa.create_engine("postgresql+psycopg2://u@127.0.0.1:1/oryx_none_test"))
handle = lock.CoordinationHandle(sa.create_engine("postgresql+psycopg2://u@127.0.0.1:1/oryx_none_test"))
print(json.dumps({"state": orc.state, "held": handle.held, "threads": sorted({t.name for t in
      __import__("threading").enumerate()} - before),
      "signals_unchanged": all(signal.getsignal(s) == h for s, h in handlers.items())}))
'''

API_PROBE = r'''
import json, socket, sys
socket.socket.connect = lambda self, address: (_ for _ in ()).throw(OSError("réseau interdit"))
import api
names = ("core._activity_orchestrator", "core._activity_orchestrator_lock", "core._activity_lifecycle_sweeps",
         "core._activity_lifecycle_diagnostics", "core._activity_orchestrator_observability")
print(json.dumps({"loaded": sorted(n for n in names if n in sys.modules)}))
'''


def _python(probe, environment=None):
    from tests.test_f2_http_dormancy import _clean_env
    out = subprocess.run([sys.executable, "-c", probe], cwd=REPO_ROOT, capture_output=True, text=True,
                         env=_clean_env(environment or {}), timeout=180)
    assert out.returncode == 0, out.stderr[-3000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_import_and_construction_open_no_connection_no_thread_and_no_signal_handler():
    result = _python(PROBE)
    assert result["state"] == "created" and result["held"] is False and result["threads"] == []
    assert result["signals_unchanged"] is True


@pytest.mark.parametrize("environment", [{}, {"ORYX_ORCHESTRATOR": "1", "ORYX_ACTIVITY_ORCHESTRATOR": "1",
                                              "ORYX_PRODUCT_ANALYTICS": "1", "ORYX_V0_T08_ENABLED": "1",
                                              "ORYX_F2_ENABLED": "1"}])
def test_the_real_api_never_loads_the_orchestrator_whatever_the_environment(environment):
    assert _python(API_PROBE, environment) == {"loaded": []}


MARKERS = ("_activity_orchestrator", "_activity_lifecycle_sweeps", "_activity_lifecycle_diagnostics",
           "ActivityOrchestrator", "CoordinationHandle", "run_until_stopped", "0x4F525958")


def test_nothing_outside_the_tests_and_the_documentation_names_the_orchestrator():
    offenders = []
    for path in sorted(REPO_ROOT.rglob("*")):
        if (not path.is_file() or path in PR5_MODULES or ".git" in path.parts or "__pycache__" in path.parts
                or "node_modules" in path.parts or path.suffix not in (".py", ".js", ".html", ".ts", ".json", ".sh",
                                                                        ".yml", ".yaml", ".toml", ".ini", ".cfg",
                                                                        ".txt", ".mjs", ".md", ".service",
                                                                        ".Procfile")):
            continue
        relative = path.relative_to(REPO_ROOT)
        if relative.parts[0] in ("tests", "docs"):
            continue
        if any(marker in path.read_text(encoding="utf-8", errors="ignore") for marker in MARKERS):
            offenders.append(str(relative))
    assert offenders == []
    for name in ("Procfile", "railway.json", "railway.toml", "nixpacks.toml"):
        candidate = REPO_ROOT / name
        if candidate.exists():
            assert not any(m in candidate.read_text(encoding="utf-8") for m in MARKERS)


FORBIDDEN_IN_PR5 = ("os.environ", "getenv", "Thread(", "asyncio", "import signal", "signal.signal", "atexit", "socket", "requests", "httpx",
                    "smtplib", "APIRouter", "FastAPI", "authz_f2", "auth_f2", "f2_runtime", "_activity_proof_bridge",
                    "print(", "time.sleep", "while True", "redis", "INSERT", "UPDATE ", "DELETE", "TRUNCATE",
                    "with_for_update", "FOR UPDATE", "FOR SHARE", "echo=True", "create_engine", "tombstone",
                    "checkpoint", "alembic")


def test_the_five_modules_are_nominal_dormant_and_never_write():
    for module in PR5_MODULES:
        check_pr5_module(module)
        text = module.read_text(encoding="utf-8")
        found = [marker for marker in FORBIDDEN_IN_PR5 if marker in text]
        assert found == [], (module.name, found)
    lock = (REPO_ROOT / "core" / "_activity_orchestrator_lock.py").read_text(encoding="utf-8")
    assert lock.count("pg_try_advisory_lock(") == 1 and lock.count("pg_advisory_unlock(") == 1
    assert "pg_advisory_lock(" not in lock and "unlock_all" not in lock


def test_the_orchestrator_calls_only_the_ten_page_functions_through_the_closed_registry():
    assert tuple(route.function for route in sweeps.ROUTES) == (
        "recover_certified_page", "expire_pending_page", "terminate_campaigns_page", "finalize_sessions_page",
        "purge_resolved_page", "purge_campaign_proofs_page", "expire_events_page", "purge_participations_page",
        "purge_campaigns_page", "inspect_events_page")
    assert set(route.function for route in sweeps.ROUTES) == set(PAGE_FUNCTIONS)
    tree = ast.parse((REPO_ROOT / "core" / "_activity_lifecycle_sweeps.py").read_text(encoding="utf-8"))
    boundary_attributes = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(
        n.value, ast.Name) and n.value.id in ("pb", "eb", "sb", "cb")}
    assert not boundary_attributes & {"recover_certified_proof", "expire_pending_proof", "purge_proof",
                                      "expire_event", "inspect_event", "finalize_session", "purge_participation",
                                      "terminate_campaign", "purge_campaign_proof", "purge_campaign"}
    orchestrator_tree = ast.parse((REPO_ROOT / "core" / "_activity_orchestrator.py").read_text(encoding="utf-8"))
    imported = {n.module for n in ast.walk(orchestrator_tree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(orchestrator_tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported == {"threading", "time", "contextlib", "dataclasses", "core", "core._activity_transactions"}
    for route in sweeps.ROUTES:
        signature = __import__("inspect").signature(route.page())
        assert list(signature.parameters) == ["engine", "limit", "after"], route.name
        assert all(p.kind == p.KEYWORD_ONLY for name, p in signature.parameters.items() if name != "engine")


def test_the_registry_the_cadences_the_page_sizes_and_the_types_are_exactly_the_frozen_ones():
    expected = {"certified": (30, 5, pl.ProofCursor, pb.PageReport), "pending": (60, 10, pl.ProofCursor, pb.PageReport),
                "termination": (60, 5, cl.TerminationCursor, cb.PageReport),
                "sessions": (60, 10, sl.SessionCursor, sb.FinalizationPageReport),
                "proof_purge": (60, 10, pl.ProofCursor, pb.PageReport),
                "campaign_proof_purge": (60, 5, cl.CampaignProofCursor, cb.PageReport),
                "events": (60, 10, el.ExpiryCursor, eb.ExpiryPageReport),
                "participations": (60, 5, sl.ParticipationCursor, sb.PurgePageReport),
                "campaigns": (300, 1, cl.CampaignPurgeCursor, cb.PageReport),
                "integrity": (86400, 10, el.IntegrityCursor, eb.IntegrityPageReport)}
    assert sweeps.ROUTE_NAMES == tuple(expected)
    for name, (cadence, size, cursor, report) in expected.items():
        route = R[name]
        assert (route.cadence, route.page_size, route.cursor_type, route.report_type) == (cadence, size, cursor, report)
        assert route.sql_compare is (name == "participations")  # seule position contenant une chaîne
    assert diagnostics.DIAGNOSTICS == ("certified", "pending", "termination", "sessions", "proof_purge",
                                       "campaign_proof_purge", "events", "participations", "campaigns")
    assert (O.HEAD_CADENCE, O.HEAD_PAGE_SIZE, O.DIAGNOSTIC_CADENCE) == (30.0, 5, 60.0)
    assert (O.CYCLE_TIME_BUDGET, O.CYCLE_UNIT_BUDGET, O.MIN_ACTIVE_PAUSE, O.IDLE_VERIFICATION, O.STANDBY_RETRY) == (
        30.0, 10, 1.0, 5.0, 5.0)
    assert not hasattr(sweeps, "register") and not hasattr(O, "register")
    assert list(__import__("inspect").signature(O.ActivityOrchestrator).parameters) == ["engine", "_monotonic",
                                                                                         "_wait"]


def test_the_ring_has_exactly_thirteen_ordered_positions():
    assert O.RING == ("certified", "termination", "pending", "proof_purge", "campaign_proof_purge", "events",
                      "certified", "participations", "sessions", "campaigns", "certified_head_or_principal",
                      "integrity", "diagnostics")


def test_the_coordination_key_is_fixed_in_the_two_integer_space():
    assert (coordination.ORCHESTRATOR_LOCK_NAMESPACE, coordination.ORCHESTRATOR_LOCK_KEY) == (0x4F525958, 1)
    assert coordination.TWO_INT_KEY_SPACE == 2 and 0 < 0x4F525958 < 2 ** 31
    assert "ORCHESTRATOR_LOCK" not in "".join(p for p in __import__("inspect").signature(
        coordination.CoordinationHandle).parameters)


def test_the_backoff_is_exact_capped_and_bounded():
    assert [O.backoff_seconds(n) for n in range(1, 8)] == [5, 10, 20, 40, 60, 60, 60]
    assert O.backoff_seconds(10 ** 9) == 60 and O.backoff_seconds(0) == 5


def test_the_classification_table_is_explicit_complete_and_keeps_historical_meanings():
    for route in sweeps.ROUTES:
        table = sweeps.CLASSIFICATION[route.name]
        assert len(table) == len(route.outcomes) * (1 + len(route.reasons))
        assert sweeps.UNCLASSIFIED not in table.values()
    c = sweeps.classify
    assert c(R["certified"], "resolved", "technical_uncertainty") == sweeps.ESTABLISHED_MUTATION
    assert c(R["certified"], "conflict", "operation_conflict") == sweeps.CONCURRENT_CONFLICT
    assert c(R["certified"], "conflict", "record_incoherent") == sweeps.CANONICAL_INCOHERENCE
    assert c(R["certified"], "unknown", "technical_uncertainty") == sweeps.UNCERTAIN
    assert c(R["proof_purge"], "not_admissible", "retention_incoherent") == sweeps.RETENTION_ANOMALY
    assert c(R["proof_purge"], "absent", "unconfirmed_commit") == sweeps.UNCERTAIN
    assert c(R["proof_purge"], "absent", None) == sweeps.NOMINAL
    assert c(R["proof_purge"], "still_present", "technical_uncertainty") == sweeps.UNCERTAIN
    assert c(R["participations"], "blocked", "event_scope_remaining") == sweeps.LEGITIMATE_BLOCK
    assert c(R["participations"], "conflict", "dependency_changed") == sweeps.DEPENDENCY_CHANGED
    # Correctif R1 (B3.1) : la NATURE du motif est conservée, la certitude reste celle de l'issue.
    assert c(R["campaigns"], "unknown", "scan_budget_exceeded") == sweeps.CAPACITY_LIMIT
    assert sweeps.is_uncertain(R["campaigns"], "unknown", "scan_budget_exceeded")
    assert c(R["campaigns"], "not_admissible", "deadline_unestablished") == sweeps.DEADLINE_UNESTABLISHED
    assert c(R["termination"], "unknown", "clock_incoherent") == sweeps.CLOCK_ANOMALY
    assert sweeps.is_uncertain(R["termination"], "unknown", "clock_incoherent")
    assert c(R["proof_purge"], "not_admissible", "clock_incoherent") == sweeps.CLOCK_ANOMALY
    assert c(R["events"], "conflict", "identity_changed") == sweeps.IDENTITY_CHANGED
    assert c(R["events"], "unconfirmed", "unconfirmed_commit") == sweeps.UNCERTAIN
    assert c(R["integrity"], "inconsistent", "retention_incoherent") == sweeps.CANONICAL_INCOHERENCE
    assert c(R["integrity"], "valid", None) == sweeps.NOMINAL
    assert c(R["campaign_proof_purge"], "resolved_and_purged", None) == sweeps.ESTABLISHED_MUTATION
    assert c(R["sessions"], "not_admissible", "retention_expired") == sweeps.NOMINAL
    # Mutations établies : exactement les issues historiques (B4).
    assert {r.name: r.established for r in sweeps.ROUTES} == {
        "certified": ("finalized", "resolved"), "pending": ("resolved",), "termination": ("closed", "cancelled"),
        "sessions": ("finalized",), "proof_purge": ("purged",), "campaign_proof_purge": ("purged",
                                                                                         "resolved_and_purged"),
        "events": ("pruned", "purged"), "participations": ("purged",), "campaigns": ("purged",), "integrity": ()}


def test_representations_never_reveal_positions_or_identifiers():
    route = R["certified"]
    cursor = cursor_for(route, 7)
    state = O._RouteState(route, cursor=cursor, upper_bound=cursor)
    texts = [repr(state), repr(sweeps.BoundRead(sweeps.BOUND_ESTABLISHED, cursor)), repr(route),
             repr(sweeps.validate_report(route, report_for(route, {"finalized": 5}, next_cursor=cursor),
                                         page_size=5))]
    for text in texts:
        assert str(cursor.proof_id) not in text and "2026" not in text, text
    assert "<private>" in repr(cursor)


# ==========================================================================
# B. Ordonnancement pur (horloge monotone déterministe)
# ==========================================================================

def _running(h):
    assert h.orchestrator.start() == O.RUNNING
    return h.orchestrator


def test_the_first_turn_follows_the_ring_and_the_head_takes_position_eleven(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)  # bornes très hautes : tous les parcours restent en balayage
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    log = h.tasks(monkeypatch)
    orc = _running(h)
    for _ in range(40):
        if len(log) >= 26:
            break
        orc.run_cycle()
    assert log[:13] == ["certified", "termination", "pending", "proof_purge", "campaign_proof_purge", "events",
                        "certified", "participations", "sessions", "campaigns", "certified_head", "integrity",
                        "diagnostics"]
    # Deuxième tour : tête non due (30 s monotones non écoulées) -> certified principal en position 11.
    assert log[13:26] == ["certified", "termination", "pending", "proof_purge", "campaign_proof_purge", "events",
                          "certified", "participations", "sessions", "campaigns", "certified", "integrity",
                          "diagnostics"]


def test_the_ring_position_is_kept_between_cycles_and_advances_even_after_a_failure(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    h.pages.scripts["termination"] = [RuntimeError("panne")] * 3
    log = h.tasks(monkeypatch)
    orc = _running(h)
    first = orc.run_cycle()
    assert first.outcome == O.UNIT_BUDGET_REACHED and first.units == 10
    assert orc._ring_position == 10  # jamais réinitialisée au début du cycle suivant
    orc.run_cycle()
    assert log[10] == "certified_head"  # le cycle suivant reprend en position 11
    assert log[1] == "termination" and log[2] == "pending"  # l'échec a consommé l'opportunité


def test_a_permanent_certified_inflow_never_starves_the_other_routes(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    log = h.tasks(monkeypatch)
    orc = _running(h)
    for _ in range(40):
        orc.run_cycle()
        h.clock.advance(1.0)
    counts = {task: log.count(task) for task in set(log)}
    # Trois positions sur treize (douze lorsque les diagnostics attendent leur cadence) : jamais davantage.
    assert counts["certified"] + counts["certified_head"] <= 3 * len(log) / 12 + 3
    for name in sweeps.ROUTE_NAMES:
        if name != "certified":
            assert counts[name] >= len(log) // 13 - 1, (name, counts)


def test_non_admissible_positions_are_skipped_and_a_full_empty_turn_ends_the_cycle(monkeypatch):
    h = Harness(monkeypatch)  # toutes les bornes vides
    orc = _running(h)
    first = orc.run_cycle()
    assert first.outcome == O.UNIT_BUDGET_REACHED
    _until_idle(orc)
    assert orc.run_cycle().outcome == O.IDLE and orc.run_cycle().units == 0


def test_cadences_start_after_the_sweep_with_exact_equality_and_no_catch_up(monkeypatch):
    h = Harness(monkeypatch)
    orc = _running(h)
    _until_idle(orc)
    state = orc._routes["events"]
    completed = state.last_sweep_completed_at
    assert state.next_eligible_at == completed + 60.0
    calls = len(h.bounds.calls)
    h.clock.now = completed + 60.0 - 1e-6
    assert not orc._route_admissible(state, h.clock())
    h.clock.now = completed + 60.0  # égalité : admissible
    assert orc._route_admissible(state, h.clock())
    h.clock.now = completed + 10 * 60.0  # panne de dix cadences : UNE seule exécution, aucun rattrapage
    _until_idle(orc)
    assert h.bounds.calls[calls:].count("events") == 1
    assert orc._routes["integrity"].next_eligible_at == orc._routes["integrity"].last_sweep_completed_at + 86400


def test_pages_of_the_same_sweep_follow_without_waiting_for_the_cadence(monkeypatch):
    h = Harness(monkeypatch)
    route = R["integrity"]
    h.bounds.at("integrity", 3)
    h.pages.scripts["integrity"] = [report_for(route, {"valid": 10}, next_cursor=cursor_for(route, n))
                                    for n in (1, 2, 3)]
    orc = _running(h)
    _until_idle(orc)
    assert h.pages.names().count("integrity") == 3  # trois pages, aucune attente de 24 h entre elles
    assert h.bounds.calls.count("integrity") == 1  # borne immuable : jamais relue pendant le balayage
    assert orc._routes["integrity"].sweeps_completed == 1
    assert h.diagnostics.calls == list(diagnostics.DIAGNOSTICS)  # neuf diagnostics enchaînés, sans 60 s entre eux


def test_the_unit_budget_and_every_auxiliary_operation_count(monkeypatch):
    h = Harness(monkeypatch)
    orc = _running(h)
    report = orc.run_cycle()
    assert report.units == 10 and report.outcome == O.UNIT_BUDGET_REACHED
    # Début de cycle, puis avant ET après chaque unité : sans unité de budget supplémentaire.
    assert FakeHandle.instances[0].verifications == 1 + 2 * 10
    kinds = dict(report.unit_kinds)
    assert kinds.get("upper_bound", 0) + kinds.get("head_page", 0) + kinds.get("diagnostic", 0) == 10


def test_the_soft_time_budget_lets_a_launched_unit_finish_and_reports_the_overrun(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc = _running(h)
    for _ in range(3):
        orc.run_cycle()  # bornes établies : les opportunités suivantes sont des pages
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name, step=lambda: h.clock.advance(20.0))
    report = orc.run_cycle()
    assert report.outcome == O.TIME_BUDGET_REACHED and report.budget_exceeded and report.duration >= 40.0
    assert dict(report.unit_kinds)["page"] == 2  # la seconde page, lancée sous le budget, n'est jamais interrompue


def test_a_pre_unit_verification_crossing_the_budget_launches_nothing_and_keeps_the_ring(monkeypatch):
    h = Harness(monkeypatch)
    orc = _running(h)
    calls = {"n": 0}

    def slow():
        calls["n"] += 1
        if calls["n"] == 4:  # contrôle préalable d'une unité : 31 s
            h.clock.advance(31.0)
        return True
    FakeHandle.verify_hook = slow
    log = h.tasks(monkeypatch)
    report = orc.run_cycle()
    assert report.outcome == O.TIME_BUDGET_REACHED and report.units == 1 and log == ["certified"]
    assert orc._ring_position == 1  # l'opportunité non lancée reste la prochaine


def test_the_backoff_sequence_is_exact_and_the_cursor_is_never_reset(monkeypatch):
    h = Harness(monkeypatch)
    route = R["events"]
    h.bounds.at("events", 100)
    h.pages.scripts["events"] = [report_for(route, {"not_due": 10}, next_cursor=cursor_for(route, 1))] + [
        RuntimeError("panne")] * 6
    orc = _running(h)
    state = orc._routes["events"]
    delays = []
    for _ in range(60):
        if len(delays) >= 6:
            break
        before = state.page_failures
        orc.run_cycle()
        if state.page_failures > before:
            delays.append(round(state.backoff_until - h.clock(), 6))
            assert state.cursor == cursor_for(route, 1)  # dernier curseur valide conservé
            h.clock.now = state.backoff_until
    assert [round(d) for d in delays] == [5, 10, 20, 40, 60, 60]
    calls = [after for name, _, after in h.pages.calls if name == "events"]
    assert calls[0] is None and all(after == cursor_for(route, 1) for after in calls[1:])


def test_the_head_and_the_principal_certified_states_are_independent(monkeypatch):
    h = Harness(monkeypatch)
    route = R["certified"]
    h.bounds.at("certified", 100)
    principal = cursor_for(route, 1)
    h.pages.scripts["certified"] = [report_for(route, {"finalized": 5}, next_cursor=principal)] + [
        RuntimeError("panne principale")] * 50
    orc = _running(h)
    log = h.tasks(monkeypatch)
    for _ in range(4):
        orc.run_cycle()
    state, head = orc._routes["certified"], orc._head
    assert "certified_head" in log and state.cursor == principal and state.upper_bound == cursor_for(route, 100)
    assert state.page_failures >= 1 and head.failures >= 1  # l'échec principal ne suspend pas la tête...
    head.failures = 0
    h.pages.scripts["certified"] = [report_for(route, {"finalized": 5}, next_cursor=cursor_for(route, 999))]
    h.clock.now = max(head.next_eligible_at, head.backoff_until, h.clock())
    orc._ring_position = 10
    orc._head_unit({"examined": 0, "established": 0, "uncertain": 0})
    assert head.failures == 0 and state.page_failures >= 1  # ...et sa réussite ne réinitialise pas le principal
    assert state.cursor == principal and state.upper_bound == cursor_for(route, 100)  # curseur rendu ignoré
    calls = [after for name, limit, after in h.pages.calls if name == "certified" and limit == 5]
    assert None in calls


def _progressing_participations(h, pages=2):
    route = R["participations"]
    h.bounds.at("participations", 10 ** 6)
    h.pages.scripts["participations"] = [report_for(route, {"purged": 5}, next_cursor=cursor_for(route, n))
                                         for n in range(1, pages + 1)]
    return route


def test_progress_pending_keeps_the_report_once_and_launches_no_page_until_the_comparison(monkeypatch):
    h = Harness(monkeypatch)
    route = _progressing_participations(h)
    outcomes = [sweeps.Comparison(sweeps.COMPARISON_FAILED)] * 2 + [sweeps.Comparison(sweeps.COMPARED, True, False)]
    seen = []

    def compare(engine, route_, proposed, previous, bound):
        seen.append((proposed, previous, h.pages.names().count("participations")))
        return outcomes.pop(0) if outcomes else sweeps.Comparison(sweeps.COMPARED, True, False)
    monkeypatch.setattr(sweeps, "compare_in_sql", compare)
    orc = _running(h)
    state = orc._routes["participations"]
    for _ in range(20):
        if seen:
            break
        orc.run_cycle()
    assert state.progress_pending and state.cursor is None and state.backoff_until > h.clock()
    assert state.session_counters[("outcome", "purged", None)] == 5  # rapport compté une fois
    orc.run_cycle()  # backoff en cours : ni page ni comparaison
    assert len(seen) == 1 and h.pages.names().count("participations") == 1
    for _ in range(20):  # borné : une régression échoue, jamais ne boucle
        if len(seen) >= 4:
            break
        h.clock.now = max(h.clock(), state.backoff_until)
        orc.run_cycle()
    assert len(seen) >= 4
    # Trois comparaisons de la MÊME position proposée (deux échecs puis succès) sans aucune page entre elles.
    assert [entry[2] for entry in seen[:3]] == [1, 1, 1]
    assert [entry[0] for entry in seen[:3]] == [cursor_for(route, 1)] * 3 and seen[3][1] == cursor_for(route, 1)
    calls = [after for name, _, after in h.pages.calls if name == "participations"]
    assert calls[:2] == [None, cursor_for(route, 1)]
    examined = sum(5 for _ in calls[:2])
    assert state.session_counters[("outcome", "purged", None)] == examined  # aucun double comptage


def test_a_divergent_comparison_refuses_the_progression_and_keeps_the_last_valid_cursor(monkeypatch):
    h = Harness(monkeypatch)
    _progressing_participations(h)
    monkeypatch.setattr(sweeps, "compare_in_sql", lambda *a: sweeps.Comparison(sweeps.COMPARED, False, False))
    orc = _running(h)
    for _ in range(3):
        orc.run_cycle()
    state = orc._routes["participations"]
    assert state.cursor is None and state.pending_progress is None and state.violation
    assert orc.supervisor.is_active("participations", observability.TECHNICAL_FAILURES)
    assert state.backoff_until > h.clock()


@pytest.mark.parametrize("case", ["same", "regressing", "other_type", "other_selection"])
def test_non_progressing_or_foreign_cursors_are_contract_violations(monkeypatch, case):
    h = Harness(monkeypatch)
    route = R["events"]
    h.bounds.at("events", 100)
    first = cursor_for(route, 5)
    bad = {"same": first, "regressing": cursor_for(route, 4), "other_type": el.IntegrityCursor(uuid.uuid4()),
           "other_selection": cursor_for(R["certified"], 6)}[case]
    def forged(after):
        report = report_for(route, {"not_due": 10}, next_cursor=first)
        object.__setattr__(report, "next_cursor", bad)
        return report
    h.pages.scripts["events"] = [report_for(route, {"not_due": 10}, next_cursor=first), forged]
    orc = _running(h)
    state = orc._routes["events"]
    for _ in range(4):
        orc.run_cycle()
    assert [after for name, _, after in h.pages.calls if name == "events"] == [None, first]
    assert state.cursor == first and state.violation and state.backoff_until > h.clock()
    assert orc.supervisor.is_active("events", observability.TECHNICAL_FAILURES)


def test_a_proof_cursor_of_another_selection_is_refused(monkeypatch):
    route = R["pending"]
    wrong = cursor_for(R["certified"], 1)
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, report_for(route, {"resolved": 10}, next_cursor=wrong), page_size=10)


def test_partial_degradation_needs_three_non_empty_pages_and_ignores_empty_ones(monkeypatch):
    h = Harness(monkeypatch)
    route = R["events"]
    h.bounds.at("events", 10 ** 6)
    degraded = lambda n: report_for(route, {"unknown": 5, "not_due": 5}, next_cursor=cursor_for(route, n))  # 50 %
    h.pages.scripts["events"] = [degraded(1), degraded(2), report_for(route, {}), ]
    orc = _running(h)
    state = orc._routes["events"]
    for _ in range(6):
        orc.run_cycle()
    assert state.degraded_page_streak == 2  # la page vide finale ne réinitialise pas la série
    h.bounds.at("events", 10 ** 6)
    h.pages.scripts["events"] = [degraded(3)]
    h.clock.advance(60.0)
    for _ in range(6):
        orc.run_cycle()
    assert state.degraded_page_streak == 3
    assert orc.supervisor.is_active("events", observability.PARTIAL_DEGRADATION)
    h.bounds.at("events", 10 ** 6)
    h.pages.scripts["events"] = [report_for(route, {"unknown": 4, "not_due": 6}, next_cursor=cursor_for(route, 9))]
    h.clock.advance(60.0)
    for _ in range(3):
        orc.run_cycle()
    assert state.degraded_page_streak == 0 and not orc.supervisor.is_active("events",
                                                                            observability.PARTIAL_DEGRADATION)


def test_a_ninety_percent_unknown_page_degrades_and_an_established_technical_resolution_does_not(monkeypatch):
    route = R["certified"]
    full = cursor_for(route, 1)  # page pleine : curseur de la frontière obligatoire (correctif R1, R1)
    facts = sweeps.validate_report(route, report_for(route, {"unknown": 4, ("resolved", "technical_uncertainty"): 1},
                                                     next_cursor=full), page_size=5)
    assert (facts.uncertain, facts.established) == (4, 1)
    facts = sweeps.validate_report(route, report_for(route, {("resolved", "technical_uncertainty"): 5},
                                                     next_cursor=full), page_size=5)
    assert (facts.uncertain, facts.established) == (0, 5)
    purge = R["proof_purge"]
    facts = sweeps.validate_report(purge, report_for(purge, {("absent", "unconfirmed_commit"): 3, "absent": 2,
                                                             "still_present": 1}), page_size=10)
    assert facts.uncertain == 4 and facts.established == 0  # absent_unconfirmed compté une seule fois


def test_a_fully_unknown_page_backs_off_but_keeps_its_valid_progression(monkeypatch):
    h = Harness(monkeypatch)
    route = R["events"]
    h.bounds.at("events", 100)
    h.pages.scripts["events"] = [report_for(route, {"unknown": 10}, next_cursor=cursor_for(route, 1))]
    orc = _running(h)
    state = orc._routes["events"]
    for _ in range(20):
        if state.cursor is not None:
            break
        orc.run_cycle()
    assert state.page_failures == 1 and state.backoff_until > h.clock() and state.cursor == cursor_for(route, 1)


def test_three_technical_failures_alert_and_a_relevant_success_recovers(monkeypatch):
    h = Harness(monkeypatch)
    route = R["termination"]
    h.bounds.at("termination", 100)
    h.pages.scripts["termination"] = [RuntimeError("x")] * 3 + [report_for(route, {"not_due": 1})]
    orc = _running(h)
    state = orc._routes["termination"]
    for _ in range(30):
        h.clock.now = max(h.clock(), state.backoff_until)
        orc.run_cycle()
        if state.sweeps_completed:
            break
    alerts = [a for a in orc.supervisor.emitted if a.code == observability.TECHNICAL_FAILURES]
    assert [a.transition for a in alerts] == ["opened", "recovered"]


def test_selection_and_sweep_stalls_alert_only_after_failures_or_an_unfinished_sweep(monkeypatch):
    h = Harness(monkeypatch)
    orc = _running(h)
    _until_idle(orc)
    h.clock.advance(20.0)  # toutes les tâches dans leur cadence nominale : aucune stagnation
    orc._evaluate_stalls(h.clock())
    for _ in range(120):  # une heure de fonctionnement normal : cadences honorées, aucune stagnation
        h.clock.advance(30.0)
        _until_idle(orc)
    assert not [a for a in orc.supervisor.emitted if a.code in (observability.SELECTION_STALLED,
                                                                 observability.SWEEP_STALLED)]
    h.bounds.scripts["campaigns"] = [sweeps.BoundRead(sweeps.BOUND_FAILED)] * 100
    state = orc._routes["campaigns"]
    for _ in range(80):
        h.clock.now = max(h.clock() + 10.0, state.backoff_until)
        orc.run_cycle()
    codes = {a.code for a in orc.supervisor.emitted if a.scope == "campaigns"}
    assert observability.SELECTION_STALLED in codes and observability.SWEEP_STALLED in codes
    # Seuils : sélection de la purge finale 10 min, balayage courant 15 min, intégrité 24 h.
    assert (R["campaigns"].selection_stall, R["events"].selection_stall, R["events"].sweep_stall,
            R["integrity"].sweep_stall) == (600.0, 300.0, 900.0, 86400.0)


def test_the_integrity_sweep_is_not_stalled_while_waiting_for_its_daily_cadence(monkeypatch):
    h = Harness(monkeypatch)
    orc = _running(h)
    _until_idle(orc)
    h.clock.advance(20 * 3600.0)
    orc._evaluate_stalls(h.clock())
    assert not orc.supervisor.is_active("integrity", observability.SWEEP_STALLED)


def test_three_consecutive_budget_overruns_alert_and_a_cycle_within_budget_recovers(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name, step=lambda: h.clock.advance(31.0))
    orc = _running(h)
    for _ in range(3):
        orc.run_cycle()
    assert orc.supervisor.is_active("orchestrator", observability.CYCLE_BUDGET_OVERRUN)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc.run_cycle()
    assert not orc.supervisor.is_active("orchestrator", observability.CYCLE_BUDGET_OVERRUN)


def test_alerts_are_deduplicated_for_five_minutes_unless_the_severity_worsens():
    clock = __import__("tests.activity_orchestrator_support", fromlist=["FakeClock"]).FakeClock()
    s = observability.Supervisor(clock)
    assert s.raise_alert("events", observability.RETENTION_OVERDUE, "warning", overdue=1).transition == "opened"
    clock.advance(299.0)
    assert s.raise_alert("events", observability.RETENTION_OVERDUE, "warning", overdue=2) is None
    clock.advance(1.0)
    assert s.raise_alert("events", observability.RETENTION_OVERDUE, "warning", overdue=2).transition == "repeated"
    assert s.raise_alert("events", observability.RETENTION_OVERDUE, "critical").transition == "escalated"
    assert s.raise_alert("pending", observability.RETENTION_OVERDUE, "warning").transition == "opened"
    with pytest.raises(TypeError):
        s.raise_alert("events", observability.TECHNICAL_FAILURES, "warning", user_id="Alice Martin")
    with pytest.raises(TypeError):
        s.raise_alert("events", observability.TECHNICAL_FAILURES, "warning", cursor=uuid.uuid4())
    with pytest.raises(ValueError):
        s.raise_alert("events", "made_up_code", "warning")


def test_an_integrity_anomaly_is_closed_only_by_a_later_clean_sweep_of_the_same_route(monkeypatch):
    h = Harness(monkeypatch)
    route = R["integrity"]
    h.bounds.at("integrity", 3)
    h.pages.scripts["integrity"] = [
        report_for(route, {("inconsistent", "retention_incoherent"): 1, "valid": 9}, next_cursor=cursor_for(route, 1)),
        report_for(route, {"valid": 10}, next_cursor=cursor_for(route, 2)),
        report_for(route, {"valid": 10}, next_cursor=cursor_for(route, 3))]
    orc = _running(h)
    _until_idle(orc)
    assert orc.supervisor.is_active("integrity", observability.INTEGRITY_ANOMALY)  # même balayage : maintenue
    orc._supervise_diagnostic(quiet_report("events"))  # un diagnostic nominal sans retard ne suffit pas
    assert orc.supervisor.is_active("integrity", observability.INTEGRITY_ANOMALY)
    # Balayage suivant incomplet (unknown) : maintenue.
    h.clock.advance(86400.0)
    h.bounds.at("integrity", 1)
    h.pages.scripts["integrity"] = [report_for(route, {"valid": 9, "unknown": 1}, next_cursor=cursor_for(route, 1))]
    _until_idle(orc)
    assert orc.supervisor.is_active("integrity", observability.INTEGRITY_ANOMALY)
    # Une inspection d'événements ne clôture jamais une anomalie d'un autre parcours.
    orc.supervisor.raise_alert("proof_purge", observability.INTEGRITY_ANOMALY, "warning")
    orc._routes["proof_purge"].next_eligible_at = 10.0 ** 12  # son propre balayage n'a pas lieu
    h.clock.advance(86400.0)
    h.bounds.at("integrity", 1)
    h.pages.scripts["integrity"] = [report_for(route, {"valid": 10}, next_cursor=cursor_for(route, 1))]
    _until_idle(orc)
    assert not orc.supervisor.is_active("integrity", observability.INTEGRITY_ANOMALY)
    assert orc.supervisor.is_active("proof_purge", observability.INTEGRITY_ANOMALY)
    [recovered] = [a for a in orc.supervisor.emitted if a.transition == "recovered" and a.scope == "integrity"]
    assert dict(recovered.details) == {"finding": "anomaly_not_found_in_last_applicable_sweep"}


def _diagnostic(name, execution=diagnostics.SUCCEEDED, coverage=diagnostics.NOMINAL, **values):
    report = quiet_report(name, **values)
    return diagnostics.DiagnosticReport(name, report.kind, execution, coverage, report.observations)


def test_retention_and_business_overdue_alerts_escalate_strictly_beyond_fifteen_minutes(monkeypatch):
    h = Harness(monkeypatch)
    orc = _running(h)
    orc._supervise_diagnostic(_diagnostic("events", overdue=2, max_overdue_seconds=900.0))
    assert orc.supervisor.is_active("diagnostic_events", observability.RETENTION_OVERDUE)
    assert not orc.supervisor.is_active("diagnostic_events", observability.RETENTION_OVERDUE_SEVERE)
    orc._supervise_diagnostic(_diagnostic("events", overdue=2, max_overdue_seconds=900.001))
    assert orc.supervisor.is_active("diagnostic_events", observability.RETENTION_OVERDUE_SEVERE)
    orc._supervise_diagnostic(_diagnostic("pending", overdue=1, max_overdue_seconds=0.0))  # à l'échéance exacte
    assert orc.supervisor.is_active("diagnostic_pending", observability.BUSINESS_DEADLINE_OVERDUE)
    assert not orc.supervisor.is_active("diagnostic_pending", observability.RETENTION_OVERDUE)
    # Échec ou lecture partielle après un constat : jamais une récupération.
    orc._supervise_diagnostic(_diagnostic("events", diagnostics.FAILED, diagnostics.UNKNOWN, overdue=None,
                                          max_overdue_seconds=None))
    orc._supervise_diagnostic(_diagnostic("events", diagnostics.INCOMPLETE, diagnostics.PARTIAL, overdue=0))
    assert orc.supervisor.is_active("diagnostic_events", observability.RETENTION_OVERDUE)
    orc._supervise_diagnostic(_diagnostic("events", overdue=0))
    assert not orc.supervisor.is_active("diagnostic_events", observability.RETENTION_OVERDUE)
    assert not orc.supervisor.is_active("diagnostic_events", observability.RETENTION_OVERDUE_SEVERE)
    # Une lecture partielle conserve un constat positif déjà établi.
    orc._supervise_diagnostic(_diagnostic("participations", diagnostics.INCOMPLETE, diagnostics.PARTIAL, overdue=3,
                                          max_overdue_seconds=10.0))
    assert orc.supervisor.is_active("diagnostic_participations", observability.RETENTION_OVERDUE)


def test_the_certified_deadline_near_alert_is_preventive_at_five_minutes(monkeypatch):
    h = Harness(monkeypatch)
    orc = _running(h)
    orc._supervise_diagnostic(_diagnostic("certified", near_deadline=1, min_margin_seconds=300.0))
    assert orc.supervisor.is_active("diagnostic_certified", observability.CERTIFIED_DEADLINE_NEAR)
    orc._supervise_diagnostic(_diagnostic("certified", diagnostics.INCOMPLETE, diagnostics.PARTIAL, near_deadline=0))
    assert orc.supervisor.is_active("diagnostic_certified", observability.CERTIFIED_DEADLINE_NEAR)
    orc._supervise_diagnostic(_diagnostic("certified", near_deadline=0, min_margin_seconds=301.0))
    assert not orc.supervisor.is_active("diagnostic_certified", observability.CERTIFIED_DEADLINE_NEAR)


def test_a_failed_diagnostic_never_blocks_the_following_ones(monkeypatch):
    h = Harness(monkeypatch)
    h.diagnostics.scripts["pending"] = [_diagnostic("pending", diagnostics.FAILED, diagnostics.UNKNOWN,
                                                    overdue=None)]
    orc = _running(h)
    for _ in range(40):
        if orc._diagnostics.sweeps_completed:
            break
        orc.run_cycle()
        h.clock.now = max([h.clock()] + list(orc._diagnostics.backoff_until.values()))
    assert h.diagnostics.calls == list(diagnostics.DIAGNOSTICS)
    assert orc._diagnostics.last["pending"].execution == diagnostics.FAILED


# ==========================================================================
# C. Machine d'état, arrêt, réentrance, heartbeat
# ==========================================================================

def test_the_state_machine_transitions_and_refusals(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator
    assert orc.state == O.CREATED and FakeHandle.instances == []
    with pytest.raises(O.OrchestratorStateError):
        orc.run_cycle()
    assert orc.start() == O.RUNNING and orc.start() == O.RUNNING  # répété : aucune réacquisition
    assert len(FakeHandle.instances) == 1 and FakeHandle.instances[0].acquisitions == 1
    orc.request_stop()
    assert orc.state == O.STOPPING
    report = orc.run_cycle()
    assert report.outcome == O.STOP_REQUESTED and report.units == 0 and orc.state == O.STOPPED
    assert FakeHandle.instances[0].released
    assert orc.close() == O.STOPPED and orc.close() == O.STOPPED
    with pytest.raises(O.OrchestratorStateError):
        orc.start()
    with pytest.raises(O.OrchestratorStateError):
        orc.run_cycle()
    for source, targets in O.TRANSITIONS.items():
        assert O.COORDINATION_LOST not in O.TRANSITIONS or O.RUNNING not in O.TRANSITIONS[O.COORDINATION_LOST]
    assert O.TRANSITIONS[O.COORDINATION_LOST] == () and O.TRANSITIONS[O.STOPPED] == ()


def test_standby_does_no_business_work_and_retries_every_five_seconds(monkeypatch):
    h = Harness(monkeypatch)
    FakeHandle.acquire_outcome = coordination.BUSY
    orc = h.orchestrator
    assert orc.start() == O.STANDBY
    with pytest.raises(O.OrchestratorStateError):
        orc.run_cycle()

    def stop_after_three(timeout):
        if len(h.waits) == 3:
            orc.request_stop()
    h.on_wait = stop_after_three
    assert orc.run_until_stopped() == O.STOPPED
    assert h.waits == [5.0, 5.0, 5.0] and len(FakeHandle.instances) == 3  # nouvelle session à chaque tentative
    assert h.pages.calls == [] and h.bounds.calls == [] and h.diagnostics.calls == []


def test_a_lost_coordination_is_terminal_and_launches_nothing_more(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc = _running(h)
    verifications = {"n": 0}

    def lose_after_first_unit():
        verifications["n"] += 1
        return verifications["n"] < 3  # début de cycle, avant l'unité, puis perte après l'unité
    FakeHandle.verify_hook = lose_after_first_unit
    report = orc.run_cycle()
    assert report.outcome == O.CYCLE_COORDINATION_LOST and report.units == 1 and orc.state == O.COORDINATION_LOST
    handle = FakeHandle.instances[0]
    assert handle.destroyed and not handle.released
    calls = len(h.pages.calls) + len(h.bounds.calls)
    assert orc.run_cycle().outcome == O.CYCLE_COORDINATION_LOST
    assert len(h.pages.calls) + len(h.bounds.calls) == calls and len(FakeHandle.instances) == 1
    with pytest.raises(O.OrchestratorStateError):
        orc.start()
    assert orc.close() == O.COORDINATION_LOST
    [alert] = [a for a in orc.supervisor.emitted if a.code == observability.COORDINATION_LOST]
    assert alert.severity == "critical"


def test_a_stop_request_during_a_page_is_non_blocking_and_no_new_unit_starts(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc = _running(h)
    route = R["certified"]
    returned = []

    def stopping(after):
        orc.request_stop()  # depuis l'unité en cours : non bloquant
        returned.append(orc.state)
        return report_for(route, {"finalized": 5}, next_cursor=cursor_for(route, 1))
    h.pages.scripts["certified"] = [stopping]
    h.bounds.at("certified", 100)
    log = h.tasks(monkeypatch)
    report = orc.run_cycle()
    # Position 1 : borne haute ; position 7 : la page qui demande l'arrêt ; aucune unité ensuite.
    assert returned == [O.STOPPING] and report.outcome == O.STOP_REQUESTED and report.units == 7
    assert log[0] == log[-1] == "certified" and len(log) == 7
    assert orc.state == O.STOPPED and orc._routes["certified"].session_counters[("outcome", "finalized", None)] == 5


def test_reentrant_and_concurrent_calls_are_refused_or_serialized(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc = _running(h)
    route = R["certified"]
    h.bounds.at("certified", 100)
    h.pages.scripts["certified"] = [lambda after: orc.run_cycle()]
    with pytest.raises(O.OrchestratorReentrancy):
        orc.run_cycle()
    h.pages.scripts["certified"] = [lambda after: orc.close()]
    with pytest.raises(O.OrchestratorReentrancy):
        orc.run_cycle()
    assert not orc.stop_requested and orc.state == O.RUNNING  # refus sans effet
    # Deux fils : le second attend la fin du premier (sérialisation), jamais deux unités simultanées.
    inside, overlap, gate = [], [], threading.Event()

    def slow(after):
        inside.append(1)
        if len(inside) > 1:
            overlap.append(1)
        gate.wait(0.2)
        inside.pop()
        return report_for(route, {"finalized": 5}, next_cursor=cursor_for(route, 3 + len(overlap)))
    h.pages.scripts["certified"] = _Repeat(slow)
    threads = [threading.Thread(target=orc.run_cycle) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert overlap == []


class _Repeat(list):
    def __init__(self, action):
        super().__init__()
        self.action = action

    def __bool__(self):
        return True

    def pop(self, index=-1):
        return self.action


def test_close_during_a_cycle_waits_for_the_unit_without_any_circular_wait(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc = _running(h)
    route, entered, release = R["certified"], threading.Event(), threading.Event()

    def blocking(after):
        entered.set()
        release.wait(10)
        return report_for(route, {"finalized": 5}, next_cursor=cursor_for(route, 1))
    h.bounds.at("certified", 100)
    h.pages.scripts["certified"] = [blocking]
    cycle = threading.Thread(target=orc.run_cycle)
    cycle.start()
    results = []
    assert entered.wait(10)
    closer = threading.Thread(target=lambda: results.append(orc.close()))
    closer.start()
    closer.join(0.2)
    assert closer.is_alive() and orc.state == O.STOPPING  # arrêt enregistré, fermeture après l'unité
    release.set()
    cycle.join(10)
    closer.join(10)
    assert results == [O.STOPPED] and FakeHandle.instances[0].released


def test_the_heartbeat_is_emitted_only_when_the_main_execution_yields(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="oryx.activity_orchestrator")
    h = Harness(monkeypatch, default_empty=False)
    for name in sweeps.ROUTE_NAMES:
        h.pages.endless(name)
    orc = _running(h)
    route = R["certified"]
    during = []

    def blocked(after):
        h.clock.advance(120.0)  # unité bloquée deux minutes
        during.append(len([r for r in caplog.records if "heartbeat" in r.getMessage()]))
        return report_for(route, {"finalized": 5}, next_cursor=cursor_for(route, 1))
    h.bounds.at("certified", 100)
    h.pages.scripts["certified"] = [blocked]
    orc.run_cycle()
    heartbeats = [r.getMessage() for r in caplog.records if "heartbeat" in r.getMessage()]
    assert during == [0] and len(heartbeats) == 1  # aucun fil indépendant pendant le blocage
    assert "coordination=held" in heartbeats[0] and "state=running" in heartbeats[0]


def test_a_standby_heartbeat_never_claims_ownership(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="oryx.activity_orchestrator")
    h = Harness(monkeypatch)
    FakeHandle.acquire_outcome = coordination.BUSY
    orc = h.orchestrator
    h.on_wait = lambda timeout: orc.request_stop()
    orc.run_until_stopped()
    messages = [r.getMessage() for r in caplog.records]
    beat = [m for m in messages if "heartbeat" in m]
    assert beat and all("state=standby" in m and "coordination=not_held" in m for m in beat)
    assert any("session_started" in m and "coordination=busy" in m and "restart_is_recovery=False" in m
               for m in messages)


def test_the_loop_waits_interruptibly_between_cycles_and_never_spins(monkeypatch):
    h = Harness(monkeypatch)
    orc = h.orchestrator

    def stop_eventually(timeout):
        if len(h.waits) > 40:
            orc.request_stop()
    h.on_wait = stop_eventually
    assert orc.run_until_stopped() == O.STOPPED
    assert all(0 <= w <= 5.0 for w in h.waits) and orc._cycles <= len(h.waits) + 1
    assert O.MIN_ACTIVE_PAUSE in h.waits  # pause minimale après un cycle actif
    assert sum(1 for f in FakeHandle.instances[0].__dict__ if f) and FakeHandle.instances[0].verifications > 40


def test_a_new_instance_resets_everything_without_a_fictitious_recovery(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="oryx.activity_orchestrator")
    h = Harness(monkeypatch)
    orc = _running(h)
    orc.supervisor.raise_alert("events", observability.RETENTION_OVERDUE, "warning")
    orc.close()
    second = O.ActivityOrchestrator(h.orchestrator._engine, _monotonic=h.clock, _wait=h._wait)
    assert second.supervisor.active() == () and second._ring_position == 0
    assert all(s.cursor is None and s.upper_bound is None and s.session_counters == {}
               for s in second._routes.values())
    second.start()
    assert not [a for a in second.supervisor.emitted if a.transition == "recovered"]
    started = [r.getMessage() for r in caplog.records if "session_started" in r.getMessage()]
    assert len(started) == 2 and all("cursors_reset=True" in m and "alerts_reset=True" in m for m in started)
    assert O.RING[second._ring_position] == "certified"


# ==========================================================================
# D. Rapports : validation, ventilation et sémantiques historiques
# ==========================================================================

@pytest.mark.parametrize("name", sweeps.ROUTE_NAMES)
def test_every_historical_outcome_and_reason_validates_with_an_exact_breakdown(name):
    route = R[name]
    # Issues et motifs RÉELLEMENT possibles du parcours (vocabulaire commun de la PR 1 restreint par parcours).
    for outcome in route.possible or route.outcomes:
        for reason in (None,) + tuple(route.possible_reasons or route.reasons):
            resolutions = (("rejected", "not_authorized", 1),) if outcome == "resolved_and_purged" else ()
            cursor = cursor_for(route, 1) if route.page_size == 1 else None  # page pleine : curseur obligatoire
            report = report_for(route, {(outcome, reason): 1}, resolutions=resolutions, next_cursor=cursor)
            facts = sweeps.validate_report(route, report, page_size=route.page_size)
            assert facts.examined == 1 and facts.reason_counts == ((outcome, reason, 1),)


@pytest.mark.parametrize("mutation", ["bool_counter", "negative", "examined", "page_size", "missing_reason",
                                      "unknown_reason", "unknown_outcome", "duplicate", "absent_unconfirmed",
                                      "absent_unconfirmed_mismatch", "failed_selection", "cursor_partial_page",
                                      "historical_empty_breakdown", "wrong_type", "wrong_selection", "descendants",
                                      "resolutions"])
def test_invalid_reports_are_never_integrated(mutation):
    route = R["participations"] if mutation == "descendants" else (
        R["campaign_proof_purge"] if mutation == "resolutions" else R["proof_purge"])
    base = report_for(route, {"purged": 2, ("absent", "unconfirmed_commit"): 1})
    fields = {f: getattr(base, f) for f in base.__dataclass_fields__}

    def rebuilt(**changes):
        return type(base)(**{**fields, **changes})
    bad = {
        "bool_counter": lambda: rebuilt(purged=True, examined=2),
        "negative": lambda: rebuilt(purged=-1),
        "examined": lambda: rebuilt(examined=4),
        "page_size": lambda: report_for(route, {"purged": route.page_size + 1}),
        "missing_reason": lambda: rebuilt(reason_counts=(("purged", None, 2),)),
        "unknown_reason": lambda: rebuilt(reason_counts=(("purged", "freeform text", 2),
                                                         ("absent", "unconfirmed_commit", 1))),
        "unknown_outcome": lambda: rebuilt(reason_counts=(("deleted", None, 2), ("absent", "unconfirmed_commit", 1))),
        "duplicate": lambda: rebuilt(reason_counts=(("purged", None, 1), ("purged", None, 1),
                                                    ("absent", "unconfirmed_commit", 1))),
        "absent_unconfirmed": lambda: rebuilt(absent_unconfirmed=2),
        "absent_unconfirmed_mismatch": lambda: rebuilt(absent_unconfirmed=0),
        "failed_selection": lambda: rebuilt(selected=False),
        "cursor_partial_page": lambda: rebuilt(next_cursor=cursor_for(route, 1)),
        "historical_empty_breakdown": lambda: rebuilt(reason_counts=()),
        "wrong_type": lambda: report_for(R["events"], {"purged": 3}),
        "wrong_selection": lambda: rebuilt(selection="certified_recovery"),
        "descendants": lambda: report_for(route, {"blocked": 1}, interactions=3),
        "resolutions": lambda: report_for(route, {"resolved_and_purged": 2},
                                          resolutions=(("rejected", "not_authorized", 1),)),
    }[mutation]
    if mutation in ("unknown_outcome",) and route.report_type is cb.PageReport:
        pass
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, bad(), page_size=route.page_size)


def test_the_exceptional_resolution_breakdown_sums_to_the_resolved_and_purged_counter():
    route = R["campaign_proof_purge"]
    report = report_for(route, {"resolved_and_purged": 3, "purged": 1}, resolutions=(
        ("indeterminate", "finalization_expired", 2), ("rejected", "not_authorized", 1)))
    facts = sweeps.validate_report(route, report, page_size=5)
    assert facts.established == 4 and facts.resolutions == (("indeterminate", "finalization_expired", 2),
                                                             ("rejected", "not_authorized", 1))
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, report_for(route, {"resolved_and_purged": 1}, resolutions=(
            ("rejected", "visit_conflict", 1),)), page_size=5)


def test_absence_is_never_counted_as_a_mutation_and_uncertain_outcomes_never_as_established():
    for route in sweeps.ROUTES:
        for outcome in route.outcomes:
            if outcome in ("absent", "unknown", "unconfirmed", "still_present", "not_due", "not_admissible",
                           "conflict", "blocked", "valid", "inconsistent", "already_finalized", "already_terminal"):
                assert outcome not in route.established, (route.name, outcome)


# ==========================================================================
# E. PostgreSQL réel : lecture auxiliaire, bornes hautes, comparaisons
# ==========================================================================

@pytest.fixture
def dataset(db, clock):  # noqa: F811
    ids = forge_lifecycle_dataset(db, clock.now)
    yield ids
    cleanup(db)


def _all_candidates(db, route):
    """Pagination COMPLÈTE de la sélection historique (fonctions select_*),
    petites pages : dernier curseur = dernier candidat."""
    select = {"certified": pl.select_certified_candidates, "pending": pl.select_expired_pending_candidates,
              "proof_purge": pl.select_purgeable_candidates, "events": el.select_expired_event_candidates,
              "integrity": el.select_integrity_candidates, "sessions": sl.select_idle_session_candidates,
              "participations": sl.select_purgeable_participation_candidates,
              "termination": cl.select_due_campaign_candidates,
              "campaign_proof_purge": cl.select_campaign_expired_proof_candidates,
              "campaigns": cl.select_purgeable_campaign_candidates}[route.name]
    keys, after = [], None
    with Session(bind=db) as s:
        while True:
            page = select(s, limit=1, after=after)
            if page.next_cursor is None:
                field = next(f for f in ("proof_ids", "event_ids", "session_ids", "participations", "campaign_ids")
                             if hasattr(page, f))
                assert getattr(page, field) == ()
                break
            keys.append(route.cursor_key(page.next_cursor))
            after = page.next_cursor
    return keys


@pytest.mark.parametrize("name", sweeps.ROUTE_NAMES)
def test_each_upper_bound_is_the_last_candidate_of_the_historical_selection(db, clock, dataset, name):  # noqa: F811
    route = R[name]
    keys = _all_candidates(db, route)
    read = sweeps.read_upper_bound(db, route)
    assert keys, name  # jeu de données : au moins un candidat par sélection
    assert read.outcome == sweeps.BOUND_ESTABLISHED and type(read.bound) is route.cursor_type
    assert route.cursor_key(read.bound) == keys[-1]  # position RÉELLE, jamais un MAX par composante
    if route.cursor_type is pl.ProofCursor:
        assert read.bound.selection == route.selection


@pytest.mark.parametrize("name", sweeps.ROUTE_NAMES)
def test_every_real_boundary_page_produces_a_complete_and_valid_report(db, clock, dataset, name):  # noqa: F811
    """Rapports RÉELS des dix frontières (enrichissement additif) : ventilation
    complète, sous-compteurs cohérents, validés sans requête supplémentaire."""
    route = R[name]
    report = route.page()(db, limit=route.page_size, after=None)
    facts = sweeps.validate_report(route, report, page_size=route.page_size)
    assert facts.selected and facts.examined >= 1, name
    assert sum(count for _, _, count in report.reason_counts) == report.examined


def test_the_reversed_selection_keeps_every_filter_and_inverts_the_complete_order(db, clock):  # noqa: F811
    for route in sweeps.ROUTES:
        historical = getattr(*route.query)(clock.now, 7, None)
        reversed_ = sweeps.reversed_selection(route, clock.now)
        h_sql = " ".join(str(historical.compile(dialect=db.dialect)).split())
        r_sql = " ".join(str(reversed_.compile(dialect=db.dialect)).split())
        assert h_sql.split(" ORDER BY ")[0] == r_sql.split(" ORDER BY ")[0], route.name  # mêmes jointures et filtres
        order = h_sql.split(" ORDER BY ")[1].split(" LIMIT ")[0].split(", ")
        assert r_sql.split(" ORDER BY ")[1].split(" LIMIT ")[0].split(", ") == [f"{c} DESC" for c in order]
        assert reversed_._limit == 1 and reversed_._offset_clause is None
        assert len(order) == len(route.cursor_key(cursor_for(route, 1)))  # aucun composant omis


def test_an_empty_selection_is_an_empty_bound_and_a_failed_read_is_never_empty(db, clock, monkeypatch):  # noqa: F811
    for route in sweeps.ROUTES:
        assert sweeps.read_upper_bound(db, route) == sweeps.BoundRead(sweeps.BOUND_EMPTY)
    monkeypatch.setattr(proofs, "server_clock", lambda db_: (_ for _ in ()).throw(RuntimeError("panne")))
    assert sweeps.read_upper_bound(db, R["events"]).outcome == sweeps.BOUND_FAILED


def test_an_incoherent_bound_position_is_refused(db, clock, monkeypatch):  # noqa: F811
    route = R["events"]
    monkeypatch.setattr(sweeps, "read_only", lambda engine, work: (sweeps.ESTABLISHED, [(uuid.uuid4(), "noon")]))
    assert sweeps.read_upper_bound(db, route).outcome == sweeps.BOUND_INCOHERENT
    naive = datetime(2026, 1, 1)
    monkeypatch.setattr(sweeps, "read_only", lambda engine, work: (sweeps.ESTABLISHED, [(uuid.uuid4(), naive)]))
    assert sweeps.read_upper_bound(db, route).outcome == sweeps.BOUND_INCOHERENT


def test_the_auxiliary_transaction_is_effectively_read_only_and_owned(db, monkeypatch):  # noqa: F811
    def write(session, sink):
        session.execute(sa.text("INSERT INTO users (id, level) VALUES ('v0-p5-write', 'debutant')"))
    assert sweeps.read_only(db, write) == (sweeps.FAILED, None)
    assert sql(db, "SELECT count(*) FROM users WHERE id = 'v0-p5-write'").scalar_one() == 0

    def mode(session, sink):
        return tuple(session.execute(sa.text(
            "SELECT current_setting('transaction_read_only'), current_setting('transaction_isolation'), "
            "current_setting('lock_timeout'), current_setting('statement_timeout')")).one())
    assert sweeps.read_only(db, mode) == (sweeps.ESTABLISHED, ("on", "read committed", "2s", "5s"))
    # Mutation : sans SET TRANSACTION READ ONLY, le contrôle effectif refuse avant toute lecture.
    monkeypatch.setattr(sweeps, "READ_ONLY_GUARDS", tuple(g for g in sweeps.READ_ONLY_GUARDS if "READ ONLY" not in g))
    assert sweeps.read_only(db, mode) == (sweeps.FAILED, None)


def test_the_auxiliary_reads_refuse_autocommit_configured_or_imposed_by_the_driver(pg_url):  # noqa: F811
    with pytest.raises(TypeError):
        sweeps.read_only(sa.create_engine(pg_url, isolation_level="AUTOCOMMIT"), lambda s, k: 1)
    imposed = sa.create_engine(pg_url, poolclass=sa.pool.NullPool)

    @sa.event.listens_for(imposed, "connect")
    def autocommit(dbapi_connection, record):
        dbapi_connection.autocommit = True
    assert sweeps.read_only(imposed, lambda s, k: 1) == (sweeps.FAILED, None)  # PQTRANS_INTRANS exigé
    # Même lorsque la session paraît lecture seule (default_transaction_read_only), un AUTOCOMMIT
    # imposé reste refusé : le contrôle PQTRANS_INTRANS ne se confond pas avec le contrôle READ ONLY.
    looks_read_only = sa.create_engine(pg_url, poolclass=sa.pool.NullPool,
                                       connect_args={"options": "-c default_transaction_read_only=on"})

    @sa.event.listens_for(looks_read_only, "connect")
    def autocommit_too(dbapi_connection, record):
        dbapi_connection.autocommit = True
    assert sweeps.read_only(looks_read_only, lambda s, k: 1) == (sweeps.FAILED, None)
    looks_read_only.dispose()
    for name in diagnostics.DIAGNOSTICS:
        assert diagnostics.run_diagnostic(imposed, name).execution == diagnostics.FAILED
    imposed.dispose()


def test_python_position_order_equals_postgresql_order_to_the_microsecond(db):  # noqa: F811
    base = datetime(2026, 3, 29, 0, 59, 59, 999999, tzinfo=timezone.utc)
    instants = [base, base + timedelta(microseconds=1), base - timedelta(microseconds=1),
                base.astimezone(timezone(timedelta(hours=2))), base + timedelta(hours=1)]
    ids = [uuid.UUID("ffffffff-0000-4000-8000-000000000000"), uuid.UUID("00000000-ffff-4000-8000-000000000000"),
           uuid.UUID("7fffffff-ffff-4fff-bfff-ffffffffffff"), uuid.UUID("80000000-0000-4000-8000-000000000000")] + [
        uuid.uuid4() for _ in range(30)]
    values = [(instants[i % len(instants)], ids[i]) for i in range(len(ids))]
    with db.connect() as conn:
        ordered = conn.execute(sa.text(
            "SELECT t, i FROM unnest(CAST(:t AS timestamptz[]), CAST(:i AS uuid[])) AS v(t, i) ORDER BY t, i"),
            {"t": [v[0] for v in values], "i": [str(v[1]) for v in values]}).all()
    route = R["events"]
    python = sorted(values, key=lambda v: sweeps.python_key(route, el.ExpiryCursor(v[0], v[1])))
    assert [(t.astimezone(timezone.utc), i) for t, i in ordered] == [(t.astimezone(timezone.utc), i)
                                                                     for t, i in python]
    a, b = el.ExpiryCursor(base, ids[0]), el.ExpiryCursor(base.astimezone(timezone(timedelta(hours=2))), ids[0])
    assert sweeps.compare_in_python(route, a, None, b) == sweeps.Comparison(sweeps.COMPARED, True, True)  # égalité
    later = el.ExpiryCursor(base + timedelta(microseconds=1), ids[0])
    assert sweeps.compare_in_python(route, b, later, later) == sweeps.Comparison(sweeps.COMPARED, False, False)


def _default_collation_is_linguistic(db):
    with db.connect() as conn:
        return conn.execute(sa.text("SELECT 'B' COLLATE \"default\" < 'a' COLLATE \"default\"")).scalar_one() is False


def test_participation_positions_are_compared_by_postgresql_under_the_column_collation(db, clock, dataset):  # noqa: F811
    if not _default_collation_is_linguistic(db):
        pytest.skip("collation par défaut binaire : aucune différence d'ordre pertinente démontrable ici")
    campaign_id = dataset["expired"]
    upper, lower = sl.ParticipationCursor(campaign_id, "v0-p5-B"), sl.ParticipationCursor(campaign_id, "v0-p5-a")
    assert upper.user_id < lower.user_id  # ordre Python : 'B' < 'a'
    route = R["participations"]
    assert sweeps.compare_in_sql(db, route, lower, upper, upper) == sweeps.Comparison(sweeps.COMPARED, False, False)
    assert sweeps.compare_in_sql(db, route, upper, lower, upper) == sweeps.Comparison(sweeps.COMPARED, True, True)
    with Session(bind=db) as s:
        order = [row[1] for row in s.execute(sl._purge_query(clock.now, 100, None)).all() if row[0] == campaign_id]
    assert order.index("v0-p5-a") < order.index("v0-p5-B")  # l'ordre SQL réel confirme la comparaison
    gone = sl.ParticipationCursor(uuid.uuid4(), "v0-p5-nobody")  # positions sans ligne : comparables
    assert sweeps.compare_in_sql(db, route, gone, None, gone).outcome == sweeps.COMPARED
    with pytest.raises(TypeError):
        sweeps.python_key(route, upper)  # aucune comparaison Python possible pour ce parcours


def test_a_sweep_of_participations_follows_the_sql_order_and_never_ends_early(db, clock):  # noqa: F811
    """Comportement réel sous collation non binaire : la dernière position de
    la première page ('e') précède la borne ('F') pour PostgreSQL, alors que
    l'ordre Python la déclarerait atteinte ('e' > 'F') et achèverait le
    balayage trop tôt."""
    if not _default_collation_is_linguistic(db):
        pytest.skip("collation par défaut binaire : aucune différence d'ordre pertinente démontrable ici")
    from tests.activity_orchestrator_support import _campaign, _participants
    users = [f"v0-p5-q-{suffix}" for suffix in ("a", "b", "c", "d", "e", "F")]
    forge_users(db, users)
    d = timedelta(days=1)
    campaign = _campaign(db, clock.now, status="closed", created=-200 * d, activated=-200 * d, closed=-150 * d,
                         close_by=-150 * d)
    _participants(db, campaign, users, clock.now - 200 * d, clock.now - 188 * d)
    monotonic = __import__("tests.activity_orchestrator_support", fromlist=["FakeClock"]).FakeClock()
    orc = O.ActivityOrchestrator(db, _monotonic=monotonic, _wait=lambda t: False)
    try:
        assert orc.start() == O.RUNNING
        for state in orc._routes.values():
            if state.route.name != "participations":
                state.next_eligible_at = 10.0 ** 12
        orc._head.next_eligible_at = orc._diagnostics.next_eligible_at = 10.0 ** 12
        state = orc._routes["participations"]
        for _ in range(100):
            if state.sweeps_completed:
                break
            orc.run_cycle()
        assert state.last_sweep_counters[("outcome", "purged", None)] == 6  # UN balayage jusqu'à la borne réelle
        assert not orc.supervisor.is_active("participations", observability.TECHNICAL_FAILURES)
    finally:
        orc.close()
        cleanup(db)


def test_the_sql_comparison_uses_the_effective_column_collation_of_a_non_binary_icu_column(db):  # noqa: F811
    with db.connect() as conn:
        if not conn.execute(sa.text("SELECT count(*) FROM pg_collation WHERE collname = 'en-x-icu'")).scalar_one():
            pytest.skip("ICU indisponible dans cette instance PostgreSQL")
    sql(db, 'CREATE TABLE IF NOT EXISTS p5_icu_positions (campaign_id uuid, user_id varchar COLLATE "en-x-icu")')
    try:
        campaign = uuid.uuid4()
        sql(db, "INSERT INTO p5_icu_positions VALUES (:c, 'B'), (:c, 'a'), (:c, 'a-b'), (:c, 'ab')", c=campaign)
        position = ("p5_icu_positions", ("campaign_id", "user_id"))
        with db.connect() as conn:
            ordered = [r[0] for r in conn.execute(sa.text(
                "SELECT user_id FROM p5_icu_positions ORDER BY campaign_id, user_id"))]
            assert ordered != sorted(ordered)  # différence d'ordre pertinente démontrée
            disagreements = 0
            for left, right in zip(ordered, ordered[1:]):  # positions successives de l'ordre SQL réel
                with Session(bind=db) as s:
                    progressed, reached = sweeps.sql_compare_positions(s, position, (campaign, right),
                                                                       (campaign, left), (campaign, right))
                    backwards = sweeps.sql_compare_positions(s, position, (campaign, left), (campaign, right),
                                                             (campaign, right))
                assert (progressed, reached) == (True, True) and backwards == (False, False)
                disagreements += not right > left  # l'ordre Python aurait refusé cette progression réelle
            assert disagreements >= 1
    finally:
        sql(db, "DROP TABLE p5_icu_positions")


def test_a_failed_sql_comparison_after_a_committed_page_is_progress_pending_without_double_count(
        db, clock, dataset, monkeypatch):  # noqa: F811
    route = R["participations"]
    real = sweeps.sql_compare_positions
    failures = {"n": 2}

    def flaky(*args, **kwargs):
        if failures["n"]:
            failures["n"] -= 1
            raise RuntimeError("comparaison perdue")
        return real(*args, **kwargs)
    monkeypatch.setattr(sweeps, "sql_compare_positions", flaky)
    monotonic = __import__("tests.activity_orchestrator_support", fromlist=["FakeClock"]).FakeClock()
    orc = O.ActivityOrchestrator(db, _monotonic=monotonic, _wait=lambda t: False)
    for state in orc._routes.values():
        state.next_eligible_at = 10 ** 9 if state.route.name != "participations" else 0.0
    orc._head.next_eligible_at = orc._diagnostics.next_eligible_at = 10 ** 9
    assert orc.start() == O.RUNNING
    try:
        state = orc._routes["participations"]
        pages = []
        real_page = sb.purge_participations_page

        def counted(engine, *, limit, after):
            report = real_page(engine, limit=limit, after=after)
            pages.append(report.examined)
            return report
        monkeypatch.setattr(sb, "purge_participations_page", counted)
        for _ in range(50):
            if state.progress_pending:
                break
            orc.run_cycle()
        examined_once = sum(pages)
        assert state.cursor is None and len(pages) == 1
        assert sum(v for k, v in state.session_counters.items() if k[0] == "outcome") == examined_once
        monotonic.now = state.backoff_until
        orc.run_cycle()
        for _ in range(50):
            if not state.progress_pending:
                break
            monotonic.now = max(monotonic(), state.backoff_until)
            orc.run_cycle()
        assert state.cursor is not None or state.sweeps_completed == 1
        assert sum(v for k, v in state.session_counters.items() if k[0] == "outcome") == sum(pages)
    finally:
        orc.close()
    assert orc.state == O.STOPPED


# ==========================================================================
# F. Diagnostics sur PostgreSQL réel
# ==========================================================================

def _diag(db, name):
    report = diagnostics.run_diagnostic(db, name)
    assert (report.execution, report.coverage) == (diagnostics.SUCCEEDED, diagnostics.NOMINAL), report
    return report


def test_the_nine_diagnostics_observe_the_forged_dataset_without_any_identifier(db, clock, dataset):  # noqa: F811
    reports = {name: _diag(db, name) for name in diagnostics.DIAGNOSTICS}
    text = repr(reports)
    assert "v0-p5" not in text and not any(str(i) in text for i in dataset.values())
    for report in reports.values():
        assert all(type(v) in (int, float, type(None)) for _, v in report.observations)
    assert reports["termination"].value("overdue") == 2  # active et planned échues
    assert reports["pending"].value("overdue") == 2 * len(USERS)
    assert reports["proof_purge"].value("overdue") == 2 * len(USERS)  # 168 h atteintes (deux campagnes)
    assert reports["participations"].value("overdue") == len(USERS)
    assert reports["participations"].value("anomalies") == 4
    assert reports["campaigns"].value("overdue") == 1 and reports["campaigns"].value("anomalies") == 1
    assert reports["sessions"].value("overdue") == 2 * len(USERS) and reports["sessions"].value(
        "retention_expired") == len(USERS)
    assert reports["certified"].value("overdue") == 3 * len(USERS)  # fenêtre close (ouverte) et campagne échue
    assert reports["events"].value("overdue") == 7 and reports["events"].value("anomalies") is None
    assert reports["campaign_proof_purge"].value("overdue") == 2 * len(USERS)
    assert reports["campaign_proof_purge"].value("individual_not_due") == len(USERS)  # certified : aucune purge_after


def test_diagnostic_deadlines_are_exact_at_equality_and_one_microsecond_around(db, clock, dataset):  # noqa: F811
    [deadline] = sql(db, "SELECT close_by_at FROM product_campaigns WHERE id = :c", c=dataset["open"]).one()
    # + campagne ouverte (même close_by_at) ; la campagne hors contrat (même close_by_at) n'est jamais un retard
    # établi : comptée indéterminable (correctif R1, B1).
    for offset, overdue in ((-1, 2), (0, 3), (1, 3)):
        clock.set(deadline.astimezone(timezone.utc) + timedelta(microseconds=offset))
        report = diagnostics.run_diagnostic(db, "termination")
        assert (report.value("overdue"), report.value("indeterminate")) == (overdue, 1)


def test_the_certified_margin_and_the_deadline_near_threshold(db, clock):  # noqa: F811
    forge_users(db, USERS[:1])
    from tests.activity_orchestrator_support import _campaign, _participants, _proof, _visit
    now = clock.now
    campaign = _campaign(db, now, status="active", created=-timedelta(days=3), activated=-timedelta(days=3),
                         close_by=timedelta(days=20))
    _participants(db, campaign, USERS[:1], now - timedelta(days=2), now + timedelta(minutes=10))
    visit = _visit(db, campaign, USERS[0], now - timedelta(days=1), finalized=True)
    _proof(db, campaign, USERS[0], visit, status="certified", created=now - timedelta(hours=1),
           certified=now - timedelta(hours=1))
    deadline = now + timedelta(minutes=40)  # window_end + 30 min
    try:
        clock.set(deadline - timedelta(minutes=5))
        report = _diag(db, "certified")
        assert report.value("near_deadline") == 1 and abs(report.value("min_margin_seconds") - 300.0) < 1e-6
        clock.set(deadline - timedelta(minutes=5, microseconds=1))
        assert _diag(db, "certified").value("near_deadline") == 0
        clock.set(deadline)
        report = _diag(db, "certified")
        assert (report.value("overdue"), report.value("near_deadline"), report.value("min_margin_seconds")) == (
            1, 0, None)
    finally:
        cleanup(db)


@pytest.mark.parametrize("zone", ["UTC", "Europe/Paris", "America/New_York"])
def test_diagnostic_retention_deadlines_are_absolute_whatever_the_session_time_zone(db, clock, pg_url, zone):  # noqa: F811
    forge_users(db, USERS[:1])
    from tests.activity_orchestrator_support import _campaign, _participants
    closed = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)  # 90 jours absolus franchissent les deux changements d'heure
    now = clock.now
    campaign = _campaign(db, now, status="closed", created=closed - now - timedelta(days=10),
                         activated=closed - now - timedelta(days=10), closed=closed - now, close_by=closed - now)
    _participants(db, campaign, USERS[:1], closed - timedelta(days=8), closed - timedelta(days=1))
    zoned = sa.create_engine(pg_url, poolclass=sa.pool.NullPool, connect_args={"options": f"-c TimeZone={zone}"})
    try:
        deadline = closed + timedelta(hours=2160)
        for offset, overdue in ((-1, 0), (0, 1)):
            clock.set(deadline + timedelta(microseconds=offset))
            assert diagnostics.run_diagnostic(zoned, "participations").value("overdue") == overdue, zone
            assert diagnostics.run_diagnostic(zoned, "campaigns").value("overdue") == overdue, zone
    finally:
        zoned.dispose()
        cleanup(db)


def test_a_failed_or_partial_diagnostic_never_claims_an_absence(db, clock, monkeypatch):  # noqa: F811
    real = diagnostics._termination_probes

    def second_probe_fails(now):
        first, second = real(now)
        return first, (sa.select(sa.func.pg_sleep(0) / 0), second[1])  # division : échec de la 2e sonde
    monkeypatch.setattr(diagnostics, "_PROBES", {**diagnostics._PROBES, "termination": second_probe_fails})
    report = diagnostics.run_diagnostic(db, "termination")
    assert (report.execution, report.coverage) == (diagnostics.INCOMPLETE, diagnostics.PARTIAL)
    assert report.value("overdue") == 0 and report.value("anomalies") is None
    assert not report.established("overdue")
    monkeypatch.setattr(proofs, "server_clock", lambda db_: (_ for _ in ()).throw(RuntimeError("panne")))
    failed = diagnostics.run_diagnostic(db, "events")
    assert (failed.execution, failed.coverage) == (diagnostics.FAILED, diagnostics.UNKNOWN)
    assert all(value is None for _, value in failed.observations)


def test_the_diagnostics_take_no_row_lock_and_write_nothing(db, clock, dataset):  # noqa: F811
    for name in diagnostics.DIAGNOSTICS:
        def work(session, sink, name=name):
            now = proofs.server_clock(session)
            for statement, _ in diagnostics._PROBES[name](now):
                session.execute(statement).one()
            return session.execute(sa.text(
                "SELECT count(*) FROM pg_locks WHERE pid = pg_backend_pid() AND locktype IN ('tuple', 'advisory') "
                "OR (pid = pg_backend_pid() AND locktype = 'relation' AND mode <> 'AccessShareLock')")).scalar_one()
        assert sweeps.read_only(db, work) == (sweeps.ESTABLISHED, 0), name
        for statement, _ in diagnostics._PROBES[name](clock.now):
            assert statement._for_update_arg is None, name
            # Colonnes rendues : agrégats seulement (aucune colonne, donc aucun identifiant).
            assert not any(isinstance(c, sa.Column) for c in statement.selected_columns), name


def test_the_diagnostic_plans_are_bounded_reads(db, clock, dataset):  # noqa: F811
    for name in diagnostics.DIAGNOSTICS:
        for statement, _ in diagnostics._PROBES[name](clock.now):
            compiled = statement.compile(dialect=db.dialect, compile_kwargs={"render_postcompile": True})
            with db.connect() as conn:
                plan = "\n".join(r[0] for r in conn.exec_driver_sql(f"EXPLAIN {compiled}", compiled.params))
            assert "Aggregate" in plan and "LockRows" not in plan and "ModifyTable" not in plan, (name, plan)


def test_the_nominal_diagnostic_and_selection_miss_a_forged_future_deadline_that_integrity_detects(
        db, clock, monkeypatch):  # noqa: F811
    from tests.test_activity_participation_lifecycle import _historical_event, _wave
    _wave(db)
    event = _historical_event(db)
    clock.advance(days=91)  # finalité réellement échue
    sql(db, "UPDATE product_activity_events SET next_scope_expires_at = :x, purge_after_at = :x WHERE id = :i",
        x=clock.now + timedelta(days=30), i=event.id)  # état accepté par les contraintes SQL
    try:
        assert diagnostics.run_diagnostic(db, "events").value("overdue") == 0  # aucune attestation pour autant
        assert sweeps.read_upper_bound(db, R["events"]).outcome == sweeps.BOUND_EMPTY
        integrity = eb.inspect_events_page(db, limit=10)
        assert integrity.inconsistent == 1
        monotonic = __import__("tests.activity_orchestrator_support", fromlist=["FakeClock"]).FakeClock()
        orc = O.ActivityOrchestrator(db, _monotonic=monotonic, _wait=lambda t: False)
        assert orc.start() == O.RUNNING
        try:
            _until_idle(orc)
            assert orc.supervisor.is_active("integrity", observability.INTEGRITY_ANOMALY)
            assert not orc.supervisor.is_active("diagnostic_events", observability.RETENTION_OVERDUE)
            monotonic.advance(120.0)
            _until_idle(orc)
            assert orc.supervisor.is_active("integrity", observability.INTEGRITY_ANOMALY)  # jamais close par le nominal
        finally:
            orc.close()
    finally:
        sql(db, "DELETE FROM product_activity_events WHERE id = :i", i=event.id)


# ==========================================================================
# G. Journaux et confidentialité
# ==========================================================================

def test_no_identifier_cursor_or_secret_reaches_the_orchestrator_logs(db, clock, dataset, caplog, pg_url):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    monotonic = __import__("tests.activity_orchestrator_support", fromlist=["FakeClock"]).FakeClock()
    orc = O.ActivityOrchestrator(db, _monotonic=monotonic, _wait=lambda t: False)
    orc.start()
    try:
        for _ in range(12):
            orc.run_cycle()
            monotonic.advance(61.0)
    finally:
        orc.close()
    secrets = [str(i) for i in dataset.values()] + list(USERS) + [pg_url, "password"]
    for record in caplog.records:
        if record.name in ("oryx.activity_orchestrator",):
            message = record.getMessage()
            assert not any(secret in message for secret in secrets), message
            assert "Cursor" not in message and "retention-scopes" not in message and "pid" not in message
            assert record.exc_info is None
    snapshot = json.dumps(orc.snapshot(), default=str)
    assert not any(secret in snapshot for secret in secrets[: len(dataset) + len(USERS)])
    assert sa.engine.make_url(pg_url).password is None or sa.engine.make_url(pg_url).password not in repr(orc)
