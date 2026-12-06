"""V0-T08/A2 — gardes temporelles du pont B renforcé (A0 émission, A1
inscription, A2 certification) sous le VRAI runner F2, contre un VRAI
PostgreSQL (16 et 18 en CI). Oracles locaux A2-L01 à A2-L12 (spécification
locale A2 V1.1 §6) et mutations négatives R06.

Conventions :
- INJECTION signalée : horloge PostgreSQL scriptée du seul moteur analytics
  (réécriture de l'instruction clock_timestamp() lue par t0 / t1 / settle,
  jamais F2 ni une autre source), pannes SQL ciblées, écrivain de test
  (échéance F2, fenêtre de participation, dates d'une visite) ; ces
  injections ne prétendent jamais reproduire un phénomène réel autre que
  celui décrit ;
- phénomène RÉEL : attentes de verrous PostgreSQL entre connexions,
  concurrence de transactions, lecture d'images complètes depuis une
  connexion indépendante, catalogue (tests/test_activity_a2_temporal.py).
"""
import ast
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy import func, select

from core import _activity_proof_bridge as bridge
from core import _activity_temporal as tg
from core import _activity_transactions as tx
from core.product_analytics import common, proofs
from core.product_analytics import sessions as ps
from tests.activity_proof_support import (
    CREATE,
    PROOF_APP,
    Background,
    Holder,
    analytics_engine,
    committed,
    definitive_rows,
    registry,
    rows,
    waiting,
)
from tests.authz_f2_support import USER_A, create_command
from tests.test_activity_proof_bridge import (  # noqa: F401 — fixtures
    F2Spy,
    _deadlocks,
    _uncertain_commit,
    alice,
    env,
    exact,
    f2_touch,
    interactions,
    no_identifier_logged,
    run,
    schema,
    spy,
    wave,
)
from tests.test_authz_f2_concurrency import wait_until
from tests.test_f2_http_dormancy import _clean_env
from tests.test_migration_0002_analysis_sessions import REPO_ROOT
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

US = timedelta(microseconds=1)
HOLDER_APP = "v0-a2-holder"
V, I, R, P, C, FS = ("product_activity_sessions", "product_activity_session_interactions",
                     "product_activity_proof_registry", "product_campaign_participants", "product_campaigns",
                     "oryx_sessions")
SHORT = {V: "V", I: "I", R: "R", P: "P", C: "C", FS: "FS", "product_activity_event_attributions": "A",
         "product_activity_events": "E"}
LOCK_LABELS = ("K", "P S", "C S", "V X", "V S", "I S", "R X", "FS S", "P X", "C X", "I X", "V KS", "P KS", "C KS")
A0_GRAPH = ["K", "P S", "C S", "V X", "FS S"]
A12_GRAPH = ["K", "P S", "C S", "V S", "I S", "R X"]


EXPECTED_DEADLOCKS = {}


@pytest.fixture
def analytics(pg_url, schema):  # noqa: F811
    """Moteur analytics (comme tests/test_activity_proof_bridge.py), avec
    un nombre d'interblocages ATTENDU réglable par le seul test d'injection
    de deadlock (aucun cycle nominal accepté)."""
    engine = analytics_engine(pg_url)
    EXPECTED_DEADLOCKS[engine] = 0
    before = _deadlocks(engine)
    yield engine
    assert definitive_rows(engine) == (0, 0)
    assert _deadlocks(engine) - before == EXPECTED_DEADLOCKS.pop(engine), "interblocage PostgreSQL inattendu"
    engine.dispose()


@pytest.fixture
def holders(pg_url, schema):  # noqa: F811
    engine = sa.create_engine(pg_url, poolclass=sa.pool.NullPool, connect_args={"application_name": HOLDER_APP})
    yield engine
    engine.dispose()


@pytest.fixture
def settles(monkeypatch):
    """Compte les appels au règlement historique (A3) par le pont."""
    calls = []
    real = proofs.settle

    def counted(db, **kwargs):
        calls.append(kwargs["proof_id"])
        return real(db, **kwargs)
    monkeypatch.setattr(proofs, "settle", counted)
    return calls


# --------------------------------------------------------------------------
# Outils : horloge scriptée (INJECTION), trace, images
# --------------------------------------------------------------------------

REAL, NULL, ERROR = "real", "null", "error"


