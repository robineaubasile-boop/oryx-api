"""V0-T08/A1 — propriété et qualification des transactions des frontières
privées dormantes 2C / C (core/_activity_transactions.py,
core/_activity_event_finalization.py), contre un VRAI PostgreSQL (16 et 18).
Oracles locaux de la spécification A1 V1.1 couverts ici : A1-L01 à L05
(chemins 2C / C), L12 à L17. Le pont B : tests/test_activity_a1_bridge.py.

Les anomalies sont RÉELLES quand PostgreSQL / psycopg2 permettent de les
produire (autocommit DBAPI à la connexion ou au checkout, transaction
étrangère réellement ouverte par le pilote, bloc en échec, mode lecture
seule du serveur, isolation réellement installée, délai de verrou,
interblocage, terminaison réelle du backend) ; sinon INJECTÉES et signalées
comme telles dans le nom du test (statuts libpq ACTIVE / UNKNOWN /
illisible, réplique, valeurs de qualification ambiguës, neutralisation
impossible). Aucune vraie réplique n'est disponible ici : le standby réel
est transféré à Q3.
"""
import ast
import functools
import json
import os
import pathlib
import subprocess
import sys
import uuid
from types import SimpleNamespace

import psycopg2.extensions
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core import _activity_campaign_lifecycle as cb
from core import _activity_event_finalization as fb
from core import _activity_event_lifecycle as eb
from core import _activity_lifecycle_sweeps as sweeps
from core import _activity_orchestrator_lock as olock
from core import _activity_participation_lifecycle as pb
from core import _activity_proof_lifecycle as lb
from core import _activity_transactions as tx
from core.models import User
from core.product_analytics import finalization as fz
from core.product_analytics import proof_lifecycle as pl
from core.product_analytics import proofs
from tests.activity_proof_support import PROOF_APP, REGISTRY, Holder, proof_row, rows
from tests.test_activity_campaign_lifecycle import _due_everything, f2  # noqa: F401 — fixture f2
from tests.test_activity_event_finalization import (  # noqa: F401 — fixtures engine, db, clock
    USER_A,
    _certified,
    clock,
    db,
    engine,
)
from tests.test_activity_event_lifecycle import _due_event
from tests.test_activity_participation_lifecycle import _open_visit
from tests.test_activity_proof_lifecycle import _due_rejected, _lose_commit, _xid
from tests.test_activity_proof_lifecycle import (
    test_a_real_deadlock_caused_by_an_outside_writer_is_detected_and_purges_nothing_wrongly as _historic_deadlock,
)
from tests.test_f2_http_dormancy import _clean_env
from tests.test_migration_0002_analysis_sessions import REPO_ROOT
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

GUARDS = list(fb.ANALYTICS_GUARDS)
QUALIFICATION = tx._QUALIFICATION
UNKNOWN_OUTCOME = lb.LifecycleOutcome(lb.UNKNOWN, lb.UNKNOWN, proofs.TECHNICAL_UNCERTAINTY)
FOREIGN_USER = "a1-foreign-user"


# --------------------------------------------------------------------------
# Instruments
# --------------------------------------------------------------------------

class Units:
    """Chaque unité gardée ouverte par la frontière C : statut libpq à
    l'ouverture, instructions de SA connexion, appels de qualification et de
    scellé (avec le nombre d'instructions déjà émises), COMMIT."""

    def __init__(self, engine, monkeypatch):
        self.units, self.by_session, self.by_dbapi = [], {}, {}
        real_open, real_qualify, real_seal, real_release = fb._open, tx._qualify, tx._seal, fb._release

        def open_(session, engine_):
            unit = {"statements": [], "events": []}
            self.units.append(unit)
            self.by_session[id(session)] = unit
            try:
                opening = real_open(session, engine_)
            except Exception:
                unit["events"].append(("refused_at_open",))
                raise
            self.by_dbapi[id(opening.dbapi)] = unit
            unit["dbapi"] = id(opening.dbapi)
            unit["events"].append(("open", tx._dbapi_status(opening.dbapi)))
            return opening

        def release(session):
            try:
                return real_release(session)
            finally:  # fin de l'unité : l'identifiant de la connexion physique peut être réutilisé ensuite
                unit = self.by_session.pop(id(session), None)
                if unit is not None and self.by_dbapi.get(unit.get("dbapi")) is unit:
                    del self.by_dbapi[unit["dbapi"]]

        def event(name, real):
            def wrapped(session):
                unit = self.by_session.get(id(session))
                if unit is not None:
                    unit["events"].append((name, len(unit["statements"])))
                return real(session)
            return wrapped
        monkeypatch.setattr(fb, "_open", open_)
        monkeypatch.setattr(tx, "_qualify", event("qualify", real_qualify))
        monkeypatch.setattr(tx, "_seal", event("seal", real_seal))
        monkeypatch.setattr(fb, "_seal", event("seal", real_seal))
        monkeypatch.setattr(fb, "_release", release)
        self.engine = engine
        sa.event.listen(engine, "before_cursor_execute", self._statement)
        sa.event.listen(engine, "commit", self._commit)

    def remove(self):
        sa.event.remove(self.engine, "commit", self._commit)
        sa.event.remove(self.engine, "before_cursor_execute", self._statement)

    def _unit(self, conn):
        return self.by_dbapi.get(id(conn.connection.dbapi_connection))

    def _statement(self, conn, cursor, statement, parameters, context, executemany):
        unit = self._unit(conn)
        if unit is not None:
            unit["statements"].append(" ".join(statement.split()))

    def _commit(self, conn):
        unit = self._unit(conn)
        if unit is not None:
            unit["events"].append(("commit", len(unit["statements"])))

    def check(self):
        """Invariants A1 de CHAQUE unité ; rend le nombre d'unités."""
        for unit in self.units:
            events, statements = unit["events"], unit["statements"]
            assert events[0] == ("open", tx._IDLE), events  # R01 : statut initial établi AVANT tout SET
            assert statements[:4] == GUARDS + [QUALIFICATION], statements[:5]  # SET historiques, puis qualification
            assert statements.count(QUALIFICATION) == 1 and events[1] == ("qualify", 3), events
            commits = [e for e in events if e[0] == "commit"]
            seals = [e for e in events if e[0] == "seal"]
            if commits:  # retour du travail puis immédiatement avant COMMIT ; aucune instruction entre les deux
                assert len(commits) == 1 and len(seals) == 2, events
                assert seals[-1][1] == commits[0][1] == len(statements), (events, statements[-3:])
        return len(self.units)


@pytest.fixture
def units(db, monkeypatch):
    recorder = Units(db, monkeypatch)
    yield recorder
    recorder.remove()


class Nested:
    """Discipline du chemin (R02) : tout begin_nested() d'une unité gardée
    doit être appelé SANS mutation ORM en attente (sinon begin_nested() la
    flusherait hors de son SAVEPOINT)."""

    def __init__(self, monkeypatch):
        self.calls, self.violations = 0, []
        real = Session.begin_nested

        def begin_nested(session):
            if tx._opening_of(session) is not None:
                self.calls += 1
                if session.new or session.dirty or session.deleted:
                    self.violations.append((len(session.new), len(session.dirty), len(session.deleted)))
            return real(session)
        monkeypatch.setattr(Session, "begin_nested", begin_nested)


def _counted(engine):
    """Connexions physiques, checkouts, invalidations du pool."""
    seen = {"connect": 0, "checkout": 0, "invalidate": 0, "dbapi": []}

    def connect(dbapi_connection, record):
        seen["connect"] += 1

    def checkout(dbapi_connection, record, proxy):
        seen["checkout"] += 1
        seen["dbapi"].append(dbapi_connection)  # référence forte : aucune réattribution d'id()

    def invalidate(dbapi_connection, record, exception):
        seen["invalidate"] += 1
    for name, fn in (("connect", connect), ("checkout", checkout), ("invalidate", invalidate)):
        sa.event.listen(engine, name, fn)
    return seen


def _statements(engine):
    seen = []
    sa.event.listen(engine, "before_cursor_execute", lambda conn, cursor, statement, *a: seen.append(
        " ".join(statement.split())))
    return seen


