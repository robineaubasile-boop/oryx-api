"""V0-T08/A1 — sécurisation transactionnelle du pont B dormant
(core/_activity_proof_bridge.py), contre un VRAI PostgreSQL (16 et 18) et le
VRAI runner F2. Oracles locaux de la spécification A1 V1.1 couverts ici :
A1-L01, L02, L03, L05 (pont), L06, L07, L08, L09, L10, L11, L12, L13, L18.
Les frontières 2C / C, R04 et L14 à L17 : tests/test_activity_a1_transactions.py.

Méthode (spécification § 5) : chaque transaction analytics du pont ouvre sa
propre connexion physique (moteur NullPool des tests) ; les connexions
ouvertes PENDANT l'appel sont numérotées (phase 1 = A0 origine, 2 = A1
inscription, 3 = A2 certification, 4 = A3 règlement). Les anomalies sont
soit RÉELLES (autocommit DBAPI, transaction étrangère ouverte par le pilote,
mode lecture seule du serveur, isolation réellement installée, délai de
verrou, terminaison réelle du backend), soit INJECTÉES et signalées comme
telles (réplique PostgreSQL : aucune vraie réplique disponible ici, Q3).
Pour chaque refus : images de toutes les lignes pertinentes (avec xmin),
trace SQL par phase, nombre d'appels F2 et des services, jamais une
inférence de non-COMMIT depuis une exception client.
"""
import logging
import re
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core import _activity_proof_bridge as bridge
from core import _activity_transactions as tx
from core.authz_f2.runner import AUTHORIZED, UNAVAILABLE, AuthorizationOutcome, AuthorizedTransactionRunner
from core.models import User
from core.product_analytics import proofs
from tests.activity_proof_support import Holder, registry, rows
from tests.authz_f2_support import create_command, replace_command
from tests.test_activity_proof_bridge import (  # noqa: F401 — fixtures
    F2Spy,
    _uncertain_commit,
    alice,
    analytics,
    env,
    exact,
    interactions,
    no_identifier_logged,
    run,
    schema,
    spy,
    visits,
    wave,
)
from tests.test_activity_a1_transactions import NEVER, Unclosable, _releases, unclosable_engine
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

QUALIFICATION = tx._QUALIFICATION
GUARDS = list(bridge.ANALYTICS_GUARDS)
PHASES = {1: "A0", 2: "A1", 3: "A2", 4: "A3"}
TABLES = ("product_activity_proof_registry", "product_activity_session_interactions", "product_activity_sessions",
          "product_campaign_participants", "product_campaigns", "oryx_sessions")


# --------------------------------------------------------------------------
# Instruments
# --------------------------------------------------------------------------

class Phases:
    """Numérote les connexions physiques analytics ouvertes pendant l'appel
    (NullPool : une connexion par transaction du pont) ; trace par phase ;
    actions RÉELLES sur la connexion du pilote à la connexion / au checkout ;
    réécritures INJECTÉES (signalées) d'instructions d'une phase."""

    def __init__(self, engine):
        self.engine, self.armed, self.count = engine, False, 0
        self.on_connect, self.on_checkout, self.rewrite = {}, {}, {}
        self.trace, self.status, self.by_dbapi = {}, {}, {}
        self.alive = []  # références fortes : aucun id() réattribué pendant le test
        sa.event.listen(engine, "connect", self._connect)
        sa.event.listen(engine, "checkout", self._checkout)
        sa.event.listen(engine, "before_cursor_execute", self._before, retval=True)

    def remove(self):
        sa.event.remove(self.engine, "before_cursor_execute", self._before)
        sa.event.remove(self.engine, "checkout", self._checkout)
        sa.event.remove(self.engine, "connect", self._connect)

    def _connect(self, dbapi_connection, record):
        if self.armed:
            self.count += 1
            record.info["a1_phase"] = self.count
            self.by_dbapi[id(dbapi_connection)] = self.count
            self.alive.append(dbapi_connection)
            action = self.on_connect.get(self.count)
            if action:
                action(dbapi_connection)

    def _checkout(self, dbapi_connection, record, proxy):
        phase = record.info.get("a1_phase")
        action = self.on_checkout.get(phase)
        if action:
            action(dbapi_connection)
        if phase is not None:
            self.status[phase] = dbapi_connection.info.transaction_status

    def _before(self, conn, cursor, statement, parameters, context, executemany):
        phase = conn.info.get("a1_phase")
        if phase is None:
            return statement, parameters
        change = self.rewrite.get(phase)
        if change:
            statement = change(statement)
        self.trace.setdefault(phase, []).append(" ".join(statement.split()))
        return statement, parameters

    def of(self, session):
        """Phase d'une Session de frontière, sans accesseur qui reconnecte."""
        opening = tx._opening_of(session)
        return None if opening is None else self.by_dbapi.get(id(opening.dbapi))

    def business(self, phase):
        """Instructions d'une phase autres que les SET historiques et la qualification."""
        return [s for s in self.trace.get(phase, []) if not s.startswith(("SET TRANSACTION ", "SET LOCAL "))
                and not s.startswith(QUALIFICATION.split(",")[0])]


@pytest.fixture
def phases(analytics):
    instrument = Phases(analytics)
    yield instrument
    instrument.remove()


# V0-T08/A2 (nominatif) : le pont compose désormais les sous-chemins PRIVÉS
# renforcés du registre ; chaque phase reste comptée sous son libellé
# historique (A0 = open_origin, A1 = register_pending, A2 = certify_pending,
# A3 = settle, inchangé), assertions A1 inchangées.
PHASE_SERVICES = {"open_origin": "_prepare_origin", "register_pending": "_register_guarded",
                  "certify_pending": "_certify_guarded", "settle": "settle"}


class Calls:
    """Compte les appels des services du registre (délégation au vrai service)."""

    def __init__(self, monkeypatch):
        self.counts = {}
        for name, service in PHASE_SERVICES.items():
            real = getattr(proofs, service)

            def counted(*args, _real=real, _name=name, **kwargs):
                self.counts[_name] = self.counts.get(_name, 0) + 1
                return _real(*args, **kwargs)
            monkeypatch.setattr(proofs, service, counted)

    def __getitem__(self, name):
        return self.counts.get(name, 0)