class ScriptedClock:
    """INJECTION signalée : la n-ième lecture `SELECT clock_timestamp()` du
    seul moteur analytics rend la n-ième valeur du script (datetime UTC
    littérale, NULL, ou erreur SQL) ; REAL ou script épuisé : horloge
    réelle. Lectures effectives dans `reads`."""

    def __init__(self, engine, script):
        self.engine, self.script, self.reads = engine, list(script), []

    def _rewrite(self, conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT clock_timestamp()"):
            value = self.script.pop(0) if self.script else REAL
            self.reads.append(value)
            if value is NULL:
                statement = "SELECT CAST(NULL AS TIMESTAMP WITH TIME ZONE) AS clock_timestamp_1"
            elif value is ERROR:
                statement = "SELECT clock_timestamp() + (1 / 0) * interval '1 second' AS clock_timestamp_1"
            elif isinstance(value, datetime):
                assert value.tzinfo is not None
                statement = f"SELECT CAST('{value.isoformat()}' AS TIMESTAMP WITH TIME ZONE) AS clock_timestamp_1"
        return statement, parameters

    def __enter__(self):
        sa.event.listen(self.engine, "before_cursor_execute", self._rewrite, retval=True)
        return self

    def __exit__(self, *exc):
        sa.event.remove(self.engine, "before_cursor_execute", self._rewrite)


def _label(statement: str) -> str:
    s = " ".join(statement.split())
    if s.startswith("SET "):
        return "SET"
    if s.startswith("SELECT current_setting('transaction_isolation')"):
        return "qualify"
    if "pg_advisory_xact_lock" in s:
        return "K"
    if "AS clock_timestamp_1" in s:
        return "clock"
    if s.startswith("SAVEPOINT"):
        return "SAVEPOINT"
    if s.startswith("RELEASE SAVEPOINT"):
        return "RELEASE"
    if s.startswith("ROLLBACK TO SAVEPOINT"):
        return "ROLLBACK TO"
    match = re.match(r"(INSERT INTO|UPDATE|DELETE FROM) (\w+)", s)
    if match:
        return f"{match.group(1).split()[0]} {SHORT.get(match.group(2), match.group(2))}"
    match = re.search(r" FROM (\w+)", s)
    table = SHORT.get(match.group(1), match.group(1)) if match else "?"
    if s.endswith("FOR SHARE"):
        return f"{table} S"
    if s.endswith("FOR UPDATE"):
        return f"{table} X"
    if s.endswith("FOR KEY SHARE"):
        return f"{table} KS"
    return f"read {table}"


class Trace:
    """Trace PAR CONNEXION des instructions analytics (étiquetées), des
    COMMIT et ROLLBACK, et des marques posées par le test."""

    def __init__(self, engine):
        self.engine, self.events, self.lock = engine, [], threading.Lock()

    def _key(self, conn):
        return id(conn.connection.dbapi_connection) if conn.connection is not None else None

    def _statement(self, conn, cursor, statement, parameters, context, executemany):
        with self.lock:
            self.events.append((self._key(conn), _label(statement)))

    def _commit(self, conn):
        with self.lock:
            self.events.append((self._key(conn), "COMMIT"))

    def _rollback(self, conn):
        with self.lock:
            self.events.append((self._key(conn), "ROLLBACK"))

    def mark(self, label):
        with self.lock:
            self.events.append((None, label))

    def __enter__(self):
        sa.event.listen(self.engine, "before_cursor_execute", self._statement)
        sa.event.listen(self.engine, "commit", self._commit)
        sa.event.listen(self.engine, "rollback", self._rollback)
        return self

    def __exit__(self, *exc):
        sa.event.remove(self.engine, "before_cursor_execute", self._statement)
        sa.event.remove(self.engine, "commit", self._commit)
        sa.event.remove(self.engine, "rollback", self._rollback)

    def units(self) -> list:
        """Unités du PONT (transactions qualifiées par A1) dans l'ordre :
        listes d'étiquettes terminées par COMMIT ou ROLLBACK, sans SET ni
        qualification ; les lectures d'observation du test sont ignorées."""
        units, current = [], {}
        for key, label in self.events:
            if key is None or label == "SET":
                continue
            if label == "qualify":
                current[key] = []
                continue
            if key not in current:
                continue
            current[key].append(label)
            if label in ("COMMIT", "ROLLBACK"):
                units.append(current.pop(key))
        assert not current, current
        return units


def _collapse(labels) -> list:
    out = []
    for label in labels:
        if not out or out[-1] != label:
            out.append(label)
    return out


def check_unit(labels, graph) -> dict:
    """Oracle R01 / R02 / R04 d'une unité COMMITTÉE : verrous (graphe exact,
    réacquisitions K identiques regroupées), aucun verrou ni DML avant / après
    leur place, t0 = première lecture d'horloge APRÈS tous les verrous, DML
    seulement entre t0 et t1 dans des SAVEPOINT tous libérés avant t1,
    t1 = DERNIÈRE instruction, immédiatement suivie du COMMIT."""
    assert labels[-1] == "COMMIT", labels
    clocks = [i for i, label in enumerate(labels) if label == "clock"]
    assert len(clocks) == 2, labels
    t0, t1 = clocks
    assert t1 == len(labels) - 2, labels  # aucune instruction entre t1 et le COMMIT
    locks = [label for label in labels[:t0] if label in LOCK_LABELS]
    assert _collapse(locks) == graph, labels
    assert not [label for label in labels[t0:] if label in LOCK_LABELS], labels  # aucune prise tardive
    dml = [i for i, label in enumerate(labels) if label.split()[0] in ("INSERT", "UPDATE", "DELETE")]
    assert dml and all(t0 < i < t1 for i in dml), labels
    depth = 0
    for i, label in enumerate(labels[:t1]):
        depth += {"SAVEPOINT": 1, "RELEASE": -1, "ROLLBACK TO": -1}.get(label, 0)
        if label.split()[0] in ("INSERT", "UPDATE", "DELETE"):
            assert depth == 1, labels  # mutation dans le SAVEPOINT de l'unité
    assert depth == 0 and "ROLLBACK TO" not in labels, labels  # SAVEPOINT libérés avant t1
    return {"t0": t0, "t1": t1, "locks": locks}


def image(analytics, user_id=USER_A) -> dict:
    """Images COMPLÈTES V / I / R (xmin compris), connexion indépendante."""
    return {
        "V": rows(analytics, f"SELECT *, xmin::text AS xmin FROM {V} WHERE user_id = :u ORDER BY opened_at, id",
                  u=user_id),
        "I": rows(analytics, f"SELECT *, xmin::text AS xmin FROM {I} WHERE user_id = :u "
                             "ORDER BY recorded_at, interaction_key", u=user_id),
        "R": registry(analytics, user_id),
    }


def participation(analytics, campaign) -> dict:
    return rows(analytics, f"SELECT p.*, c.activated_at, c.close_by_at FROM {P} p JOIN {C} c ON c.id = p.campaign_id "
                           "WHERE p.campaign_id = :c AND p.user_id = :u", c=campaign, u=USER_A)[0]


def fs_expiry(env, issued):
    return rows(env.engine, f"SELECT absolute_expires_at AS at FROM {FS} WHERE id = :s", s=issued.session_id)[0]["at"]


def go(env, analytics, issued, campaign, *, script=None, command=None):
    """Exécution du pont, horloge scriptée éventuelle, trace : (résultat,
    unités, lectures d'horloge)."""
    command = command or create_command()
    with Trace(analytics) as trace:
        if script is None:
            result = run(env, analytics, issued, command, campaign)
            reads = None
        else:
            with ScriptedClock(analytics, script) as clock:
                result = run(env, analytics, issued, command, campaign)
            reads = clock.reads
    return result, trace.units(), reads


def the_proof(analytics):
    [row] = registry(analytics)
    return row


def report(state, reason=None):
    return bridge.ProofReport(state, reason)


UNKNOWN = report(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
A0_LOST = report(proofs.ABSENT, proofs.TECHNICAL_UNCERTAINTY)


# --------------------------------------------------------------------------
# A2-L06 / R01 / R04 : trace nominale complète t0 / t1 / COMMIT
# --------------------------------------------------------------------------

TRACE_PREFIX = "A2-TRACE| "


def _publish_trace(capsys, name, units):
    """Trace étiquetée publiée dans le journal (preuve CI PG16 / PG18) ;
    aucune valeur, aucun identifiant : étiquettes de rang seulement."""
    with capsys.disabled():
        print()
        for index, unit in enumerate(units):
            marked = []
            clocks = [i for i, label in enumerate(unit) if label == "clock"]
            for i, label in enumerate(unit):
                marked.append({clocks[0]: "t0", clocks[-1]: "t1"}.get(i, label) if len(clocks) == 2 else label)
            print(f"{TRACE_PREFIX}{name} unit{index} " + " > ".join(marked))


def test_l06_nominal_trace_locks_then_t0_then_effects_then_t1_then_commit(env, analytics, alice, spy, settles,
                                                                         capsys):
    campaign = wave(analytics)
    result, units, _ = go(env, analytics, alice, campaign)
    _publish_trace(capsys, "absent-visit", units)
    exact(spy, result)
    assert result.proof == report(proofs.CERTIFIED) and settles == []
    assert len(units) == 3
    a0, a1, a2 = units
    check_unit(a0, A0_GRAPH)
    check_unit(a1, A12_GRAPH)
    check_unit(a2, A12_GRAPH)
    assert [x for x in a0 if x.split()[0] in ("INSERT", "UPDATE")] == ["INSERT V", "INSERT I"]
    assert [x for x in a1 if x.split()[0] in ("INSERT", "UPDATE")] == ["INSERT R"]
    assert [x for x in a2 if x.split()[0] in ("INSERT", "UPDATE")] == ["UPDATE R"]
    row = the_proof(analytics)
    [origin] = interactions(analytics)
    # Dates : t0 de chaque phase, chronologie origine <= created_at <= certified_at.
    assert origin["recorded_at"] <= row["created_at"] <= row["certified_at"]


def test_l06_trace_of_the_continue_and_expired_branches(env, analytics, alice, spy, capsys):
    campaign = wave(analytics)
    f2_touch(analytics, campaign, alice)
    result, units, _ = go(env, analytics, alice, campaign)
    _publish_trace(capsys, "continue-visit", units[:1])
    assert result.proof == report(proofs.CERTIFIED)
    check_unit(units[0], A0_GRAPH)
    assert [x for x in units[0] if x.split()[0] in ("INSERT", "UPDATE")] == ["UPDATE V", "INSERT I"]
    # Branche expirée (écrivain de test : visite ouverte, dernière activité il y a 31 minutes).
    _age_open_visit(analytics, minutes=31)
    result, units, _ = go(env, analytics, alice, campaign)
    _publish_trace(capsys, "expired-visit", units[:1])
    assert result.proof == report(proofs.CERTIFIED)
    check_unit(units[0], A0_GRAPH)
    assert [x for x in units[0] if x.split()[0] in ("INSERT", "UPDATE")] == ["UPDATE V", "INSERT V", "INSERT I"]


def _age_open_visit(analytics, *, minutes):
    """ÉCRIVAIN DE TEST signalé : vieillit la visite ouverte d'ALICE (dates
    cohérentes avec les CHECK : idle = last + 30 min, opened <= last)."""
    with analytics.begin() as conn:
        conn.execute(sa.text(
            f"UPDATE {V} SET opened_at = t.at - make_interval(mins => :m + 5), "
            "last_activity_at = t.at - make_interval(mins => :m), "
            "idle_expires_at = t.at - make_interval(mins => :m) + interval '30 minutes' "
            "FROM (SELECT clock_timestamp() AS at) t WHERE user_id = :u AND finalized_at IS NULL"),
            {"m": minutes, "u": USER_A})


# --------------------------------------------------------------------------
# A2-L01 : −1 µs / égalité / +1 µs à chaque borne, par le pont réel
# --------------------------------------------------------------------------

@pytest.mark.parametrize("offset", [-US, timedelta(0), US])
def test_l01_window_end_admits_only_the_strictly_earlier_instant_in_every_phase(env, analytics, alice, spy,
                                                                                offset):
    campaign = wave(analytics)
    end = participation(analytics, campaign)["window_end_at"]
    at = end + offset
    result, units, reads = go(env, analytics, alice, campaign, script=[at] * 6)
    exact(spy, result)
    if offset < timedelta(0):
        assert result.proof == report(proofs.CERTIFIED) and reads == [at] * 6
        row = the_proof(analytics)
        [origin] = interactions(analytics)
        assert origin["recorded_at"] == row["created_at"] == row["certified_at"] == at  # dates = t0, exactes
        for unit, graph in zip(units, (A0_GRAPH, A12_GRAPH, A12_GRAPH)):
            check_unit(unit, graph)
    else:
        assert result.proof == report(proofs.ABSENT, proofs.WINDOW_EXPIRED) and reads == [at]  # t0 seul
        assert image(analytics) == {"V": [], "I": [], "R": []}
        assert units == [[label for label in units[0]]] and units[0][-1] == "ROLLBACK"


@pytest.mark.parametrize("offset", [-US, timedelta(0), US])
def test_l01_j0_is_an_inclusive_lower_bound(env, analytics, alice, spy, offset):
    campaign = wave(analytics)
    j0 = participation(analytics, campaign)["window_start_at"]
    at = j0 + offset
    result, _, _ = go(env, analytics, alice, campaign, script=[at] * 6)
    if offset < timedelta(0):
        assert result.proof == report(proofs.ABSENT, proofs.NOT_AUTHORIZED)
        assert image(analytics) == {"V": [], "I": [], "R": []}
    else:
        assert result.proof == report(proofs.CERTIFIED) and the_proof(analytics)["created_at"] == at


@pytest.mark.parametrize("offset", [-US, timedelta(0), US])
def test_l01_the_f2_absolute_expiry_is_a_strict_upper_bound(env, analytics, alice, monkeypatch, offset):
    campaign = wave(analytics)
    spy = F2Spy(monkeypatch, after=lambda: env.expire_at(alice.session_id, "clock_timestamp() + interval '1 day'"))
    expiry = []
    real = bridge._capture_f2_session

    def capture(db, principal):
        facts = real(db, principal)
        expiry.append(facts.absolute_expires_at)
        return facts
    monkeypatch.setattr(bridge, "_capture_f2_session", capture)
    # Échéance F2 (écrivain de test, après F2) : maintenant + 1 jour, donc AVANT la fin de fenêtre (J0 + 12 j).
    planned = []

    class Planned(ScriptedClock):
        def _rewrite(self, conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("SELECT clock_timestamp()") and not self.script and not self.reads:
                self.script = [expiry[0] + offset] * 6
                planned.append(self.script[0])
            return super()._rewrite(conn, cursor, statement, parameters, context, executemany)
    with Planned(analytics, []) as clock:
        result = run(env, analytics, alice, create_command(), campaign)
    exact(spy, result)
    assert clock.reads[0] == planned[0] == expiry[0] + offset
    if offset < timedelta(0):
        assert result.proof == report(proofs.CERTIFIED)
    else:
        assert result.proof == report(proofs.ABSENT, proofs.NOT_AUTHORIZED)
        assert image(analytics) == {"V": [], "I": [], "R": []}


@pytest.mark.parametrize("offset, branch", [(-US, "continue"), (timedelta(0), "expired"), (US, "expired")])
def test_l01_the_original_idle_threshold_selects_one_branch(env, analytics, alice, offset, branch):
    campaign = wave(analytics)
    visit, _ = f2_touch(analytics, campaign, alice)
    [before] = image(analytics)["V"]
    at = before["idle_expires_at"] + offset
    result, units, _ = go(env, analytics, alice, campaign, script=[at] * 6)
    assert result.proof == report(proofs.CERTIFIED)
    after = image(analytics)
    row = the_proof(analytics)
    if branch == "continue":
        [current] = after["V"]
        assert current["id"] == visit and current["opened_at"] == before["opened_at"]
        assert (current["last_activity_at"], current["idle_expires_at"]) == (at, at + timedelta(minutes=30))
    else:
        closed, current = after["V"]
        assert closed["id"] == visit and (closed["finalized_at"], closed["end_reason"]) == (at, "inactivity")
        assert closed["last_activity_at"] == before["last_activity_at"]  # aucune activité inventée
        assert closed["idle_expires_at"] == before["idle_expires_at"]
        assert current["id"] != visit and current["opened_at"] == current["last_activity_at"] == at
    assert row["visit_id"] == after["V"][-1]["id"]


def test_l01_last_activity_equal_to_t0_is_a_licit_continuation(env, analytics, alice):
    campaign = wave(analytics)
    visit, _ = f2_touch(analytics, campaign, alice)
    [before] = image(analytics)["V"]
    at = before["last_activity_at"]
    result, _, _ = go(env, analytics, alice, campaign, script=[at] * 6)
    assert result.proof == report(proofs.CERTIFIED) and image(analytics)["V"][0]["id"] == visit


# --------------------------------------------------------------------------
# A2-L03 : ancienne échéance franchie entre t0 et t1 ; contre-épreuve
# --------------------------------------------------------------------------

def _crossing_idle(env, analytics, alice):
    campaign = wave(analytics)
    f2_touch(analytics, campaign, alice)
    before = image(analytics)
    idle = before["V"][0]["idle_expires_at"]
    result, units, reads = go(env, analytics, alice, campaign, script=[idle - US, idle] + [idle] * 4)
    return before, result, units, reads


def test_l03_the_original_idle_reached_at_t1_refuses_despite_the_extended_one(env, analytics, alice, spy, capsys):
    before, result, units, reads = _crossing_idle(env, analytics, alice)
    _publish_trace(capsys, "a0-refused-at-t1", units[:1])
    exact(spy, result)
    assert result.proof == A0_LOST and reads[:2] == [reads[1] - US, reads[1]] and len(reads) == 2
    assert image(analytics) == before  # restauration EXACTE V / I (xmin compris), R vide
    assert units[0][-2:] == ["clock", "ROLLBACK"]  # refus après t1 : rollback de l'unité entière
    assert "UPDATE V" in units[0] and "INSERT I" in units[0] and "RELEASE" in units[0]  # flushés puis annulés


def test_l03_counter_proof_a_guard_using_the_new_idle_is_detected(env, analytics, alice, monkeypatch):
    """MUTATION « nouvelle échéance » : la borne haute devient t0 + 30 min ;
    l'oracle ci-dessus échoue (l'effet tardif est committé)."""
    real = proofs._visit_branch

    def mutated(visit, t0, inactivity):
        branch, bounds = real(visit, t0, inactivity)
        if branch == tg.VISIT_CONTINUE:
            bounds = (bounds[0], tg._Bound("new_idle", tg.UPPER, t0 + inactivity, tg.CHRONOLOGY))
        return branch, bounds
    monkeypatch.setattr(proofs, "_visit_branch", mutated)
    before, result, _, _ = _crossing_idle(env, analytics, alice)
    with pytest.raises(AssertionError):
        assert result.proof == A0_LOST and image(analytics) == before
    assert result.proof == report(proofs.CERTIFIED)  # effet tardif accepté par la mutation


# --------------------------------------------------------------------------
# A2-L01 / L08 / L09 : bornes franchies à t1 dans A1 et A2, recul, horloge
# --------------------------------------------------------------------------

def _wave_end(analytics):
    campaign = wave(analytics)
    return campaign, participation(analytics, campaign)["window_end_at"]


def test_l01_the_window_end_reached_at_t1_of_the_registration_cancels_it(env, analytics, alice, settles):
    campaign, end = _wave_end(analytics)
    result, units, reads = go(env, analytics, alice, campaign, script=[end - US, end - US, end - US, end])
    assert result.proof == UNKNOWN and reads == [end - US] * 3 + [end]
    assert registry(analytics) == [] and settles == []
    assert len(interactions(analytics)) == 1  # A0 committée, origine durable : jamais réutilisée ensuite
    assert units[1][-2:] == ["clock", "ROLLBACK"] and "INSERT R" in units[1]


def test_l09_the_window_end_reached_at_t1_of_the_certification_keeps_the_pending_proof(env, analytics, alice,
                                                                                       settles, capsys):
    campaign, end = _wave_end(analytics)
    holder = {}
    real = proofs._certify_guarded

    def before_certification(db, **kwargs):
        holder["image"] = image(analytics)
        return real(db, **kwargs)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proofs, "_certify_guarded", before_certification)
        result, units, reads = go(env, analytics, alice, campaign, script=[end - US] * 5 + [end])
    _publish_trace(capsys, "a2-refused-at-t1", units)
    assert result.proof == UNKNOWN and settles == []  # refus de garde : jamais réglable
    assert image(analytics) == holder["image"]  # pending EXACTE (xmin compris), promotion flushée annulée
    assert the_proof(analytics)["status"] == "pending"
    assert units[2][-2:] == ["clock", "ROLLBACK"] and "UPDATE R" in units[2]


def test_l09_a_rejection_established_at_t0_is_terminal_with_the_same_reason_at_t1(env, analytics, alice, settles):
    campaign, end = _wave_end(analytics)
    result, units, _ = go(env, analytics, alice, campaign, script=[end - US] * 4 + [end, end + US])
    assert result.proof == report(proofs.REJECTED, proofs.WINDOW_EXPIRED) and settles == []
    row = the_proof(analytics)
    assert (row["status"], row["resolved_at"], row["purge_after_at"], row["certified_at"]) == (
        "rejected", end, end + timedelta(hours=168), None)
    check_unit(units[2], A12_GRAPH)


@pytest.mark.parametrize("phase", [0, 1, 2])
def test_l08_a_clock_regression_between_t0_and_t1_cancels_the_unit(env, analytics, alice, settles, phase):
    campaign = wave(analytics)
    base = datetime.now(timezone.utc) + timedelta(seconds=5)
    script = [base] * 6
    script[2 * phase + 1] = base - US
    result, _, _ = go(env, analytics, alice, campaign, script=script)
    assert settles == []
    if phase == 0:
        assert result.proof == A0_LOST and image(analytics) == {"V": [], "I": [], "R": []}
    elif phase == 1:
        assert result.proof == UNKNOWN and registry(analytics) == []
    else:
        assert result.proof == UNKNOWN and the_proof(analytics)["status"] == "pending"


@pytest.mark.parametrize("phase, point, value", [(0, 0, NULL), (0, 1, ERROR), (1, 0, ERROR), (1, 1, NULL),
                                                 (2, 0, NULL), (2, 1, ERROR)])
def test_l08_an_unavailable_clock_is_never_a_presumed_time(env, analytics, alice, settles, phase, point, value):
    campaign = wave(analytics)
    base = datetime.now(timezone.utc) + timedelta(seconds=5)
    script = [base] * 6
    script[2 * phase + point] = value
    result, _, _ = go(env, analytics, alice, campaign, script=script)
    assert settles == []  # jamais réglable : horloge indisponible = refus de garde
    if phase == 0:
        assert result.proof == A0_LOST and image(analytics) == {"V": [], "I": [], "R": []}
    elif phase == 1:
        assert result.proof == UNKNOWN and registry(analytics) == []
    else:
        assert result.proof == UNKNOWN and the_proof(analytics)["status"] == "pending"


def test_l08_t0_before_the_origin_or_before_created_at_never_backdates(env, analytics, alice, settles):
    campaign = wave(analytics)
    base = datetime.now(timezone.utc) + timedelta(seconds=5)
    # A1 : t0 < origine (recorded_at) -> causalité non établie, rien inscrit.
    result, _, _ = go(env, analytics, alice, campaign, script=[base, base, base - US, base - US])
    assert result.proof == report(proofs.ABSENT, proofs.TECHNICAL_UNCERTAINTY) and registry(analytics) == []
    # A2 : t0 < created_at -> restitution de la pending, aucune date inventée, aucun règlement.
    result, _, _ = go(env, analytics, alice, campaign, script=[base, base, base, base, base - US, base - US])
    assert result.proof == report(proofs.PENDING, proofs.TECHNICAL_UNCERTAINTY) and settles == []
    row = the_proof(analytics)
    assert (row["status"], row["created_at"], row["certified_at"]) == ("pending", base, None)


def test_l08_a_valid_t1_never_repairs_an_invalid_t0(env, analytics, alice):
    campaign, end = _wave_end(analytics)
    result, _, reads = go(env, analytics, alice, campaign, script=[end, end - US])
    assert result.proof == report(proofs.ABSENT, proofs.WINDOW_EXPIRED) and reads == [end]  # décidé à t0
    assert image(analytics) == {"V": [], "I": [], "R": []}


def test_l08_the_session_time_zone_never_changes_the_stored_instants(env, alice, pg_url):  # noqa: F811
    engine = sa.create_engine(pg_url, poolclass=sa.pool.NullPool, connect_args={
        "application_name": PROOF_APP, "options": "-c TimeZone=Pacific/Chatham"})
    try:
        campaign = wave(engine)
        at = datetime(2026, 12, 6, 23, 59, 59, 999999, tzinfo=timezone.utc)
        at = max(at, datetime.now(timezone.utc) + timedelta(seconds=5))
        with ScriptedClock(engine, [at] * 6):
            result = run(env, engine, alice, create_command(), campaign)
        assert result.proof == report(proofs.CERTIFIED)
        row = rows(engine, f"SELECT created_at, certified_at, current_setting('TimeZone') AS tz FROM {R}")[0]
        assert row["tz"] == "Pacific/Chatham" and row["created_at"] == row["certified_at"] == at
    finally:
        engine.dispose()


# --------------------------------------------------------------------------
# A2-L02 : attentes réelles K / P / C / V / FS (A0) et K / P / C / V / I / R (A1, A2)
# --------------------------------------------------------------------------

def _lock_sql(target, *, campaign, issued, analytics, operation=None):
    digest = ps.environment_digest(issued.session_id)
    if target == "K":
        key = (proofs.session_lock_keys(campaign, USER_A, digest, uuid.uuid4())[0] if operation is None
               else proofs.proof_lock_key(operation))
        return "SELECT pg_advisory_xact_lock(:k)", {"k": key}
    if target == "P":
        return f"SELECT 1 FROM {P} WHERE campaign_id = :c AND user_id = :u FOR UPDATE", {"c": campaign, "u": USER_A}
    if target == "C":
        return f"SELECT 1 FROM {C} WHERE id = :c FOR UPDATE", {"c": campaign}
    if target == "V":
        mode = "FOR SHARE" if operation is None else "FOR UPDATE"  # A0 prend V X ; A1 / A2 prennent V S
        return f"SELECT 1 FROM {V} WHERE user_id = :u AND finalized_at IS NULL {mode}", {"u": USER_A}
    if target == "I":
        return f"SELECT 1 FROM {I} WHERE user_id = :u AND interaction_kind = 'activity' FOR UPDATE", {"u": USER_A}
    if target == "R":
        return f"SELECT 1 FROM {R} WHERE user_id = :u FOR UPDATE", {"u": USER_A}
    if target == "FS":
        return f"SELECT 1 FROM {FS} WHERE id = :s FOR UPDATE", {"s": issued.session_id}
    raise AssertionError(target)


def _release(holder, holders):
    instant = holder.db.execute(sa.text("SELECT clock_timestamp()")).scalar_one()
    holder.commit()
    return instant


@pytest.mark.parametrize("target", ["K", "P", "C", "V", "FS"])
def test_l02_a0_waits_then_reads_t0_after_the_release_and_refuses_a_crossed_f2_expiry(
        env, analytics, alice, holders, monkeypatch, target):
    """Phénomène RÉEL : attente PostgreSQL de A0 sur un verrou tenu par une
    autre connexion. ÉCRIVAIN DE TEST : pendant l'attente, l'échéance F2
    absolue est amenée à l'instant présent (borne franchie AVANT t0)."""
    campaign = wave(analytics)
    if target == "V":
        f2_touch(analytics, campaign, alice)
    before = image(analytics)
    held = {}

    def hold():
        sql, params = _lock_sql(target, campaign=campaign, issued=alice, analytics=analytics)
        held["holder"] = Holder(holders, sql=sql, **params)
    spy = F2Spy(monkeypatch, after=hold)
    measured = Background(lambda: run(env, analytics, alice, create_command(), campaign))
    measured.start()
    wait_until(lambda: waiting(analytics) == 1, timeout=1.5, message="A0 n'attend pas le verrou tenu")
    if target == "FS":
        held["holder"].db.execute(sa.text(f"UPDATE {FS} SET absolute_expires_at = t.at, "
                                          "created_at = t.at - interval '15 days' "
                                          "FROM (SELECT clock_timestamp() AS at) t WHERE id = :s"),
                                  {"s": alice.session_id})
    else:
        env.expire_at(alice.session_id, "clock_timestamp()")
    _release(held["holder"], holders)
    measured.join(20)
    exact(spy, measured.result)
    assert measured.result.proof == report(proofs.ABSENT, proofs.NOT_AUTHORIZED)
    assert image(analytics) == before  # aucun effet tardif


@pytest.mark.parametrize("target", ["K", "P", "C", "V", "FS"])
def test_l02_a0_t0_is_read_after_the_wait_positive_control(env, analytics, alice, holders, monkeypatch, target):
    campaign = wave(analytics)
    if target == "V":
        f2_touch(analytics, campaign, alice)
    held = {}

    def hold():
        sql, params = _lock_sql(target, campaign=campaign, issued=alice, analytics=analytics)
        held["holder"] = Holder(holders, sql=sql, **params)
    F2Spy(monkeypatch, after=hold)
    measured = Background(lambda: run(env, analytics, alice, create_command(), campaign))
    measured.start()
    wait_until(lambda: waiting(analytics) == 1, timeout=1.5, message="A0 n'attend pas le verrou tenu")
    time.sleep(0.2)
    released = _release(held["holder"], holders)
    measured.join(20)
    assert measured.result.proof == report(proofs.CERTIFIED)
    origin = [i for i in interactions(analytics) if i["interaction_key"] == the_proof(analytics)["interaction_key"]]
    assert origin[0]["recorded_at"] > released  # t0 lu APRÈS la libération (jamais l'heure de début)


def test_l02_counter_proof_a_fixed_transaction_clock_is_detected(env, analytics, alice, holders, monkeypatch):
    """MUTATION « horloge de transaction figée » (now()) : la date écrite
    précède la libération ; l'oracle de contrôle positif échoue."""
    def fixed(db, point):
        return tg._instant(db.execute(select(func.now())).scalar_one(), point)
    monkeypatch.setattr(proofs, "_pg_instant", fixed)
    with pytest.raises(AssertionError):
        test_l02_a0_t0_is_read_after_the_wait_positive_control(env, analytics, alice, holders, monkeypatch, "P")


def _hook_phase(monkeypatch, name, action):
    real = getattr(proofs, name)

    def hooked(db, **kwargs):
        action(kwargs["run"])
        return real(db, **kwargs)
    monkeypatch.setattr(proofs, name, hooked)


def _expire_window(engine, campaign, *, conn=None, delay="0 seconds"):
    """ÉCRIVAIN DE TEST signalé : fin de fenêtre amenée à l'instant présent
    (+ délai)."""
    sql = sa.text(f"UPDATE {P} SET window_end_at = clock_timestamp() + interval '{delay}' "
                  "WHERE campaign_id = :c AND user_id = :u")
    if conn is not None:
        conn.execute(sql, {"c": campaign, "u": USER_A})
        return
    with engine.begin() as connection:
        connection.execute(sql, {"c": campaign, "u": USER_A})


# A1 : aucune ligne R à tenir avant l'inscription (K(preuve) sérialise l'opération : cas K) ; A2 : les six rangs.
@pytest.mark.parametrize("phase, target", [("_register_guarded", t) for t in ("K", "P", "C", "V", "I")]
                         + [("_certify_guarded", t) for t in ("K", "P", "C", "V", "I", "R")])
def test_l02_a1_a2_wait_then_t0_after_the_release_refuses_a_crossed_window(
        env, analytics, alice, holders, monkeypatch, settles, phase, target):
    campaign = wave(analytics)
    held = {}

    def hold(run_):
        if target not in ("K", "P"):
            # Verrou tenu APRÈS P S de la phase : l'échéance est posée avant la phase, franchie pendant l'attente.
            _expire_window(holders, campaign, delay="300 milliseconds")
        sql, params = _lock_sql(target, campaign=campaign, issued=alice, analytics=analytics,
                                operation=run_._operation)
        held["holder"] = Holder(holders, sql=sql, **params)
    _hook_phase(monkeypatch, phase, hold)
    measured = Background(lambda: run(env, analytics, alice, create_command(), campaign))
    measured.start()
    wait_until(lambda: waiting(analytics) == 1, timeout=1.5, message="la phase n'attend pas le verrou tenu")
    if target == "P":
        _expire_window(holders, campaign, conn=held["holder"].db)
    elif target == "K":
        _expire_window(holders, campaign)
    time.sleep(0.5)  # la borne est franchie pendant l'attente, avant t0
    released = _release(held["holder"], holders)
    measured.join(20)
    assert settles == []
    if phase == "_register_guarded":
        assert measured.result.proof == report(proofs.ABSENT, proofs.WINDOW_EXPIRED) and registry(analytics) == []
    else:
        assert measured.result.proof == report(proofs.REJECTED, proofs.WINDOW_EXPIRED)
        row = the_proof(analytics)
        assert row["certified_at"] is None and row["resolved_at"] > released  # rejet historique à t0 tardif


# --------------------------------------------------------------------------
# A2-L04 / L11 : concurrence réelle (touche / touche, touche / inactivité,
# touche / logout), graphe sans inversion
# --------------------------------------------------------------------------

def test_l04_two_concurrent_touches_on_an_empty_environment_share_one_visit(env, analytics, alice):
    campaign = wave(analytics)
    barrier = threading.Barrier(2)
    real = proofs._prepare_origin

    def together(db, **kwargs):
        barrier.wait(5)
        return real(db, **kwargs)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proofs, "_prepare_origin", together)
        first = Background(lambda: run(env, analytics, alice, create_command(), campaign))
        second = Background(lambda: run(env, analytics, alice, create_command(), campaign))
        first.start(), second.start()
        first.join(30), second.join(30)
    assert first.result.proof == second.result.proof == report(proofs.CERTIFIED)
    state = image(analytics)
    [visit] = state["V"]
    assert visit["finalized_at"] is None and len(state["I"]) == 2 and len(state["R"]) == 2
    assert {i["session_id"] for i in state["I"]} == {visit["id"]} == {r["visit_id"] for r in state["R"]}


def test_l04_an_expired_visit_touch_racing_the_inactivity_finalizer_keeps_one_open_visit(env, analytics, alice):
    campaign = wave(analytics)
    old, _ = f2_touch(analytics, campaign, alice)
    _age_open_visit(analytics, minutes=31)
    barrier = threading.Barrier(2)
    real = proofs._prepare_origin

    def together(db, **kwargs):
        barrier.wait(5)
        return real(db, **kwargs)

    def finalize():
        barrier.wait(5)
        return committed(analytics, lambda db: ps.finalize_idle_sessions(db, campaign_id=campaign))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proofs, "_prepare_origin", together)
        touching = Background(lambda: run(env, analytics, alice, create_command(), campaign))
        finalizer = Background(finalize)
        touching.start(), finalizer.start()
        touching.join(30), finalizer.join(30)
    assert touching.error is None and finalizer.error is None
    assert touching.result.proof == report(proofs.CERTIFIED)
    state = image(analytics)
    closed = [v for v in state["V"] if v["id"] == old]
    assert len(closed) == 1 and closed[0]["end_reason"] == "inactivity"
    assert closed[0]["finalized_at"] >= closed[0]["idle_expires_at"]
    assert len([v for v in state["V"] if v["finalized_at"] is None]) == 1  # une seule visite ouverte
    [row] = state["R"]
    assert row["visit_id"] != old