def _pooled(db):
    """Moteur À POOL (une connexion) : retour au pool observable."""
    return sa.create_engine(db.url, pool_size=1, max_overflow=0, connect_args={"application_name": PROOF_APP})


class Unclosable(psycopg2.extensions.connection):
    """Connexion psycopg2 RÉELLE dont la fermeture physique peut être
    refusée (INJECTION signalée : aucun pilote ne reproduit de façon
    déterministe une fermeture impossible). `refusals` : nombre d'appels à
    close() ignorés ; le backend PostgreSQL reste alors RÉELLEMENT vivant,
    avec sa transaction éventuelle et ses verrous. Toujours fermée pour de
    bon en fin de test (release_all)."""
    instances = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.refusals = 0
        Unclosable.instances.append(self)

    def close(self):
        if self.refusals:
            self.refusals -= 1
            return None
        return super().close()

    @classmethod
    def release_all(cls):
        while cls.instances:
            connection = cls.instances.pop()
            connection.refusals = 0
            try:
                connection.close()  # le serveur annule toute transaction restée ouverte
            except Exception:  # noqa: BLE001
                pass


NEVER = 10 ** 6  # refus permanent de la fermeture physique


def unclosable_engine(url, *, pool=False):
    arguments = {"application_name": PROOF_APP, "connection_factory": Unclosable}
    if pool:
        return sa.create_engine(url, pool_size=1, max_overflow=0, connect_args=arguments)
    return sa.create_engine(url, poolclass=sa.pool.NullPool, connect_args=arguments)


def _releases(monkeypatch, module):
    """Issues CONSTATÉES de _release (instrument d'observation, délégation au vrai)."""
    seen = []
    real = tx._release
    monkeypatch.setattr(module, "_release", lambda session: seen.append(real(session)) or seen[-1])
    return seen


def _foreign_user_count(db) -> int:
    return rows(db, "SELECT count(*) AS n FROM users WHERE id = :u", u=FOREIGN_USER)[0]["n"]


def _purge_users(db):
    with db.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id LIKE 'a1-%'"))


# --------------------------------------------------------------------------
# A1-L01 / L02 — refus statique, avant toute connexion
# --------------------------------------------------------------------------

class _Imitation:
    __class__ = sa.Engine  # isinstance() serait trompé ; le type réel ne l'est pas


class _BrokenInspection(sa.Engine):
    def __init__(self):  # noqa: D107 — aucun pool, aucune connexion
        pass

    def get_execution_options(self):
        raise RuntimeError("inspection impossible")


def test_l01_imitations_and_uninspectable_engines_are_refused_statically(db):
    assert isinstance(_Imitation(), sa.Engine)  # le piège est réel
    async_flagged = sa.create_engine(db.url, poolclass=sa.pool.NullPool)
    async_flagged.dialect.is_async = True  # dialecte déclaré asynchrone
    # Un VRAI AsyncEngine n'est pas constructible ici (ni greenlet ni pilote asynchrone installés ; aucune
    # dépendance ajoutée) : il n'est pas un Engine (refus par type exact), et le dialecte déclaré asynchrone
    # d'un Engine synchrone est refusé ci-dessous.
    candidates = (_Imitation(), _BrokenInspection(), async_flagged, SimpleNamespace(dialect=db.dialect),
                  None, db.url, sa.create_engine("sqlite://"))
    for candidate in candidates:
        with pytest.raises(TypeError):
            tx._require_engine(candidate)
    assert tx._require_engine(db) is db  # moteur nominal inchangé


@pytest.mark.parametrize("kind", ["connection", "session"])
def test_l01_the_guarded_c_transaction_never_touches_a_caller_transaction(db, kind):
    seen = _statements(db)
    calls = []
    with (db.connect() if kind == "connection" else Session(bind=db)) as caller:
        xid = _xid(caller)
        status = fb._transaction(caller, tx._owned(lambda s: calls.append(s)))
        assert status == (fb._FAILED, None) and calls == []
        assert caller.in_transaction() and _xid(caller) == xid  # ni committée, ni annulée, ni fermée
        caller.rollback()
    assert [s for s in seen if "txid_current" not in s] == []  # aucune instruction de la frontière


@pytest.mark.parametrize("option", ["autocommit_engine", "autocommit_option", "read_only"])
def test_l02_explicit_autocommit_or_read_only_refuses_the_guarded_unit_before_any_connection(db, option):
    url = db.url
    engine = {"autocommit_engine": lambda: sa.create_engine(url, poolclass=sa.pool.NullPool,
                                                            isolation_level="AUTOCOMMIT"),
              "autocommit_option": lambda: db.execution_options(isolation_level="AUTOCOMMIT"),
              "read_only": lambda: db.execution_options(postgresql_readonly=True)}[option]()
    seen = _counted(engine)
    calls = []
    assert fb._transaction(engine, tx._owned(lambda s: calls.append(s))) == (fb._FAILED, None)
    assert calls == [] and seen["connect"] == seen["checkout"] == 0


# --------------------------------------------------------------------------
# A1-L03 — autocommit DBAPI caché (connexion et checkout)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("hook", ["connect", "checkout"])
def test_l03_a_hidden_driver_autocommit_is_refused_before_the_qualification_and_discarded(db, clock, hook):
    proof, row = _due_rejected(db, clock)
    pooled = _pooled(db)
    try:
        armed = [True]

        def autocommit(dbapi_connection, *args):
            if armed[0]:
                dbapi_connection.autocommit = True
        sa.event.listen(pooled, hook, autocommit)
        seen, counts = _statements(pooled), _counted(pooled)
        assert lb.purge_proof(pooled, proof_id=proof.proof_id) == UNKNOWN_OUTCOME
        assert seen == GUARDS  # seules les gardes historiques : ni qualification, ni SQL métier
        assert counts["checkout"] == 1 and counts["invalidate"] == 1  # écartée, jamais rendue saine au pool
        assert proof_row(db, proof.proof_id) == row
        armed[0] = False
        first = counts["dbapi"][0]
        assert lb.purge_proof(pooled, proof_id=proof.proof_id).outcome == lb.PURGED  # même moteur, connexion neuve
        assert counts["dbapi"][1] is not first and counts["connect"] == 2
    finally:
        pooled.dispose()


# --------------------------------------------------------------------------
# A1-L04 — R01 : état initial de la connexion, isolation, lecture seule, primaire
# --------------------------------------------------------------------------

def _foreign_transaction(dbapi_connection, *args):
    cursor = dbapi_connection.cursor()  # bloc ouvert et écriture étrangère, jamais committés
    cursor.execute("INSERT INTO users (id, level) VALUES (%s, 'debutant')", (FOREIGN_USER,))
    cursor.close()


def _foreign_error(dbapi_connection, *args):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SELECT 1 / 0")
    except Exception:  # noqa: BLE001 — bloc en échec : PQTRANS_INERROR
        pass
    cursor.close()


@pytest.mark.parametrize("state, action, expected", [("intrans", _foreign_transaction, tx._INTRANS),
                                                     ("inerror", _foreign_error, tx._INERROR)])
def test_l04_r01_a_connection_handed_over_inside_a_transaction_is_refused_before_any_set(db, clock, state, action,
                                                                                         expected):
    proof, row = _due_rejected(db, clock)
    pooled = _pooled(db)
    statuses = []
    try:
        def foreign(dbapi_connection, record, proxy):
            action(dbapi_connection)
            statuses.append(dbapi_connection.info.transaction_status)
        sa.event.listen(pooled, "checkout", foreign)
        seen, counts = _statements(pooled), _counted(pooled)
        assert lb.purge_proof(pooled, proof_id=proof.proof_id) == UNKNOWN_OUTCOME
        assert statuses == [expected]  # état DBAPI initial RÉEL observé
        assert seen == []  # aucun SET de l'unité, aucune qualification permissive
        assert counts["checkout"] == 1 and counts["invalidate"] == 1  # aucune reprise après nettoyage ; écartée
        assert _foreign_user_count(db) == 0  # la transaction héritée n'a jamais été committée
        assert proof_row(db, proof.proof_id) == row
    finally:
        pooled.dispose()
        _purge_users(db)