@pytest.fixture
def calls(monkeypatch):
    return Calls(monkeypatch)


def images(analytics) -> dict:
    """Images de TOUTES les lignes pertinentes (xmin compris : aucune
    réécriture invisible)."""
    return {table: rows(analytics, f"SELECT t.*, t.xmin::text AS xmin FROM {table} t ORDER BY t::text")
            for table in TABLES}


def measured(env, analytics, alice, phases, command=None, campaign=None, **kwargs):
    campaign = campaign or wave(analytics)
    phases.armed = True
    try:
        return run(env, analytics, alice, command or create_command(), campaign, **kwargs)
    finally:
        phases.armed = False


def hidden_autocommit(dbapi_connection):
    dbapi_connection.autocommit = True  # invisible à l'examen statique


def foreign_transaction(dbapi_connection):
    cursor = dbapi_connection.cursor()  # le pilote ouvre un bloc : PQTRANS_INTRANS avant toute unité
    cursor.execute("SELECT 1")
    cursor.close()


def foreign_error(dbapi_connection):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SELECT 1 / 0")  # bloc en échec : PQTRANS_INERROR
    except Exception:  # noqa: BLE001
        pass
    cursor.close()


def read_only_server(dbapi_connection):
    cursor = dbapi_connection.cursor()  # mode serveur RÉEL de la session : lecture seule
    cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    cursor.close()
    dbapi_connection.commit()


def serializable_guard(statement):
    # Garde d'isolation rendue inefficace : PostgreSQL installe RÉELLEMENT SERIALIZABLE.
    return statement.replace("ISOLATION LEVEL READ COMMITTED", "ISOLATION LEVEL SERIALIZABLE")


def replica_injected(statement):
    # INJECTION signalée : aucune vraie réplique ici (vrai standby : Q3).
    return statement.replace("pg_is_in_recovery()", "true") if statement == QUALIFICATION else statement


def pending_rows(analytics):
    return [(r["status"], r["certified_at"], r["resolved_at"], r["resolution_reason"], r["xmin"])
            for r in rows(analytics, "SELECT p.*, p.xmin::text AS xmin FROM product_activity_proof_registry p")]


# --------------------------------------------------------------------------
# A1-L01 / L02 — refus statique après F2, aucune connexion analytics
# --------------------------------------------------------------------------

class _FakeEngine:
    """Objet imitant un Engine (__class__ falsifié)."""
    __class__ = sa.Engine
    url = None


def _async_engine(url):
    """Moteur dont le dialecte se déclare asynchrone (un VRAI AsyncEngine
    n'est pas constructible ici : ni greenlet ni pilote asynchrone installés,
    aucune dépendance ajoutée ; il ne serait de toute façon pas un Engine)."""
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    engine.dialect.is_async = True
    return engine


@pytest.mark.parametrize("case", ["none", "url", "text", "sqlite", "async_engine", "connection", "session",
                                  "imitation", "autocommit", "autocommit_option", "read_only"])
def test_l01_l02_an_inadmissible_analytics_engine_is_refused_after_f2_without_any_connection(
        env, analytics, alice, spy, phases, calls, case):
    campaign = wave(analytics)
    url = analytics.url
    autocommit = sa.create_engine(url, poolclass=sa.pool.NullPool, isolation_level="AUTOCOMMIT")
    candidates = {
        "none": None, "url": url, "text": url.render_as_string(hide_password=False),
        "sqlite": sa.create_engine("sqlite://"), "async_engine": _async_engine(url), "imitation": _FakeEngine(), "autocommit": autocommit,
        "autocommit_option": analytics.execution_options(isolation_level="AUTOCOMMIT"),
        "read_only": analytics.execution_options(postgresql_readonly=True),
    }
    before = images(analytics)
    with analytics.connect() as caller:
        xid = caller.execute(sa.text("SELECT txid_current()")).scalar_one()
        target = {"connection": caller, "session": Session(bind=caller)}.get(case, candidates.get(case))
        phases.armed = True
        try:
            result = bridge.run_with_proof_certification(env.runner(), alice.credential(), create_command(),
                                                         analytics_engine=target, campaign_id=campaign)
        finally:
            phases.armed = False
        assert caller.in_transaction() and caller.execute(sa.text("SELECT txid_current()")).scalar_one() == xid
        caller.rollback()
    exact(spy, result)  # F2 unique, outcome exact
    assert result.proof == bridge.ProofReport(proofs.ABSENT, proofs.SOURCE_UNVERIFIED)
    assert phases.count == 0 and phases.trace == {}  # aucune connexion analytics, aucun SQL
    assert calls.counts == {} and images(analytics) == before
    autocommit.dispose()


def test_l01_the_static_filter_comes_after_f2_and_never_before(env, analytics, alice, monkeypatch):
    order = []
    real_run, real_require = AuthorizedTransactionRunner._run_attested, bridge._require_engine
    monkeypatch.setattr(AuthorizedTransactionRunner, "_run_attested",
                        lambda *a: (order.append("f2"), real_run(*a))[1])
    monkeypatch.setattr(bridge, "_require_engine", lambda e: (order.append("static"), real_require(e))[1])
    result = run(env, analytics, alice, create_command(), wave(analytics))
    assert result.proof.state == proofs.CERTIFIED
    assert order[0] == "f2" and order.count("f2") == 1 and "static" in order


# --------------------------------------------------------------------------
# A1-L05 (pont) — chemin nominal : chaque transaction qualifiée séparément
# --------------------------------------------------------------------------