def test_l11_a_logout_racing_the_emission_never_reopens_and_never_deadlocks(env, analytics, alice):
    from tests.test_activity_proof_bridge import logout
    campaign = wave(analytics)
    f2_touch(analytics, campaign, alice)
    barrier = threading.Barrier(2)
    real = proofs._prepare_origin

    def together(db, **kwargs):
        barrier.wait(5)
        return real(db, **kwargs)

    def disconnect():
        barrier.wait(5)
        logout(env, analytics, campaign, alice)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proofs, "_prepare_origin", together)
        measured = Background(lambda: run(env, analytics, alice, create_command(), campaign))
        closing = Background(disconnect)
        measured.start(), closing.start()
        measured.join(30), closing.join(30)
    assert closing.error is None and measured.error is None
    state = image(analytics)
    assert [v for v in state["V"] if v["finalized_at"] is None] == []  # la déconnexion clôt, rien n'est rouvert
    assert measured.result.proof in (report(proofs.CERTIFIED), report(proofs.ABSENT, proofs.NOT_AUTHORIZED))
    if measured.result.proof.state == proofs.ABSENT:
        assert state["R"] == []


def test_l11_a_lock_timeout_during_a1_leaves_no_partial_effect(env, analytics, alice, holders, monkeypatch,
                                                               settles):
    """INJECTION : verrou V tenu au-delà de lock_timeout (2 s)."""
    campaign = wave(analytics)
    held = {}

    def hold(run_):
        sql, params = _lock_sql("V", campaign=campaign, issued=alice, analytics=analytics, operation=run_._operation)
        held["holder"] = Holder(holders, sql=sql, **params)
    _hook_phase(monkeypatch, "_register_guarded", hold)
    result = run(env, analytics, alice, create_command(), campaign)
    held["holder"].rollback()
    assert result.proof == UNKNOWN and registry(analytics) == [] and settles == []