@pytest.mark.parametrize("status", [tx._ACTIVE, tx._UNKNOWN, None], ids=["active", "unknown", "unreadable"])
def test_l04_r01_injected_non_reproducible_initial_states_are_refused(db, clock, monkeypatch, status):
    """INJECTION signalée : ACTIVE (requête en cours), UNKNOWN (connexion
    perdue) et statut illisible ne se reproduisent pas de façon déterministe
    au checkout avec psycopg2 ; seul le premier relevé (avant SET) est falsifié."""
    proof, row = _due_rejected(db, clock)
    real = tx._dbapi_status
    first = []

    def injected(dbapi_connection):
        if not first:
            first.append(True)
            return status
        return real(dbapi_connection)
    monkeypatch.setattr(tx, "_dbapi_status", injected)
    seen = _statements(db)
    assert lb.purge_proof(db, proof_id=proof.proof_id) == UNKNOWN_OUTCOME
    assert seen == [] and proof_row(db, proof.proof_id) == row


def _rewriting(db, change):
    engine = sa.create_engine(db.url, poolclass=sa.pool.NullPool, connect_args={"application_name": PROOF_APP})
    sa.event.listen(engine, "before_cursor_execute",
                    lambda conn, cursor, statement, parameters, *a: (change(statement), parameters), retval=True)
    return engine


def _read_only_server(db):
    engine = sa.create_engine(db.url, poolclass=sa.pool.NullPool, connect_args={"application_name": PROOF_APP})

    def read_only(dbapi_connection, record):
        cursor = dbapi_connection.cursor()
        cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")  # mode serveur RÉEL
        cursor.close()
        dbapi_connection.commit()
    sa.event.listen(engine, "connect", read_only)
    return engine


QUALIFICATION_ANOMALIES = {
    "read_only_server_real": _read_only_server,
    "isolation_guard_ineffective_real": lambda db: _rewriting(db, lambda s: s.replace(
        "ISOLATION LEVEL READ COMMITTED", "ISOLATION LEVEL REPEATABLE READ")),
    "replica_injected": lambda db: _rewriting(db, lambda s: s.replace("pg_is_in_recovery()", "true")
                                              if s == QUALIFICATION else s),
    "ambiguous_values_injected": lambda db: _rewriting(db, lambda s: "SELECT NULL, NULL, NULL, NULL"
                                                       if s == QUALIFICATION else s),
}


@pytest.mark.parametrize("anomaly", list(QUALIFICATION_ANOMALIES))
def test_l04_the_server_facts_of_each_unit_are_established_before_any_work(db, clock, anomaly):
    proof, row = _due_rejected(db, clock)
    engine = QUALIFICATION_ANOMALIES[anomaly](db)
    try:
        seen = _statements(engine)
        assert lb.purge_proof(engine, proof_id=proof.proof_id) == UNKNOWN_OUTCOME
        assert len(seen) == 4 and all(s.startswith("SET ") for s in seen[:3])  # gardes, qualification, refus
        assert not [s for s in seen if REGISTRY in s or "pg_advisory" in s]  # aucun accès métier
        assert proof_row(db, proof.proof_id) == row
        for page in (lb.purge_resolved_page, lb.recover_certified_page, lb.expire_pending_page):
            report = page(engine)
            assert (report.selected, report.examined) == (False, 0), page.__name__  # la sélection aussi
    finally:
        engine.dispose()


def test_l04_a_serializable_server_default_is_overridden_by_the_installed_guard(db, clock):
    """L'isolation READ COMMITTED est la garde installée, pas le défaut
    initial du serveur : un défaut SERIALIZABLE RÉEL est corrigé par le SET
    historique et la qualification le constate."""
    proof, _ = _due_rejected(db, clock)
    engine = sa.create_engine(db.url, poolclass=sa.pool.NullPool,
                              connect_args={"options": "-c default_transaction_isolation=serializable"})
    try:
        with engine.connect() as probe:
            assert probe.exec_driver_sql("SHOW transaction_isolation").scalar_one() == "serializable"
        assert lb.purge_proof(engine, proof_id=proof.proof_id).outcome == lb.PURGED
    finally:
        engine.dispose()


# --------------------------------------------------------------------------
# A1-L05 / L14 — nominal 2C : chaque unité (sélection, travail, relecture) qualifiée
# --------------------------------------------------------------------------

def test_l05_l14_every_unit_of_the_four_families_is_opened_qualified_and_sealed(db, clock, f2, units, monkeypatch):
    nested = Nested(monkeypatch)
    proof, _ = _due_rejected(db, clock)
    report = lb.purge_resolved_page(db)
    assert (report.examined, report.purged) == (1, 1)
    certified = _certified(db)
    clock.advance(seconds=1)
    seen, remove = _lose_commit(db, "INSERT INTO product_activity_events", really_commit=True)
    try:  # écriture du bloc C, COMMIT incertain, relecture À TRAVERS _establish
        assert lb.recover_certified_proof(db, proof_id=certified.proof_id).outcome == lb.FINALIZED
    finally:
        remove()
    assert seen == ["lost"]
    proof_units = units.check()
    assert proof_units == 4  # sélection + purge + écriture + relecture
    event, _ = _due_event(db, clock)
    report = eb.expire_events_page(db)
    assert report.examined == report.purged >= 1  # l'événement échu (et ceux des preuves précédentes)
    after_events = units.check()
    assert after_events == proof_units + 1 + report.examined  # sélection + une unité par candidat
    campaign_id, visit_id = _open_visit(db, clock)
    clock.advance(hours=1)
    report = pb.finalize_sessions_page(db)
    assert report.finalized == report.examined >= 1
    after_visits = units.check()
    assert after_visits == after_events + 1 + report.examined
    _due_everything(db, clock, f2)
    report = cb.terminate_campaigns_page(db)
    assert report.selected and report.examined >= 1
    assert units.check() == after_visits + 1 + report.examined  # une unité qualifiée par transaction
    assert nested.calls >= 4 and nested.violations == []  # discipline des SAVEPOINT sur les parcours nominaux
    del event, campaign_id, visit_id, proof


def test_l14_a_valid_selection_then_an_unqualifiable_unit_is_never_counted(db, clock):
    proof, row = _due_rejected(db, clock)
    connects = []

    def second_in_transaction(dbapi_connection, record):
        connects.append(1)
        if len(connects) == 2:
            _foreign_transaction(dbapi_connection)
    sa.event.listen(db, "connect", second_in_transaction)
    try:
        report = lb.purge_resolved_page(db)
    finally:
        sa.event.remove(db, "connect", second_in_transaction)
        _purge_users(db)
    assert (report.selected, report.examined, report.purged) == (True, 1, 0)
    assert report.counters()["unknown"] == 1 and proof_row(db, proof.proof_id) == row


@pytest.mark.parametrize("really_commit", [True, False])
def test_l14_a_lost_commit_then_an_unqualifiable_reread_through_establish_is_unknown(db, clock, really_commit):
    certified = _certified(db)
    clock.advance(seconds=1)
    connects = []

    def reread_in_transaction(dbapi_connection, record):
        connects.append(1)
        if len(connects) == 2:
            _foreign_transaction(dbapi_connection)
    sa.event.listen(db, "connect", reread_in_transaction)
    seen, remove = _lose_commit(db, "INSERT INTO product_activity_events", really_commit=really_commit)
    try:
        assert lb.recover_certified_proof(db, proof_id=certified.proof_id) == UNKNOWN_OUTCOME
    finally:
        remove()
        sa.event.remove(db, "connect", reread_in_transaction)
        _purge_users(db)
    assert seen == ["lost"] and len(connects) == 2  # aucune troisième connexion, aucun retry
    row = proof_row(db, certified.proof_id)
    assert row["status"] == ("recorded" if really_commit else "certified")  # observation indépendante