def test_l05_the_nominal_path_qualifies_each_of_its_transactions_and_keeps_the_f2_result(
        env, analytics, alice, spy, phases, calls, caplog):
    result = measured(env, analytics, alice, phases)
    exact(spy, result)
    assert result.proof == bridge.ProofReport(proofs.CERTIFIED, None)
    assert phases.count == 3  # A0, A1, A2 ; aucun A3
    for phase in (1, 2, 3):
        trace = phases.trace[phase]
        assert phases.status[phase] == tx._IDLE  # statut libpq initial de l'unité
        assert trace[:4] == GUARDS + [QUALIFICATION], PHASES[phase]  # SET historiques, PUIS qualification
        assert trace.count(QUALIFICATION) == 1 and phases.business(phase)  # puis seulement le travail
    assert calls.counts == {"open_origin": 1, "register_pending": 1, "certify_pending": 1}
    [row] = registry(analytics)
    assert row["status"] == "certified" and row["certified_at"] is not None
    no_identifier_logged(caplog)


# --------------------------------------------------------------------------
# A1-L03 / L04 / L06 / L07 / L08 — refus de qualification par phase
# --------------------------------------------------------------------------

ANOMALIES = {
    "hidden_autocommit": ("connect", hidden_autocommit, None),
    "foreign_transaction": ("checkout", foreign_transaction, None),
    "foreign_error": ("checkout", foreign_error, None),
    "read_only_server": ("connect", read_only_server, None),
    "isolation_guard_ineffective": (None, None, serializable_guard),
    "replica_injected": (None, None, replica_injected),
}


def _arm(phases, phase, anomaly):
    hook, action, rewrite = ANOMALIES[anomaly]
    if hook == "connect":
        phases.on_connect[phase] = action
    elif hook == "checkout":
        phases.on_checkout[phase] = action
    if rewrite:
        phases.rewrite[phase] = rewrite


def _refused_before_work(phases, phase, anomaly):
    trace = phases.trace.get(phase, [])
    assert phases.business(phase) == [], (anomaly, trace)  # ni lecture, ni verrou, ni écriture métier
    if anomaly in ("foreign_transaction", "foreign_error"):
        assert trace == []  # refus AVANT le premier SET : aucune instruction de l'unité
    elif anomaly == "hidden_autocommit":
        assert trace == GUARDS  # seules les gardes historiques, jamais la qualification (A1-L03)
    else:  # gardes installées, qualification exécutée puis refus : rien d'autre
        assert len(trace) == 4 and all(s.startswith("SET ") for s in trace[:3]), trace
        assert trace[3].startswith("SELECT current_setting('transaction_isolation')"), trace