def test_l11_a_killed_connection_during_a2_leaves_the_pending_proof_intact(env, analytics, alice, holders,
                                                                            monkeypatch, settles):
    """INJECTION : la connexion de la certification est terminée
    (pg_terminate_backend) pendant son attente."""
    campaign = wave(analytics)
    held = {}

    def hold(run_):
        sql, params = _lock_sql("R", campaign=campaign, issued=alice, analytics=analytics, operation=run_._operation)
        held["holder"] = Holder(holders, sql=sql, **params)
    _hook_phase(monkeypatch, "_certify_guarded", hold)
    measured = Background(lambda: run(env, analytics, alice, create_command(), campaign))
    measured.start()
    wait_until(lambda: waiting(analytics) == 1, timeout=1.5, message="la certification n'attend pas")
    before = registry(analytics)
    with holders.connect() as conn:
        assert conn.execute(sa.text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE "
                                    "application_name = :a AND wait_event_type = 'Lock'"),
                            {"a": PROOF_APP}).scalar_one()
    measured.join(20)
    held["holder"].rollback()
    assert measured.result.proof.state in (bridge.UNKNOWN, proofs.INDETERMINATE)
    after = registry(analytics)
    if measured.result.proof.state == bridge.UNKNOWN:
        assert after == before and settles == []
    else:  # échec technique admissible -> règlement historique de la MÊME preuve
        assert [r["id"] for r in after] == [r["id"] for r in before] and settles == [before[0]["id"]]


def test_l11_an_injected_deadlock_against_a_foreign_order_leaves_no_partial_effect(env, analytics, alice, holders,
                                                                                  monkeypatch, settles):
    """INJECTION : une connexion tierce tient V X puis réclame K(preuve) —
    ordre ÉTRANGER au graphe nominal. PostgreSQL rompt le cycle ; l'unité A1
    éventuellement victime n'a aucun effet partiel."""
    campaign = wave(analytics)
    held = {}

    def hold(run_):
        sql, params = _lock_sql("V", campaign=campaign, issued=alice, analytics=analytics, operation=run_._operation)
        held["holder"] = Holder(holders, sql=sql, **params)
        held["key"] = proofs.proof_lock_key(run_._operation)
    _hook_phase(monkeypatch, "_register_guarded", hold)
    measured = Background(lambda: run(env, analytics, alice, create_command(), campaign))
    measured.start()
    wait_until(lambda: waiting(analytics) == 1, timeout=1.5, message="A1 n'attend pas V")
    EXPECTED_DEADLOCKS[analytics] = 1
    victim = None
    try:
        held["holder"].db.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": held["key"]})
    except sa.exc.OperationalError as error:
        victim = "holder" if error.orig.pgcode == "40P01" else None
    finally:
        held["holder"].rollback()
    measured.join(20)
    if victim == "holder":
        assert measured.result.proof == report(proofs.CERTIFIED)
    else:
        assert measured.result.proof == UNKNOWN and registry(analytics) == [] and settles == []


def _locks_on_a(holders) -> list:
    with holders.connect() as conn:
        return sorted(tuple(r) for r in conn.execute(sa.text(
            "SELECT l.locktype, l.mode, l.granted FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
            "WHERE a.application_name = :app AND (l.relation = CAST(:a AS regclass) OR (l.locktype = 'tuple' "
            "AND l.relation = CAST(:a AS regclass)))"),
            {"app": PROOF_APP, "a": "product_activity_event_attributions"}).all())


@pytest.mark.parametrize("phase", ["_register_guarded", "_certify_guarded"])
def test_l11_the_r_to_a_foreign_key_holds_no_lock_on_a_when_recorded_event_id_is_null(
        env, analytics, alice, holders, monkeypatch, phase):
    """Phénomène RÉEL : verrous de l'unité sur A (attributions) observés
    depuis une connexion indépendante, unité suspendue juste après t1 :
    AUCUN (ni de table, ni de ligne). À l'INSERT R, le trigger RI de la FK
    R -> A ouvre A en ROW SHARE le temps de constater recorded_event_id NULL
    (MATCH SIMPLE), puis le relâche ; l'UPDATE R de la certification ne
    change aucune colonne de la FK (aucun trigger RI)."""
    expected = []
    campaign = wave(analytics)
    inside, release, seen = threading.Event(), threading.Event(), []
    real = getattr(proofs, phase)

    def paused(db, **kwargs):
        decision = real(db, **kwargs)
        inside.set()
        assert release.wait(20)
        return decision
    monkeypatch.setattr(proofs, phase, paused)
    measured = Background(lambda: run(env, analytics, alice, create_command(), campaign))
    measured.start()
    assert inside.wait(20)
    seen.append(_locks_on_a(holders))
    release.set()
    measured.join(20)
    assert measured.result.proof == report(proofs.CERTIFIED)
    assert seen == [expected]


def test_l11_a_row_share_compatible_lock_on_a_never_blocks_the_certification(env, analytics, alice, holders):
    """Phénomène RÉEL : A tenue en SHARE ROW EXCLUSIVE (bloque toute écriture
    et tout FOR UPDATE / FOR KEY SHARE de lignes de A) : la chaîne A0-A2
    n'attend jamais A. ACCESS EXCLUSIVE / EXCLUSIVE (DDL, LOCK TABLE), jamais
    pris par un chemin nominal, bloqueraient le ROW SHARE transitoire du
    trigger RI de l'INSERT R (limite documentée, voir le test suivant)."""
    campaign = wave(analytics)
    holder = Holder(holders, sql="LOCK TABLE product_activity_event_attributions IN SHARE ROW EXCLUSIVE MODE")
    try:
        result = run(env, analytics, alice, create_command(), campaign)
    finally:
        holder.rollback()
    assert result.proof == report(proofs.CERTIFIED)


def test_l11_an_access_exclusive_lock_on_a_times_out_the_registration_without_effect(env, analytics, alice,
                                                                                     holders, settles):
    """Phénomène RÉEL (limite) : ACCESS EXCLUSIVE sur A (DDL hors chemin
    nominal) -> le ROW SHARE TRANSITOIRE du trigger RI de l'INSERT R attend
    jusqu'à lock_timeout ; unité annulée, rien d'inscrit, aucun règlement."""
    campaign = wave(analytics)
    holder = Holder(holders, sql="LOCK TABLE product_activity_event_attributions IN ACCESS EXCLUSIVE MODE")
    try:
        result = run(env, analytics, alice, create_command(), campaign)
    finally:
        holder.rollback()
    assert result.proof == UNKNOWN and registry(analytics) == [] and settles == []
    assert len(interactions(analytics)) == 1  # A0 committée, jamais réutilisée


# --------------------------------------------------------------------------
# A2-L05 / L06 : échec après chaque flush ; ORM sale ; rollback total
# --------------------------------------------------------------------------

class FailOn:
    """INJECTION signalée : erreur SQL ordinaire au premier passage de
    l'instruction `prefix` (après les mutations déjà flushées)."""

    def __init__(self, engine, prefix, *, nth=1):
        self.engine, self.prefix, self.nth, self.hits = engine, prefix, nth, 0

    def _rewrite(self, conn, cursor, statement, parameters, context, executemany):
        if " ".join(statement.split()).startswith(self.prefix):
            self.hits += 1
            if self.hits == self.nth:
                statement = "SELECT 1 / 0"
                parameters = {} if isinstance(parameters, dict) else ()
        return statement, parameters

    def __enter__(self):
        sa.event.listen(self.engine, "before_cursor_execute", self._rewrite, retval=True)
        return self

    def __exit__(self, *exc):
        sa.event.remove(self.engine, "before_cursor_execute", self._rewrite)


@pytest.mark.parametrize("point", ["INSERT INTO product_activity_sessions",      # après fermeture de V ancienne
                                   "INSERT INTO product_activity_session_interactions",  # après V nouvelle
                                   "RELEASE SAVEPOINT",                           # après I
                                   "SELECT product_activity_sessions.id"])        # après RELEASE (image)
def test_l05_a_failure_after_each_flush_of_the_expired_branch_rolls_everything_back(env, analytics, alice, point):
    campaign = wave(analytics)
    f2_touch(analytics, campaign, alice)
    _age_open_visit(analytics, minutes=31)
    before = image(analytics)
    with FailOn(analytics, point) as failure:
        result = run(env, analytics, alice, create_command(), campaign)
    assert failure.hits >= 1 and result.proof == A0_LOST
    assert image(analytics) == before  # V ancienne ouverte, aucune V nouvelle, aucune I (xmin identiques)
    opened = [v for v in before["V"] if v["finalized_at"] is None]
    assert len(opened) == 1  # index partiel préservé


@pytest.mark.parametrize("point", ["RELEASE SAVEPOINT", "SELECT product_activity_proof_registry.id, "
                                                        "product_activity_proof_registry.status"])
def test_l05_a_failure_after_the_registration_flush_registers_nothing(env, analytics, alice, settles, point):
    campaign = wave(analytics)
    real = proofs._register_guarded
    box = {}

    def armed(db, **kwargs):
        box["failure"] = FailOn(analytics, point).__enter__()
        try:
            return real(db, **kwargs)
        finally:
            box["failure"].__exit__()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proofs, "_register_guarded", armed)
        result = run(env, analytics, alice, create_command(), campaign)
    assert box["failure"].hits >= 1 and result.proof == UNKNOWN and registry(analytics) == [] and settles == []


def test_l09_an_ordinary_sql_failure_after_the_promotion_flush_is_settled_historically(env, analytics, alice,
                                                                                       settles):
    """Contrôle POSITIF : erreur SQL ordinaire (INJECTION) après la promotion
    flushée et libérée -> tentative admissible -> règlement historique de la
    MÊME preuve (indeterminate), jamais certifiée."""
    campaign = wave(analytics)
    real = proofs._certify_guarded
    box = {}

    def armed(db, **kwargs):
        box["failure"] = FailOn(analytics, "SELECT product_activity_proof_registry.id, "
                                           "product_activity_proof_registry.status").__enter__()
        try:
            return real(db, **kwargs)
        finally:
            box["failure"].__exit__()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proofs, "_certify_guarded", armed)
        result = run(env, analytics, alice, create_command(), campaign)
    row = the_proof(analytics)
    assert result.proof == report(proofs.INDETERMINATE, proofs.TECHNICAL_UNCERTAINTY)
    assert settles == [row["id"]] and row["certified_at"] is None


def test_l06_a_dirty_orm_state_before_t1_cancels_the_emission(env, analytics, alice, monkeypatch):
    """INJECTION : mutation ORM non flushée laissée avant t1 ; le scellé A1
    (sans SQL) refuse, rien n'est committé."""
    campaign = wave(analytics)
    f2_touch(analytics, campaign, alice)
    before = image(analytics)
    real = ps._touch_image

    def dirty(db, facts, image_):
        real(db, facts, image_)
        db.get(ps.ProductActivitySession, image_.visit_id).end_reason = None  # attribut touché, non flushé
        db.get(ps.ProductActivitySession, image_.visit_id).last_activity_at += US
    monkeypatch.setattr(ps, "_touch_image", dirty)
    result = run(env, analytics, alice, create_command(), campaign)
    assert result.proof == A0_LOST and image(analytics) == before


# --------------------------------------------------------------------------
# R06 : mutations négatives sur la trace (FS après DML, t1 avant RELEASE,
# SQL après t1, V / I non verrouillées avant R)
# --------------------------------------------------------------------------

def _mutated_trace(env, analytics, alice):
    campaign = wave(analytics)
    result, units, _ = go(env, analytics, alice, campaign)
    for unit, graph in zip(units, (A0_GRAPH, A12_GRAPH, A12_GRAPH)):
        check_unit(unit, graph)
    return result


def test_r06_mutation_fs_after_dml_is_detected(env, analytics, alice, monkeypatch):
    real = ps._apply_touch

    def late(db, facts, branch, t0):
        out = real(db, facts, branch, t0)
        db.execute(bridge._F2_SESSION_STATUS, {"session_id": str(alice.session_id)})
        return out
    monkeypatch.setattr(ps, "_apply_touch", late)
    with pytest.raises(AssertionError):
        _mutated_trace(env, analytics, alice)


def test_r06_mutation_t1_before_release_is_detected(env, analytics, alice, monkeypatch):
    def unreleased(db, apply):
        db.begin_nested()
        apply()
        db.flush()
    monkeypatch.setattr(proofs, "_write", unreleased)
    with pytest.raises(AssertionError):
        _mutated_trace(env, analytics, alice)


def test_r06_mutation_sql_after_t1_is_detected(env, analytics, alice, monkeypatch):
    real = proofs._pg_instant

    def chatty(db, point):
        value = real(db, point)
        if point == tg.T1:
            db.execute(sa.text("SELECT 1"))
        return value
    monkeypatch.setattr(proofs, "_pg_instant", chatty)
    with pytest.raises(AssertionError):
        _mutated_trace(env, analytics, alice)


def test_r06_mutation_no_v_i_lock_before_r_is_detected(env, analytics, alice, monkeypatch):
    def unlocked(db, origin, operation):
        common.lock_identities(db, proofs.proof_lock_key(operation))
        participation_ = proofs._participation(db, origin.campaign_id, origin.user_id, shared_lock=True)
        campaign = proofs.campaigns.lock_campaign(db, origin.campaign_id, shared=True)
        proof = proofs._proof_for_update(db, operation)
        return proofs._ScopeFacts(participation_.participation_status, campaign.status,
                                  tg._fact(campaign.activated_at, required=False),
                                  tg._fact(participation_.window_start_at, required=True),
                                  tg._fact(participation_.window_end_at, required=True),
                                  tg._fact(campaign.close_by_at, required=True), None, proofs._proof_values(proof))
    monkeypatch.setattr(proofs, "_locked_scope", unlocked)
    with pytest.raises(AssertionError):
        _mutated_trace(env, analytics, alice)