def test_l14_the_guarded_character_is_transmitted_through_establish_and_never_degrades(db, clock):
    work = tx._owned(lambda s, proof_id: proof_id)
    bound = tx._bind(work, proof_id=1)
    assert tx._guarded(bound) and bound._work is work._work and bound._arguments == {"proof_id": 1}
    historic = tx._bind(lambda s, proof_id: proof_id, proof_id=1)
    assert not tx._guarded(historic) and historic(None) == 1  # forme historique non gardée, inchangée
    # Un lambda qui MASQUE le travail gardé : échec fermé (aucune qualification pré-SET n'existe).
    calls = []
    masked = lambda s: tx._owned(lambda s_: calls.append(s_))(s)  # noqa: E731
    assert fb._transaction(db, masked) == (fb._FAILED, None) and calls == []
    # Les deux entrées historiques exclues gardent leur parcours non gardé.
    opened = []
    real_open = fb._open
    fb_open = lambda *a: (opened.append(a), real_open(*a))[1]  # noqa: E731
    try:
        fb._open = fb_open
        report = fb.finalize_in_transaction(db, proof_id=uuid.uuid4())
    finally:
        fb._open = real_open
    assert report.state == fz.ABSENT and opened == []


# --------------------------------------------------------------------------
# A1-L12 / L13 — discipline ORM (R02), échec avant COMMIT, perte de connexion (R05)
# --------------------------------------------------------------------------

def _add_user(s):
    s.add(User(id="a1-unflushed", level="debutant"))


def _dirty_user(s):
    s.get(User, USER_A).level = "expert"


def _delete_user(s):
    s.delete(s.get(User, USER_A))


def _open_savepoint(s):
    s.begin_nested()


def _flushed_then_savepoint_left_open(s):
    s.execute(sa.text("UPDATE users SET level = 'expert' WHERE id = :u"), {"u": USER_A})
    s.begin_nested()


@pytest.mark.parametrize("work", [_add_user, _dirty_user, _delete_user, _open_savepoint,
                                  _flushed_then_savepoint_left_open],
                         ids=["unflushed_insert", "dirty", "unflushed_delete", "open_savepoint", "flushed_then_open"])
def test_l12_a_residual_orm_mutation_or_open_savepoint_refuses_the_whole_unit_without_corrective_flush(db, work):
    users_before = rows(db, "SELECT u.*, u.xmin::text AS xmin FROM users u ORDER BY id")
    seen, counts = _statements(db), _counted(db)
    assert fb._transaction(db, tx._owned(work)) == (fb._FAILED, None)
    dml = [s for s in seen if s.startswith(("INSERT", "DELETE"))]
    assert dml == []  # aucun flush correctif, aucune DML ORM au COMMIT
    assert "COMMIT" not in seen and "RELEASE SAVEPOINT" not in " ".join(seen)
    assert counts["invalidate"] == 1  # refus de garde : connexion écartée
    assert rows(db, "SELECT u.*, u.xmin::text AS xmin FROM users u ORDER BY id") == users_before  # rollback intégral


def test_l12_a_foreign_mutation_flushed_by_begin_nested_is_detected_by_the_path_discipline(db, monkeypatch):
    """Limite assumée (R02) : begin_nested() flushe une mutation étrangère
    AVANT son SAVEPOINT ; le contrôle final (session alors propre) ne peut
    pas le voir. La garantie est la discipline des chemins : aucun service
    nominal ne le permet (vérifié sur les parcours des quatre familles, test
    L05) ; ce callback synthétique fermé est détecté par le même contrôle."""
    nested = Nested(monkeypatch)

    def synthetic(s):
        s.add(User(id="a1-before-savepoint", level="debutant"))
        with s.begin_nested():
            pass
    try:
        fb._transaction(db, tx._owned(synthetic))
        assert nested.calls == 1 and nested.violations == [(1, 0, 0)]  # détecté
    finally:
        _purge_users(db)


def test_l12_no_statement_is_emitted_between_the_final_guard_and_the_commit(db, clock, units):
    proof, _ = _due_rejected(db, clock)
    assert lb.purge_proof(db, proof_id=proof.proof_id).outcome == lb.PURGED
    assert units.check() == 1  # scellé au retour du travail, puis avant COMMIT, sans aucune instruction


def test_l12_an_ordinary_error_is_rolled_back_and_the_healthy_connection_returns_to_the_pool(db, clock, monkeypatch):
    proof, row = _due_rejected(db, clock)
    pooled = _pooled(db)
    cleanups = []
    real_discard = fb._discard_unit
    monkeypatch.setattr(fb, "_discard_unit", lambda s, refused: cleanups.append(real_discard(s, refused=refused))
                        or cleanups[-1])
    holder = Holder(db, sql=f"SELECT 1 FROM {REGISTRY} WHERE id = :i FOR UPDATE", i=proof.proof_id)
    try:
        counts = _counted(pooled)
        assert lb.purge_proof(pooled, proof_id=proof.proof_id) == UNKNOWN_OUTCOME  # délai de verrou RÉEL
        holder.rollback()
        assert cleanups == [(True, tx._ROLLED_BACK)] and counts["invalidate"] == 0
        assert proof_row(db, proof.proof_id) == row
        assert lb.purge_proof(pooled, proof_id=proof.proof_id).outcome == lb.PURGED
        assert counts["dbapi"][0] is counts["dbapi"][1] and counts["connect"] == 1  # rendue saine, réutilisée
    finally:
        pooled.dispose()


def test_l12_a_real_deadlock_is_an_ordinary_error_rolled_back_on_the_owned_connection(engine, monkeypatch):
    cleanups = []
    real_discard = fb._discard_unit
    monkeypatch.setattr(fb, "_discard_unit", lambda s, refused: cleanups.append(real_discard(s, refused=refused))
                        or cleanups[-1])
    _historic_deadlock(engine, monkeypatch)  # interblocage RÉEL détecté par PostgreSQL (assertions historiques)
    assert cleanups in ([], [(True, tx._ROLLED_BACK)])  # victime : rollback confirmé ; sinon purge committée


def test_l12_a_failed_rollback_discards_the_connection_and_the_pool_never_reuses_it(db, clock, monkeypatch):
    pooled = _pooled(db)
    real_rollback = sa.engine.RootTransaction.rollback

    def failing(transaction):  # ROLLBACK de l'unité possédée non confirmé (injection signalée)
        if transaction.connection.engine is pooled and transaction.is_active:
            raise OSError("ROLLBACK impossible")
        return real_rollback(transaction)
    monkeypatch.setattr(sa.engine.RootTransaction, "rollback", failing)
    try:
        counts = _counted(pooled)

        def boom(s):
            s.execute(sa.text("SELECT 1 / 0"))
        assert fb._transaction(pooled, tx._owned(boom)) == (fb._FAILED, None)
        assert counts["invalidate"] == 1
        assert fb._transaction(pooled, tx._owned(lambda s: "ok")) == (fb._COMMITTED, "ok")
        assert counts["dbapi"][0] is not counts["dbapi"][1] and counts["connect"] == 2  # jamais réutilisée
    finally:
        pooled.dispose()


def test_l12_an_unestablished_neutralization_is_reported_prudently(db, clock, monkeypatch):
    """INJECTION signalée : la fermeture de la connexion possédée ne peut pas
    être établie (aucun pilote ne le reproduit de façon déterministe)."""
    proof, row = _due_rejected(db, clock)
    monkeypatch.setattr(tx, "_neutralize", lambda opening: False)
    results = []
    real_discard = tx._discard_unit
    monkeypatch.setattr(fb, "_discard_unit", lambda s, refused: results.append(real_discard(s, refused=refused))
                        or results[-1])
    monkeypatch.setattr(pl, "purge_resolved_proof", lambda db_, proof_id: _add_user(db_))  # refus au scellé
    users_before = rows(db, "SELECT u.*, u.xmin::text AS xmin FROM users u ORDER BY id")
    assert lb.purge_proof(db, proof_id=proof.proof_id) == UNKNOWN_OUTCOME  # rapport prudent, aucun succès
    assert results == [(True, tx._UNESTABLISHED)]  # ni rollback confirmé revendiqué, ni neutralisation
    assert proof_row(db, proof.proof_id) == row
    assert rows(db, "SELECT u.*, u.xmin::text AS xmin FROM users u ORDER BY id") == users_before