@pytest.mark.parametrize("anomaly", list(ANOMALIES))
def test_l03_l04_l06_an_unqualified_origin_transaction_changes_nothing(env, analytics, alice, spy, phases, calls,
                                                                       anomaly):
    campaign = wave(analytics)
    before = images(analytics)
    _arm(phases, 1, anomaly)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert result.proof == bridge.ProofReport(proofs.ABSENT, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.count == 1  # aucune transaction A1, aucune reprise sur une autre connexion
    _refused_before_work(phases, 1, anomaly)
    assert calls.counts == {} and images(analytics) == before  # V / I / R identiques (xmin compris)


@pytest.mark.parametrize("anomaly", list(ANOMALIES))
def test_l07_an_unqualified_registration_after_a_confirmed_origin_adds_no_proof(env, analytics, alice, spy, phases,
                                                                                calls, anomaly):
    campaign = wave(analytics)
    _arm(phases, 2, anomaly)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.count == 2 and calls.counts == {"open_origin": 1}  # ni A2 ni A3
    _refused_before_work(phases, 2, anomaly)
    assert registry(analytics) == [] and len(interactions(analytics)) == 1  # V / I durables d'A0 préservées


@pytest.mark.parametrize("anomaly", list(ANOMALIES))
def test_l08_an_unqualified_certification_never_settles_the_durable_pending_proof(env, analytics, alice, spy, phases,
                                                                                  calls, anomaly):
    campaign = wave(analytics)
    _arm(phases, 3, anomaly)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.count == 3  # la connexion suivante serait valide : aucune A3 n'est tentée
    _refused_before_work(phases, 3, anomaly)
    assert calls["certify_pending"] == 0 and calls["settle"] == 0  # A2 jamais atteinte, aucun règlement
    [row] = registry(analytics)
    assert (row["status"], row["certified_at"], row["resolved_at"]) == ("pending", None, None)  # pending intacte


# --------------------------------------------------------------------------
# A1-L08 / L09 — disposition A2 (R03) après invocation effective du service
# --------------------------------------------------------------------------

def _certify_with(monkeypatch, after):
    """Remplace la certification composée par le pont (A2 : proofs._certify_guarded)
    par le VRAI service suivi de `after` (dans la même transaction, sur la même Session)."""
    real = proofs._certify_guarded
    seen = []

    def certify(db, **kwargs):
        decision = real(db, **kwargs)
        seen.append(decision)
        after(db)
        return decision
    monkeypatch.setattr(proofs, "_certify_guarded", certify)
    return seen


def _orm_residual(db):
    db.add(User(id=uuid.uuid4(), level="debutant"))  # INSERT ORM jamais flushé


def _open_savepoint(db):
    db.begin_nested()  # SAVEPOINT jamais fermé


def _dirty(db):
    user = db.get(User, db.execute(sa.text("SELECT user_id FROM product_activity_proof_registry")).scalar_one())
    user.level = "expert"  # UPDATE ORM en attente


def _sql_error(db):
    db.execute(sa.text("SELECT 1 / 0"))  # erreur SQL ordinaire : INERROR, aucune substitution


def _ownership_lost(db):
    pid = db.execute(sa.text("SELECT pg_backend_pid()")).scalar_one()
    with sa.create_engine(db.get_bind().url, poolclass=sa.pool.NullPool).connect() as admin:
        admin.execute(sa.text("SELECT pg_terminate_backend(:p)"), {"p": pid})  # perte RÉELLE du backend
    db.execute(sa.text("SELECT 1"))


@pytest.mark.parametrize("after, disposition", [
    (_orm_residual, bridge.A2_GUARD_REFUSED), (_open_savepoint, bridge.A2_GUARD_REFUSED),
    (_dirty, bridge.A2_GUARD_REFUSED), (_ownership_lost, bridge.A2_GUARD_REFUSED)],
    ids=["orm_residual", "open_savepoint", "dirty", "ownership_lost"])
def test_l08_l09_a_final_guard_refusal_after_the_flushed_certification_is_never_settled(
        env, analytics, alice, spy, phases, calls, monkeypatch, after, disposition):
    campaign = wave(analytics)
    dispositions = []
    real_disposition = bridge._disposition
    monkeypatch.setattr(bridge, "_disposition", lambda a, s: dispositions.append(real_disposition(a, s)) or
                        dispositions[-1])
    seen = _certify_with(monkeypatch, after)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert len(seen) == 1 and seen[0].written  # la certification a RÉELLEMENT été flushée...
    assert any(s.startswith("UPDATE product_activity_proof_registry") for s in phases.trace[3])
    assert dispositions[2] == disposition  # ...puis refusée par la garde finale ou la propriété perdue
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.count == 3 and calls["settle"] == 0  # zéro règlement, aucune A3
    [row] = registry(analytics)
    assert (row["status"], row["certified_at"]) == ("pending", None)  # rollback total de la mutation flushée
    assert rows(analytics, "SELECT count(*) AS n FROM users WHERE level = 'expert'")[0]["n"] == 0


def test_l09_an_ordinary_sql_error_is_an_admissible_attempt_settled_in_a_new_qualified_transaction(
        env, analytics, alice, spy, phases, calls, monkeypatch):
    campaign = wave(analytics)
    dispositions = []
    real_disposition = bridge._disposition
    monkeypatch.setattr(bridge, "_disposition", lambda a, s: dispositions.append(real_disposition(a, s)) or
                        dispositions[-1])
    _certify_with(monkeypatch, _sql_error)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert dispositions[2] == bridge.A2_TECHNICAL_FAILURE
    assert result.proof == bridge.ProofReport(proofs.INDETERMINATE, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.count == 4 and calls["settle"] == 1
    assert phases.trace[4][:4] == GUARDS + [QUALIFICATION]  # A3 : nouvelle transaction, qualifiée
    [row] = registry(analytics)
    assert (row["status"], row["certified_at"], row["resolution_reason"]) == ("indeterminate", None,
                                                                              "technical_uncertainty")


def test_l12_a_real_lock_timeout_in_the_certification_is_admissible_and_settles_the_same_proof(
        env, analytics, alice, spy, phases, calls, monkeypatch):
    campaign = wave(analytics)
    holders = []
    real_certify = proofs._certify_guarded
    third = sa.create_engine(analytics.url, poolclass=sa.pool.NullPool)  # hors des phases numérotées

    def certify(db, **kwargs):  # verrou RÉEL tenu par une autre transaction sur la ligne de la preuve
        holders.append(Holder(third, sql="SELECT 1 FROM product_activity_proof_registry WHERE id = :i FOR UPDATE",
                              i=kwargs["proof_id"]))
        try:
            return real_certify(db, **kwargs)
        finally:
            holders[-1].rollback()  # libérée avant A3
    monkeypatch.setattr(proofs, "_certify_guarded", certify)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    third.dispose()
    exact(spy, result)
    assert len(holders) == 1 and any(s.startswith("SELECT pg_advisory_xact_lock") for s in phases.trace[3])
    assert result.proof == bridge.ProofReport(proofs.INDETERMINATE, proofs.TECHNICAL_UNCERTAINTY)
    assert calls["settle"] == 1 and phases.count == 4
    [row] = registry(analytics)
    assert row["status"] == "indeterminate" and row["certified_at"] is None


def test_l09_an_admissible_attempt_with_an_unqualified_settlement_transaction_reads_nothing(
        env, analytics, alice, spy, phases, calls, monkeypatch):
    campaign = wave(analytics)
    _certify_with(monkeypatch, _sql_error)
    phases.on_connect[4] = hidden_autocommit  # la relecture / le règlement A3 n'est pas qualifiable
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.trace[4] == GUARDS and phases.business(4) == []  # aucun accès au registre
    assert calls["settle"] == 0
    [row] = registry(analytics)
    assert (row["status"], row["certified_at"]) == ("pending", None)  # aucun succès inventé


@pytest.mark.parametrize("really_commit, state, status", [(True, proofs.CERTIFIED, "certified"),
                                                          (False, proofs.INDETERMINATE, "indeterminate")])
def test_l09_l11_an_uncertain_certification_commit_after_valid_final_guards_is_settled_on_the_same_proof(
        env, analytics, alice, spy, phases, calls, monkeypatch, really_commit, state, status):
    campaign = wave(analytics)
    dispositions = []
    real_disposition = bridge._disposition
    monkeypatch.setattr(bridge, "_disposition", lambda a, s: dispositions.append(real_disposition(a, s)) or
                        dispositions[-1])
    seen, remove = _uncertain_commit(analytics, "UPDATE product_activity_proof_registry", really_commit=really_commit)
    try:
        result = measured(env, analytics, alice, phases, campaign=campaign)
    finally:
        remove()
    exact(spy, result)
    assert seen == ["lost"] and dispositions[2] == bridge.A2_COMMIT_UNCERTAIN
    assert result.proof.state == state and calls["certify_pending"] == 1 and calls["settle"] == 1
    assert phases.trace[4][:4] == GUARDS + [QUALIFICATION]
    [row] = registry(analytics)  # une seule identité, aucun retry de certification
    assert row["status"] == status and (row["certified_at"] is not None) is really_commit


def test_l08_a_certification_never_reached_because_its_opening_failed_is_never_settled(
        env, analytics, alice, spy, phases, calls, monkeypatch):
    """Échec AVANT le service A2 (garde pré-SET) : jamais de règlement, même
    si la connexion suivante est saine (historique : règlement après tout
    _FAILED ; R03 : interdit)."""
    campaign = wave(analytics)
    phases.on_checkout[3] = foreign_transaction
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.trace.get(3, []) == [] and calls["certify_pending"] == 0 and calls["settle"] == 0
    [row] = registry(analytics)
    assert row["status"] == "pending"


def test_l09_an_unclassifiable_attempt_whose_cleanup_cannot_be_established_is_never_settled(
        env, analytics, alice, spy, phases, calls, monkeypatch):
    campaign = wave(analytics)
    _certify_with(monkeypatch, _sql_error)
    real_discard = bridge._discard_unit
    monkeypatch.setattr(bridge, "_discard_unit", lambda session, refused: (real_discard(session, refused=refused)[0],
                                                                           tx._UNESTABLISHED))
    dispositions = []
    real_disposition = bridge._disposition
    monkeypatch.setattr(bridge, "_disposition", lambda a, s: dispositions.append(real_disposition(a, s)) or
                        dispositions[-1])
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert dispositions[2] == bridge.A2_UNCLASSIFIABLE  # nettoyage non établi (INJECTION signalée)
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert calls["settle"] == 0 and [r["status"] for r in registry(analytics)] == ["pending"]


def test_r03_the_disposition_is_recorded_at_the_service_call_point_not_at_the_callback_creation():
    attempt = bridge._Attempt()
    work = lambda db: attempt.invoke(lambda db_: "fait", db)  # noqa: E731 — construction du callback
    assert attempt.reached is False and bridge._disposition(attempt, bridge._FAILED) == bridge.A2_NOT_REACHED
    assert work(None) == "fait" and attempt.reached is True
    attempt.intact, attempt.cleanup, attempt.released = True, tx._ROLLED_BACK, tx._RELEASED
    assert bridge._disposition(attempt, bridge._FAILED) == bridge.A2_TECHNICAL_FAILURE
    attempt.released = tx._UNESTABLISHED  # R05 : libération non constatée après un rollback
    assert bridge._disposition(attempt, bridge._FAILED) == bridge.A2_UNCLASSIFIABLE
    attempt.released = tx._RELEASED
    attempt.refused = True
    assert bridge._disposition(attempt, bridge._FAILED) == bridge.A2_GUARD_REFUSED
    attempt.refused, attempt.intact = False, False
    assert bridge._disposition(attempt, bridge._FAILED) == bridge.A2_GUARD_REFUSED  # propriété perdue
    attempt.intact, attempt.cleanup = True, tx._UNESTABLISHED
    assert bridge._disposition(attempt, bridge._FAILED) == bridge.A2_UNCLASSIFIABLE
    attempt.sealed = True
    # R05 : COMMIT incertain ; suite mutante admissible SEULEMENT si la connexion est constatée écartée.
    for cleanup in (tx._NEUTRALIZED, tx._UNESTABLISHED):
        attempt.cleanup = cleanup
        for released, disposition in ((tx._NEUTRALIZED, bridge.A2_COMMIT_UNCERTAIN),
                                       (tx._UNESTABLISHED, bridge.A2_UNCLASSIFIABLE),
                                       (tx._RELEASED, bridge.A2_UNCLASSIFIABLE), (None, bridge.A2_UNCLASSIFIABLE)):
            attempt.released = released
            assert bridge._disposition(attempt, bridge._UNCERTAIN) == disposition
    attempt.cleanup, attempt.released = tx._NEUTRALIZED, tx._NEUTRALIZED
    assert bridge._disposition(attempt, bridge._UNCERTAIN) == bridge.A2_COMMIT_UNCERTAIN
    attempt.released = tx._UNESTABLISHED  # un COMMIT confirmé le reste, quelle que soit la libération
    assert bridge._disposition(attempt, bridge._COMMITTED) == bridge.A2_COMMITTED
    assert bridge._SETTLEABLE == (bridge.A2_TECHNICAL_FAILURE, bridge.A2_COMMIT_UNCERTAIN)
    assert len(set(bridge.A2_DISPOSITIONS)) == 6
    assert not set(bridge.A2_DISPOSITIONS) & set(bridge.REPORT_STATES)  # jamais un état public


# --------------------------------------------------------------------------
# A1-L10 / L11 — COMMIT incertains A0 et A3, nettoyage (R05)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("really_commit", [True, False])
def test_l10_an_uncertain_origin_commit_never_leads_to_a_registration(env, analytics, alice, spy, phases, calls,
                                                                       really_commit):
    campaign = wave(analytics)
    seen, remove = _uncertain_commit(analytics, "INSERT INTO product_activity_session_interactions",
                                     really_commit=really_commit)
    try:
        result = measured(env, analytics, alice, phases, campaign=campaign)
    finally:
        remove()
    exact(spy, result)
    assert seen == ["lost"] and result.proof == bridge.ProofReport(proofs.ABSENT, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.count == 1 and calls.counts == {"open_origin": 1}  # aucune A1, aucune seconde origine
    assert registry(analytics) == [] and len(interactions(analytics)) == (1 if really_commit else 0)


def test_l10_a_confirmed_origin_commit_is_transmitted_once(env, analytics, alice, spy, phases, calls):
    result = measured(env, analytics, alice, phases)
    exact(spy, result)
    assert calls["open_origin"] == 1 and len(interactions(analytics)) == 1
    [row] = registry(analytics)
    assert row["interaction_key"] == interactions(analytics)[0]["interaction_key"]


@pytest.mark.parametrize("really_commit", [True, False])
def test_l11_an_uncertain_settlement_commit_claims_nothing(env, analytics, alice, spy, phases, calls, monkeypatch,
                                                           really_commit):
    campaign = wave(analytics)
    _certify_with(monkeypatch, _sql_error)
    seen = []

    def lose(conn):
        if conn.info.get("a1_phase") == 4 and not seen:
            seen.append("lost")
            if really_commit:
                conn.connection.dbapi_connection.commit()
            raise OSError("confirmation du COMMIT de règlement perdue")
    sa.event.listen(analytics, "commit", lose)
    try:
        result = measured(env, analytics, alice, phases, campaign=campaign)
    finally:
        sa.event.remove(analytics, "commit", lose)
    exact(spy, result)
    assert seen == ["lost"] and result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert calls["settle"] == 1 and phases.count == 4  # aucune relance automatique
    [row] = registry(analytics)
    assert row["status"] == ("indeterminate" if really_commit else "pending")  # observation indépendante


@pytest.mark.parametrize("really_commit", [True, False])
def test_l11_an_uncertain_commit_followed_by_a_failed_close_stays_uncertain(env, analytics, alice, spy, phases,
                                                                            calls, monkeypatch, really_commit):
    campaign = wave(analytics)
    closes = []
    real_close = Session.close

    def failing_close(session):
        opening = tx._opening_of(session)
        if phases.of(session) == 3:
            closes.append("failed")
            real_close(session)
            raise OSError("fermeture impossible")
        return real_close(session)
    monkeypatch.setattr(Session, "close", failing_close)
    seen, remove = _uncertain_commit(analytics, "UPDATE product_activity_proof_registry", really_commit=really_commit)
    try:
        result = measured(env, analytics, alice, phases, campaign=campaign)
    finally:
        remove()
    exact(spy, result)
    assert seen == ["lost"] and closes == ["failed"]
    assert result.proof.state == (proofs.CERTIFIED if really_commit else proofs.INDETERMINATE)  # jamais un échec certain
    [row] = registry(analytics)
    assert row["status"] == ("certified" if really_commit else "indeterminate")


def test_l11_a_confirmed_commit_stays_confirmed_despite_a_failed_close(env, analytics, alice, spy, phases, calls,
                                                                       monkeypatch):
    campaign = wave(analytics)
    closes = []
    real_close = Session.close

    def failing_close(session):
        if phases.of(session) == 3:
            closes.append("failed")
            real_close(session)
            raise OSError("fermeture impossible")
        return real_close(session)
    monkeypatch.setattr(Session, "close", failing_close)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    assert closes == ["failed"]
    exact(spy, result)
    assert result.proof == bridge.ProofReport(proofs.CERTIFIED, None)  # COMMIT confirmé : jamais un rollback supposé
    assert calls["settle"] == 0 and [r["status"] for r in registry(analytics)] == ["certified"]


# --------------------------------------------------------------------------
# Audit PR #261, B01 (R03 / R05) : neutralisation CONSTATÉE avant toute suite mutante
# --------------------------------------------------------------------------

@pytest.fixture
def unclosable(env, analytics):
    """Moteur analytics (NullPool, connexions psycopg2 RÉELLES) dont la
    fermeture physique peut être refusée par phase : INJECTION signalée
    (aucun pilote ne reproduit de façon déterministe une fermeture
    impossible). Le backend PostgreSQL reste alors RÉELLEMENT vivant, avec sa
    transaction et ses verrous. Libéré AVANT le nettoyage de l'environnement."""
    engine = unclosable_engine(analytics.url)
    instrument = Phases(engine)
    try:
        yield engine, instrument
    finally:
        instrument.remove()
        engine.dispose()
        Unclosable.release_all()


def _refuse_close(times):
    return lambda dbapi_connection: setattr(dbapi_connection, "refusals", times)


def _observed(monkeypatch):
    dispositions = []
    real_disposition = bridge._disposition
    monkeypatch.setattr(bridge, "_disposition", lambda a, s: dispositions.append(real_disposition(a, s)) or
                        dispositions[-1])
    return dispositions, _releases(monkeypatch, bridge)


def _failing_close(monkeypatch, phases, phase):
    """Session.close échoue SANS fermer (INJECTION signalée) pour la phase donnée."""
    closes = []
    real_close = Session.close

    def failing_close(session):
        if phases.of(session) == phase:
            closes.append("failed")
            raise OSError("fermeture de Session impossible")
        return real_close(session)
    monkeypatch.setattr(Session, "close", failing_close)
    return closes


def _durable(analytics):
    return {table: image for table, image in images(analytics).items() if table != "oryx_sessions"}


@pytest.mark.parametrize("really_commit", [True, False])
@pytest.mark.parametrize("close_fails", [False, True], ids=["neutralization_refused", "and_session_close_failed"])
def test_l09_l11_l12_b01_an_uncertain_certification_without_established_neutralization_is_never_settled(
        env, analytics, alice, spy, calls, monkeypatch, unclosable, really_commit, close_fails):
    """COMMIT A2 réellement effectué ou jamais effectué, confirmation perdue,
    neutralisation NON établie (fermeture physique refusée ; en plus, échec
    ultérieur de Session.close) : le COMMIT reste incertain (jamais un
    rollback présumé), la tentative est non classable, AUCUN règlement."""
    engine, phases = unclosable
    campaign = wave(analytics)
    dispositions, released = _observed(monkeypatch)
    phases.on_connect[3] = _refuse_close(NEVER)
    closes = _failing_close(monkeypatch, phases, 3) if close_fails else []
    seen, remove = _uncertain_commit(engine, "UPDATE product_activity_proof_registry", really_commit=really_commit)
    try:
        result = measured(env, engine, alice, phases, campaign=campaign)
    finally:
        remove()
    exact(spy, result)
    assert seen == ["lost"] and closes == (["failed"] if close_fails else [])
    assert dispositions[2] == bridge.A2_UNCLASSIFIABLE and released[2] == tx._UNESTABLISHED
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert calls["certify_pending"] == 1 and calls["settle"] == 0 and phases.count == 3  # ni retry, ni A3
    third = [d for d in phases.alive if phases.by_dbapi[id(d)] == 3]
    assert len(third) == 1 and third[0].closed == 0  # constat honnête : backend RÉELLEMENT resté ouvert
    [row] = registry(analytics)
    assert row["status"] == ("certified" if really_commit else "pending")  # jamais "indeterminate"
    during = _durable(analytics)
    Unclosable.release_all()  # le serveur annule la transaction restée ouverte (COMMIT jamais effectué)
    assert _durable(analytics) == during  # aucune mutation différée : images durables identiques (xmin compris)


@pytest.mark.parametrize("really_commit, state, status", [(True, proofs.CERTIFIED, "certified"),
                                                          (False, proofs.INDETERMINATE, "indeterminate")])
def test_l09_l11_b01_an_uncertain_certification_whose_neutralization_is_established_at_release_is_settled(
        env, analytics, alice, spy, calls, monkeypatch, unclosable, really_commit, state, status):
    """Contrôle positif : neutralisation d'abord refusée au COMMIT, puis
    CONSTATÉE à la libération (fermeture physique effective) : COMMIT
    incertain admissible, règlement historique de la MÊME preuve, une fois."""
    engine, phases = unclosable
    campaign = wave(analytics)
    dispositions, released = _observed(monkeypatch)
    phases.on_connect[3] = _refuse_close(2)  # les deux tentatives de _neutralize_unit sont refusées
    seen, remove = _uncertain_commit(engine, "UPDATE product_activity_proof_registry", really_commit=really_commit)
    try:
        result = measured(env, engine, alice, phases, campaign=campaign)
    finally:
        remove()
    exact(spy, result)
    assert seen == ["lost"] and released[2] == tx._NEUTRALIZED and dispositions[2] == bridge.A2_COMMIT_UNCERTAIN
    third = [d for d in phases.alive if phases.by_dbapi[id(d)] == 3]
    assert len(third) == 1 and third[0].closed != 0 and third[0].refusals == 0  # fermeture RÉELLEMENT constatée
    assert result.proof.state == state and calls["certify_pending"] == 1 and calls["settle"] == 1
    assert phases.count == 4 and phases.trace[4][:4] == GUARDS + [QUALIFICATION]
    [row] = registry(analytics)
    assert row["status"] == status and (row["certified_at"] is not None) is really_commit


@pytest.mark.parametrize("really_commit", [True, False])
def test_l11_l12_b01_an_uncertain_registration_without_established_neutralization_is_never_certified(
        env, analytics, alice, spy, calls, monkeypatch, unclosable, really_commit):
    """Même règle sur A1 : inscription au COMMIT incertain et connexion non
    constatée écartée : ni certification ni règlement (aucune suite mutante)."""
    engine, phases = unclosable
    campaign = wave(analytics)
    _, released = _observed(monkeypatch)
    phases.on_connect[2] = _refuse_close(NEVER)
    seen, remove = _uncertain_commit(engine, "INSERT INTO product_activity_proof_registry",
                                     really_commit=really_commit)
    try:
        result = measured(env, engine, alice, phases, campaign=campaign)
    finally:
        remove()
    exact(spy, result)
    assert seen == ["lost"] and released[1] == tx._UNESTABLISHED
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert calls["register_pending"] == 1 and calls["certify_pending"] == 0 and calls["settle"] == 0
    assert phases.count == 2
    assert [r["status"] for r in registry(analytics)] == (["pending"] if really_commit else [])
    during = _durable(analytics)
    Unclosable.release_all()
    assert _durable(analytics) == during


def test_l09_l12_b01_a_technical_failure_whose_release_is_not_established_is_never_settled(
        env, analytics, alice, spy, calls, monkeypatch, unclosable):
    """Erreur SQL ordinaire (rollback confirmé sur la connexion possédée),
    puis Session.close en échec ET fermeture physique refusée (INJECTIONS
    signalées) : libération non constatée, tentative non classable, aucun
    règlement ; la preuve pending est intacte."""
    engine, phases = unclosable
    campaign = wave(analytics)
    dispositions, released = _observed(monkeypatch)
    _certify_with(monkeypatch, _sql_error)
    phases.on_connect[3] = _refuse_close(NEVER)
    closes = _failing_close(monkeypatch, phases, 3)
    result = measured(env, engine, alice, phases, campaign=campaign)
    exact(spy, result)
    assert closes == ["failed"] and released[2] == tx._UNESTABLISHED and dispositions[2] == bridge.A2_UNCLASSIFIABLE
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert calls["certify_pending"] == 1 and calls["settle"] == 0 and phases.count == 3
    [row] = registry(analytics)
    assert (row["status"], row["certified_at"]) == ("pending", None)
    during = _durable(analytics)
    Unclosable.release_all()
    assert _durable(analytics) == during


def test_l11_b01_a_confirmed_commit_stays_confirmed_despite_an_unestablished_neutralization(
        env, analytics, alice, spy, calls, monkeypatch, unclosable):
    """COMMIT A2 confirmé, puis Session.close en échec ET fermeture physique
    refusée : le succès confirmé est préservé (jamais rétrogradé), aucun
    règlement, aucune réutilisation de la connexion douteuse."""
    engine, phases = unclosable
    campaign = wave(analytics)
    dispositions, released = _observed(monkeypatch)
    phases.on_connect[3] = _refuse_close(NEVER)
    closes = _failing_close(monkeypatch, phases, 3)
    result = measured(env, engine, alice, phases, campaign=campaign)
    exact(spy, result)
    assert closes == ["failed"] and released[2] == tx._UNESTABLISHED and dispositions[2] == bridge.A2_COMMITTED
    assert result.proof == bridge.ProofReport(proofs.CERTIFIED, None)
    assert calls["settle"] == 0 and phases.count == 3 and [r["status"] for r in registry(analytics)] == ["certified"]


# --------------------------------------------------------------------------
# A1-L12 / L13 — échec avant COMMIT, perte de connexion
# --------------------------------------------------------------------------

def test_l12_a_failed_rollback_neutralizes_the_owned_connection_and_settles_nothing_prematurely(
        env, analytics, alice, spy, phases, calls, monkeypatch):
    campaign = wave(analytics)
    _certify_with(monkeypatch, _sql_error)
    invalidations = []
    real_rollback = sa.engine.RootTransaction.rollback

    def failing_rollback(transaction):  # ROLLBACK de l'unité A3 possédée non confirmé (injection signalée)
        handle = transaction.connection._dbapi_connection  # attribut : aucune reconnexion
        dbapi = getattr(handle, "dbapi_connection", None)
        if transaction.is_active and phases.by_dbapi.get(id(dbapi)) == 3:
            raise OSError("ROLLBACK impossible")
        return real_rollback(transaction)
    monkeypatch.setattr(sa.engine.RootTransaction, "rollback", failing_rollback)
    listener = lambda *a: invalidations.append("invalidated")  # noqa: E731
    sa.event.listen(analytics, "invalidate", listener)
    try:
        result = measured(env, analytics, alice, phases, campaign=campaign)
    finally:
        sa.event.remove(analytics, "invalidate", listener)
    exact(spy, result)
    # Rollback non confirmé mais connexion écartée (fermée : le serveur abandonne la transaction) :
    # neutralisation établie, tentative technique admissible, règlement historique dans une NOUVELLE transaction.
    assert invalidations and result.proof == bridge.ProofReport(proofs.INDETERMINATE, proofs.TECHNICAL_UNCERTAINTY)
    [row] = registry(analytics)
    assert (row["status"], row["certified_at"]) == ("indeterminate", None)


def test_l13_a_real_connection_loss_in_the_certification_forbids_the_settlement(env, analytics, alice, spy, phases,
                                                                               calls, monkeypatch):
    campaign = wave(analytics)
    _certify_with(monkeypatch, _ownership_lost)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    exact(spy, result)
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert phases.count == 3 and calls["settle"] == 0  # pas de reprise sur une nouvelle connexion
    [row] = registry(analytics)
    assert (row["status"], row["certified_at"]) == ("pending", None)  # backend terminé : rien de committé


def test_l13_a_connection_swapped_inside_the_unit_is_never_committed(env, analytics, alice, spy, phases, calls,
                                                                    monkeypatch):
    campaign = wave(analytics)
    other = sa.create_engine(analytics.url, poolclass=sa.pool.NullPool)

    def second_connection(db):
        db.connection(bind_arguments={"bind": other})  # substitution de bind dans l'unité
    _certify_with(monkeypatch, second_connection)
    result = measured(env, analytics, alice, phases, campaign=campaign)
    other.dispose()
    exact(spy, result)
    assert result.proof == bridge.ProofReport(bridge.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
    assert calls["settle"] == 0 and [r["status"] for r in registry(analytics)] == ["pending"]


# --------------------------------------------------------------------------
# A1-L18 — F2 refus, rejeu, no-op, erreur, COMMIT incertain : aucune connexion
# --------------------------------------------------------------------------

def test_l18_f2_refusals_replays_noops_and_errors_never_reach_analytics(env, analytics, alice, phases, calls,
                                                                       monkeypatch, caplog):
    campaign = wave(analytics)
    command = create_command()
    assert run(env, analytics, alice, command, campaign).proof.state == proofs.CERTIFIED
    position = env.insert_position(quantity=4.5, purchase_price=100.0, target_percent=10.0)
    before = images(analytics)
    calls.counts.clear()  # préparation ci-dessus exclue
    opens = []
    real_open = tx._open
    monkeypatch.setattr(bridge, "_open", lambda *a: (opens.append(a), real_open(*a))[1])
    phases.armed = True
    try:
        replay = run(env, analytics, alice, command, campaign)  # rejeu du reçu
        noop = run(env, analytics, alice, replace_command(position, 0), campaign)  # no-op
        refused = run(env, analytics, alice, create_command(command.operation_id, quantity="7"), campaign)
        env.service.revoke_session(alice.session_id, "security")
        invalid = run(env, analytics, alice, create_command(), campaign)  # session révoquée
        monkeypatch.setattr(AuthorizedTransactionRunner, "_run_attested",
                            lambda *a: (_ for _ in ()).throw(RuntimeError("erreur F2")))
        with pytest.raises(RuntimeError, match="erreur F2"):
            run(env, analytics, alice, create_command(), campaign)  # l'exception F2 se propage inchangée
    finally:
        phases.armed = False
    assert replay.proof == noop.proof == bridge.ProofReport(proofs.ABSENT, proofs.NO_NEW_EFFECT)
    assert refused.outcome.status != AUTHORIZED and invalid.outcome.status != AUTHORIZED
    assert refused.proof.reason == invalid.proof.reason == proofs.SOURCE_UNVERIFIED
    assert phases.count == 0 and opens == [] and calls.counts == {}  # ni connexion, ni qualification analytics
    after = images(analytics)
    assert after.pop("oryx_sessions") != before.pop("oryx_sessions")  # seule la révocation F2 du test elle-même
    assert after == before  # registre, interactions, visites, campagnes : intacts
    for record in caplog.records:
        assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", record.getMessage())


def test_l18_an_uncertain_f2_commit_never_reaches_analytics(env, analytics, alice, spy, phases, calls):
    commits = []

    def commit_then_lose(conn):
        if not commits and conn.info.get("receipt"):
            commits.append("commit")
            conn.connection.dbapi_connection.commit()
            raise OSError("connexion perdue après COMMIT")

    def mark(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO portfolio_write_idempotency"):
            conn.info["receipt"] = True
    campaign = wave(analytics)
    sa.event.listen(env.engine, "before_cursor_execute", mark)
    sa.event.listen(env.engine, "commit", commit_then_lose)
    try:
        result = measured(env, analytics, alice, phases, campaign=campaign)
    finally:
        sa.event.remove(env.engine, "commit", commit_then_lose)
        sa.event.remove(env.engine, "before_cursor_execute", mark)
        env.engine.dispose()
    assert commits == ["commit"] and result.outcome == AuthorizationOutcome(UNAVAILABLE)
    assert phases.count == 0 and calls.counts == {} and registry(analytics) == []


def test_l18_the_logs_stay_closed_states_and_reasons(env, analytics, alice, phases, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="oryx.activity_proofs")
    _certify_with(monkeypatch, _orm_residual)
    measured(env, analytics, alice, phases)
    no_identifier_logged(caplog)
    for record in caplog.records:
        message = record.getMessage()
        assert "postgresql" not in message and "SELECT" not in message and "password" not in message