def test_r06_mutation_temporal_refusal_classified_as_technical_is_detected(env, analytics, alice, monkeypatch,
                                                                           settles, capsys):
    """MUTATION : le pont ne reconnaît plus _TemporalRefused ; le refus t1 de
    la certification devient « réglable » et la pending est résolue :
    l'oracle L09 (pending intacte, zéro règlement) échoue."""
    monkeypatch.setattr(bridge, "_TemporalRefused", type("Other", (Exception,), {}))
    monkeypatch.setattr(sys.modules[__name__], "_publish_trace", lambda *args: None)  # trace du mutant non publiée
    with pytest.raises(AssertionError):
        test_l09_the_window_end_reached_at_t1_of_the_certification_keeps_the_pending_proof(env, analytics, alice,
                                                                                           settles, capsys)
    assert settles  # le règlement interdit a bien eu lieu sous la mutation


# --------------------------------------------------------------------------
# A2-L07 / L09 / R03 : publication après COMMIT, continuation, restitutions
# --------------------------------------------------------------------------

def _publication_order(monkeypatch, trace):
    real = proofs._publish

    def marked(run_, provisional):
        trace.mark("PUBLISH")
        return real(run_, provisional)
    monkeypatch.setattr(proofs, "_publish", marked)


def _published_after_commit(trace) -> bool:
    labels = [label for _, label in trace.events if label not in ("SET", "qualify")]
    publish = labels.index("PUBLISH")
    return labels[publish - 1] == "COMMIT" and labels.count("PUBLISH") == 1


def test_l07_the_origin_is_published_only_after_the_confirmed_commit(env, analytics, alice, monkeypatch):
    campaign = wave(analytics)
    with Trace(analytics) as trace:
        _publication_order(monkeypatch, trace)
        result = run(env, analytics, alice, create_command(), campaign)
    assert result.proof == report(proofs.CERTIFIED) and _published_after_commit(trace)


def test_r06_mutation_origin_published_before_commit_is_detected(env, analytics, alice, monkeypatch):
    campaign = wave(analytics)
    real_emit, real_publish = proofs._emit_origin, proofs._publish
    with Trace(analytics) as trace:
        _publication_order(monkeypatch, trace)
        marked = proofs._publish

        def early(db, **kwargs):
            provisional = real_emit(db, **kwargs)
            if not isinstance(provisional, str):
                marked(kwargs["run"], provisional)
                kwargs["run"]._stage = proofs._ORIGIN  # la mutation masque sa publication anticipée
                kwargs["run"]._origin = None
                kwargs["run"]._provisional = provisional
            return provisional
        monkeypatch.setattr(proofs, "_emit_origin", early)
        monkeypatch.setattr(proofs, "_publish", lambda run_, provisional: real_publish(run_, provisional))
        run(env, analytics, alice, create_command(), campaign)
    assert not _published_after_commit(trace)


@pytest.mark.parametrize("really_commit", [True, False])
def test_l09_an_uncertain_a0_commit_publishes_nothing(env, analytics, alice, monkeypatch, really_commit):
    campaign = wave(analytics)
    published = []
    real = proofs._publish
    monkeypatch.setattr(proofs, "_publish", lambda run_, p: published.append(1) or real(run_, p))
    seen, remove = _uncertain_commit(analytics, "INSERT INTO product_activity_session_interactions",
                                     really_commit=really_commit)
    try:
        result = run(env, analytics, alice, create_command(), campaign)
    finally:
        remove()
    assert seen == ["lost"] and published == [] and result.proof == A0_LOST and registry(analytics) == []
    assert len(interactions(analytics)) == (1 if really_commit else 0)  # durable mais jamais une origine


def test_r06_mutation_old_origin_reuse_is_detected(env, analytics, alice, monkeypatch):
    """MUTATION : la publication substitue une interaction ANCIENNE de la
    même visite ; l'oracle « origine = interaction nouvelle » échoue."""
    campaign = wave(analytics)
    _, old_key = f2_touch(analytics, campaign, alice)
    real = proofs._publish

    def reuse(run_, provisional):
        old = [i for i in interactions(analytics) if i["interaction_key"] == old_key][0]
        provisional = proofs._Provisional(provisional.campaign_id, provisional.user_id, old["session_id"], old_key,
                                          old["recorded_at"])
        run_._provisional = provisional
        return real(run_, provisional)
    monkeypatch.setattr(proofs, "_publish", reuse)
    run(env, analytics, alice, create_command(), campaign)
    with pytest.raises(AssertionError):
        assert the_proof(analytics)["interaction_key"] != old_key


def _scripted_run(attested=None):
    op = proofs.CommittedOperation(USER_A, CREATE, uuid.uuid4(), True)
    return proofs._begin(attested or object(), op, owned=tx._seal), op


def test_l07_the_continuation_is_private_single_use_and_bound():
    import copy
    import pickle
    attested = object()
    run_, op = _scripted_run(attested)
    assert run_._bound(attested) and not run_._bound(object()) and repr(run_) == "_Run(<private>)"
    for attempt in (lambda: pickle.dumps(run_), lambda: copy.copy(run_), lambda: copy.deepcopy(run_)):
        with pytest.raises(TypeError):
            attempt()
    with pytest.raises(proofs._RunRefused):
        run_._take(proofs._REGISTRATION)  # aucune origine publiée
    run_._take(proofs._ORIGIN)
    with pytest.raises(proofs._RunRefused):
        run_._take(proofs._ORIGIN)  # droit déjà consommé
    run_._enter(proofs._ORIGIN)
    with pytest.raises(proofs._RunRefused):
        run_._enter(proofs._ORIGIN)  # entrée répétée
    with pytest.raises(proofs._RunRefused):
        proofs._publish(run_, proofs._Provisional(uuid.uuid4(), USER_A, uuid.uuid4(), uuid.uuid4(),
                                                  datetime.now(timezone.utc)))  # provisoire étrangère
    run_._close()
    assert not run_._bound(attested)
    for phase in (proofs._ORIGIN, proofs._REGISTRATION, proofs._CERTIFICATION, proofs._SETTLEMENT):
        with pytest.raises(proofs._RunRefused):
            run_._take(phase)
    with pytest.raises(proofs._RunRefused):
        proofs._begin(attested, proofs.CommittedOperation(USER_A, CREATE, uuid.uuid4(), False), owned=tx._seal)
    with pytest.raises(proofs._RunRefused):
        proofs._begin(None, op, owned=tx._seal)
    for owned in (None, True, "tx._seal"):  # B02 : contrôle d'unité obligatoire, jamais par défaut
        with pytest.raises(proofs._RunRefused):
            proofs._begin(attested, op, owned=owned)
    with pytest.raises(TypeError):
        proofs._begin(attested, op)


class NoSql:
    """Session factice : toute instruction est une faute du test."""

    def __getattr__(self, name):
        raise AssertionError(f"accès Session inattendu : {name}")


@pytest.mark.parametrize("case", ["fresh", "foreign_id", "no_candidate", "not_a_run", "closed"])
def test_l07_a_direct_call_of_a_strengthened_subpath_reads_and_writes_nothing(case):
    run_, _ = _scripted_run()
    proof_id = uuid.uuid4()
    if case in ("foreign_id", "closed"):
        run_._candidate = uuid.uuid4()
    if case == "closed":
        proof_id = run_._candidate
        run_._close()
    if case == "not_a_run":
        run_ = object()
    with pytest.raises(proofs._RunRefused):
        if case == "fresh":
            proofs._register_guarded(NoSql(), run=run_)
        else:
            proofs._certify_guarded(NoSql(), run=run_, proof_id=proof_id)
    with pytest.raises(proofs._RunRefused):
        proofs._prepare_origin(NoSql(), run=_scripted_run()[0], campaign_id=uuid.uuid4(), environment_key=uuid.uuid4())


def test_r06_mutation_repeated_continuation_is_detected(monkeypatch):
    """MUTATION : _enter n'invalide plus le droit consommé ; l'oracle de
    consommation unique échoue."""
    def lax(self, phase):
        self._entered = True
    monkeypatch.setattr(proofs._Run, "_enter", lax)
    with pytest.raises(pytest.fail.Exception):
        test_l07_the_continuation_is_private_single_use_and_bound()


def test_l07_a_pre_existing_pending_proof_is_restituted_never_followed(env, analytics, alice, settles):
    """Preuve pending préexistante (inscription historique, test) pour la
    MÊME opération : restitution pure ; ni INSERT, ni certification, ni
    changement de date."""
    from tests.activity_proof_support import open_origin, register
    campaign = wave(analytics)
    op_id = uuid.uuid4()
    op = proofs.CommittedOperation(USER_A, CREATE, op_id, True)
    origin = open_origin(analytics, op, campaign_id=campaign, environment=alice.session_id)
    register(analytics, origin, op)
    before = registry(analytics)
    result, units, _ = go(env, analytics, alice, campaign, command=create_command(op_id))
    assert result.proof.state == proofs.ABSENT and result.proof.reason in (proofs.OPERATION_CONFLICT,
                                                                          proofs.VISIT_CONFLICT)
    assert registry(analytics) == before and settles == [] and len(units) == 2  # A0 puis A1, aucune A2


@pytest.mark.parametrize("winner", ["exact", "divergent"])
def test_l07_a_uniqueness_winner_is_reread_never_overwritten(env, analytics, alice, holders, monkeypatch, settles,
                                                             winner):
    """ÉCRIVAIN HORS SERVICE (test) : une preuve de la même opération est
    committée entre la capture R X (absente) et l'INSERT ; défense finale
    par l'unicité, relecture pure, aucune suite mutante."""
    campaign = wave(analytics)
    real = proofs._locked_scope

    def racing(db, origin, operation):
        scope = real(db, origin, operation)
        if scope.proof is None:
            key = origin.interaction_key if winner == "exact" else uuid.uuid4()
            with holders.begin() as conn:
                conn.execute(sa.text("SET LOCAL session_replication_role = replica"))  # FK : écrivain de test
                conn.execute(sa.text(
                    f"INSERT INTO {R} (id, campaign_id, user_id, visit_id, interaction_key, interaction_kind, "
                    "event_type, surface, source_operation_kind, source_operation_id, status, created_at) VALUES "
                    "(:i, :c, :u, :v, :k, 'activity', 'portfolio_used', 'portfolio', :kind, :o, 'pending', "
                    "clock_timestamp())"), {"i": uuid.uuid4(), "c": origin.campaign_id, "u": origin.user_id,
                                            "v": origin.visit_id, "k": key, "kind": operation.operation_kind,
                                            "o": operation.operation_id})
        return scope
    monkeypatch.setattr(proofs, "_locked_scope", racing)
    result = run(env, analytics, alice, create_command(), campaign)
    [row] = registry(analytics)
    assert row["status"] == "pending" and row["certified_at"] is None and settles == []
    if winner == "exact":
        assert result.proof == report(proofs.PENDING)
    else:
        assert result.proof.state == proofs.ABSENT and result.proof.reason == proofs.OPERATION_CONFLICT
    with holders.begin() as conn:  # nettoyage de l'écrivain de test (FK hors service)
        conn.execute(sa.text(f"DELETE FROM {R} WHERE id = :i"), {"i": row["id"]})


# --------------------------------------------------------------------------
# A2-L10 / L12 : préservation 2C, inventaire, appelants, dormance
# --------------------------------------------------------------------------

NEW_PRIVATE = {"core/product_analytics/proofs.py": {"_begin", "_prepare_origin", "_emit_origin", "_publish",
                                                     "_register_guarded", "_certify_guarded", "_Run", "_RunRefused",
                                                     "_pg_instant", "_locked_scope", "_proof_image", "_owned_unit",
                                                     "_same_unit"},
               "core/product_analytics/sessions.py": {"_prepare_touch", "_apply_touch", "_touch_image",
                                                      "_held_visit", "_TouchFacts", "_TouchImage", "_UnitRefused",
                                                      "_Unit", "_unit_of", "_require_unit", "_unit_ended"}}
NAMES = set().union(*NEW_PRIVATE.values()) | {"_activity_temporal", "_TemporalRefused", "_final_port",
                                              "_CompositionContext", "_maintenance_instant", "_simulate_composition",
                                              "_SyntheticEvidence", "_guard_refused"}
ALLOWED_CALLERS = {"core/_activity_proof_bridge.py", "core/_activity_temporal.py", "core/product_analytics/proofs.py",
                   "core/product_analytics/sessions.py"}


def _repository_sources() -> dict:
    found = {}
    for path in sorted(REPO_ROOT.rglob("*")):
        relative = path.relative_to(REPO_ROOT)
        if relative.parts[0] in ("tests", "docs", ".git") or "__pycache__" in relative.parts \
                or "node_modules" in relative.parts or not path.is_file():
            continue
        if path.suffix in (".py", ".js", ".ts", ".html", ".json", ".sh", ".yml", ".yaml", ".toml", ".ini", ".cfg",
                           ".txt", ".md"):
            found[relative.as_posix()] = path.read_text(encoding="utf-8", errors="ignore")
    return found


GENERIC = {"_Run", "_RunRefused", "_begin", "_publish", "_Unit"}  # noms courts : seulement via un alias de module
DISTINCT = NAMES - GENERIC
MODULES = {"core.product_analytics.proofs", "core.product_analytics.sessions", "core._activity_temporal"}
WORD = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(sorted(map(re.escape, DISTINCT))) + r")(?![A-Za-z0-9_])")


def _a2_offenders(sources) -> list:
    """Carte A2-L12 : import, alias de module, attribut, nom distinctif,
    chaîne (getattr / import_module / texte) hors du graphe nominatif."""
    offenders = []
    for path, source in sources.items():
        if path in ALLOWED_CALLERS:
            continue
        if not path.endswith(".py"):
            offenders += [(path, match) for match in WORD.findall(source)]
            continue
        tree = ast.parse(source)
        aliases = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in MODULES:
                        aliases.add(alias.asname or alias.name.split(".")[0])
                        if alias.name == "core._activity_temporal":
                            offenders.append((path, alias.name))
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    full = f"{node.module}.{alias.name}"
                    if full in MODULES:
                        aliases.add(alias.asname or alias.name)
                        if full == "core._activity_temporal":
                            offenders.append((path, full))
                    elif node.module in MODULES and (alias.name in NAMES or node.module == "core._activity_temporal"):
                        offenders.append((path, full))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and (node.attr in DISTINCT or (
                    node.attr in GENERIC and isinstance(node.value, ast.Name) and node.value.id in aliases)):
                offenders.append((path, node.attr))
            elif isinstance(node, ast.Name) and node.id in DISTINCT:
                offenders.append((path, node.id))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                offenders += [(path, match) for match in WORD.findall(node.value)]
    return offenders