def _terminate_self(s):
    pid = s.execute(sa.text("SELECT pg_backend_pid()")).scalar_one()
    with sa.create_engine(s.get_bind().url, poolclass=sa.pool.NullPool).connect() as admin:
        admin.execute(sa.text("SELECT pg_terminate_backend(:p)"), {"p": pid})
    s.execute(sa.text("SELECT 1"))


def test_l13_a_real_connection_loss_after_qualification_is_never_resumed_on_a_new_backend(db, clock, monkeypatch):
    proof, row = _due_rejected(db, clock)
    real = pl.purge_resolved_proof

    def lost(db_, proof_id):
        _terminate_self(db_)
        return real(db_, proof_id=proof_id)
    monkeypatch.setattr(pl, "purge_resolved_proof", lost)
    counts = _counted(db)
    assert lb.purge_proof(db, proof_id=proof.proof_id) == UNKNOWN_OUTCOME
    assert counts["connect"] == 1  # aucune nouvelle acquisition pour vérifier, poursuivre ou nettoyer
    assert proof_row(db, proof.proof_id) == row


@pytest.mark.parametrize("change", ["invalidated", "rebound"])
def test_l13_an_identity_change_inside_the_unit_is_never_committed(db, change):
    other = sa.create_engine(db.url, poolclass=sa.pool.NullPool)
    counts = _counted(db)

    def work(s):
        s.execute(sa.text("UPDATE users SET level = 'expert' WHERE id = :u"), {"u": USER_A})
        if change == "invalidated":
            s.connection().invalidate()
        else:
            s.connection(bind_arguments={"bind": other})
    try:
        assert fb._transaction(db, tx._owned(work)) == (fb._FAILED, None)
    finally:
        other.dispose()
    assert counts["connect"] == 1
    assert rows(db, "SELECT level FROM users WHERE id = :u", u=USER_A)[0]["level"] != "expert"


def test_l13_a_hook_committing_out_of_contract_is_refused_but_not_undone(db):
    """Caractérisation de la LIMITE du modèle de confiance : un code qui
    committe lui-même la transaction (hors contrat) est refusé au scellé
    (statut IDLE) ; ce qu'il a committé ne peut pas être annulé."""
    def hook(s):
        s.execute(sa.text("INSERT INTO users (id, level) VALUES ('a1-hook', 'debutant')"))
        s.connection().connection.dbapi_connection.commit()
    try:
        assert fb._transaction(db, tx._owned(hook)) == (fb._FAILED, None)
        assert rows(db, "SELECT count(*) AS n FROM users WHERE id = 'a1-hook'")[0]["n"] == 1  # limite assumée
    finally:
        _purge_users(db)


# --------------------------------------------------------------------------
# Audit PR #261, B01 (R05) côté C / 2C : libération CONSTATÉE, jamais présumée
# --------------------------------------------------------------------------

def _touch(s):
    s.execute(sa.text("UPDATE users SET level = level WHERE id = :u"), {"u": USER_A})
    return "fait"


def _losing(engine, *, really_commit):
    """Confirmation du COMMIT perdue pour la PREMIÈRE unité du moteur
    (effectué réellement, ou jamais envoyé : transaction serveur restée
    ouverte tant que la connexion vit)."""
    lost = []

    def lose(conn):
        if not lost:
            lost.append("lost")
            if really_commit:
                conn.connection.dbapi_connection.commit()
            raise OSError("confirmation du COMMIT perdue")
    sa.event.listen(engine, "commit", lose)
    return lost


@pytest.mark.parametrize("case", ["committed", "commit_lost_neutralized", "commit_lost_unestablished",
                                  "committed_then_close_failed"])
def test_l11_l12_r05_the_release_reports_only_what_is_physically_established(db, monkeypatch, case):
    engine = unclosable_engine(db.url, pool=True)
    released = _releases(monkeypatch, fb)
    counts = _counted(engine)
    try:
        if case.startswith("commit_lost"):
            lost = _losing(engine, really_commit=True)
        if case == "commit_lost_unestablished":
            sa.event.listen(engine, "connect", lambda dbapi, record: setattr(dbapi, "refusals", NEVER), once=True)
        if case == "committed_then_close_failed":
            real_close = Session.close

            def failing_close(session):
                if tx._opening_of(session) is not None and not released:
                    raise OSError("fermeture de Session impossible")
                return real_close(session)
            monkeypatch.setattr(Session, "close", failing_close)
        status = fb._transaction(engine, tx._owned(_touch))
        first = counts["dbapi"][0]
        expected = {"committed": ((fb._COMMITTED, "fait"), tx._RELEASED),
                    "commit_lost_neutralized": ((fb._UNCERTAIN, "fait"), tx._NEUTRALIZED),
                    "commit_lost_unestablished": ((fb._UNCERTAIN, "fait"), tx._UNESTABLISHED),
                    "committed_then_close_failed": ((fb._COMMITTED, "fait"), tx._NEUTRALIZED)}[case]
        # Un COMMIT confirmé le reste ; un COMMIT incertain le reste (jamais un échec certain).
        assert (status, released) == (expected[0], [expected[1]])
        if case.startswith("commit_lost"):
            assert lost == ["lost"]
        if case == "commit_lost_unestablished":
            assert first.closed == 0  # constat honnête : la connexion physique est RÉELLEMENT restée ouverte
        else:
            assert (first.closed != 0) is (case != "committed")
        assert fb._transaction(engine, tx._owned(_touch)) == (fb._COMMITTED, "fait")
        # Jamais resservie après un doute, même non neutralisée (retirée du pool) ; réutilisée si saine.
        assert (counts["dbapi"][1] is first) is (case == "committed")
    finally:
        engine.dispose()
        Unclosable.release_all()


def test_l12_r05_an_unneutralized_uncertain_2c_commit_never_concludes_through_its_reread(db, clock, monkeypatch):
    """2C : après un COMMIT incertain, seule une relecture NON MUTANTE suit,
    sous les mêmes verrous. Suppression jamais committée (COMMIT jamais
    envoyé) ET neutralisation non établie (fermeture refusée, INJECTION
    signalée) : la transaction serveur RÉELLEMENT restée ouverte garde son
    verrou ; la relecture ne conclut rien (délai de verrou réel), aucune
    écriture ; une fois la connexion fermée pour de bon, la ligne est intacte."""
    proof, row = _due_rejected(db, clock)
    engine = unclosable_engine(db.url)
    released = _releases(monkeypatch, fb)
    try:
        sa.event.listen(engine, "connect", lambda dbapi, record: setattr(dbapi, "refusals", NEVER), once=True)
        lost = _losing(engine, really_commit=False)
        seen = _statements(engine)
        assert lb.purge_proof(engine, proof_id=proof.proof_id) == UNKNOWN_OUTCOME
        assert lost == ["lost"] and released[0] == tx._UNESTABLISHED
        assert [s for s in seen if s.startswith("DELETE")].__len__() == 1  # aucune nouvelle tentative
        assert proof_row(db, proof.proof_id) == row  # suppression jamais visible
    finally:
        engine.dispose()
        Unclosable.release_all()
    assert proof_row(db, proof.proof_id) == row  # le serveur a annulé la transaction restée ouverte


# --------------------------------------------------------------------------
# Audit PR #261, B02 (R04) : cohérence fermée du travail gardé et de sa relecture
# --------------------------------------------------------------------------

B02_CASES = {
    "observe_omitted": (True, {}),
    "observe_none": (True, {"observe": None}),
    "observe_historic_unguarded": (True, {"observe": fz.observe_proof}),
    "observe_unguarded_lambda": (True, {"observe": lambda s, proof_id: fz.observe_proof(s, proof_id=proof_id)}),
    "unguarded_work_guarded_observe": (False, {"observe": tx._owned(fz.observe_proof)}),
}


@pytest.mark.parametrize("case", list(B02_CASES))
def test_l14_l16_b02_an_incoherent_reread_is_refused_before_any_work_and_any_connection(db, case):
    guarded, kwargs = B02_CASES[case]
    calls = []
    work = (lambda s, proof_id: calls.append("work"))
    work = tx._owned(work) if guarded else work
    counts = _counted(db)
    for entry in (fb._run, fb._establish):
        with pytest.raises(TypeError):
            entry(db, work, uuid.uuid4(), **kwargs)
    assert calls == [] and counts["connect"] == counts["checkout"] == 0  # refus AVANT tout travail


@pytest.mark.parametrize("really_commit", [True, False])
def test_l14_b02_an_uncertain_commit_with_a_correctly_guarded_reread_is_unchanged(db, clock, units, really_commit):
    certified = _certified(db)
    clock.advance(seconds=1)
    seen, remove = _lose_commit(db, "INSERT INTO product_activity_events", really_commit=really_commit)
    try:
        outcome = lb.recover_certified_proof(db, proof_id=certified.proof_id)
    finally:
        remove()
    assert seen == ["lost"] and units.check() == 2  # écriture puis relecture, toutes deux ouvertes et qualifiées
    assert (outcome.outcome == lb.FINALIZED) is really_commit  # établie par la relecture gardée, jamais présumée
    assert proof_row(db, certified.proof_id)["status"] == ("recorded" if really_commit else "certified")


@pytest.mark.parametrize("entry", ["finalize_in_transaction", "expire_pending_in_transaction"])
def test_l14_b02_the_two_excluded_historic_entries_keep_their_unguarded_default_reread(db, monkeypatch, entry):
    opened = []
    real_open = fb._open
    monkeypatch.setattr(fb, "_open", lambda *a: opened.append(a) or real_open(*a))
    report = getattr(fb, entry)(db, proof_id=uuid.uuid4())
    assert report.state == fz.ABSENT and opened == []  # parcours historique non gardé, relecture par défaut
    assert fb._coherent(fz.finalize_certified_proof, None) and fb._coherent(fz.resolve_expired_pending_proof, None)


# --------------------------------------------------------------------------
# A1-L15 — lecture READ ONLY et coordination : inchangées
# --------------------------------------------------------------------------

def test_l15_the_read_only_sweeps_and_the_coordination_keep_their_own_guards(db, monkeypatch):
    opened, qualified = [], []
    monkeypatch.setattr(tx, "_qualify", lambda s: qualified.append(s))
    monkeypatch.setattr(fb, "_open", lambda *a: opened.append(a))
    seen = _statements(db)
    status, value = sweeps.read_only(db, lambda s, sink: s.execute(sa.text(
        "SELECT current_setting('transaction_read_only')")).scalar_one())
    assert (status, value) == (sweeps.ESTABLISHED, "on") and opened == qualified == []
    assert seen[:4] == list(sweeps.READ_ONLY_GUARDS) and QUALIFICATION not in seen
    assert sweeps._require_effective_transaction is tx._require_effective_transaction
    assert olock._INTRANS is tx._INTRANS == 2 and olock._require_engine is tx._require_engine


# --------------------------------------------------------------------------
# A1-L16 — R04 : carte nominative et exclusions transitives (sources hors tests)
# --------------------------------------------------------------------------

C_MODULE, BRIDGE_MODULE, TX_MODULE = ("core._activity_event_finalization", "core._activity_proof_bridge",
                                      "core._activity_transactions")
PROTECTED = {C_MODULE: "C", BRIDGE_MODULE: "B", TX_MODULE: "TX"}
SENSITIVE_C = {"finalize_in_transaction", "expire_pending_in_transaction", "_run", "_establish", "_transaction"}
GUARDED_CALLS = {"_run", "_transaction"}  # seules frontières C appelables, et seulement avec un travail _owned
# Carte nominative attendue (graphe nominal du dépôt, hors tests et docs).
EXPECTED_C = {
    "core/_activity_proof_lifecycle.py": {"_run", "_transaction"},
    "core/_activity_event_lifecycle.py": {"_transaction"},
    "core/_activity_participation_lifecycle.py": {"_transaction"},
    "core/_activity_campaign_lifecycle.py": {"_transaction"},
}
C_INTERNAL = {"_establish": {"_transaction"}, "_run": {"_establish"}, "finalize_in_transaction": {"_run"},
              "expire_pending_in_transaction": {"_run"}}
EXPECTED_TX = {
    "core/_activity_event_finalization.py": {"_NotOwned", "_bind", "_discard_unit", "_guarded", "_neutralize_unit",
                                             "_open", "_release", "_require_engine", "_seal"},
    "core/_activity_proof_bridge.py": {"_NEUTRALIZED", "_RELEASED", "_ROLLED_BACK", "_UNESTABLISHED", "_NotOwned",
                                       "_discard_unit",
                                       "_neutralize_unit", "_open", "_owned", "_release", "_require_engine", "_seal"},
    "core/_activity_proof_lifecycle.py": {"_INTRANS", "_owned", "_require_effective_transaction", "_require_engine"},
    "core/_activity_event_lifecycle.py": {"_owned", "_require_engine"},
    "core/_activity_participation_lifecycle.py": {"_owned", "_require_engine"},
    "core/_activity_campaign_lifecycle.py": {"_owned", "_require_engine"},
    "core/_activity_lifecycle_sweeps.py": {"_require_effective_transaction", "_require_engine"},
    "core/_activity_orchestrator.py": {"_require_engine"},
    "core/_activity_orchestrator_lock.py": {"_INTRANS", "_require_engine"},
}
TEXT_SUFFIXES = (".js", ".html", ".ts", ".json", ".sh", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".txt", ".md")
DYNAMIC = ("import_module", "__import__", "spec_from_file_location", "run_module", "run_path", "exec", "eval")


@functools.lru_cache(maxsize=1)
def _read_sources() -> tuple:
    found = []
    for directory, subdirectories, files in os.walk(REPO_ROOT):
        relative = pathlib.Path(directory).relative_to(REPO_ROOT)
        if relative.parts[:1] in (("tests",), ("docs",), (".git",)):
            subdirectories[:] = []
            continue
        subdirectories[:] = sorted(d for d in subdirectories if d not in ("__pycache__", "node_modules", ".git"))
        for name in sorted(files):
            path = pathlib.Path(directory) / name
            if path.suffix == ".py" or path.suffix in TEXT_SUFFIXES:
                found.append((path.relative_to(REPO_ROOT).as_posix(),
                              path.read_text(encoding="utf-8", errors="ignore")))
    return tuple(found)


def _sources() -> dict:
    """Sources hors tests et docs (copie neuve : les fixtures négatives la mutent)."""
    return dict(_read_sources())


def _module_of(path) -> str:
    return path[:-3].replace("/", ".")