def test_l12_the_strengthened_helpers_are_reached_only_by_their_nominative_graph():
    sources = _repository_sources()
    assert _a2_offenders(sources) == []
    # Couverture non vide : chaque entrée renforcée est réellement appelée par le pont ou par son module.
    bridge_source = sources["core/_activity_proof_bridge.py"]
    for name in ("_begin", "_prepare_origin", "_emit_origin", "_publish", "_register_guarded", "_certify_guarded"):
        assert f"proofs.{name}" in bridge_source, name
    proofs_source = sources["core/product_analytics/proofs.py"]
    for name in ("_prepare_touch", "_apply_touch", "_touch_image"):
        assert f"sessions.{name}" in proofs_source, name


@pytest.mark.parametrize("fixture", [
    ("api.py", "\nfrom core.product_analytics.proofs import _register_guarded\n"),
    ("api.py", "\nfrom core.product_analytics import proofs as p\nx = p._certify_guarded\n"),
    ("core/evaluation_worker.py", "\nimport core._activity_temporal as t\n"),
    ("core/evaluation_worker.py", "\nimport importlib\nimportlib.import_module('core._activity_temporal')\n"),
    ("core/_activity_proof_lifecycle.py", "\ndef _x(p):\n    return getattr(p, '_emit_origin')\n"),
    ("core/product_analytics/finalization.py", "\ndef _x(s):\n    return s._apply_touch\n"),
    ("scripts/a2_fixture.sh", "python -c 'import core._activity_temporal'\n"),
])
def test_l12_each_negative_fixture_is_detected(fixture):
    sources = _repository_sources()
    path, extra = fixture
    sources[path] = sources.get(path, "") + extra
    assert _a2_offenders(sources) != []


# ---- A2-L12 renforcé (audit PR #262, B02) : carte NOMINATIVE intramodule ----
#
# La carte intermodules ci-dessus ignore les fichiers autorisés ; elle ne
# démontre donc pas les appelants EXACTS à l'intérieur de ces fichiers. La
# carte intramodule ci-dessous fige, par fonction (ou méthode) de chaque
# fichier autorisé, l'ensemble EXACT des noms renforcés qu'elle référence ;
# des règles structurelles vérifient en plus l'appel sous propriétaire
# transactionnel, la publication après la transaction, la consommation
# unique des phases, la liaison au contrôle A1 et l'ordre contrôle -> SQL ->
# mutation. Limites (documentées dans le dossier) : analyse statique par
# noms et par ordre de lignes, sans flot de contrôle ni répartition
# dynamique (données, exec, monkeypatch à l'exécution) ; les contre-épreuves
# d'exécution (B01 / B02 ci-dessous) la complètent.

INTRA_FILES = ("core/_activity_proof_bridge.py", "core/product_analytics/proofs.py",
               "core/product_analytics/sessions.py")
HARDENED = {"_begin", "_prepare_origin", "_emit_origin", "_publish", "_register_guarded", "_certify_guarded", "_Run",
            "_RunRefused", "_UnitRefused", "_pg_instant", "_locked_scope", "_proof_image", "_owned_unit",
            "_same_unit", "_require_run", "_prepare_touch", "_apply_touch", "_touch_image", "_held_visit",
            "_TouchFacts", "_TouchImage", "_Unit", "_unit_of", "_require_unit", "_unit_ended", "_final_port",
            "_guard_refused", "_seal", "_Plan", "_Provisional", "_TemporalRefused", "_decide", "_confirm",
            "_visit_branch"}
MODULE_SCOPE = "<module>"
EXPECTED_INTRA = {
    "core/_activity_proof_bridge.py": {
        "_guard_refused": {"_RunRefused", "_TemporalRefused", "_UnitRefused"},
        "_transaction": {"_guard_refused", "_seal"},
        "_open_origin": {"_emit_origin", "_prepare_origin", "_publish"},
        "_certify": {"_certify_guarded", "_register_guarded"},
        "run_with_proof_certification": {"_begin", "_seal"},
    },
    "core/product_analytics/proofs.py": {
        MODULE_SCOPE: {"_UnitRefused", "_TouchFacts"},  # alias du refus de liaison ; champ de _Plan (hors imports)
        "_Run._take": {"_RunRefused"},
        "_Run._enter": {"_RunRefused"},
        "_begin": {"_Run", "_RunRefused"},
        "_require_run": {"_Run", "_RunRefused"},
        "_owned_unit": {"_Run", "_RunRefused", "_Unit", "_unit_of"},
        "_same_unit": {"_Run", "_RunRefused", "_require_unit"},
        "_pg_instant": {"_TemporalRefused"},
        "_prepare_origin": {"_Plan", "_Run", "_UnitRefused", "_owned_unit", "_prepare_touch", "_require_run",
                            "_require_unit"},
        "_emit_origin": {"_Plan", "_Provisional", "_Run", "_RunRefused", "_apply_touch", "_confirm", "_decide",
                         "_final_port", "_pg_instant", "_same_unit", "_touch_image", "_visit_branch"},
        "_publish": {"_Plan", "_Provisional", "_Run", "_RunRefused", "_unit_ended"},
        "_proof_image": {"_TemporalRefused"},
        "_register_guarded": {"_Run", "_confirm", "_decide", "_final_port", "_locked_scope", "_owned_unit",
                              "_pg_instant", "_proof_image", "_require_run", "_same_unit"},
        "_certify_guarded": {"_Run", "_RunRefused", "_TemporalRefused", "_confirm", "_decide", "_final_port",
                             "_locked_scope", "_owned_unit", "_pg_instant", "_proof_image", "_require_run",
                             "_same_unit"},
    },
    "core/product_analytics/sessions.py": {
        MODULE_SCOPE: {"_Unit"},  # champ de _TouchFacts (hors imports)
        "_unit_of": {"_Unit", "_UnitRefused"},
        "_require_unit": {"_Unit", "_UnitRefused"},
        "_unit_ended": {"_Unit"},
        "_TouchFacts.__post_init__": {"_Unit", "_UnitRefused"},
        "_prepare_touch": {"_TouchFacts", "_unit_of"},
        "_held_visit": {"_TemporalRefused", "_TouchFacts", "_require_unit"},
        "_apply_touch": {"_TemporalRefused", "_TouchFacts", "_TouchImage", "_UnitRefused", "_held_visit",
                         "_require_unit"},
        "_touch_image": {"_TemporalRefused", "_TouchFacts", "_TouchImage", "_require_unit"},
    },
}
WORKS = ("_prepare_origin", "_emit_origin", "_register_guarded", "_certify_guarded")  # sous propriétaire A1
ENTRY_CONTROLS = {"_prepare_origin": "_owned_unit", "_register_guarded": "_owned_unit",
                  "_certify_guarded": "_owned_unit", "_emit_origin": "_same_unit"}
MUTATIONS = {"_write", "_apply_touch"}


def _used(node) -> set:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in HARDENED} | {
        n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute) and n.attr in HARDENED}


def _intra_map(sources) -> dict:
    found = {}
    for path in INTRA_FILES:
        tree = ast.parse(sources[path])
        scopes, module = {}, set()
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                scopes[node.name] = _used(node)
            elif isinstance(node, ast.ClassDef):
                for member in node.body:
                    if isinstance(member, ast.FunctionDef):
                        scopes[f"{node.name}.{member.name}"] = _used(member)
                module |= {name for member in node.body if not isinstance(member, ast.FunctionDef)
                           for name in _used(member)}
            else:
                module |= _used(node)
        if module:
            scopes[MODULE_SCOPE] = module
        found[path] = {scope: names for scope, names in scopes.items() if names}
    return found


def _parents(tree) -> dict:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _callee(call) -> str | None:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None


def _uses_db(call) -> bool:
    args = list(call.args) + [k.value for k in call.keywords]
    func = call.func
    return any(isinstance(a, ast.Name) and a.id == "db" for a in args) or (
        isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "db")


def _structural_problems(sources) -> list:
    problems = []
    bridge_tree = ast.parse(sources["core/_activity_proof_bridge.py"])
    parents = _parents(bridge_tree)
    owner_works = set()  # lambdas / fonctions imbriquées passées à _transaction (travail sous propriétaire A1)
    nested = {n.name: n for n in ast.walk(bridge_tree) if isinstance(n, ast.FunctionDef)}
    for call in [n for n in ast.walk(bridge_tree) if isinstance(n, ast.Call) and _callee(n) == "_transaction"]:
        for arg in call.args[1:2]:
            if isinstance(arg, ast.Lambda):
                owner_works.add(arg)
            elif isinstance(arg, ast.Name) and arg.id in nested:
                owner_works.add(nested[arg.id])
    for node in ast.walk(bridge_tree):
        if isinstance(node, ast.Attribute) and node.attr in WORKS:
            ancestor = parents.get(node)
            while ancestor is not None and ancestor not in owner_works:
                ancestor = parents.get(ancestor)
            if ancestor is None:
                problems.append(("hors propriétaire", node.attr))
    publishes = [n for n in ast.walk(bridge_tree) if isinstance(n, ast.Attribute) and n.attr == "_publish"]
    origin = nested["_open_origin"]
    transactions = [n.lineno for n in ast.walk(origin) if isinstance(n, ast.Call) and _callee(n) == "_transaction"]
    for node in publishes:
        ancestor, inside = parents.get(node), False
        while ancestor is not None and ancestor is not origin:
            inside |= isinstance(ancestor, (ast.Lambda, ast.FunctionDef))
            ancestor = parents.get(ancestor)
        if ancestor is not origin or inside or not transactions or node.lineno < max(transactions):
            problems.append(("publication", node.lineno))
    if len(publishes) != 1:
        problems.append(("publication", len(publishes)))
    takes = [n.args[0].attr for n in ast.walk(bridge_tree) if isinstance(n, ast.Call) and _callee(n) == "_take"
             and n.args and isinstance(n.args[0], ast.Attribute)]
    if sorted(takes) != sorted(["_ORIGIN", "_REGISTRATION", "_CERTIFICATION", "_SETTLEMENT"]):
        problems.append(("phases", tuple(sorted(takes))))
    begins = [n for n in ast.walk(bridge_tree) if isinstance(n, ast.Call) and _callee(n) == "_begin"]
    if len(begins) != 1 or [(k.arg, getattr(k.value, "id", None)) for k in begins[0].keywords] != [("owned", "_seal")]:
        problems.append(("contrôle A1", len(begins)))
    for path, entries in (("core/product_analytics/proofs.py", ENTRY_CONTROLS),
                          ("core/product_analytics/sessions.py", {"_apply_touch": "_require_unit",
                                                                  "_held_visit": "_require_unit",
                                                                  "_touch_image": "_require_unit",
                                                                  "_prepare_touch": "_unit_of"})):
        functions = {n.name: n for n in ast.parse(sources[path]).body if isinstance(n, ast.FunctionDef)}
        for name, control in entries.items():
            calls = sorted((n for n in ast.walk(functions[name]) if isinstance(n, ast.Call)),
                           key=lambda n: (n.lineno, n.col_offset))
            db_calls = [n for n in calls if _uses_db(n)]
            if not db_calls or _callee(db_calls[0]) != control:
                problems.append(("contrôle d'entrée", f"{path}:{name}"))
            for index, call in enumerate(db_calls):
                if _callee(call) in MUTATIONS and path.endswith("proofs.py") and (
                        index == 0 or _callee(db_calls[index - 1]) != "_same_unit"):
                    problems.append(("mutation sans liaison", f"{name}:{call.lineno}"))
    return problems


def test_l12_the_intramodule_map_is_exactly_the_nominative_graph():
    sources = _repository_sources()
    assert _intra_map(sources) == EXPECTED_INTRA
    assert _structural_problems(sources) == []
    # Les entrées historiques des modules autorisés n'apparaissent pas dans la carte.
    for path, entries in {"core/product_analytics/proofs.py": ("open_origin", "read_origin", "register_pending",
                                                               "certify_pending", "settle", "server_clock"),
                          "core/product_analytics/sessions.py": ("touch_activity_session", "close_activity_session",
                                                                 "finalize_idle_sessions", "attempt_session_touch",
                                                                 "attempt_session_close")}.items():
        assert not set(entries) & set(EXPECTED_INTRA[path]), path


BRIDGE_PATH, PROOFS_PATH, SESSIONS_PATH = INTRA_FILES


def _mutate(sources, path, old, new):
    assert sources[path].count(old) == 1, (path, old)
    sources[path] = sources[path].replace(old, new)