def _analyze(sources: dict) -> dict:
    """Carte nominative : imports, alias, références, appels gardés ou non,
    chargements dynamiques, mentions textuelles. Rend {"refs", "tx", "unguarded",
    "dynamic", "text"}."""
    refs, tx_names, unguarded, dynamic, text = {}, {}, [], [], []
    for path, source in sources.items():
        if not path.endswith(".py"):
            for name in (C_MODULE, BRIDGE_MODULE, TX_MODULE, "_activity_event_finalization", "_activity_proof_bridge",
                         "finalize_in_transaction", "expire_pending_in_transaction", "run_with_proof_certification"):
                if name in source:
                    text.append((path, name))
            continue
        tree = ast.parse(source)
        own = _module_of(path)
        modules, names = {}, {}  # alias -> module protégé ; nom -> (module, attribut)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in PROTECTED:
                        modules[alias.asname or alias.name] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    full = f"{node.module}.{alias.name}"
                    if full in PROTECTED:
                        modules[alias.asname or alias.name] = full
                    elif node.module in PROTECTED:
                        names[alias.asname or alias.name] = (node.module, alias.name)
                        if node.module == TX_MODULE:
                            tx_names.setdefault(path, set()).add(alias.name)
                        else:
                            refs.setdefault(path, set()).add((PROTECTED[node.module], alias.name))
        if own in PROTECTED:
            names.update({n.name: (own, n.name) for n in tree.body if isinstance(n, ast.FunctionDef)})

        def target(expr):
            if isinstance(expr, ast.Attribute):
                base = expr.value
                if isinstance(base, ast.Name) and base.id in modules:
                    return modules[base.id], expr.attr
                dotted = ast.unparse(base)
                if dotted in PROTECTED:
                    return dotted, expr.attr
            if isinstance(expr, ast.Name) and expr.id in names:
                return names[expr.id]
            return None

        def guarded_work(expr):
            return (isinstance(expr, ast.Call) and target(expr.func) == (TX_MODULE, "_owned")) or (
                isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "_owned"
                and names.get("_owned") == (TX_MODULE, "_owned"))

        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and n.body
                      and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                hit = target(node.func)
                function = node.func.id if isinstance(node.func, ast.Name) else (
                    node.func.attr if isinstance(node.func, ast.Attribute) else "")
                if function in DYNAMIC or (function == "getattr" and node.args and (
                        target(ast.Attribute(value=node.args[0], attr="_")) or ast.unparse(node.args[0]) in modules)):
                    dynamic.append((path, ast.unparse(node)[:80]))
                if hit and hit[0] == C_MODULE and hit[1] in SENSITIVE_C:
                    called.add(id(node.func))
                    if own == C_MODULE:
                        continue  # chaîne interne, vérifiée par C_INTERNAL
                    work = node.args[1] if len(node.args) > 1 else None
                    observe = [k.value for k in node.keywords if k.arg == "observe"]
                    # _run : relecture gardée EXPLICITE et unique obligatoire (omise, None, non gardée, passée
                    # par **kwargs ou en position : violation) ; _transaction : aucune relecture.
                    closed_observe = (len(observe) == 1 and guarded_work(observe[0]) and len(node.args) <= 3
                                      and all(k.arg is not None for k in node.keywords)) if hit[1] == "_run" else (
                        observe == [] and len(node.args) == 2 and not node.keywords)
                    if hit[1] not in GUARDED_CALLS or not guarded_work(work) or not closed_observe:
                        unguarded.append((path, hit[1], ast.unparse(node)[:80]))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                for name in (C_MODULE, BRIDGE_MODULE, TX_MODULE):
                    if name in node.value and own not in PROTECTED:
                        dynamic.append((path, node.value[:80]))
        for node in ast.walk(tree):
            hit = target(node) if isinstance(node, (ast.Attribute, ast.Name)) else None
            if hit is None or hit[0] == TX_MODULE:
                continue
            if hit[0] == BRIDGE_MODULE and own != BRIDGE_MODULE:
                refs.setdefault(path, set()).add(("B", hit[1]))
            elif hit[0] == C_MODULE and hit[1] in SENSITIVE_C:
                if own == C_MODULE:
                    continue
                refs.setdefault(path, set()).add(("C", hit[1]))
                if id(node) not in called and isinstance(node, ast.Attribute):
                    unguarded.append((path, hit[1], "référence hors appel (alias, callback)"))
        for name, alias in modules.items():
            if alias == BRIDGE_MODULE:
                refs.setdefault(path, set()).add(("B", "module"))
    return {"refs": refs, "tx": tx_names, "unguarded": unguarded, "dynamic": dynamic, "text": text}


def _c_internal_graph(source) -> dict:
    """Graphe interne de C : toute fonction de premier niveau qui appelle
    une frontière sensible ; chaque appel interne de _transaction transmet
    le caractère gardé par _bind (jamais un travail brut ni un lambda)."""
    graph = {}
    for function in ast.parse(source).body:
        if not isinstance(function, ast.FunctionDef):
            continue
        callees = set()
        for call in ast.walk(function):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in SENSITIVE_C:
                callees.add(call.func.id)
                if call.func.id == "_transaction" and function.name != "_transaction" and not (
                        len(call.args) > 1 and isinstance(call.args[1], ast.Call)
                        and isinstance(call.args[1].func, ast.Name) and call.args[1].func.id == "_bind"):
                    callees.add("<transaction sans _bind>")
        if callees:
            graph[function.name] = callees
    return graph


def _violations(sources) -> list:
    report = _analyze(sources)
    problems = []
    refs = {path: {attr for kind, attr in found if kind == "C"} for path, found in report["refs"].items()}
    refs = {path: found for path, found in refs.items() if found}
    if refs != EXPECTED_C:
        problems.append(("carte C", refs))
    bridge = sorted(path for path, found in report["refs"].items() if any(kind == "B" for kind, _ in found))
    if bridge:
        problems.append(("appelant du pont B", bridge))
    if report["tx"] != EXPECTED_TX:
        problems.append(("gardes", report["tx"]))
    if report["unguarded"]:
        problems.append(("appel non gardé", report["unguarded"]))
    if report["dynamic"]:
        problems.append(("chargement dynamique", report["dynamic"]))
    if report["text"]:
        problems.append(("mention hors Python", report["text"]))
    if _c_internal_graph(sources["core/_activity_event_finalization.py"]) != C_INTERNAL:
        problems.append(("chaîne interne C", _c_internal_graph(sources["core/_activity_event_finalization.py"])))
    return problems


def test_l16_the_nominal_graph_matches_the_nominative_map_exactly():
    sources = _sources()
    assert _violations(sources) == []
    report = _analyze(sources)
    # Les deux entrées historiques exclues : aucun appelant hors de leur propre module.
    assert not [p for p, found in report["refs"].items()
                if {("C", "finalize_in_transaction"), ("C", "expire_pending_in_transaction")} & found]


NEGATIVE_FIXTURES = {
    "alias_finalize": ("api.py", "\nfrom core._activity_event_finalization import finalize_in_transaction as fit\n"),
    "alias_expire": ("api.py", "\nfrom core import _activity_event_finalization as fb2\n"
                               "fb2.expire_pending_in_transaction(None, proof_id=None)\n"),
    "unguarded_transaction_in_whitelisted": (
        "core/_activity_event_lifecycle.py",
        "\ndef _x(engine):\n    return finalization_boundary._transaction(engine, lambda db: None)\n"),
    "unguarded_run_in_whitelisted": (
        "core/_activity_proof_lifecycle.py",
        "\ndef _x(engine, proof_id):\n    return finalization_boundary._run(engine, finalization.observe_proof, "
        "proof_id)\n"),
    "unguarded_observe_in_whitelisted": (
        "core/_activity_proof_lifecycle.py",
        "\ndef _x(engine, w, proof_id):\n    return finalization_boundary._run(engine, _owned(w), proof_id, "
        "observe=finalization.observe_proof)\n"),
    "establish_from_whitelisted": (
        "core/_activity_campaign_lifecycle.py",
        "\ndef _x(engine, w, i):\n    return finalization_boundary._establish(engine, _owned(w), i)\n"),
    "indirect_alias_callback": (
        "core/_activity_participation_lifecycle.py",
        "\ndef _x(engine, w):\n    run = finalization_boundary._transaction\n    return run(engine, w)\n"),
    "getattr_dynamic": ("core/_activity_event_lifecycle.py",
                        "\ndef _x():\n    return getattr(finalization_boundary, '_run')\n"),
    "import_module_dynamic": ("core/evaluation_worker.py",
                              "\nimport importlib\nimportlib.import_module('core._activity_event_finalization')\n"),
    "bridge_caller": ("api.py", "\nfrom core import _activity_proof_bridge\n"),
    "new_guard_importer": ("core/evaluation_worker.py", "\nfrom core._activity_transactions import _open\n"),
    "text_reference": ("scripts/a1_fixture.sh", "python -c 'import core._activity_event_finalization'\n"),
    "internal_chain_bypass": ("core/_activity_event_finalization.py",
                              "\ndef _y(engine, w):\n    return _transaction(engine, _bind(w))\n"),
    "establish_without_bind": ("core/_activity_event_finalization.py", None),
    "establish_with_lambda": ("core/_activity_event_finalization.py", None),
    # B02 (audit) : relecture omise, None, non gardée, contournée, ou retirée de l'appelant nominal.
    "guarded_run_observe_omitted": (
        "core/_activity_proof_lifecycle.py",
        "\ndef _x(engine, w, proof_id):\n    return finalization_boundary._run(engine, _owned(w), proof_id)\n"),
    "guarded_run_observe_none": (
        "core/_activity_proof_lifecycle.py",
        "\ndef _x(engine, w, proof_id):\n    return finalization_boundary._run(engine, _owned(w), proof_id, "
        "observe=None)\n"),
    "guarded_run_observe_unguarded_lambda": (
        "core/_activity_proof_lifecycle.py",
        "\ndef _x(engine, w, proof_id):\n    return finalization_boundary._run(engine, _owned(w), proof_id, "
        "observe=lambda db, proof_id: finalization.observe_proof(db, proof_id=proof_id))\n"),
    "guarded_run_observe_via_kwargs": (
        "core/_activity_proof_lifecycle.py",
        "\ndef _x(engine, w, proof_id, **k):\n    return finalization_boundary._run(engine, _owned(w), proof_id, "
        "**k)\n"),
    "guarded_run_from_other_whitelisted_module": (
        "core/_activity_event_lifecycle.py",
        "\ndef _x(engine, w, proof_id):\n    return finalization_boundary._run(engine, _owned(w), proof_id, "
        "observe=_owned(w))\n"),
    "transaction_with_extra_argument": (
        "core/_activity_campaign_lifecycle.py",
        "\ndef _x(engine, w):\n    return finalization_boundary._transaction(engine, _owned(w), w)\n"),
    "nominal_caller_observe_removed": ("core/_activity_proof_lifecycle.py", None),
}


@pytest.mark.parametrize("fixture", list(NEGATIVE_FIXTURES))
def test_l16_each_mutated_fixture_is_detected_even_from_a_whitelisted_module(fixture):
    sources = _sources()
    path, addition = NEGATIVE_FIXTURES[fixture]
    if fixture == "nominal_caller_observe_removed":  # suppression du SEUL observe=_owned(...) de l'appelant nominal
        nominal = ("finalization_boundary._run(engine, _owned(work), proof_id,\n"
                   "                                        observe=_owned(finalization.observe_proof))")
        assert sources[path].count(nominal) == 1
        sources[path] = sources[path].replace(nominal, "finalization_boundary._run(engine, _owned(work), proof_id)")
    elif addition is None:
        replacement = {"establish_without_bind": "_transaction(engine, work)",
                       "establish_with_lambda": "_transaction(engine, lambda db: work(db, proof_id=proof_id))"}
        sources[path] = sources[path].replace("_transaction(engine, _bind(work, proof_id=proof_id))",
                                              replacement[fixture])
        assert sources[path] != _sources()[path]
    else:
        sources[path] = sources.get(path, "") + addition
    problems = _violations(sources)
    assert problems != [], fixture  # le contrôle échoue sur la fixture mutée
    expected = {"guarded_run_observe_omitted": "appel non gardé", "guarded_run_observe_none": "appel non gardé",
                "guarded_run_observe_unguarded_lambda": "appel non gardé",
                "guarded_run_observe_via_kwargs": "appel non gardé",
                "transaction_with_extra_argument": "appel non gardé",
                "nominal_caller_observe_removed": "appel non gardé",
                "guarded_run_from_other_whitelisted_module": "carte C"}.get(fixture)
    if expected is not None:  # B02 : détecté pour la BONNE raison
        assert expected in [kind for kind, _ in problems], (fixture, problems)


PROBE = r'''
import json, socket, sys
socket.socket.connect = lambda self, address: (_ for _ in ()).throw(OSError("réseau interdit"))
import importlib
for name in sys.argv[1:]:
    importlib.import_module(name)
loaded = sorted(n for n in sys.modules if n in ("core._activity_event_finalization", "core._activity_proof_bridge",
                "core._activity_transactions") or n.startswith("core.product_analytics")
                or n.startswith("core._activity_"))
print(json.dumps({"loaded": loaded}))
'''


@pytest.mark.parametrize("entry", ["api", "core.evaluation_worker", "scripts.run_evaluation_worker"])
def test_l16_the_real_api_and_worker_entries_never_load_analytics_whatever_the_environment(entry):
    for environment in ({}, {"ORYX_PRODUCT_ANALYTICS": "1", "ORYX_V0_T08_ENABLED": "1", "ORYX_ACTIVITY_PROOFS": "1",
                             "ORYX_EVENT_FINALIZATION": "1", "ORYX_F2_ENABLED": "1", "ORYX_ACTIVITY_LIFECYCLE": "1",
                             "ORYX_ACTIVITY_ORCHESTRATOR": "1", "ORYX_A1": "1"}):
        out = subprocess.run([sys.executable, "-c", PROBE, entry], cwd=REPO_ROOT, capture_output=True, text=True,
                             env=_clean_env(environment), timeout=120)
        assert out.returncode == 0, out.stderr[-2000:]
        assert json.loads(out.stdout.strip().splitlines()[-1])["loaded"] == [], (entry, environment)


# --------------------------------------------------------------------------
# A1-L17 — caractérisation SYNTHÉTIQUE du domaine de verrouillage (non preuve Q4)
# --------------------------------------------------------------------------

L17_NAMESPACE = 0x41314C17  # espace deux-int frais : ni clés bigint K, ni coordination 2C
L17_KEY = 1717


def _free(engine) -> bool:
    return rows(engine, "SELECT count(*) AS n FROM pg_locks WHERE locktype = 'advisory' AND classid = :c "
                        "AND objid = :o AND objsubid = 2", c=L17_NAMESPACE, o=L17_KEY)[0]["n"] == 0


def _try(connection) -> bool:
    return connection.execute(sa.text("SELECT pg_try_advisory_xact_lock(:c, :o)"),
                              {"c": L17_NAMESPACE, "o": L17_KEY}).scalar_one()


def _challenge(first, second) -> list:
    """A prend, B tente sans attendre, A relâche, B prend ; deux connexions
    physiques distinctes (backends distincts vérifiés)."""
    observed = []
    with first.connect() as a, second.connect() as b:
        assert a.exec_driver_sql("SELECT pg_backend_pid()").scalar_one() != b.exec_driver_sql(
            "SELECT pg_backend_pid()").scalar_one()
        a.rollback(), b.rollback()
        observed.append(_try(a))
        observed.append(_try(b))  # conflit attendu si même domaine
        a.rollback()
        observed.append(_try(b))
        b.rollback()
    return observed


def test_l17_synthetic_lock_domain_characterization_positive_and_negative(db, pg_url):  # noqa: F811
    assert L17_NAMESPACE != olock.ORCHESTRATOR_LOCK_NAMESPACE
    one = sa.create_engine(db.url, poolclass=sa.pool.NullPool)
    two = sa.create_engine(db.url, poolclass=sa.pool.NullPool)  # moteur DISTINCT, même base
    try:
        assert _free(db)
        assert _challenge(one, two) == [True, False, True]  # même domaine : conflit constaté
        assert _challenge(two, one) == [True, False, True]  # sens inverse
        assert _free(db)  # aucune fuite
    finally:
        one.dispose(), two.dispose()
    # Contrôle négatif : base RÉELLEMENT séparée (même serveur jetable) : aucun conflit, preuve refusée.
    other_name = f"{db.url.database[:-5]}_a1l17_test"
    admin = sa.create_engine(db.url, poolclass=sa.pool.NullPool, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            if not conn.execute(sa.text("SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user"
                                        )).scalar_one():
                pytest.skip("contrôle négatif L17 non exécutable : aucun droit CREATEDB (transfert B4)")
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{other_name}"')
            conn.exec_driver_sql(f'CREATE DATABASE "{other_name}"')
        separate = sa.create_engine(db.url.set(database=other_name), poolclass=sa.pool.NullPool)
        try:
            assert _challenge(one, separate) == [True, True, True]  # B ne voit pas le conflit : domaine distinct
        finally:
            separate.dispose()
    finally:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{other_name}"')
        admin.dispose()
    # Synthétique : ne prouve que le domaine de CES connexions À CET INSTANT ; ni URL, PID, OID, nom de base,
    # ni réussite ponctuelle ne prouvent les routages futurs (A1-T05 ; B4 / Q1 / Q3 / Q4).