INTRA_FIXTURES = {
    # Appel renforcé depuis une fonction historique d'un module déjà autorisé.
    "historical_settle_calls_certify": (PROOFS_PATH, "    common.lock_identities(db, proof_lock_key(operation))  "
                                                     "# rang 1, puis rang 5 : sous-ensemble ordonné\n",
                                        "    _certify_guarded(db, run=None, proof_id=proof_id)\n"
                                        "    common.lock_identities(db, proof_lock_key(operation))  "
                                        "# rang 1, puis rang 5 : sous-ensemble ordonné\n"),
    "historical_touch_calls_apply": (SESSIONS_PATH, "def finalize_idle_sessions(db, *, campaign_id: uuid.UUID) -> list:",
                                     "def finalize_idle_sessions(db, *, campaign_id: uuid.UUID) -> list:\n"
                                     "    _apply_touch(db, None, 'absent', None)"),
    # Appel direct hors propriétaire transactionnel (même fonction, mêmes noms : carte inchangée).
    "direct_call_outside_owner": (BRIDGE_PATH, "    run._take(proofs._REGISTRATION)\n",
                                  "    run._take(proofs._REGISTRATION)\n    proofs._register_guarded(None, run=run)\n"),
    # Appel indirect hors propriétaire : nouvelle fonction du pont.
    "indirect_helper": (BRIDGE_PATH, "def _admissible_engine(engine) -> bool:",
                        "def _shortcut(db, run):\n    return proofs._certify_guarded(db, run=run, proof_id=None)\n\n\n"
                        "def _admissible_engine(engine) -> bool:"),
    # Contournement de la préparation / de l'applicabilité du plan.
    "emit_without_entry_binding": (PROOFS_PATH, "    _same_unit(run, db, touch.unit)  # AVANT t0 et toute mutation : "
                                                "plan lié à CETTE unité possédée\n", ""),
    "emit_without_binding_before_apply": (PROOFS_PATH, "    _same_unit(run, db, touch.unit)  # immédiatement avant la "
                                                       "mutation\n", ""),
    "apply_without_unit": (SESSIONS_PATH, "    _require_unit(db, facts.unit)  # AVANT toute mutation : même Session, "
                                          "même transaction racine active\n", ""),
    "register_without_entry_control": (PROOFS_PATH, "    run = _require_run(run, _REGISTRATION)\n"
                                                    "    unit = _owned_unit(run, db)  # avant toute instruction\n",
                                       "    run = _require_run(run, _REGISTRATION)\n    unit = None\n"),
    "apply_without_preparation": (PROOFS_PATH, "def _acquisition_bounds(",
                                  "def _quick(db, touch, t0):\n    return sessions._apply_touch(db, touch, 'absent', t0)"
                                  "\n\n\ndef _acquisition_bounds("),
    # Rejeu de continuation ou publication incohérente.
    "repeated_take": (BRIDGE_PATH, "    run._take(proofs._CERTIFICATION, proof_id=proof_id)\n",
                      "    run._take(proofs._CERTIFICATION, proof_id=proof_id)\n"
                      "    run._take(proofs._CERTIFICATION, proof_id=proof_id)\n"),
    "publication_inside_the_unit": (BRIDGE_PATH, "        return provisional\n\n    status, value = _transaction(engine, emit)",
                                    "        return proofs._publish(run, provisional)\n\n"
                                    "    status, value = _transaction(engine, emit)"),
    "continuation_without_a1_control": (BRIDGE_PATH, "proofs._begin(attested, operation, owned=_seal)",
                                        "proofs._begin(attested, operation, owned=lambda db: None)"),
}


@pytest.mark.parametrize("fixture", sorted(INTRA_FIXTURES))
def test_l12_each_intramodule_negative_fixture_is_detected(fixture):
    sources = _repository_sources()
    path, old, new = INTRA_FIXTURES[fixture]
    _mutate(sources, path, old, new)
    assert _intra_map(sources) != EXPECTED_INTRA or _structural_problems(sources) != [], fixture


@pytest.mark.parametrize("path, extra", [
    ("core/_activity_transactions.py", "\nfrom core.product_analytics import proofs as _p\nx = _p._register_guarded\n"),
    ("core/_activity_transactions.py", "\nimport core._activity_temporal\n"),
    ("core/_activity_proof_lifecycle.py", "\ndef _x(s):\n    return s._require_unit\n"),
    ("core/_activity_event_finalization.py", "\ndef _x(p):\n    return p._owned_unit\n"),
])
def test_l12_the_a1_and_2c_exclusions_are_preserved(path, extra):
    sources = _repository_sources()
    sources[path] = sources[path] + extra
    assert _a2_offenders(sources) != []
    from tests.test_activity_a1_transactions import _sources, _violations
    assert _violations(_sources()) == []  # carte A1-L16 inchangée sur l'arbre réel


def test_l12_the_historical_entries_never_reach_the_strengthened_path():
    """Les entrées historiques (open_origin, register_pending,
    certify_pending, settle, touch_activity_session) n'appellent aucun
    helper renforcé ni la garde temporelle : leurs graphes restent ceux de
    l'arbre A1 mergé (tests historiques inchangés)."""
    for path, entries in {"core/product_analytics/proofs.py": ("open_origin", "register_pending", "certify_pending",
                                                               "settle", "read_origin"),
                          "core/product_analytics/sessions.py": ("touch_activity_session", "close_activity_session",
                                                                 "finalize_idle_sessions")}.items():
        tree = ast.parse((REPO_ROOT / path).read_text(encoding="utf-8"))
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        for entry in entries:
            used = {n.id for n in ast.walk(functions[entry]) if isinstance(n, ast.Name)} | {
                n.attr for n in ast.walk(functions[entry]) if isinstance(n, ast.Attribute)}
            assert not (used & (NAMES | {"_decide", "_confirm", "_visit_branch", "_Bound", "_instant"})), entry


def test_l10_the_2c_modules_never_import_the_temporal_guard():
    for path in sorted((REPO_ROOT / "core").rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in ALLOWED_CALLERS:
            continue
        assert "_activity_temporal" not in path.read_text(encoding="utf-8"), relative


def test_l10_the_guarded_observe_counter_proof_still_detects_its_removal():
    """Contre-épreuve A1 maintenue (retrait d'observe gardé de l'appelant
    nominal 2C) : la carte A1-L16 la détecte toujours sur l'arbre A2."""
    from tests.test_activity_a1_transactions import _sources, _violations
    sources = _sources()
    assert _violations(sources) == []
    path = "core/_activity_proof_lifecycle.py"
    guarded = "observe=_owned(finalization.observe_proof))"
    assert sources[path].count(guarded) == 1
    sources[path] = sources[path].replace(",\n                                        " + guarded, ")")
    if sources[path].count(guarded) == 1:  # forme alternative : suppression de l'argument seul
        sources[path] = sources[path].replace(guarded, ")")
    assert ("appel non gardé" in [kind for kind, _ in _violations(sources)])


PROBE = r"""
import json, socket, sys
socket.socket.connect = lambda self, address: (_ for _ in ()).throw(OSError("réseau interdit"))
import importlib
importlib.import_module(sys.argv[1])
print(json.dumps({"loaded": sorted(n for n in sys.modules if n == "core._activity_temporal"
                                   or n.startswith("core.product_analytics") or n.startswith("core._activity_"))}))
"""


@pytest.mark.parametrize("entry", ["api", "core.evaluation_worker", "scripts.run_evaluation_worker"])
@pytest.mark.parametrize("historical", [False, True])
def test_l12_api_and_worker_never_load_the_temporal_guard_whatever_the_environment(entry, historical):
    import json
    environment = {"ORYX_PRODUCT_ANALYTICS": "1", "ORYX_V0_T08_ENABLED": "1", "ORYX_ACTIVITY_PROOFS": "1",
                   "ORYX_EVENT_FINALIZATION": "1", "ORYX_F2_ENABLED": "1", "ORYX_ACTIVITY_LIFECYCLE": "1",
                   "ORYX_ACTIVITY_ORCHESTRATOR": "1", "ORYX_A1": "1", "ORYX_A2": "1",
                   "ORYX_ACTIVITY_TEMPORAL": "1"} if historical else {}
    out = subprocess.run([sys.executable, "-c", PROBE, entry], cwd=REPO_ROOT, env=_clean_env(environment),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1])["loaded"] == [], (entry, environment)


def test_l12_no_identifier_is_logged_by_a_refused_run(env, analytics, alice, caplog):
    campaign, end = _wave_end(analytics)
    go(env, analytics, alice, campaign, script=[end - US] * 5 + [end])
    no_identifier_logged(caplog)


# --------------------------------------------------------------------------
# Audit PR #262 — B01 (R03 / R04) : un refus de continuation dans le service
# de certification réellement invoqué n'est JAMAIS réglable
# --------------------------------------------------------------------------

@pytest.fixture
def dispositions(monkeypatch):
    """Dispositions A2 PRIVÉES de chaque transaction du pont, dans l'ordre."""
    seen = []
    real = bridge._disposition

    def recorded(attempt, status):
        value = real(attempt, status)
        seen.append(value)
        return value
    monkeypatch.setattr(bridge, "_disposition", recorded)
    return seen


def _refusing_certification(analytics, case, holder):
    """Enveloppe du service de certification INVOQUÉ par le pont (au point
    d'appel effectif : attempt.invoke) : la preuve pending est committée ;
    la continuation soumise au VRAI service est absente, invalide, déjà
    consommée, fermée ou étrangère."""
    real = proofs._certify_guarded

    def refused(db, *, run, proof_id):
        holder["image"] = image(analytics)  # pending committée, connexion indépendante
        holder["pending"] = the_proof(analytics)
        if case == "absent":
            run = None
        elif case == "invalid":
            proof_id = uuid.uuid4()
        elif case == "consumed":
            run._enter(proofs._CERTIFICATION)
        elif case == "closed":
            run._close()
        elif case == "foreign":
            run = _scripted_run()[0]
        try:
            return real(db, run=run, proof_id=proof_id)
        except proofs._RunRefused:
            holder["refused"] = True
            raise
    return refused


B01_CASES = ["absent", "invalid", "consumed", "closed", "foreign"]


@pytest.mark.parametrize("case", B01_CASES)
def test_b01_a_refused_continuation_in_the_invoked_certification_is_never_settled(
        env, analytics, alice, spy, settles, dispositions, monkeypatch, case):
    campaign = wave(analytics)
    holder = {}
    monkeypatch.setattr(proofs, "_certify_guarded", _refusing_certification(analytics, case, holder))
    result = run(env, analytics, alice, create_command(), campaign)
    exact(spy, result)  # F2 unique, résultat rendu tel quel
    assert holder["refused"] and holder["pending"]["status"] == "pending"
    assert result.proof == UNKNOWN  # rapport prudent
    assert settles == []  # aucun règlement
    assert image(analytics) == holder["image"]  # image durable EXACTE : état, dates, xmin
    row = the_proof(analytics)
    assert (row["status"], row["certified_at"], row["resolved_at"], row["purge_after_at"]) == (
        "pending", None, None, None)
    assert dispositions == [bridge.A2_NOT_REACHED, bridge.A2_NOT_REACHED, bridge.A2_GUARD_REFUSED]


def test_b01_mutation_a_run_refusal_classified_as_technical_is_detected(env, analytics, alice, spy, settles,
                                                                         dispositions, monkeypatch):
    """MUTATION : le pont ne reconnaît plus _RunRefused / _UnitRefused ; le
    refus de continuation devient « panne technique réglable » et la pending
    est réglée : l'oracle B01 échoue."""
    monkeypatch.setattr(bridge, "_guard_refused", lambda error: type(error) in (tx._NotOwned, tg._TemporalRefused))
    with pytest.raises(AssertionError):
        test_b01_a_refused_continuation_in_the_invoked_certification_is_never_settled(
            env, analytics, alice, spy, settles, dispositions, monkeypatch, "consumed")
    assert settles and the_proof(analytics)["status"] == "indeterminate"
    assert bridge.A2_TECHNICAL_FAILURE in dispositions


def test_b01_the_refusal_is_never_converted_into_an_ownership_loss():
    assert bridge._guard_refused(proofs._RunRefused("x")) and bridge._guard_refused(proofs._UnitRefused("x"))
    assert bridge._guard_refused(tx._NotOwned()) and bridge._guard_refused(tg._TemporalRefused(tg.IMAGE, tg.T1))
    assert not issubclass(proofs._RunRefused, tx._NotOwned) and not issubclass(proofs._UnitRefused, tx._NotOwned)
    # Type exact : ni une sous-classe, ni une erreur ordinaire, ni une erreur métier voisine.
    sub = type("Sub", (proofs._RunRefused,), {})
    for other in (sub("x"), RuntimeError("x"), sa.exc.OperationalError("s", {}, Exception()),
                  proofs.ProofRefused("x", reason=proofs.NOT_AUTHORIZED), proofs.InvalidProductAnalyticsInput("x")):
        assert not bridge._guard_refused(other)


# --------------------------------------------------------------------------
# Audit PR #262 — B02 (R01 / R03 / R05) : faits liés à l'unité A1 possédée
# --------------------------------------------------------------------------

def test_b02_a_plan_prepared_in_one_unit_is_refused_in_another_session_and_after_its_end(env, analytics, alice):
    campaign = wave(analytics)
    before = image(analytics)
    run_, _ = _scripted_run()
    run_._take(proofs._ORIGIN)
    box = {}
    with Trace(analytics) as trace:
        def prepare(db):
            box["db"] = db
            box["plan"] = proofs._prepare_origin(db, run=run_, campaign_id=campaign, environment_key=alice.session_id)
            assert type(box["plan"]) is proofs._Plan
            other = bridge._Attempt()  # autre Session, unité A1 possédée et QUALIFIÉE, même plan
            box["other"] = bridge._transaction(analytics, lambda db2: other.invoke(
                proofs._emit_origin, db2, run=run_, plan=box["plan"], upper_bounds=()), other), other
            raise bridge._Discard("prepared")
        assert bridge._transaction(analytics, prepare)[0] == bridge._DISCARDED
        ended = bridge._Attempt()  # nouvelle unité qualifiée, transaction racine de préparation terminée
        box["ended"] = bridge._transaction(analytics, lambda db: ended.invoke(
            proofs._emit_origin, db, run=run_, plan=box["plan"], upper_bounds=()), ended), ended
        trace.mark("SAME-SESSION")
        with pytest.raises((tx._NotOwned, proofs._UnitRefused)):  # même Session, racine terminée
            proofs._emit_origin(box["db"], run=run_, plan=box["plan"], upper_bounds=())
    for (status, value), attempt in (box["other"], box["ended"]):
        assert (status, value) == (bridge._FAILED, None)
        assert attempt.refused and attempt.disposition == bridge.A2_GUARD_REFUSED
    other_unit, prepared, ended_unit = trace.units()
    assert other_unit == ["ROLLBACK"] and ended_unit == ["ROLLBACK"]  # aucune instruction métier
    assert "K" in prepared and prepared[-1] == "ROLLBACK"
    assert [label for _, label in trace.events][-1] == "SAME-SESSION"  # aucune instruction après la marque
    assert image(analytics) == before


def _plan_in_a_discarded_unit(analytics, alice, campaign, run_):
    box = {}

    def prepare(db):
        box["plan"] = proofs._prepare_origin(db, run=run_, campaign_id=campaign, environment_key=alice.session_id)
        raise bridge._Discard(None)
    bridge._transaction(analytics, prepare)
    return box["plan"]


@pytest.mark.parametrize("subpath", ["prepare", "emit", "register", "certify", "apply_touch", "touch_image"])
def test_b02_a_strengthened_subpath_outside_a_qualified_a1_unit_runs_no_sql(env, analytics, alice, subpath):
    """Session ordinaire avec une VRAIE transaction ouverte (INTRANS) mais
    non ouverte ni qualifiée par A1 ; autres paramètres valides : refus
    avant toute instruction."""
    from sqlalchemy.orm import Session
    campaign = wave(analytics)
    run_, op = _scripted_run()
    origin = proofs.OriginSnapshot(campaign, USER_A, uuid.uuid4(), uuid.uuid4(), datetime.now(timezone.utc), CREATE,
                                   op.operation_id)
    plan = None
    if subpath in ("emit", "apply_touch", "touch_image"):
        run_._take(proofs._ORIGIN)
        plan = _plan_in_a_discarded_unit(analytics, alice, campaign, run_)
    elif subpath == "prepare":
        run_._take(proofs._ORIGIN)
    else:  # état de continuation posé par le test (échafaudage), contrôle d'unité seul en cause
        run_._origin, run_._candidate = origin, uuid.uuid4()
        run_._stage = proofs._REGISTRATION if subpath == "register" else proofs._CERTIFICATION
    plain = Session(bind=analytics, autoflush=False, expire_on_commit=False)
    plain.execute(sa.text("SELECT 1"))
    calls = {
        "prepare": lambda: proofs._prepare_origin(plain, run=run_, campaign_id=campaign,
                                                  environment_key=alice.session_id),
        "emit": lambda: proofs._emit_origin(plain, run=run_, plan=plan, upper_bounds=()),
        "register": lambda: proofs._register_guarded(plain, run=run_),
        "certify": lambda: proofs._certify_guarded(plain, run=run_, proof_id=run_._candidate),
        "apply_touch": lambda: ps._apply_touch(plain, plan.touch, tg.VISIT_ABSENT, datetime.now(timezone.utc)),
        "touch_image": lambda: ps._touch_image(plain, plan.touch, None),
    }
    try:
        with Trace(analytics) as trace:
            with pytest.raises((tx._NotOwned, proofs._UnitRefused)):
                calls[subpath]()
        assert trace.events == []  # aucune instruction, a fortiori aucune mutation
    finally:
        plain.rollback()
        plain.close()
    assert image(analytics) == {"V": [], "I": [], "R": []}


def test_b02_a_publication_from_the_open_emission_unit_is_refused(env, analytics, alice, monkeypatch, dispositions):
    campaign = wave(analytics)
    before = image(analytics)
    real = proofs._emit_origin
    box = {}

    def early(db, **kwargs):
        provisional = real(db, **kwargs)
        try:
            proofs._publish(kwargs["run"], provisional)
        except proofs._RunRefused:
            box["refused"] = True
            raise
        return provisional
    monkeypatch.setattr(proofs, "_emit_origin", early)
    result = run(env, analytics, alice, create_command(), campaign)
    assert box["refused"] and result.proof == A0_LOST and image(analytics) == before
    assert dispositions == [bridge.A2_NOT_REACHED]  # A0 annulée ; aucune phase suivante


# --------------------------------------------------------------------------
# Audit PR #262 — B03 : attente PostgreSQL RÉELLE entre t0 et t1, échéance
# réellement franchie pendant l'écriture, t1 refusé
# --------------------------------------------------------------------------

class ForeignWriter:
    """ÉCRIVAIN DE TEST hors protocole (connexion indépendante, sans verrou
    K) : juste avant la PREMIÈRE instruction analytics qui commence par
    `prefix`, insère dans SA transaction la même ligne sous un autre
    identifiant et la garde ouverte : l'unité mesurée attend RÉELLEMENT
    l'index unique (phénomène PostgreSQL). Un fil libère l'attente
    (ROLLBACK : aucun effet durable de l'écrivain) après avoir constaté
    l'attente puis le franchissement réel de l'échéance."""

    def __init__(self, analytics, holders, prefix, deadline):
        self.analytics, self.holders, self.prefix, self.deadline = analytics, holders, prefix, deadline
        self.fired, self.observed, self.raw, self.releaser = False, {}, None, None

    def _clock(self):
        with self.holders.connect() as conn:
            return conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()

    def _before(self, conn, cursor, statement, parameters, context, executemany):
        if self.fired or not statement.startswith(self.prefix):
            return
        self.fired = True
        assert isinstance(parameters, dict) and "id" in parameters, (statement, type(parameters))
        foreign = dict(parameters, id=str(uuid.uuid4()) if isinstance(parameters["id"], str) else uuid.uuid4())
        self.raw = self.holders.raw_connection()
        cur = self.raw.cursor()
        cur.execute(statement, foreign)
        cur.execute("SELECT clock_timestamp()")
        self.observed["inserted_at"] = cur.fetchone()[0]
        self.releaser = Background(self._release)
        self.releaser.start()

    def _release(self):
        wait_until(lambda: waiting(self.analytics) == 1, timeout=1.5, message="aucune attente réelle")
        self.observed["waiting_at"] = self._clock()
        self.observed["wait"] = rows(self.analytics, "SELECT wait_event_type, wait_event FROM pg_stat_activity "
                                                     "WHERE application_name = :a AND wait_event_type = 'Lock'",
                                     a=PROOF_APP)
        while self._clock() <= self.deadline():
            time.sleep(0.01)
        self.observed["released_at"] = self._clock()
        self.raw.rollback()
        self.raw.close()

    def __enter__(self):
        sa.event.listen(self.analytics, "before_cursor_execute", self._before)
        return self

    def __exit__(self, *exc):
        sa.event.remove(self.analytics, "before_cursor_execute", self._before)
        if self.releaser is not None:
            self.releaser.join(10)


def _recorded_instants(monkeypatch, sink):
    real = proofs._pg_instant

    def recorded(db, point):
        value = real(db, point)
        sink.append((point, value))
        return value
    monkeypatch.setattr(proofs, "_pg_instant", recorded)


def _assert_real_wait_after_t0(writer, t0, t1, deadline):
    observed = writer.observed
    assert writer.fired and not writer.releaser.is_alive()
    assert [row["wait_event"] for row in observed["wait"]] == ["transactionid"]  # attente d'unicité réelle
    assert t0 < deadline  # t0 réel admissible
    assert t0 < observed["inserted_at"] <= observed["waiting_at"]  # l'attente commence APRÈS t0
    assert deadline < observed["released_at"] <= t1  # libérée après le franchissement réel ; t1 refusé


def test_b03_a_real_uniqueness_wait_after_t0_crosses_the_window_end_and_t1_refuses_the_registration(
        env, analytics, alice, holders, spy, settles, monkeypatch, capsys):
    campaign = wave(analytics)
    state, instants = {}, []
    real_publish = proofs._publish

    def publish_then_set_the_deadline(run_, provisional):
        origin = real_publish(run_, provisional)
        # Échéance ORIGINALE posée AVANT l'unité A1 (écrivain de test), inchangée ensuite.
        _expire_window(holders, campaign, delay="600 milliseconds")
        state["deadline"] = participation(analytics, campaign)["window_end_at"]
        state["after_a0"] = image(analytics)
        _recorded_instants(monkeypatch, instants)
        return origin
    monkeypatch.setattr(proofs, "_publish", publish_then_set_the_deadline)
    with ForeignWriter(analytics, holders, "INSERT INTO product_activity_proof_registry",
                       lambda: state["deadline"]) as writer:
        result, units, _ = go(env, analytics, alice, campaign)
    _publish_trace(capsys, "b03-real-wait-a1", units[1:2])
    exact(spy, result)
    assert result.proof == UNKNOWN and settles == [] and registry(analytics) == []
    assert [point for point, _ in instants] == [tg.T0, tg.T1]
    (_, t0), (_, t1) = instants
    _assert_real_wait_after_t0(writer, t0, t1, state["deadline"])
    assert participation(analytics, campaign)["window_end_at"] == state["deadline"]  # échéance inchangée
    assert image(analytics) == state["after_a0"]  # rollback intégral : V / I exactes (xmin), aucune R
    a1 = units[1]
    assert a1[-2:] == ["clock", "ROLLBACK"] and a1.index("clock") < a1.index("INSERT R")


def test_b03_a_real_partial_unique_wait_after_t0_crosses_the_window_end_and_t1_refuses_the_emission(
        env, analytics, alice, holders, monkeypatch, capsys):
    campaign = wave(analytics)
    before = image(analytics)
    state, instants = {}, []

    def set_the_deadline():
        # Échéance ORIGINALE posée après F2 et AVANT l'unité A0 (écrivain de test), inchangée ensuite.
        _expire_window(holders, campaign, delay="600 milliseconds")
        state["deadline"] = participation(analytics, campaign)["window_end_at"]
    spy = F2Spy(monkeypatch, after=set_the_deadline)
    _recorded_instants(monkeypatch, instants)
    with ForeignWriter(analytics, holders, "INSERT INTO product_activity_sessions",
                       lambda: state["deadline"]) as writer:
        result, units, _ = go(env, analytics, alice, campaign)
    _publish_trace(capsys, "b03-real-wait-a0", units[:1])
    exact(spy, result)
    assert result.proof == A0_LOST
    assert [point for point, _ in instants] == [tg.T0, tg.T1]
    (_, t0), (_, t1) = instants
    _assert_real_wait_after_t0(writer, t0, t1, state["deadline"])
    assert participation(analytics, campaign)["window_end_at"] == state["deadline"]
    assert image(analytics) == before  # aucune visite, aucune interaction, aucune preuve
    a0 = units[0]
    assert a0[-2:] == ["clock", "ROLLBACK"] and a0.index("clock") < a0.index("INSERT V")


# --------------------------------------------------------------------------
# Audit PR #262 — B03 : rejeu après purge EFFECTIVE (mécanisme historique)
# --------------------------------------------------------------------------

def test_b03_a_retained_origin_or_continuation_after_an_effective_purge_produces_nothing(
        env, analytics, alice, monkeypatch, pg_url):  # noqa: F811
    from core import _activity_proof_lifecycle as lifecycle
    campaign, end = _wave_end(analytics)
    spy = F2Spy(monkeypatch)
    kept = {}
    real_begin, real_publish = proofs._begin, proofs._publish

    def begin(attested, operation, *, owned):
        kept["attested"], kept["operation"] = attested, operation
        kept["run"] = real_begin(attested, operation, owned=owned)
        return kept["run"]

    def publish(run_, provisional):
        kept["origin"] = real_publish(run_, provisional)
        return kept["origin"]
    monkeypatch.setattr(proofs, "_begin", begin)
    monkeypatch.setattr(proofs, "_publish", publish)
    command = create_command()
    # 1. Exécution et preuve : rejet terminal établi à t0 (INJECTION d'horloge du seul moteur analytics).
    result, _, _ = go(env, analytics, alice, campaign, script=[end - US] * 4 + [end, end + US], command=command)
    assert result.proof == report(proofs.REJECTED, proofs.WINDOW_EXPIRED)
    proof = the_proof(analytics)
    assert proof["purge_after_at"] == end + timedelta(hours=168)
    # 2. Disparition EFFECTIVE par le mécanisme historique (purge 2C, code inchangé), horloge de purge
    #    INJECTÉE à l'échéance de conservation (égalité admise par la règle historique) sur un moteur dédié.
    purger = analytics_engine(pg_url)
    try:
        with ScriptedClock(purger, [end + timedelta(hours=168)] * 4):
            outcome = lifecycle.purge_proof(purger, proof_id=proof["id"])
    finally:
        purger.dispose()
    assert outcome.outcome == lifecycle.PURGED, outcome
    assert registry(analytics) == []
    after_purge = image(analytics)
    old_run, origin, operation, attested = kept["run"], kept["origin"], kept["operation"], kept["attested"]
    assert old_run._stage == proofs._CLOSED  # continuation fermée en fin d'exécution, conservée par le test
    # 3. Réutilisation par la frontière renforcée : aucune instruction, aucune écriture.
    with Trace(analytics) as trace:
        with pytest.raises(proofs._RunRefused):
            bridge._certify(analytics, old_run, origin, operation)
        with pytest.raises(proofs._RunRefused):
            bridge._open_origin(analytics, old_run, campaign, attested.outcome.principal)
        fresh = real_begin(attested, operation, owned=tx._seal)  # nouvelle continuation, même sortie attestée
        with pytest.raises(proofs._RunRefused):
            bridge._certify(analytics, fresh, origin, operation)  # aucune origine publiée par CETTE continuation
        attempt = bridge._Attempt()
        status, _ = bridge._transaction(analytics, lambda db: attempt.invoke(proofs._register_guarded, db,
                                                                             run=old_run), attempt)
        assert status == bridge._FAILED and attempt.disposition == bridge.A2_GUARD_REFUSED
    assert trace.units() == [["ROLLBACK"]]  # unité qualifiée refusée avant toute instruction métier
    # Voie historique : l'origine publiée n'a jamais été émise par open_origin (_ISSUED) : refusée.
    historical = committed(analytics, lambda db: proofs.register_pending(db, origin=origin, operation=operation))
    assert (historical.state, historical.reason, historical.written) == (proofs.ABSENT, proofs.ORIGIN_UNVERIFIED,
                                                                         False)
    # 4. Rejeu de la même commande : F2 appelé UNE fois pour cet appel (rejeu reconnu), rien d'écrit.
    again = run(env, analytics, alice, command, campaign)
    assert again.proof == report(proofs.ABSENT, proofs.NO_NEW_EFFECT)
    assert spy.calls == 2  # exécution initiale + rejeu explicite : aucune nouvelle tentative F2
    assert registry(analytics) == []  # ni réinscription, ni certification
    assert image(analytics) == after_purge  # ni nouvelle origine, ni prolongation (V / I exactes, xmin)
