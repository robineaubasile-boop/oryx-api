"""V0-T08/A3 — protocole fermé des écrivains JSON et protection des parents
logiques : oracles locaux A3-L01 à A3-L09 de la spécification technique
locale T08/A3 V1.2 (figée le 10 décembre 2026), contre un VRAI PostgreSQL
jetable (16 et 18 en CI). Dossier : docs/v0_t08_a3.md.

Aucun symbole de production n'est modifié par ce lot : ces essais ÉPROUVENT
les protections existantes au SHA A2 (cc9ecb97c7a4ec78116d415293988e94289d7f54).

Conventions (voir le dossier, section D) :
- ÉCRIVAIN PROTOCOLAIRE SYNTHÉTIQUE : session SQL de banc qui applique le
  protocole (P S puis C S, relecture fraîche des parents, puis INSERT ou
  UPDATE de E) avec l'ADMISSIBILITÉ MÉTIER NEUTRALISÉE (étiquette
  « neutralisée ») pour isoler le conflit de verrous ; jamais un écrivain
  autorisé ni un symbole de production ;
- VARIANTE DÉGRADÉE : le même écrivain sans P S / C S (ou sans validateur
  de révision) ; elle reproduit la violation et l'oracle d'orphelin DOIT la
  détecter dans la base jetable ; aucune dégradation dans le code de
  production ;
- FIXTURE PRIVILÉGIÉE : montage SQL direct (identité du banc) des documents
  JSON seuls, des raccourcissements hérités et des injections de
  dépendance ; jamais un écrivain autorisé ;
- BARRIÈRE : rendez-vous de banc autour d'un point de service
  (monkeypatch de test), corroboré par l'observation SERVEUR
  (pg_blocking_pids, verrou de tuple de la relation attendue) depuis une
  connexion d'observation indépendante ; aucun verdict fondé sur un délai ;
- RÔLES SYNTHÉTIQUES : rôles NOLOGIN créés puis supprimés dans le serveur
  jetable (SET ROLE dans une transaction du banc) ; ils éprouvent la
  méthode locale et n'établissent AUCUN droit de production (L11, Q1/Q4).

Les traces publiées (préfixe « A3-TRACE| ») ne contiennent aucun
identifiant, aucune valeur de document ni secret : étiquettes, relations,
issues, versions et durées seulement.
"""
import ast
import json
import re
import threading
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core import _activity_campaign_lifecycle as cb
from core import _activity_event_lifecycle as eb
from core import _activity_lifecycle_sweeps as sweeps
from core import _activity_participation_lifecycle as sb
from core import _activity_proof_lifecycle as pb
from core.product_analytics import campaign_lifecycle as cl
from core.product_analytics import common
from core.product_analytics import events as pe
from core.product_analytics import finalization as fz
from core.product_analytics import participation_lifecycle as pl
from core.product_analytics import proofs
from core.product_analytics import retention
from core.product_analytics.common import InvalidRetentionScopes, RetentionRevisionRefused
from tests.activity_proof_support import (
    ATTRIBUTIONS,
    EVENTS,
    REGISTRY,
    Background,
    Holder,
    committed,
    rows,
    utc,
)
from tests.pg_guard import assert_disposable_connection
from tests.test_activity_campaign_lifecycle import _deadline as _campaign_deadline
from tests.test_activity_campaign_lifecycle import _empty_expired, _outsider_event
from tests.test_activity_event_finalization import (  # noqa: F401 — fixtures engine, db, clock
    USER_A,
    USER_B,
    _certified,
    _wait,
    clock,
    db,
    engine,
    finalize,
)
from tests.test_activity_event_lifecycle import _certified_event, _event, _historical, _lose_commit, _shorten
from tests.test_activity_participation_lifecycle import _expire_campaign, _two_campaigns, _withdraw
from tests.test_migration_0002_analysis_sessions import REPO_ROOT
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

P, C, H, L = ("product_campaign_participants", "product_campaigns", "product_campaign_cohorts",
              "product_cohort_seats")
V, I = "product_activity_sessions", "product_activity_session_interactions"
ALL_TABLES = (C, H, L, P, V, I, REGISTRY, ATTRIBUTIONS, EVENTS)
WRITER_APP, OBSERVER_APP = "v0-a3-writer", "v0-a3-observer"
TRACE = "A3-TRACE| "
DOC_VERSION = retention.RETENTION_SCOPES_VERSION


# --------------------------------------------------------------------------
# 0. Outils : images indépendantes, observateur serveur, barrières, oracles
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def actors(pg_url):  # noqa: F811
    """Connexions INDÉPENDANTES de l'écrivain synthétique et de
    l'observateur (application_name distincts, NullPool)."""
    writer = sa.create_engine(pg_url, poolclass=sa.pool.NullPool, connect_args={"application_name": WRITER_APP})
    observer = sa.create_engine(pg_url, poolclass=sa.pool.NullPool, connect_args={"application_name": OBSERVER_APP})
    yield SimpleNamespace(writer=writer, observer=observer)
    writer.dispose()
    observer.dispose()


def image(engine) -> dict:
    """Images COMMITTÉES de toutes les tables analytics (xmin compris), lues
    depuis une connexion indépendante."""
    return {table: rows(engine, f"SELECT t.*, t.xmin::text AS xmin FROM {table} t ORDER BY t::text")
            for table in ALL_TABLES}


def without(world: dict, *tables) -> dict:
    return {table: content for table, content in world.items() if table not in tables}


def _publish(capsys, name, text):
    with capsys.disabled():
        print()
        for line in str(text).splitlines():
            print(f"{TRACE}{name} {line}")


def server_version(engine) -> str:
    return rows(engine, "SELECT current_setting('server_version') AS v")[0]["v"]


def backend_pid(session) -> int:
    """PID serveur de la connexion de `session`, sans aucune instruction SQL."""
    return session.connection().connection.dbapi_connection.get_backend_pid()


def wait_state(observer, pid) -> dict:
    """Attente observée CÔTÉ SERVEUR : bloqueurs, type d'attente, relations
    des verrous de tuple tenus par `pid` (rang de l'attente sur une ligne)."""
    found = rows(observer, """
        SELECT a.wait_event_type, a.wait_event, pg_blocking_pids(a.pid) AS blockers,
               (SELECT array_agg(DISTINCT c.relname::text ORDER BY c.relname::text)
                  FROM pg_locks l JOIN pg_class c ON c.oid = l.relation
                 WHERE l.pid = a.pid AND l.locktype = 'tuple') AS tuple_relations
          FROM pg_stat_activity a WHERE a.pid = :p""", p=pid)
    return found[0] if found else {"blockers": [], "tuple_relations": None, "wait_event_type": None}


def await_blocked(observer, waiter_pid, holder_pid, relation) -> dict:
    """Rendez-vous : `waiter_pid` est bloqué PAR `holder_pid` sur une ligne de
    `relation` (constat serveur, jamais un délai)."""
    def blocked():
        state = wait_state(observer, waiter_pid)
        return holder_pid in (state["blockers"] or []) and relation in (state["tuple_relations"] or [])
    _wait(blocked, f"attente serveur sur {relation} non observée")
    state = wait_state(observer, waiter_pid)
    assert state["wait_event_type"] == "Lock", state
    return state


class Barrier:
    """Barrière de BANC autour d'un point de service : signale l'arrivée,
    retient le service jusqu'à release(), puis l'exécute ; `fail_after` :
    panne injectée APRÈS l'effet réel (rollback de toute l'unité)."""

    def __init__(self, *, fail_after=False):
        self.reached, self.released = threading.Event(), threading.Event()
        self.fail_after, self.pid, self.calls = fail_after, None, 0

    def around(self, real):
        def at_barrier(db, *args, **kwargs):
            self.calls += 1
            self.pid = backend_pid(db)
            self.reached.set()
            assert self.released.wait(30), "barrière jamais relâchée"
            result = real(db, *args, **kwargs)
            if self.fail_after:
                raise RuntimeError("panne injectée après l'effet (banc)")
            return result
        return at_barrier

    def wait(self):
        assert self.reached.wait(30), "point de service jamais atteint"
        return self.pid

    def release(self):
        self.released.set()


class PidAt:
    """Capture le PID de l'unité de service au premier appel d'un point (sans SQL)."""

    def __init__(self, real, predicate=lambda *a, **k: True):
        self.real, self.predicate, self.pid = real, predicate, None
        self.seen = threading.Event()

    def __call__(self, db, *args, **kwargs):
        if self.pid is None and self.predicate(*args, **kwargs):
            self.pid = backend_pid(db)
            self.seen.set()
        return self.real(db, *args, **kwargs)

    def wait(self):
        assert self.seen.wait(30), "unité de service jamais démarrée"
        return self.pid


class Calls:
    """Espion : appels et résultats d'une fonction de service."""

    def __init__(self, real):
        self.real, self.results = real, []

    def __call__(self, *args, **kwargs):
        result = self.real(*args, **kwargs)
        self.results.append(result)
        return result


def _scope_targets(document):
    """Campagnes désignées par un document lisible (lecture limitée), ou None."""
    return retention.lenient_campaigns(document)


def campaign_orphans(engine) -> list:
    """ORACLE (K3) : références JSON vers une campagne absente."""
    campaigns = {r["id"] for r in rows(engine, f"SELECT id FROM {C}")}
    found = []
    for event in rows(engine, f"SELECT id, retention_scopes FROM {EVENTS} ORDER BY id"):
        targets = _scope_targets(event["retention_scopes"]) or set()
        found += [(event["id"], target) for target in sorted(targets, key=str) if target not in campaigns]
    return found


def participation_orphans(engine) -> list:
    """ORACLE (S2) : références JSON (campagne, utilisateur de E) sans participation."""
    couples = {(r["campaign_id"], r["user_id"]) for r in rows(engine, f"SELECT campaign_id, user_id FROM {P}")}
    found = []
    for event in rows(engine, f"SELECT id, user_id, retention_scopes FROM {EVENTS} ORDER BY id"):
        targets = _scope_targets(event["retention_scopes"]) or set()
        found += [(event["id"], target) for target in sorted(targets, key=str)
                  if (target, event["user_id"]) not in couples]
    return found


def _campaign_row(engine, campaign_id):
    [row] = rows(engine, f"SELECT * FROM {C} WHERE id = :c", c=campaign_id)
    return SimpleNamespace(**row)


def canonical_document(engine, campaign_ids, occurred_at) -> dict:
    """Document canonique (constructeur historique) des finalités maximales."""
    scopes = [retention.campaign_scope(_campaign_row(engine, c), utc(occurred_at)) for c in campaign_ids]
    return retention.build_retention_document(scopes)


def _bounds(document):
    return retention.retention_bounds(retention.parse_retention_scopes(document))


_EVENT_COLUMNS = []


def _event_columns(engine) -> list:
    if not _EVENT_COLUMNS:
        _EVENT_COLUMNS.extend(r["c"] for r in rows(engine, """
            SELECT column_name AS c FROM information_schema.columns
             WHERE table_schema = 'public' AND table_name = :t ORDER BY ordinal_position""", t=EVENTS))
    return list(_EVENT_COLUMNS)


def _insert_like(conn, template_id, *, event_id, document, user_id=None, bounds=None):
    """INSERT synthétique de E copié d'un modèle (identité, clé et document
    remplacés) ; colonnes de conservation égales aux bornes du document
    lorsqu'il est lisible, sinon `bounds`."""
    columns = _event_columns(conn.engine) if hasattr(conn, "engine") else _EVENT_COLUMNS
    if bounds is None:
        bounds = _bounds(document)
    replaced = {"id": ":id", "idempotency_key": ":key", "retention_scopes": "CAST(:doc AS jsonb)",
                "next_scope_expires_at": ":next", "purge_after_at": ":last", "visit_id": ":visit"}
    if user_id is not None:
        replaced["user_id"] = ":user"
    select_list = ", ".join(replaced.get(c, c) for c in columns)
    params = {"id": event_id, "key": uuid.uuid4(), "doc": json.dumps(document), "next": bounds[0],
              "last": bounds[1], "visit": uuid.uuid4(), "template": template_id}
    if user_id is not None:
        params["user"] = user_id
    return conn.execute(sa.text(f"INSERT INTO {EVENTS} ({', '.join(columns)}) SELECT {select_list} "
                                f"FROM {EVENTS} WHERE id = :template"), params).rowcount


def privileged(db, statement, **params):
    """FIXTURE PRIVILÉGIÉE (identité du banc, transaction committée)."""
    with db.begin() as conn:
        return conn.execute(sa.text(statement), params)


def privileged_insert(db, template_id, **kwargs):
    _event_columns(db)
    with db.begin() as conn:
        assert _insert_like(conn, template_id, **kwargs) == 1


class ProtocolWriter:
    """ÉCRIVAIN PROTOCOLAIRE SYNTHÉTIQUE (admissibilité métier NEUTRALISÉE) :
    plan indicatif sans verrou, puis P S (si `participation`) → C S →
    relecture fraîche des parents → INSERT (mode « insert ») ou révision
    par le validateur historique puis UPDATE (mode « update ») → COMMIT ou
    ROLLBACK selon `outcome`. `protect=False` : VARIANTE DÉGRADÉE (aucun
    verrou de parent, aucun validateur). `role` : SET ROLE local (rôle
    synthétique). Rapport : `verdict` parmi written / refused_parent_absent
    / refused_revision / permission_denied ; `pid`."""

    def __init__(self, engine, *, campaign_id, user_id, template_id, mode="insert", protect=True, role=None,
                 participation=True, event_id=None, document=None, outcome="commit"):
        self.engine, self.campaign_id, self.user_id = engine, campaign_id, user_id
        self.template_id, self.mode, self.protect, self.role = template_id, mode, protect, role
        self.participation, self.outcome = participation, outcome
        self.event_id = event_id or uuid.uuid4()
        self.document = document
        self.plan = None
        self.verdict = self.pid = None
        self.started = threading.Event()
        self.session = None

    def indicative_plan(self):
        """Plan INDICATIF antérieur (lecture sans verrou, transaction séparée)."""
        self.plan = {
            "participation": bool(rows(self.engine, f"SELECT 1 FROM {P} WHERE campaign_id = :c AND user_id = :u",
                                       c=self.campaign_id, u=self.user_id)),
            "campaign": bool(rows(self.engine, f"SELECT 1 FROM {C} WHERE id = :c", c=self.campaign_id))}
        return self.plan

    def _locked_parents(self, s) -> bool:
        if self.participation:
            found = s.execute(sa.text(f"SELECT campaign_id FROM {P} WHERE campaign_id = :c AND user_id = :u "
                                      "FOR SHARE"), {"c": self.campaign_id, "u": self.user_id}).first()
            if found is None:
                return False
        return s.execute(sa.text(f"SELECT id FROM {C} WHERE id = :c FOR SHARE"),
                         {"c": self.campaign_id}).first() is not None

    def steps(self, s):
        """Étapes jusqu'à l'effet (sans COMMIT) : rend le verdict."""
        self.session = s
        self.pid = backend_pid(s)
        s.execute(sa.text("SET LOCAL lock_timeout = '20s'"))
        if self.role is not None:
            s.execute(sa.text(f"SET LOCAL ROLE {self.role}"))
        self.started.set()
        try:
            if self.protect and not self._locked_parents(s):
                return "refused_parent_absent"  # relecture fraîche : parent disparu, aucun DML
            if self.mode == "insert":
                _insert_like(s.connection(), self.template_id, event_id=self.event_id, document=self.document,
                             user_id=self.user_id)
                return "written"
            [current] = s.execute(sa.text(f"SELECT retention_scopes FROM {EVENTS} WHERE id = :i"),
                                  {"i": self.template_id}).scalars().all()
            if self.protect:
                try:
                    retention.validate_scope_revision(current, self.document)
                except RetentionRevisionRefused:
                    return "refused_revision"  # ajout rétroactif : toujours refusé
            last = _bounds(self.document)
            s.execute(sa.text(f"UPDATE {EVENTS} SET retention_scopes = CAST(:d AS jsonb), "
                              "next_scope_expires_at = :n, purge_after_at = :l WHERE id = :i"),
                      {"d": json.dumps(self.document), "n": last[0], "l": last[1], "i": self.template_id})
            return "written"
        except sa.exc.ProgrammingError as exc:
            if getattr(exc.orig, "pgcode", None) == "42501":
                return "permission_denied"
            raise

    def run(self):
        _event_columns(self.engine)
        with Session(bind=self.engine, autoflush=False) as s:
            self.verdict = self.steps(s)
            if self.verdict == "written" and self.outcome == "commit":
                s.commit()
            else:
                s.rollback()
        return self.verdict


def _hold_writer(writer: ProtocolWriter) -> Holder:
    """Écrivain PREMIER : effets et verrous gardés jusqu'à commit()/rollback()."""
    _event_columns(writer.engine)
    holder = Holder(writer.engine)
    writer.verdict = writer.steps(holder.db)
    return holder


# --------------------------------------------------------------------------
# Montages JSON seuls (FIXTURES PRIVILÉGIÉES et vrais services 2A/2B/2C)
# --------------------------------------------------------------------------

def s2_json_only(db, clock):
    """S2 : P(A, USER_A) échue, R/A absentes, une visite ; E de USER_A
    (vrai record_event) rattaché à B seulement. Rend (A, B, modèle)."""
    a, b, _ = _two_campaigns(db, clock)
    _withdraw(db, a)  # l'événement suivant n'est rattaché qu'à B
    template = _historical_event(db)
    _expire_campaign(db, clock, a)
    return a, b, template


def _historical_event(db):
    from tests.test_activity_event_lifecycle import _record
    return _record(db, USER_A, event_type="coach_used", surface="coach", source="client_signal")


def k3_json_only(db, clock):
    """K3 : campagne A terminale échue SANS dépendance physique ; E de USER_B
    (autre utilisateur, jamais inscrit à A) rattaché à sa campagne B. Rend
    (A, B, modèle)."""
    a = _empty_expired(db, clock)
    b, template, _ = _outsider_event(db, clock)
    clock.set(_campaign_deadline(db, a))
    return a, b, template


def _occurred(db, event_id):
    return _event(db, event_id)["occurred_at"]


def s2_purge(db, campaign_id, user=USER_A):
    return sb.purge_participation(db, campaign_id=campaign_id, user_id=user)


def k3_purge(db, campaign_id):
    return cb.purge_campaign(db, campaign_id=campaign_id)


S2_BLOCKED = sb.PurgeOutcome(sb.BLOCKED, pl.EVENT_SCOPE_REMAINING)
S2_INCOHERENT = sb.PurgeOutcome(sb.CONFLICT, pl.RETENTION_INCOHERENT)
S2_CHANGED = sb.PurgeOutcome(sb.CONFLICT, pl.DEPENDENCY_CHANGED)
K3_BLOCKED = cb.Outcome(cb.BLOCKED, cl.EVENT_SCOPE_REMAINING)
K3_INCOHERENT = cb.Outcome(cb.CONFLICT, cl.RETENTION_INCOHERENT)
K3_CHANGED = cb.Outcome(cb.CONFLICT, cl.DEPENDENCY_CHANGED)
K3_PURGED = cb.Outcome(cb.PURGED, None, None, 0, 0)
K3_BUDGET = cb.Outcome(cb.UNKNOWN, cl.SCAN_BUDGET_EXCEEDED)


def s2_purged(interactions=1, sessions=1):
    return sb.PurgeOutcome(sb.PURGED, None, interactions, sessions)


# --------------------------------------------------------------------------
# A3-L01 — Contrat JSON : création stricte, enveloppe CHECK / contenu refusé
# --------------------------------------------------------------------------

_AT = "2026-12-01T10:00:00.000000Z"
_LATER = "2026-12-02T10:00:00.000000Z"
_ID1, _ID2 = "a0000000-0000-4000-8000-00000000000a", "b0000000-0000-4000-8000-00000000000b"


def _item(**overrides):
    base = {"kind": "campaign", "campaign_id": _ID1, "policy_version": "v0-retention-v1", "expires_at": _AT}
    base.update(overrides)
    return base


VALID_DOCUMENTS = {
    "mono": {"version": DOC_VERSION, "scopes": [_item()]},
    "multi": {"version": DOC_VERSION, "scopes": [_item(), _item(campaign_id=_ID2, expires_at=_LATER)]},
    "multi_same_instant": {"version": DOC_VERSION, "scopes": [_item(), _item(campaign_id=_ID2)]},
}
REFUSED_DOCUMENTS = {
    "not_an_object": ["scopes"],
    "extra_key": {"version": DOC_VERSION, "scopes": [_item()], "x": 1},
    "missing_version": {"scopes": [_item()]},
    "other_version": {"version": "retention-scopes-v2", "scopes": [_item()]},
    "version_type": {"version": 1, "scopes": [_item()]},
    "scopes_not_list": {"version": DOC_VERSION, "scopes": _item()},
    "empty_scopes": {"version": DOC_VERSION, "scopes": []},
    "item_not_object": {"version": DOC_VERSION, "scopes": ["campaign"]},
    "item_extra_key": {"version": DOC_VERSION, "scopes": [_item(target=_ID2)]},
    "item_missing_key": {"version": DOC_VERSION, "scopes": [
        {k: v for k, v in _item().items() if k != "policy_version"}]},
    "unknown_kind": {"version": DOC_VERSION, "scopes": [_item(kind="user")]},
    "uppercase_uuid": {"version": DOC_VERSION, "scopes": [_item(campaign_id=_ID1.upper())]},
    "hex32_uuid": {"version": DOC_VERSION, "scopes": [_item(campaign_id=_ID1.replace("-", ""))]},
    "not_uuid": {"version": DOC_VERSION, "scopes": [_item(campaign_id="campaign-a")]},
    "numeric_uuid": {"version": DOC_VERSION, "scopes": [_item(campaign_id=7)]},
    "unknown_policy": {"version": DOC_VERSION, "scopes": [_item(policy_version="v9")]},
    "date_without_micro": {"version": DOC_VERSION, "scopes": [_item(expires_at="2026-12-01T10:00:00Z")]},
    "date_offset": {"version": DOC_VERSION, "scopes": [_item(expires_at="2026-12-01T10:00:00.000000+00:00")]},
    "date_invalid": {"version": DOC_VERSION, "scopes": [_item(expires_at="2026-02-30T10:00:00.000000Z")]},
    "duplicate_campaign": {"version": DOC_VERSION, "scopes": [_item(), _item(expires_at=_LATER)]},
    "unsorted": {"version": DOC_VERSION, "scopes": [_item(expires_at=_LATER), _item(campaign_id=_ID2)]},
    "unsorted_same_instant": {"version": DOC_VERSION, "scopes": [_item(campaign_id=_ID2), _item()]},
}


@pytest.mark.parametrize("name", sorted(VALID_DOCUMENTS))
def test_l01_valid_mono_and_multi_finality_documents_are_canonical(name):
    document = VALID_DOCUMENTS[name]
    scopes = retention.parse_retention_scopes(document)
    assert retention.build_retention_document(scopes) == document  # canonique : reconstruit à l'identique
    first, last = retention.retention_bounds(scopes)
    assert retention.validate_retention_columns(document, next_scope_expires_at=first, purge_after_at=last) == scopes


@pytest.mark.parametrize("name", sorted(REFUSED_DOCUMENTS))
def test_l01_every_out_of_contract_document_is_strictly_refused(name):
    with pytest.raises(InvalidRetentionScopes):
        retention.parse_retention_scopes(REFUSED_DOCUMENTS[name])


@pytest.mark.parametrize("columns", ["min_late", "min_early", "max_early", "max_late", "swapped"])
def test_l01_wrong_min_or_max_columns_are_refused(columns):
    document = VALID_DOCUMENTS["multi"]
    first, last = _bounds(document)
    tick = timedelta(microseconds=1)
    actual = {"min_late": (first + tick, last), "min_early": (first - tick, last), "max_early": (first, last - tick),
              "max_late": (first, last + tick), "swapped": (last, first)}[columns]
    with pytest.raises(InvalidRetentionScopes):
        retention.validate_retention_columns(document, next_scope_expires_at=actual[0], purge_after_at=actual[1])


def _enrolled_wave(db, clock, user=USER_A):
    from tests.activity_proof_support import open_wave
    campaign_id = open_wave(db, user)
    clock.advance(seconds=1)
    return campaign_id


def test_l01_attachment_refuses_wrong_user_parent_window_policy_and_excess(db, clock):
    a = _enrolled_wave(db, clock)
    campaign = _campaign_row(db, a)
    occurred = clock.now
    good = retention.campaign_scope(campaign, occurred)

    def verify(scope, *, user=USER_A, at=occurred):
        with Session(bind=db) as s:
            retention.verify_scopes_against_campaigns(s, (scope,), user_id=user, occurred_at=at)
    verify(good)  # contrôle positif
    verify(retention.RetentionScope("campaign", a, good.policy_version, good.expires_at - timedelta(days=1)))
    cases = {
        "other_user": dict(scope=good, user=USER_B),
        "unknown_parent": dict(scope=retention.RetentionScope("campaign", uuid.uuid4(), good.policy_version,
                                                              good.expires_at)),
        "before_window": dict(scope=good, at=occurred - timedelta(days=1)),
        "after_window": dict(scope=good, at=occurred + timedelta(days=13)),
        "other_policy": dict(scope=retention.RetentionScope("campaign", a, "v-other", good.expires_at)),
        "beyond_maximum": dict(scope=retention.RetentionScope("campaign", a, good.policy_version,
                                                              good.expires_at + timedelta(microseconds=1))),
    }
    for name, case in cases.items():
        with pytest.raises(InvalidRetentionScopes):
            verify(case.pop("scope"), **case)
        assert name


@pytest.mark.parametrize("document, accepted", [
    ({"version": DOC_VERSION, "scopes": [{"kind": "user"}]}, True),
    ({"version": DOC_VERSION, "scopes": ["opaque"]}, True),
    ({"version": DOC_VERSION, "scopes": [_item(campaign_id="not-a-uuid")]}, True),
    ({"version": DOC_VERSION, "scopes": [_item(), _item()]}, True),
    ({"version": DOC_VERSION, "scopes": []}, False),
    ({"version": "retention-scopes-v2", "scopes": [_item()]}, False),
    ({"version": DOC_VERSION, "scopes": [_item()], "x": 1}, False),
    ({"scopes": [_item()]}, False),
])
def test_l01_the_check_accepts_only_the_envelope_and_the_services_refuse_the_content(db, clock, document, accepted):
    """CHECK 0022 : structure EXTÉRIEURE seulement. Enveloppe acceptée mais
    contenu hors contrat : E2 non valide, S2/K3 en conflit ; enveloppe
    refusée : violation SQL, aucune ligne."""
    a, b, template = k3_json_only(db, clock)
    document = json.loads(json.dumps(document).replace(_ID1, str(a)))  # le document désigne A
    before = image(db)
    event_id = uuid.uuid4()
    late = utc(_event(db, template.id)["purge_after_at"])
    if not accepted:
        with pytest.raises(sa.exc.IntegrityError) as raised:
            privileged_insert(db, template.id, event_id=event_id, document=document, bounds=(late, late))
        assert raised.value.orig.pgcode == "23514"  # check_violation
        assert image(db) == before
        return
    privileged_insert(db, template.id, event_id=event_id, document=document, bounds=(late, late))
    with pytest.raises(InvalidRetentionScopes):
        retention.parse_retention_scopes(document)
    assert eb.inspect_event(db, event_id=event_id).outcome != eb.VALID
    assert k3_purge(db, a) == K3_INCOHERENT  # contenu indéterminable : la campagne ne peut être exclue
    assert image(db)[EVENTS] == rows(db, f"SELECT t.*, t.xmin::text AS xmin FROM {EVENTS} t ORDER BY t::text")
    del b


def test_l01_the_certified_creation_is_exactly_the_maximal_canonical_scope(db, clock):
    """C (W25) : une seule finalité exacte, politique de la campagne,
    échéance maximale fondée sur occurred_at ; colonnes min/max exactes ;
    replay C sous conservation : même événement, aucune écriture."""
    proof = _certified_event(db, clock)
    event = _event(db, proof.id)
    occurred = utc(event["occurred_at"])
    expected = canonical_document(db, [proof.campaign_id], occurred)
    assert event["retention_scopes"] == expected
    assert (utc(event["next_scope_expires_at"]), utc(event["purge_after_at"])) == _bounds(expected)
    assert _bounds(expected)[1] == occurred + timedelta(days=90)
    before = image(db)
    replay = finalize(db, proof.proof_id)
    assert (replay.state, replay.reason, replay.written, replay.event_id) == (fz.RECORDED, None, False, proof.id)
    assert image(db) == before


def test_l01_counter_proof_a_shortened_constructor_is_detected_by_the_image_oracle(db, clock, monkeypatch):
    """VARIANTE DÉGRADÉE (banc) : le constructeur substitue une échéance plus
    courte ; l'oracle d'image de création ÉCHOUE (égalité au maximum)."""
    real = retention.campaign_scope

    def shortened(campaign, occurred_at):
        scope = real(campaign, occurred_at)
        return retention.RetentionScope(scope.kind, scope.campaign_id, scope.policy_version,
                                        scope.expires_at - timedelta(days=1))
    monkeypatch.setattr(retention, "campaign_scope", shortened)
    proof = _certified_event(db, clock)
    monkeypatch.setattr(retention, "campaign_scope", real)
    event = _event(db, proof.id)
    assert event["retention_scopes"] != canonical_document(db, [proof.campaign_id], utc(event["occurred_at"]))


# --------------------------------------------------------------------------
# A3-L02 — S2 : P S de l'écrivain contre P X de la purge
# --------------------------------------------------------------------------

def _s2_writer(actors, db, a, template, *, mode="insert", **kwargs):
    occurred = _occurred(db, template.id)
    if mode == "insert":
        document = canonical_document(db, [a], occurred)
    else:  # ajout de la finalité A au document existant (B)
        b = next(iter(retention.lenient_campaigns(_event(db, template.id)["retention_scopes"])))
        document = canonical_document(db, [a, b], occurred)
    return ProtocolWriter(actors.writer, campaign_id=a, user_id=USER_A, template_id=template.id, mode=mode,
                          document=document, **kwargs)


@pytest.mark.parametrize("outcome", ["commit", "rollback"])
def test_l02_writer_first_holds_p_share_until_commit_and_the_purge_rereads(db, clock, actors, monkeypatch, capsys,
                                                                           outcome):
    a, _, template = s2_json_only(db, clock)
    writer = _s2_writer(actors, db, a, template, outcome=outcome)
    scans = Calls(pl._event_scope_problem)
    monkeypatch.setattr(pl, "_event_scope_problem", scans)
    pid = PidAt(pl._participation, lambda *a, **k: k.get("mode") == "update")
    monkeypatch.setattr(pl, "_participation", pid)
    holder = _hold_writer(writer)
    assert writer.verdict == "written"
    purge = Background(lambda: s2_purge(db, a))
    purge.start()
    state = await_blocked(actors.observer, pid.wait(), writer.pid, P)
    holder.commit() if outcome == "commit" else holder.rollback()
    result = purge.outcome()
    _publish(capsys, f"l02-writer-first-{outcome}",
             f"pg {server_version(db)}\npurge waits on {state['tuple_relations']} held by writer "
             f"({state['wait_event_type']}/{state['wait_event']})\nresult {result.outcome}/{result.reason}\n"
             f"scan results {scans.results}")
    if outcome == "commit":
        assert result == S2_BLOCKED and scans.results == [pl.EVENT_SCOPE_REMAINING]  # scan réellement atteint
        assert rows(db, f"SELECT 1 FROM {P} WHERE campaign_id = :c", c=a)  # parent conservé
        assert participation_orphans(db) == []
    else:
        assert result == s2_purged() and scans.results == [None, None]  # l'admissibilité recalculée décide
        assert rows(db, f"SELECT 1 FROM {EVENTS} WHERE id = :i", i=writer.event_id) == []
        assert participation_orphans(db) == []


def _barrier_purge(monkeypatch, module, name, *, fail_after=False):
    barrier = Barrier(fail_after=fail_after)
    monkeypatch.setattr(module, name, barrier.around(getattr(module, name)))
    return barrier


@pytest.mark.parametrize("mode", ["insert", "update"])
@pytest.mark.parametrize("purge_outcome", ["commit", "rollback"])
def test_l02_purge_first_the_writer_waits_then_refuses_or_revalidates(db, clock, actors, monkeypatch, capsys, mode,
                                                                      purge_outcome):
    """Purge PREMIÈRE, barrière après la seconde lecture et avant DELETE ;
    écrivain parti d'un plan indicatif ANTÉRIEUR (caduc après COMMIT)."""
    a, _, template = s2_json_only(db, clock)
    writer = _s2_writer(actors, db, a, template, mode=mode)
    assert writer.indicative_plan() == {"participation": True, "campaign": True}
    barrier = _barrier_purge(monkeypatch, pl, "_delete", fail_after=purge_outcome == "rollback")
    before = image(db)
    purge = Background(lambda: s2_purge(db, a))
    purge.start()
    holder_pid = barrier.wait()
    acting = Background(writer.run)
    acting.start()
    assert writer.started.wait(30)
    state = await_blocked(actors.observer, writer.pid, holder_pid, P)
    barrier.release()
    result = purge.outcome()
    verdict = acting.outcome()
    _publish(capsys, f"l02-purge-first-{mode}-{purge_outcome}",
             f"pg {server_version(db)}\nwriter waits on {state['tuple_relations']} held by purge\n"
             f"purge {result.outcome}/{result.reason}\nwriter {verdict}")
    after = image(db)
    if purge_outcome == "commit":
        assert result == s2_purged()
        assert verdict == "refused_parent_absent"  # relecture fraîche : P disparue, aucun INSERT/UPDATE
        assert after[EVENTS] == before[EVENTS]
    elif mode == "insert":
        assert result.outcome == sb.UNKNOWN and verdict == "written"  # droits et prédicats revalidés
        assert without(after, EVENTS) == without(before, EVENTS)
        assert {r["id"] for r in after[EVENTS]} == {r["id"] for r in before[EVENTS]} | {writer.event_id}
    else:
        assert result.outcome == sb.UNKNOWN and verdict == "refused_revision"  # UPDATE d'ajout : toujours refusé
        assert after == before
    assert participation_orphans(db) == []


def test_l02_an_add_update_is_refused_in_both_orders_and_never_durable(db, clock, actors):
    """UPDATE qui ajouterait une finalité : refusé par le validateur
    historique écrivain premier comme purge première ; la purge suit."""
    a, _, template = s2_json_only(db, clock)
    writer = _s2_writer(actors, db, a, template, mode="update")
    before = image(db)
    holder = _hold_writer(writer)
    assert writer.verdict == "refused_revision"
    holder.rollback()
    assert image(db) == before
    assert s2_purge(db, a) == s2_purged()
    assert participation_orphans(db) == []


@pytest.mark.parametrize("mode", ["insert", "update"])
def test_l02_counter_proof_an_unprotected_writer_after_the_last_reread_leaves_a_detected_orphan(
        db, clock, actors, monkeypatch, capsys, mode):
    """VARIANTE DÉGRADÉE : sans P S / C S (ni validateur), l'écriture passe
    dans la fenêtre après la seconde lecture ; la purge efface le parent ;
    l'oracle DÉTECTE l'orphelin synthétique (base jetable)."""
    a, _, template = s2_json_only(db, clock)
    writer = _s2_writer(actors, db, a, template, mode=mode, protect=False)
    barrier = _barrier_purge(monkeypatch, pl, "_delete")
    purge = Background(lambda: s2_purge(db, a))
    purge.start()
    barrier.wait()
    assert writer.run() == "written"  # aucune attente : aucun parent protégé
    barrier.release()
    assert purge.outcome() == s2_purged()
    orphans = participation_orphans(db)
    _publish(capsys, f"l02-degraded-{mode}", f"pg {server_version(db)}\norphans detected {len(orphans)}")
    target = writer.event_id if mode == "insert" else template.id
    assert orphans == [(target, a)]


def test_l02_an_excluded_role_is_refused_in_the_window_after_the_last_reread(db, clock, actors, monkeypatch,
                                                                             synthetic_roles):
    a, _, template = s2_json_only(db, clock)
    excluded = synthetic_roles.excluded
    for mode in ("insert", "update"):
        writer = _s2_writer(actors, db, a, template, mode=mode, protect=False, role=excluded)
        with pytest.MonkeyPatch.context() as bench:  # barrière propre à l'itération ; horloge conservée
            barrier = _barrier_purge(bench, pl, "_delete", fail_after=True)
            before = image(db)
            purge = Background(lambda: s2_purge(db, a))
            purge.start()
            barrier.wait()
            assert writer.run() == "permission_denied"  # refus PostgreSQL réel (42501), dans la fenêtre
            barrier.release()
            assert purge.outcome().outcome == sb.UNKNOWN  # purge annulée par le banc : parent intact
            assert image(db) == before
    assert s2_purge(db, a) == s2_purged()
    assert participation_orphans(db) == []


def test_l02_a_physical_dependency_short_circuits_before_the_json_scan(db, clock, monkeypatch):
    """Témoin distinct : une preuve résiduelle bloque S2 AVANT le scan JSON."""
    from tests.test_activity_participation_lifecycle import _proof_in_state
    proof = _proof_in_state(db, clock, "certified")
    _expire_campaign(db, clock, proof.campaign_id)
    scans = Calls(pl._event_scope_problem)
    monkeypatch.setattr(pl, "_event_scope_problem", scans)
    before = image(db)
    assert s2_purge(db, proof.campaign_id) == sb.PurgeOutcome(sb.BLOCKED, pl.PROOF_REMAINING)
    assert scans.results == [] and image(db) == before


# --------------------------------------------------------------------------
# A3-L03 — K3 : C S de l'écrivain contre C X de la purge, JSON seul
# --------------------------------------------------------------------------

def _k3_writer(actors, db, a, template, **kwargs):
    """Écrivain synthétique d'un AUTRE utilisateur (USER_B, jamais inscrit à
    A) : C S seulement (aucune P ; admissibilité NEUTRALISÉE)."""
    document = canonical_document(db, [a], _occurred(db, template.id))
    return ProtocolWriter(actors.writer, campaign_id=a, user_id=USER_B, template_id=template.id,
                          participation=False, document=document, **kwargs)


@pytest.mark.parametrize("outcome", ["commit", "rollback"])
def test_l03_writer_first_holds_c_share_and_the_global_scan_sees_the_other_user(db, clock, actors, monkeypatch,
                                                                               capsys, outcome):
    a, _, template = k3_json_only(db, clock)
    writer = _k3_writer(actors, db, a, template, outcome=outcome)
    scans = Calls(cl._event_scope_scan)
    monkeypatch.setattr(cl, "_event_scope_scan", scans)
    pid = PidAt(cl._campaign, lambda *a, **k: k.get("mode") == "update")
    monkeypatch.setattr(cl, "_campaign", pid)
    holder = _hold_writer(writer)
    assert writer.verdict == "written"
    purge = Background(lambda: k3_purge(db, a))
    purge.start()
    state = await_blocked(actors.observer, pid.wait(), writer.pid, C)
    holder.commit() if outcome == "commit" else holder.rollback()
    result = purge.outcome()
    _publish(capsys, f"l03-writer-first-{outcome}",
             f"pg {server_version(db)}\npurge waits on {state['tuple_relations']} held by writer\n"
             f"result {result.outcome}/{result.reason}\nscans {[(r, n) for r, n in scans.results]}")
    if outcome == "commit":
        assert result == K3_BLOCKED and scans.results[0][0] == cl.EVENT_SCOPE_REMAINING  # scan global atteint
        assert rows(db, f"SELECT 1 FROM {C} WHERE id = :c", c=a)
    else:
        assert result == K3_PURGED and [r for r, _ in scans.results] == [None, None]
    assert campaign_orphans(db) == []


@pytest.mark.parametrize("purge_outcome", ["commit", "rollback"])
def test_l03_purge_first_the_writer_waits_on_c_then_refuses_or_revalidates(db, clock, actors, monkeypatch, capsys,
                                                                           purge_outcome):
    a, _, template = k3_json_only(db, clock)
    writer = _k3_writer(actors, db, a, template)
    assert writer.indicative_plan()["campaign"] is True  # plan indicatif antérieur
    barrier = _barrier_purge(monkeypatch, cl, "_delete_campaign", fail_after=purge_outcome == "rollback")
    before = image(db)
    purge = Background(lambda: k3_purge(db, a))
    purge.start()
    holder_pid = barrier.wait()
    acting = Background(writer.run)
    acting.start()
    assert writer.started.wait(30)
    state = await_blocked(actors.observer, writer.pid, holder_pid, C)
    barrier.release()
    result = purge.outcome()
    verdict = acting.outcome()
    _publish(capsys, f"l03-purge-first-{purge_outcome}",
             f"pg {server_version(db)}\nwriter waits on {state['tuple_relations']} held by purge\n"
             f"purge {result.outcome}/{result.reason}\nwriter {verdict}")
    if purge_outcome == "commit":
        assert result == K3_PURGED and verdict == "refused_parent_absent"
        assert image(db)[EVENTS] == before[EVENTS]
    else:
        assert result.outcome == cb.UNKNOWN and verdict == "written"
        assert without(image(db), EVENTS) == without(before, EVENTS)
    assert campaign_orphans(db) == []


def test_l03_counter_proof_an_unprotected_writer_after_the_last_reread_leaves_a_detected_orphan(
        db, clock, actors, monkeypatch, capsys):
    a, _, template = k3_json_only(db, clock)
    writer = _k3_writer(actors, db, a, template, protect=False)
    barrier = _barrier_purge(monkeypatch, cl, "_delete_campaign")
    purge = Background(lambda: k3_purge(db, a))
    purge.start()
    barrier.wait()
    assert writer.run() == "written"
    barrier.release()
    assert purge.outcome() == K3_PURGED
    orphans = campaign_orphans(db)
    _publish(capsys, "l03-degraded", f"pg {server_version(db)}\norphans detected {len(orphans)}")
    assert orphans == [(writer.event_id, a)]


def test_l03_an_excluded_role_is_refused_in_the_window_after_the_last_reread(db, clock, actors, monkeypatch,
                                                                             synthetic_roles):
    a, _, template = k3_json_only(db, clock)
    writer = _k3_writer(actors, db, a, template, protect=False, role=synthetic_roles.excluded)
    barrier = _barrier_purge(monkeypatch, cl, "_delete_campaign")
    purge = Background(lambda: k3_purge(db, a))
    purge.start()
    barrier.wait()
    assert writer.run() == "permission_denied"
    barrier.release()
    assert purge.outcome() == K3_PURGED
    assert campaign_orphans(db) == []


def test_l03_a_physical_participation_short_circuits_before_the_global_scan(db, clock, monkeypatch):
    """Témoin distinct : une participation existante (FK / parent physique)
    bloque K3 AVANT le scan JSON."""
    from tests.test_activity_campaign_lifecycle import _expired_terminal
    a = _enrolled_wave(db, clock)
    _expired_terminal(db, clock, a)
    scans = Calls(cl._event_scope_scan)
    monkeypatch.setattr(cl, "_event_scope_scan", scans)
    before = image(db)
    result = k3_purge(db, a)
    assert result.outcome == cb.BLOCKED and result.reason in (cl.PARTICIPATION_REMAINING, cl.SESSION_REMAINING,
                                                              cl.INTERACTION_REMAINING)
    assert scans.results == [] and image(db) == before


# --------------------------------------------------------------------------
# A3-L04 — Références, ambiguïtés, dépendance entre les deux lectures
# --------------------------------------------------------------------------

def _forged(scope, **overrides):
    return {"version": DOC_VERSION, "scopes": [{**scope, **overrides}]}


@pytest.mark.parametrize("form, expected", [
    ("canonical_expired", "blocked"), ("uppercase_target", "conflict"), ("unknown_kind", "conflict"),
    ("indeterminable", "conflict"), ("other_campaign_only", "purged"), ("lenient_other_only", "purged"),
])
def test_l04_s2_classification_of_json_only_documents(db, clock, form, expected):
    a, b, template = s2_json_only(db, clock)
    [scope] = _event(db, template.id)["retention_scopes"]["scopes"]
    own = canonical_document(db, [a], _occurred(db, template.id))["scopes"][0]
    document = {
        "canonical_expired": {"version": DOC_VERSION, "scopes": [own]},  # échue (occurred + 90 j <= échéance S2)
        "uppercase_target": _forged(own, campaign_id=str(a).upper()),
        "unknown_kind": _forged(own, kind="user"),
        "indeterminable": {"version": DOC_VERSION, "scopes": ["opaque"]},
        "other_campaign_only": {"version": DOC_VERSION, "scopes": [scope]},
        "lenient_other_only": _forged(scope, campaign_id=scope["campaign_id"].upper()),
    }[form]
    if form == "canonical_expired":
        assert retention.parse_instant(own["expires_at"]) <= clock.now
    late = utc(_event(db, template.id)["purge_after_at"])
    privileged_insert(db, template.id, event_id=uuid.uuid4(), document=document, bounds=(late, late))
    before = image(db)
    outcome = s2_purge(db, a)
    if expected == "blocked":
        assert outcome == S2_BLOCKED
    elif expected == "conflict":
        assert outcome == S2_INCOHERENT
    else:
        assert outcome == s2_purged()
    if expected != "purged":
        assert image(db) == before  # le stock reste intact, rien n'est corrigé
    assert image(db)[EVENTS] == before[EVENTS]
    del b


def test_l04_s2_documents_of_another_user_are_outside_its_scan(db, clock):
    a, _, _ = s2_json_only(db, clock)
    b2, other, _ = _outsider_event(db, clock)
    privileged_insert(db, other.id, event_id=uuid.uuid4(), document=canonical_document(
        db, [a], _occurred(db, other.id)))  # USER_B désigne A : hors du scan S2 de USER_A
    privileged_insert(db, other.id, event_id=uuid.uuid4(), document={"version": DOC_VERSION, "scopes": ["opaque"]},
                      bounds=(utc(_event(db, other.id)["purge_after_at"]),) * 2)
    assert s2_purge(db, a) == s2_purged()
    del b2


@pytest.mark.parametrize("purge_kind", ["s2", "k3"])
def test_l04_an_ambiguity_met_after_a_presence_prevails_within_the_same_scan(db, clock, monkeypatch, purge_kind):
    """Présence rencontrée PUIS ambiguïté (ordre du scan par identifiant) :
    RETENTION_INCOHERENT l'emporte ; trace de l'ordre réellement lu."""
    if purge_kind == "s2":
        a, _, template = s2_json_only(db, clock)
    else:
        a, _, template = k3_json_only(db, clock)
    occurred = _occurred(db, template.id)
    own = canonical_document(db, [a], occurred)
    late = utc(_event(db, template.id)["purge_after_at"])
    first, last = uuid.UUID(int=1), uuid.UUID(int=(1 << 128) - 1)
    privileged_insert(db, template.id, event_id=first, document=own)
    privileged_insert(db, template.id, event_id=last, document=_forged(own["scopes"][0], kind="user"),
                      bounds=(late, late))
    seen = []
    real = retention.campaign_reference

    def traced(document, campaign_id):
        result = real(document, campaign_id)
        seen.append(result)
        return result
    monkeypatch.setattr(retention, "campaign_reference", traced)
    before = image(db)
    outcome = s2_purge(db, a) if purge_kind == "s2" else k3_purge(db, a)
    assert outcome == (S2_INCOHERENT if purge_kind == "s2" else K3_INCOHERENT)
    assert retention.REFERENCE_PRESENT in seen and seen[-1] == retention.REFERENCE_INCOHERENT
    assert seen.index(retention.REFERENCE_PRESENT) < len(seen) - 1  # la présence a été lue AVANT
    assert image(db) == before


def test_l04_s2_a_dependency_injected_before_the_second_read_is_dependency_changed(db, clock, monkeypatch, capsys):
    a, _, template = s2_json_only(db, clock)
    scans = Calls(pl._event_scope_problem)
    monkeypatch.setattr(pl, "_event_scope_problem", scans)
    real = pl._lock_descendants
    injected = []

    def inject_before_second_read(db_, model, *args):
        result = real(db_, model, *args)
        if model is pl.ProductActivitySessionInteraction and not injected:  # rang 7, avant la relecture finale
            injected.append(uuid.uuid4())
            privileged_insert(db, template.id, event_id=injected[0],
                              document=canonical_document(db, [a], _occurred(db, template.id)))
        return result
    monkeypatch.setattr(pl, "_lock_descendants", inject_before_second_read)
    outcome = s2_purge(db, a)
    _publish(capsys, "l04-s2-dependency-changed", f"internal reasons {scans.results}\nresult {outcome.reason}")
    assert outcome == S2_CHANGED and scans.results == [None, pl.EVENT_SCOPE_REMAINING]
    assert rows(db, f"SELECT 1 FROM {P} WHERE campaign_id = :c", c=a)  # zéro DML de purge
    assert participation_orphans(db) == []


def test_l04_k3_a_dependency_injected_before_the_second_read_is_dependency_changed(db, clock, monkeypatch, capsys):
    a, _, template = k3_json_only(db, clock)
    scans = Calls(cl._event_scope_scan)
    monkeypatch.setattr(cl, "_event_scope_scan", scans)
    real = cl._cohort_problem
    injected = []

    def inject_before_second_read(campaign, cohort, seats):
        if not injected:  # rang 8, après les verrous H/L, avant la relecture finale
            injected.append(uuid.uuid4())
            privileged_insert(db, template.id, event_id=injected[0],
                              document=canonical_document(db, [a], _occurred(db, template.id)))
        return real(campaign, cohort, seats)
    monkeypatch.setattr(cl, "_cohort_problem", inject_before_second_read)
    before = without(image(db), EVENTS)
    outcome = k3_purge(db, a)
    _publish(capsys, "l04-k3-dependency-changed", f"internal reasons {[r for r, _ in scans.results]}\n"
                                                  f"result {outcome.reason}")
    assert outcome == K3_CHANGED and [r for r, _ in scans.results] == [None, cl.EVENT_SCOPE_REMAINING]
    assert without(image(db), EVENTS) == before
    assert campaign_orphans(db) == []


@pytest.mark.parametrize("form, expected", [
    ("canonical", "blocked"), ("expired_canonical", "blocked"), ("ambiguous_target", "conflict"),
    ("indeterminable", "conflict"), ("excluded_conclusively", "purged"),
])
def test_l04_k3_classification_of_json_only_documents_of_another_user(db, clock, form, expected):
    a, _, template = k3_json_only(db, clock)
    [scope] = _event(db, template.id)["retention_scopes"]["scopes"]
    occurred = _occurred(db, template.id)
    own = canonical_document(db, [a], occurred)["scopes"][0]
    document = {
        "canonical": {"version": DOC_VERSION, "scopes": [own]},
        "expired_canonical": {"version": DOC_VERSION, "scopes": [{**own, "expires_at": retention.format_instant(
            utc(occurred) + timedelta(days=1))}]},
        "ambiguous_target": _forged(own, campaign_id=str(a).replace("-", "")),
        "indeterminable": {"version": DOC_VERSION, "scopes": [None]},
        "excluded_conclusively": _forged(scope, policy_version="v9"),  # anomalie propre à B : A exclue
    }[form]
    late = utc(_event(db, template.id)["purge_after_at"])
    privileged_insert(db, template.id, event_id=uuid.uuid4(), document=document, bounds=(late, late))
    before = image(db)
    outcome = k3_purge(db, a)
    assert outcome == {"blocked": K3_BLOCKED, "conflict": K3_INCOHERENT, "purged": K3_PURGED}[expected]
    if expected != "purged":
        assert image(db) == before
    assert image(db)[EVENTS] == before[EVENTS]


# --------------------------------------------------------------------------
# A3-L05 — Atomicité C / E1 et contrats distincts C ≠ E1/E2/K2
# --------------------------------------------------------------------------

def _fail(engine, prefix, *, when="after"):
    """Panne injectée avant ou après l'instruction dont le texte commence par `prefix`."""
    event = "after_cursor_execute" if when == "after" else "before_cursor_execute"

    def boom(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith(prefix):
            raise RuntimeError("panne injectée (banc)")
    sa.event.listen(engine, event, boom)
    return lambda: sa.event.remove(engine, event, boom)


@pytest.mark.parametrize("prefix", [f"INSERT INTO {EVENTS}", f"INSERT INTO {ATTRIBUTIONS}",
                                    f"UPDATE {REGISTRY}", "RELEASE SAVEPOINT"])
def test_l05_a_failure_after_e_after_a_or_after_r_restores_the_whole_image(db, clock, prefix):
    proof = _certified(db)
    clock.advance(seconds=1)
    before = image(db)
    seen = []

    def trace(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement.split("(")[0].strip())
    sa.event.listen(db, "before_cursor_execute", trace)
    remove = _fail(db, prefix)
    try:
        with pytest.raises(RuntimeError):
            finalize(db, proof.proof_id)
    finally:
        remove()
        sa.event.remove(db, "before_cursor_execute", trace)
    if prefix == "RELEASE SAVEPOINT":  # ACF-03 : panne APRÈS le RELEASE qui suit les effets E/A/R
        effects = [i for i, text in enumerate(seen) if text.startswith((f"INSERT INTO {EVENTS}",
                                                                         f"INSERT INTO {ATTRIBUTIONS}"))]
        assert effects and seen[-1].startswith("RELEASE SAVEPOINT") and max(effects) < len(seen) - 1
    assert image(db) == before  # E/A/R : aucun effet durable, xmin identiques
    decision = finalize(db, proof.proof_id)
    assert decision.state == fz.RECORDED and decision.written


def _due_multi(db, clock):
    """E historique à deux finalités d'échéances DISTINCTES (héritage raccourci
    par le banc, admissible en maintenance) ; rend (E, finalités triées par
    échéance)."""
    event = _historical(db, campaigns=2)
    occurred = utc(_event(db, event.id)["occurred_at"])
    _shorten(db, event.id, event.campaign_ids[0], occurred + timedelta(days=1))
    scopes = retention.parse_retention_scopes(_event(db, event.id)["retention_scopes"])
    ordered = sorted(scopes, key=lambda scope: scope.expires_at)
    assert ordered[0].expires_at < ordered[1].expires_at
    return event, ordered


@pytest.mark.parametrize("statement, when", [(f"UPDATE {EVENTS}", "before"), (f"UPDATE {EVENTS}", "after"),
                                             (f"DELETE FROM {EVENTS}", "before"), (f"DELETE FROM {EVENTS}", "after")])
def test_l05_a_failure_before_or_after_each_e1_dml_restores_the_whole_image(db, clock, statement, when):
    event, scopes = _due_multi(db, clock)
    # Finalité la plus proche à égalité : prune ; dernière finalité : purge.
    clock.set(scopes[0].expires_at if statement.startswith("UPDATE") else scopes[-1].expires_at)
    before = image(db)
    remove = _fail(db, statement, when=when)
    try:
        outcome = eb.expire_event(db, event_id=event.id)
    finally:
        remove()
    assert outcome.outcome == eb.UNKNOWN
    assert image(db) == before
    expected = eb.PRUNED if statement.startswith("UPDATE") else eb.PURGED
    assert eb.expire_event(db, event_id=event.id) == eb.EventOutcome(expected)


def test_l05_e1_removes_only_the_expired_scopes_at_equality_and_keeps_the_rest_bit_for_bit(db, clock):
    event, scopes = _due_multi(db, clock)
    first, second = scopes
    clock.set(first.expires_at - timedelta(microseconds=1))
    assert eb.expire_event(db, event_id=event.id) == eb.EventOutcome(eb.NOT_DUE)
    clock.set(first.expires_at)  # égalité : échue
    kept = [s for s in _event(db, event.id)["retention_scopes"]["scopes"] if s["campaign_id"] != str(first.campaign_id)]
    assert eb.expire_event(db, event_id=event.id) == eb.EventOutcome(eb.PRUNED)
    row = _event(db, event.id)
    assert row["retention_scopes"] == {"version": DOC_VERSION, "scopes": kept}  # bit à bit
    assert utc(row["next_scope_expires_at"]) == utc(row["purge_after_at"]) == retention.parse_instant(
        kept[0]["expires_at"])
    clock.set(retention.parse_instant(kept[0]["expires_at"]))
    assert eb.expire_event(db, event_id=event.id) == eb.EventOutcome(eb.PURGED)  # dernière : suppression atomique
    assert _event(db, event.id) is None


def test_l05_a_certified_event_is_never_partially_pruned(db, clock):
    proof = _certified_event(db, clock)
    event = _event(db, proof.id)
    [scope] = event["retention_scopes"]["scopes"]
    other = _enrolled_wave(db, clock)
    forged = canonical_document(db, [proof.campaign_id, other], utc(event["occurred_at"]))
    first, last = _bounds(forged)
    privileged(db, f"UPDATE {EVENTS} SET retention_scopes = CAST(:d AS jsonb), next_scope_expires_at = :n, "
                   "purge_after_at = :l WHERE id = :i", d=json.dumps(forged), n=first, l=last, i=proof.id)
    clock.set(first)
    before = image(db)
    outcome = eb.expire_event(db, event_id=proof.id)
    assert outcome.outcome == eb.CONFLICT  # jamais de prune partiel d'une finalité certifiée
    assert image(db) == before
    del scope


def _shortened_canonical(db, clock):
    """Montage PRIVILÉGIÉ : création C canonique, puis SEULE l'échéance est
    raccourcie (future), colonnes min/max cohérentes."""
    proof = _certified_event(db, clock)
    event = _event(db, proof.id)
    occurred = utc(event["occurred_at"])
    canonical = finalize(db, proof.proof_id)
    assert (canonical.state, canonical.reason, canonical.event_id) == (fz.RECORDED, None, proof.id)
    shortened = occurred + timedelta(days=30)
    _shorten(db, proof.id, proof.campaign_id, shortened)
    return proof, shortened


def test_l05_c_strict_reread_reports_record_incoherent_on_a_shortened_unexpired_scope(db, clock):
    proof, shortened = _shortened_canonical(db, clock)
    assert clock.now < shortened
    before = image(db)
    for call in (lambda: finalize(db, proof.proof_id),
                 lambda: committed(db, lambda s: fz.observe_proof(s, proof_id=proof.proof_id))):
        decision = call()
        assert (decision.state, decision.reason, decision.written, decision.event_id) == (
            fz.RECORDED, fz.RECORD_INCOHERENT, False, None)  # sans event_id canonique, sans correction
        assert image(db) == before  # zéro DML, xmin identiques
    clock.set(shortened)  # témoin séparé : échéance atteinte
    decision = finalize(db, proof.proof_id)
    assert (decision.reason, decision.written) == (fz.RETENTION_EXPIRED, False)
    assert image(db) == before


def test_l05_maintenance_e1_e2_admit_the_shortened_heritage(db, clock):
    proof, shortened = _shortened_canonical(db, clock)
    before = image(db)
    assert eb.inspect_event(db, event_id=proof.id) == eb.EventOutcome(eb.VALID)  # E2 : lecture seule
    assert eb.expire_event(db, event_id=proof.id) == eb.EventOutcome(eb.NOT_DUE)  # E1 avant échéance
    assert image(db) == before  # aucune réécriture préalable
    clock.set(shortened)
    assert eb.expire_event(db, event_id=proof.id) == eb.EventOutcome(eb.PURGED)  # R référençante, A, E
    assert _event(db, proof.id) is None
    assert rows(db, f"SELECT 1 FROM {REGISTRY} WHERE id = :i", i=proof.proof_id) == []


@pytest.mark.parametrize("anomaly", ["policy", "beyond_maximum", "attachment"])
def test_l05_maintenance_refuses_an_invalid_witness_without_effect(db, clock, anomaly):
    proof = _certified_event(db, clock)
    event = _event(db, proof.id)
    [scope] = event["retention_scopes"]["scopes"]
    occurred = utc(event["occurred_at"])
    forged = {"policy": {**scope, "policy_version": "v0-retention-v1" if scope["policy_version"] != "v0-retention-v1"
                         else "v-unknown"},
              "beyond_maximum": {**scope, "expires_at": retention.format_instant(occurred + timedelta(days=91))},
              "attachment": {**scope, "campaign_id": str(_enrolled_wave(db, clock))}}[anomaly]
    document = {"version": DOC_VERSION, "scopes": [forged]}
    bound = retention.parse_instant(forged["expires_at"])
    privileged(db, f"UPDATE {EVENTS} SET retention_scopes = CAST(:d AS jsonb), next_scope_expires_at = :b, "
                   "purge_after_at = :b WHERE id = :i", d=json.dumps(document), b=bound, i=proof.id)
    before = image(db)
    assert eb.inspect_event(db, event_id=proof.id).outcome != eb.VALID
    outcome = eb.expire_event(db, event_id=proof.id)
    assert outcome.outcome in (eb.CONFLICT, eb.NOT_DUE)
    assert image(db) == before


def test_l05_k2_admits_the_shortened_heritage_and_purges_only_r(db, clock):
    """K2 (W35) : campagne terminale échue ; R/A/E dont seule l'échéance a été
    historiquement raccourcie : R purgée, E/A inchangées."""
    proof, shortened = _shortened_canonical(db, clock)
    from tests.test_activity_campaign_lifecycle import _expire
    _expire(db, clock, proof.campaign_id)
    before = image(db)
    outcome = cb.purge_campaign_proof(db, proof_id=proof.proof_id)
    assert outcome.outcome == cb.PURGED, outcome
    after = image(db)
    assert after[EVENTS] == before[EVENTS] and after[ATTRIBUTIONS] == before[ATTRIBUTIONS]
    assert [r["id"] for r in after[REGISTRY]] == [r["id"] for r in before[REGISTRY] if r["id"] != proof.proof_id]
    del shortened


def test_l05_k2_compares_r_to_l1_before_any_a_or_e_lock(db, clock, monkeypatch):
    """Témoin de divergence R/L1 (K2) : la preuve pending relue en L1 devient
    hors service recorded et rattachée à un NOUVEL événement ; conflit
    dependency_changed sans aucun verrou A/E ni mutation."""
    from tests.test_activity_campaign_lifecycle import _expire, _forge_recorded, _pending
    from tests.test_activity_event_lifecycle import _statements
    proof = _pending(db)
    _expire(db, clock, proof.campaign_id)
    real, forged = pl._participation, {}

    def after_l1(session, campaign_id, user_id, *, mode=None):
        if not forged:
            forged["event"] = _forge_recorded(db, proof.proof_id)  # FIXTURE PRIVILÉGIÉE committée
        return real(session, campaign_id, user_id, mode=mode)
    monkeypatch.setattr(pl, "_participation", after_l1)
    seen, remove = _statements(db)
    try:
        outcome = cb.purge_campaign_proof(db, proof_id=proof.proof_id)
    finally:
        remove()
    monkeypatch.setattr(pl, "_participation", real)
    assert outcome == cb.Outcome(cb.CONFLICT, cl.DEPENDENCY_CHANGED)
    locks = [s for s in seen if " FOR " in s and "INSERT" not in s]
    assert locks[-1].startswith("SELECT") and f"FROM {REGISTRY}" in locks[-1] and locks[-1].endswith("FOR UPDATE")
    assert not [s for s in locks if f"FROM {ATTRIBUTIONS}" in s or f"FROM {EVENTS}" in s]  # aucun A/E verrouillé


def test_l05_the_revision_validator_is_pure_and_refuses_any_addition_or_extension():
    """Contrôle PUR : le validateur historique admet retrait et
    raccourcissement ; il n'est ni un permis ni un écrivain."""
    document = VALID_DOCUMENTS["multi"]
    first, second = document["scopes"]
    shortened = {"version": DOC_VERSION, "scopes": [{**first, "expires_at": "2026-11-30T10:00:00.000000Z"}, second]}
    assert retention.validate_scope_revision(document, shortened) == retention.parse_retention_scopes(shortened)
    assert retention.validate_scope_revision(document, {"version": DOC_VERSION, "scopes": [second]})
    third = _item(campaign_id="c0000000-0000-4000-8000-00000000000c", expires_at="2026-12-03T10:00:00.000000Z")
    for refused in ({"version": DOC_VERSION, "scopes": [first, second, third]},  # ajout rétroactif
                    {"version": DOC_VERSION, "scopes": [  # prolongation d'une microseconde
                        {**first, "expires_at": "2026-12-01T10:00:00.000001Z"}, second]},
                    {"version": DOC_VERSION, "scopes": [third]}):  # substitution
        with pytest.raises(RetentionRevisionRefused):
            retention.validate_scope_revision(document, refused)


# --------------------------------------------------------------------------
# A3-L06 — Fermeture des écrivains : graphe statique (positif / négatif)
# --------------------------------------------------------------------------

INSERT_E = "core.product_analytics.events:_event_row"
UPDATE_E = "core.product_analytics.event_lifecycle:_prune"
DELETE_E = "core.product_analytics.event_lifecycle:_purge"
SINKS = (INSERT_E, UPDATE_E, DELETE_E)
EXPECTED_MUTATION_SITES = {(INSERT_E, "insert"), (UPDATE_E, "update"), (DELETE_E, "delete")}
W20 = "core.product_analytics.events:record_event"
STAGE_C = "core.product_analytics.events:_stage_certified_event"
W27 = ("core._activity_event_finalization:finalize_in_transaction",
       "core._activity_event_finalization:expire_pending_in_transaction")
PROTECTED_NAMES = {"record_event", "_event_row", "_stage_certified_event", "_prune", "_purge",
                   "finalize_in_transaction", "expire_pending_in_transaction"}
_SQL_DML_E = re.compile(r"(?i)\b(insert\s+into|update|delete\s+from)\s+(public\.)?product_activity_events\b")


def production_sources() -> dict:
    """Sources de production (module pointé -> texte) : core/, api.py,
    scripts/, diagnostics/ ; ni tests/ ni docs/ (preuves) ni alembic/ (E01,
    mandat de migration distinct, voir le registre)."""
    paths = sorted((REPO_ROOT / "core").rglob("*.py")) + [REPO_ROOT / "api.py"]
    paths += sorted((REPO_ROOT / "scripts").rglob("*.py")) + sorted((REPO_ROOT / "diagnostics").rglob("*.py"))
    out = {}
    for path in paths:
        if "__pycache__" in path.parts:
            continue
        parts = list(path.relative_to(REPO_ROOT).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        out[".".join(parts)] = path.read_text(encoding="utf-8")
    return out


class Graph:
    """Graphe de RÉFÉRENCES (sur-approximation des appels) : une fonction
    référence une autre par nom local, import de symbole ou attribut d'un
    alias de module ; lambdas et callbacks compris."""

    def __init__(self):
        self.edges, self.unresolved = {}, []

    @property
    def nodes(self):
        return set(self.edges)

    def reach(self, root):
        seen, todo = set(), [root]
        while todo:
            node = todo.pop()
            if node not in seen:
                seen.add(node)
                todo.extend(self.edges.get(node, ()))
        return seen

    def referrers(self, target):
        return {node for node, out in self.edges.items() if target in out and node != target}


def _definitions(tree):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{node.name}.{item.name}", item


def _imports(module, tree, modules, graph):
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = ("module", alias.name if alias.asname
                                                                     else alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                graph.unresolved.append((module, "relative import"))
                continue
            for alias in node.names:
                full = f"{node.module}.{alias.name}"
                aliases[alias.asname or alias.name] = (("module", full) if full in modules
                                                       else ("symbol", f"{node.module}:{alias.name}"))
        elif isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
            name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
            if name in ("import_module", "__import__"):
                graph.unresolved.append((module, "dynamic import"))
    return aliases


def _resolve(expression, aliases, module, local, modules):
    chain = []
    while isinstance(expression, ast.Attribute):
        chain.append(expression.attr)
        expression = expression.value
    if not isinstance(expression, ast.Name):
        return None
    chain = [expression.id] + chain[::-1]
    head = chain[0]
    if head in local:
        return f"{module}:{head}" if len(chain) == 1 else f"{module}:{head}.{chain[1]}"
    if head not in aliases:
        return None
    kind, target = aliases[head]
    if kind == "symbol":
        return target if len(chain) == 1 else f"{target}.{chain[1]}"
    rest = chain[1:]
    while rest and f"{target}.{rest[0]}" in modules:
        target, rest = f"{target}.{rest[0]}", rest[1:]
    return f"{target}:{rest[0]}" if rest else None


def build_graph(sources) -> Graph:
    graph, modules = Graph(), set(sources)
    for module, text in sources.items():
        tree = ast.parse(text)
        aliases = _imports(module, tree, modules, graph)
        local = {name.split(".")[0] for name, _ in _definitions(tree)}
        for name, function in _definitions(tree):
            node = f"{module}:{name}"
            out = graph.edges.setdefault(node, set())
            for sub in ast.walk(function):
                if isinstance(sub, (ast.Name, ast.Attribute)) and not isinstance(getattr(sub, "ctx", None),
                                                                                  ast.Store):
                    target = _resolve(sub, aliases, module, local, modules)
                    if target is not None and target != node:
                        out.add(target)
                if (isinstance(sub, ast.Constant) and sub.value in PROTECTED_NAMES
                        and not module.startswith("core.product_analytics.event")
                        and module != "core._activity_event_finalization"):
                    graph.unresolved.append((node, f"indirection {sub.value}"))  # getattr / chaîne
    return graph


def mutation_sites(sources) -> set:
    """(fonction, nature) de chaque construction ORM ou SQL textuelle d'une écriture de E."""
    found = set()
    for module, text in sources.items():
        for name, function in _definitions(ast.parse(text)):
            node = f"{module}:{name}"
            for sub in ast.walk(function):
                if isinstance(sub, ast.Call):
                    callee = sub.func.attr if isinstance(sub.func, ast.Attribute) else getattr(sub.func, "id", None)
                    if callee == "ProductActivityEvent":
                        found.add((node, "insert"))
                    if callee in ("insert", "update", "delete") and sub.args:
                        target = sub.args[0]
                        target = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", None)
                        if target == "ProductActivityEvent":
                            found.add((node, callee))
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and _SQL_DML_E.search(sub.value):
                    found.add((node, "sql"))
    return found


EXPECTED_ROUTES = {
    "certified": ("core._activity_proof_lifecycle", "recover_certified_page"),
    "pending": ("core._activity_proof_lifecycle", "expire_pending_page"),
    "termination": ("core._activity_campaign_lifecycle", "terminate_campaigns_page"),
    "sessions": ("core._activity_participation_lifecycle", "finalize_sessions_page"),
    "proof_purge": ("core._activity_proof_lifecycle", "purge_resolved_page"),
    "campaign_proof_purge": ("core._activity_campaign_lifecycle", "purge_campaign_proofs_page"),
    "events": ("core._activity_event_lifecycle", "expire_events_page"),
    "participations": ("core._activity_participation_lifecycle", "purge_participations_page"),
    "campaigns": ("core._activity_campaign_lifecycle", "purge_campaigns_page"),
    "integrity": ("core._activity_event_lifecycle", "inspect_events_page"),
}
# Écrivains de E atteints par chaque ROUTE (registre §3, complément R01).
EXPECTED_SINKS = {"certified": {INSERT_E}, "events": {UPDATE_E, DELETE_E}}
OBSERVATIONS = ("core.product_analytics.finalization:observe_proof",
                "core.product_analytics.event_lifecycle:_observe_attempt",
                "core.product_analytics.event_lifecycle:inspect_event_integrity",
                "core.product_analytics.participation_lifecycle:observe_participation_purge",
                "core.product_analytics.campaign_lifecycle:observe_campaign_purge",
                "core.product_analytics.campaign_lifecycle:_campaign_observation",
                "core._activity_event_lifecycle:inspect_event", "core._activity_event_lifecycle:inspect_events_page")
_BOUNDARY_ALIASES = {"pb": "core._activity_proof_lifecycle", "eb": "core._activity_event_lifecycle",
                     "sb": "core._activity_participation_lifecycle", "cb": "core._activity_campaign_lifecycle"}


def route_registry(sources) -> dict:
    """ROUTES lues STATIQUEMENT dans core/_activity_lifecycle_sweeps.py :
    {nom de constante: (module de frontière, fonction de page)}."""
    tree = ast.parse(sources["core._activity_lifecycle_sweeps"])
    names = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names[target.id] = node.value.value
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Route" and len(node.args) >= 3:
            name, boundary, function = node.args[:3]
            key = names.get(getattr(name, "id", None), "?")
            assert key not in found, f"route dupliquée {key}"
            found[key] = (_BOUNDARY_ALIASES.get(getattr(boundary, "id", None), "?"), getattr(function, "value", "?"))
    return found


def closure_problems(sources) -> list:
    """Écarts au registre positif fermé (liste vide : fermeture établie)."""
    graph = build_graph(sources)
    problems = [f"unresolved {where}: {what}" for where, what in graph.unresolved]
    sites = mutation_sites(sources)
    if sites != EXPECTED_MUTATION_SITES:
        problems.append(f"mutation sites {sorted(sites ^ EXPECTED_MUTATION_SITES)}")
    if graph.referrers(INSERT_E) != {W20, STAGE_C}:
        problems.append(f"_event_row referrers {sorted(graph.referrers(INSERT_E))}")
    if graph.referrers(STAGE_C) != {"core.product_analytics.finalization:_record"}:
        problems.append(f"_stage_certified_event referrers {sorted(graph.referrers(STAGE_C))}")
    for sink in (UPDATE_E, DELETE_E):
        if graph.referrers(sink) != {"core.product_analytics.event_lifecycle:expire_event_scopes"}:
            problems.append(f"{sink} referrers {sorted(graph.referrers(sink))}")
    for excluded in (W20,) + W27:
        if graph.referrers(excluded):
            problems.append(f"excluded {excluded} referenced by {sorted(graph.referrers(excluded))}")
    routes = route_registry(sources)
    if routes != EXPECTED_ROUTES:
        problems.append(f"routes {sorted(set(routes.items()) ^ set(EXPECTED_ROUTES.items()))}")
    for name, (module, function) in EXPECTED_ROUTES.items():
        reached = {sink for sink in SINKS if sink in graph.reach(f"{module}:{function}")}
        if reached != EXPECTED_SINKS.get(name, set()):
            problems.append(f"route {name} reaches {sorted(reached)}")
    for observation in OBSERVATIONS:
        reached = [sink for sink in SINKS if sink in graph.reach(observation)]
        if observation not in graph.nodes or reached:
            problems.append(f"observation {observation} reaches {reached}")
    return problems


def test_l06_the_json_writers_and_the_ten_routes_are_exactly_the_closed_register(capsys):
    sources = production_sources()
    assert closure_problems(sources) == []
    graph = build_graph(sources)
    lines = [f"{name}: {module}.{function} -> {sorted(EXPECTED_SINKS.get(name, ())) or 'no E writer'}"
             for name, (module, function) in EXPECTED_ROUTES.items()]
    _publish(capsys, "l06-routes", "\n".join(lines) + f"\nreference graph nodes {len(graph.nodes)}")
    # Épreuve positive : le graphe n'est pas vide de sens.
    assert INSERT_E in graph.reach("core._activity_proof_lifecycle:recover_certified_page")
    assert {UPDATE_E, DELETE_E} <= graph.reach("core._activity_event_lifecycle:expire_events_page")
    # Registre exécuté : mêmes dix routes, dans l'ordre du registre, résolues à l'appel.
    assert [r.name for r in sweeps.ROUTES] == list(sweeps.ROUTE_NAMES) == list(EXPECTED_ROUTES)
    for route in sweeps.ROUTES:
        assert (route.boundary.__name__, route.function) == EXPECTED_ROUTES[route.name]
        assert route.page() is getattr(route.boundary, route.function)


def test_l06_the_orchestrator_consumes_only_the_registry_and_rereads_only_certified():
    source = (REPO_ROOT / "core" / "_activity_orchestrator.py").read_text(encoding="utf-8")
    assert "sweeps.ROUTES" in source and "route.page()(" in source
    heads = re.findall(r"ROUTES_BY_NAME\[([^\]]+)\]", source)
    assert heads and set(heads) == {"sweeps.CERTIFIED"}, heads  # réexamen de tête : route certified seule
    assert "Route(" not in source  # aucune onzième route construite hors registre


def _with(sources, module, extra):
    changed = dict(sources)
    changed[module] = changed.get(module, "") + "\n\n" + extra + "\n"
    return changed


NEGATIVE_FIXTURES = {
    "alias_call_w20": ("core.a3_fixture", "from core.product_analytics import events as anything\n\n"
                                          "def handler(db):\n    return anything.record_event(db)"),
    "symbol_import_w20": ("core.a3_fixture", "from core.product_analytics.events import record_event as rec\n\n"
                                             "def handler(db):\n    return rec(db)"),
    "intra_module_w20": ("core.product_analytics.events", "def _shortcut(db):\n    return record_event(db)"),
    "orm_insert_elsewhere": ("core.a3_fixture", "from core.models import ProductActivityEvent\n\n"
                                                "def forge():\n    return ProductActivityEvent(id=1)"),
    "orm_update_elsewhere": ("core.a3_fixture", "from sqlalchemy import update\n"
                                                "from core.models import ProductActivityEvent\n\n"
                                                "def forge():\n    return update(ProductActivityEvent)"),
    "sql_insert_elsewhere": ("core.a3_fixture", "def forge(conn):\n"
                                                "    conn.execute('INSERT INTO product_activity_events VALUES (1)')"),
    "sql_update_elsewhere": ("core.a3_fixture", "def forge(conn):\n    conn.execute(\"update public."
                                                "product_activity_events set retention_scopes = '{}'\")"),
    "w31_mutation": ("core.product_analytics.event_lifecycle",
                     "def inspect_event_integrity(db, *, event_id):\n    return _prune(db, None, (), None)"),
    "mutating_observation": ("core.product_analytics.finalization",
                             "def observe_proof(db, *, proof_id):\n    return _record(db, None, None, None)"),
    "w27_composed": ("core.a3_fixture", "from core import _activity_event_finalization as boundary\n\n"
                                        "def handler(engine):\n    return boundary.finalize_in_transaction(engine)"),
    "getattr_indirection": ("core.a3_fixture", "from core.product_analytics import events\n\n"
                                               "def handler():\n    return getattr(events, 'record_event')"),
    "relative_import": ("core.a3_fixture", "from .product_analytics import events\n\n"
                                           "def handler():\n    return events"),
    "dynamic_import": ("core.a3_fixture", "import importlib\n\n"
                                          "def handler():\n    return importlib.import_module('core')"),
    "stage_from_elsewhere": ("core.product_analytics.campaign_lifecycle",
                             "from core.product_analytics import events\n\n"
                             "def _shortcut(db):\n    return events._stage_certified_event(db)"),
    "prune_from_k3": ("core.product_analytics.campaign_lifecycle",
                      "def _shortcut(db):\n    return event_lifecycle._prune(db, None, (), None)"),
}
ROUTE_FIXTURES = {
    "eleventh_route": ("    Route(CERTIFIED, pb, \"recover_certified_page\"",
                       "    Route(\"extra\", pb, \"recover_certified_page\", 1.0, 1, None, None, None, (), (), (), (),"
                       " (), None, None, False, 1.0, 1.0),\n    Route(CERTIFIED, pb, \"recover_certified_page\""),
    "substituted_callback": ("Route(EVENTS, eb, \"expire_events_page\"", "Route(EVENTS, eb, \"inspect_events_page\""),
    "substituted_boundary": ("Route(CAMPAIGNS, cb, \"purge_campaigns_page\"",
                             "Route(CAMPAIGNS, sb, \"purge_campaigns_page\""),
}


@pytest.mark.parametrize("fixture", sorted(NEGATIVE_FIXTURES))
def test_l06_each_negative_graph_fixture_is_detected(fixture):
    module, extra = NEGATIVE_FIXTURES[fixture]
    sources = production_sources()
    if module == "core.product_analytics.campaign_lifecycle":
        assert "from core.product_analytics import" in sources[module]
    assert closure_problems(_with(sources, module, extra)) != [], fixture


@pytest.mark.parametrize("fixture", sorted(ROUTE_FIXTURES))
def test_l06_each_negative_route_fixture_is_detected(fixture):
    old, new = ROUTE_FIXTURES[fixture]
    sources = production_sources()
    text = sources["core._activity_lifecycle_sweeps"]
    assert text.count(old) == 1, fixture
    sources["core._activity_lifecycle_sweeps"] = text.replace(old, new)
    assert closure_problems(sources) != [], fixture


W_REGISTER = {  # AF1-R6 (ordre historique) : classe cible, symbole exact, appelants internes au SHA A2
    "W01": ("DURCIR", "campaigns:create_campaign", set()),
    "W02": ("EXCLURE", "campaigns:revise_campaign_policies", set()),
    "W03": ("EXCLURE", "campaigns:activate_campaign", set()),
    "W04": ("CONSERVER interne", "campaigns:apply_activation", {"campaigns:activate_campaign",
                                                               "cohort:activate_cohort_campaign"}),
    "W05": ("EXCLURE", "campaigns:close_campaign", set()),
    "W06": ("EXCLURE", "campaigns:cancel_campaign", set()),
    "W07": ("DURCIR", "cohort:define_cohort", set()),
    "W07/add": ("DURCIR", "cohort:add_cohort_seat", set()),
    "W07/helper": ("DURCIR", "cohort:_flush_or_conflict", {"cohort:define_cohort", "cohort:add_cohort_seat",
                                                         "cohort:bind_seat_to_activated_invitation",
                                                         "cohort:record_seat_authorization"}),
    "W08": ("DURCIR", "cohort:activate_cohort_campaign", set()),
    "W09": ("DURCIR", "cohort:bind_seat_to_activated_invitation", set()),
    "W10": ("DURCIR", "cohort:record_seat_authorization", set()),
    "W11": ("DURCIR", "cohort:admit_at_first_eligible_login", {"cohort:attempt_first_login_admission"}),
    "W12": ("DURCIR", "cohort:attempt_first_login_admission", set()),
    "W12/mark": ("DURCIR", "cohort:_mark_admission_failure", {"cohort:attempt_first_login_admission"}),
    "W13": ("EXCLURE", "participation:enroll_participant", set()),
    "W13/j0": ("EXCLURE", "participation:enroll_at_first_eligible_login", set()),
    "W14": ("CONSERVER interne", "participation:first_eligible_login", {"cohort:admit_at_first_eligible_login",
                                                                       "participation:enroll_at_first_eligible_login"}),
    "W14/insert": ("CONSERVER interne", "participation:_insert", {"participation:enroll_participant",
                                                                 "participation:first_eligible_login"}),
    "W15": ("CONDITIONNEL", "participation:withdraw_participant", set()),
}


def _pa(symbol):
    return f"core.product_analytics.{symbol}"


def test_l06_the_w01_w15_parent_mutations_keep_their_internal_edges_and_are_never_composed(capsys):
    sources = production_sources()
    graph = build_graph(sources)
    composed = set()
    for module, function in EXPECTED_ROUTES.values():
        composed |= graph.reach(f"{module}:{function}")
    entries = set()
    for node in graph.nodes:
        if node.startswith(("api:", "scripts.", "core.evaluation_worker", "diagnostics.")):
            entries |= graph.reach(node)
    lines = []
    for key, (klass, symbol, callers) in W_REGISTER.items():
        node = _pa(symbol)
        assert node in graph.nodes, key
        assert graph.referrers(node) == {_pa(c) for c in callers}, (key, graph.referrers(node))
        assert node not in composed and node not in entries, key  # aucune route 2C, aucune entrée réelle
        assert not {sink for sink in SINKS if sink in graph.reach(node)}, key  # pas un écrivain de E
        lines.append(f"{key} {klass} {symbol} callers={sorted(callers) or '-'}")
    _publish(capsys, "l06-w01-w15", "\n".join(lines))
    # Dormance : aucune entrée réelle (API, scripts, workers, diagnostics) n'atteint Analytics.
    assert not [n for n in entries if n.startswith(("core.product_analytics", "core._activity_"))]


# --------------------------------------------------------------------------
# A3-L06 / L11 — Rôles synthétiques sur PostgreSQL jetable (méthode locale)
# --------------------------------------------------------------------------

def _role_name(purpose):
    return f"oryx_a3_{purpose}_{uuid.uuid4().hex[:8]}"


@pytest.fixture
def synthetic_roles(engine):
    """Rôles NOLOGIN du serveur jetable, supprimés au retour. `excluded` :
    USAGE + SELECT sur E/P/C, aucun DML ; `writers` : groupe muni d'INSERT /
    UPDATE sur E ; `inherit` / `noinherit` : membres de `writers`."""
    names = SimpleNamespace(excluded=_role_name("excluded"), writers=_role_name("writers"),
                            inherit=_role_name("inherit"), noinherit=_role_name("noinherit"))
    with engine.begin() as conn:
        assert_disposable_connection(conn)
        conn.execute(sa.text(f"CREATE ROLE {names.excluded} NOLOGIN"))
        conn.execute(sa.text(f"CREATE ROLE {names.writers} NOLOGIN"))
        conn.execute(sa.text(f"CREATE ROLE {names.inherit} NOLOGIN INHERIT IN ROLE {names.writers}"))
        conn.execute(sa.text(f"CREATE ROLE {names.noinherit} NOLOGIN NOINHERIT IN ROLE {names.writers}"))
        for role in vars(names).values():
            conn.execute(sa.text(f"GRANT USAGE ON SCHEMA public TO {role}"))
            conn.execute(sa.text(f"GRANT SELECT ON {EVENTS}, {P}, {C} TO {role}"))
        conn.execute(sa.text(f"GRANT INSERT, UPDATE ON {EVENTS} TO {names.writers}"))
    try:
        yield names
    finally:
        with engine.begin() as conn:
            for role in (names.inherit, names.noinherit, names.excluded, names.writers):
                conn.execute(sa.text(f"DROP OWNED BY {role}"))
                conn.execute(sa.text(f"DROP ROLE {role}"))


def _as(engine, role, statement, **params):
    """Instruction sous SET ROLE `role` dans une transaction TOUJOURS annulée :
    'allowed' ou le SQLSTATE du refus PostgreSQL."""
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(sa.text(f"SET LOCAL ROLE {role}"))
            conn.execute(sa.text(statement), params)
            return "allowed"
        except sa.exc.DBAPIError as exc:
            return exc.orig.pgcode
        finally:
            transaction.rollback()


def _copy_insert(engine, source="id = :i"):
    """INSERT valide d'une copie de E (identifiants neufs générés par le serveur)."""
    columns = _event_columns(engine)
    fresh = {"id": "gen_random_uuid()", "idempotency_key": "gen_random_uuid()", "visit_id": "gen_random_uuid()"}
    return (f"INSERT INTO {EVENTS} ({', '.join(columns)}) SELECT {', '.join(fresh.get(c, c) for c in columns)} "
            f"FROM {EVENTS} WHERE {source}")


def _dml(engine, template_id):
    return {
        "insert_e": (_copy_insert(engine), {"i": template_id}),
        "update_e": (f"UPDATE {EVENTS} SET updated_at = updated_at WHERE id = :i", {"i": template_id}),
        "delete_e": (f"DELETE FROM {EVENTS} WHERE id = :i", {"i": template_id}),
        "update_p": (f"UPDATE {P} SET participation_status = participation_status", {}),
        "update_c": (f"UPDATE {C} SET status = status", {}),
        "share_p": (f"SELECT 1 FROM {P} FOR SHARE", {}),
        "share_c": (f"SELECT 1 FROM {C} FOR SHARE", {}),
    }


def test_l06_an_excluded_role_is_refused_every_dml_and_lock_on_e_and_parents(db, clock, synthetic_roles):
    a, _, template = s2_json_only(db, clock)
    before = image(db)
    verdicts = {name: _as(db, synthetic_roles.excluded, sql, **params) for name, (sql, params) in
                _dml(db, template.id).items()}
    assert verdicts == dict.fromkeys(verdicts, "42501"), verdicts  # insufficient_privilege, réel
    assert image(db) == before
    del a


def test_l06_inheritance_set_role_public_and_security_definer_open_indirect_paths(db, clock, synthetic_roles,
                                                                                  capsys):
    """Méthode locale : héritage, SET ROLE, PUBLIC et EXECUTE SECURITY
    DEFINER ouvrent des chemins d'écriture ; chacun est observé puis refermé."""
    _, _, template = s2_json_only(db, clock)
    insert, params = _dml(db, template.id)["insert_e"]
    roles = synthetic_roles
    observed = {"inherit": _as(db, roles.inherit, insert, **params),
                "noinherit": _as(db, roles.noinherit, insert, **params),
                "noinherit_set_role": _as(db, roles.noinherit, f"SET LOCAL ROLE {roles.writers}; " + insert, **params)}
    privileged(db, f"GRANT INSERT ON {EVENTS} TO PUBLIC")
    try:
        observed["excluded_via_public"] = _as(db, roles.excluded, insert, **params)
    finally:
        privileged(db, f"REVOKE INSERT ON {EVENTS} FROM PUBLIC")
    observed["excluded_after_revoke"] = _as(db, roles.excluded, insert, **params)
    function = f"oryx_a3_definer_{uuid.uuid4().hex[:8]}"
    body = _copy_insert(db, source="id = template") + " RETURNING 1"
    privileged(db, f"CREATE FUNCTION {function}(template uuid) RETURNS integer LANGUAGE sql SECURITY DEFINER "
                   f"SET search_path = public AS $$ {body} $$")
    try:
        call = f"SELECT {function}(:i)"
        observed["definer_default_execute"] = _as(db, roles.excluded, call, **params)  # EXECUTE à PUBLIC par défaut
        privileged(db, f"REVOKE EXECUTE ON FUNCTION {function}(uuid) FROM PUBLIC")
        observed["definer_after_revoke"] = _as(db, roles.excluded, call, **params)
    finally:
        privileged(db, f"DROP FUNCTION {function}(uuid)")
    _publish(capsys, "l06-roles", f"pg {server_version(db)}\n" + "\n".join(f"{k} {v}" for k, v in observed.items()))
    assert observed == {"inherit": "allowed", "noinherit": "42501", "noinherit_set_role": "allowed",
                        "excluded_via_public": "allowed", "excluded_after_revoke": "42501",
                        "definer_default_execute": "allowed", "definer_after_revoke": "42501"}
    assert rows(db, f"SELECT count(*) AS n FROM {EVENTS}")[0]["n"] == 1  # toutes les tentatives annulées


def test_l06_the_share_lock_of_the_protocol_requires_an_update_right_on_the_parents(db, clock, synthetic_roles,
                                                                                   capsys):
    """Constat L11 (méthode locale) : FOR SHARE exige un droit UPDATE (au
    moins une colonne) sur P et C ; DELETE / TRUNCATE ne suffisent pas. Un
    principal qui protège ses parents par P/C S détient donc un UPDATE
    résiduel sur au moins une colonne de ces parents."""
    s2_json_only(db, clock)
    role = synthetic_roles.excluded
    observed = {}
    for grant in ("DELETE", "TRUNCATE", "UPDATE (notice_version)"):
        privileged(db, f"GRANT {grant} ON {P} TO {role}")
        observed[grant] = _as(db, role, f"SELECT 1 FROM {P} FOR SHARE")
        privileged(db, f"REVOKE {grant.split()[0]} ON {P} FROM {role}" if "(" not in grant
                   else f"REVOKE UPDATE (notice_version) ON {P} FROM {role}")
    privileged(db, f"GRANT UPDATE (notice_version) ON {P} TO {role}")
    observed["residual_update"] = _as(db, role, f"UPDATE {P} SET notice_version = notice_version")
    privileged(db, f"REVOKE UPDATE (notice_version) ON {P} FROM {role}")
    _publish(capsys, "l06-share-lock-privilege", f"pg {server_version(db)}\n"
             + "\n".join(f"{k} {v}" for k, v in observed.items()))
    assert observed == {"DELETE": "42501", "TRUNCATE": "42501", "UPDATE (notice_version)": "allowed",
                        "residual_update": "allowed"}


def test_l11_the_bench_identity_inventory_does_not_exclude_a_direct_writer(db, capsys):
    """Constat L11-C01 (local) : l'identité de connexion du banc, qui a aussi
    exécuté les migrations (même URL, comme core/db.py et alembic/env.py),
    possède E/P/C et y détient INSERT/UPDATE/DELETE ; aucun RLS, aucun
    déclencheur utilisateur sur E/P/C. Le dépôt n'établit aucune séparation
    du propriétaire de schéma et des principaux d'exploitation : bypass NON
    EXCLU (preuve insuffisante), branche A3 structure à ouvrir sous mandat
    séparé. Aucune conclusion sur les droits réels de production."""
    inventory = rows(db, """
        SELECT current_user = r.rolname AS self, r.rolsuper, r.rolbypassrls,
               (SELECT bool_and(pg_get_userbyid(c.relowner) = current_user) FROM pg_class c
                 WHERE c.relname IN (:e, :p, :c) AND c.relnamespace = 'public'::regnamespace) AS owner,
               (SELECT bool_and(has_table_privilege(c.oid, 'INSERT') AND has_table_privilege(c.oid, 'UPDATE')
                                AND has_table_privilege(c.oid, 'DELETE')) FROM pg_class c
                 WHERE c.relname IN (:e, :p, :c) AND c.relnamespace = 'public'::regnamespace) AS dml,
               (SELECT bool_or(c.relrowsecurity) FROM pg_class c
                 WHERE c.relname IN (:e, :p, :c) AND c.relnamespace = 'public'::regnamespace) AS rls,
               (SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                 WHERE NOT t.tgisinternal AND c.relname IN (:e, :p, :c)) AS user_triggers
          FROM pg_roles r WHERE r.rolname = current_user""", e=EVENTS, p=P, c=C)[0]
    _publish(capsys, "l11-inventory", f"pg {server_version(db)}\n"
             + "\n".join(f"{k} {v}" for k, v in inventory.items()))
    assert inventory["self"] and inventory["owner"] and inventory["dml"]
    assert inventory["rls"] is False and inventory["user_triggers"] == 0
    db_source = (REPO_ROOT / "core" / "db.py").read_text(encoding="utf-8")
    env_source = (REPO_ROOT / "alembic" / "env.py").read_text(encoding="utf-8")
    assert "DATABASE_URL" in db_source and "DATABASE_URL" in env_source  # même variable : identité non séparée


# --------------------------------------------------------------------------
# A3-L07 — Issues incertaines de C : relecture exacte, jamais de recréation
# --------------------------------------------------------------------------

@pytest.mark.parametrize("really_commit", [True, False])
def test_l07_a_lost_ack_is_established_by_the_exact_reread_and_never_recreated(db, clock, really_commit):
    proof = _certified(db)
    clock.advance(seconds=1)
    seen, remove = _lose_commit(db, f"INSERT INTO {EVENTS}", really_commit=really_commit)
    try:
        outcome = pb.recover_certified_proof(db, proof_id=proof.proof_id)
    finally:
        remove()
    assert seen == ["lost"]
    counts = (len(rows(db, f"SELECT 1 FROM {EVENTS}")), len(rows(db, f"SELECT 1 FROM {ATTRIBUTIONS}")))
    if really_commit:
        assert outcome.outcome == pb.FINALIZED and counts == (1, 1)  # établi par la relecture du bloc C
    else:
        assert outcome.outcome == pb.UNKNOWN and counts == (0, 0)  # aucun succès présumé
        assert pb.recover_certified_proof(db, proof_id=proof.proof_id).outcome == pb.FINALIZED  # réexécution explicite
    before = image(db)
    replay = pb.recover_certified_proof(db, proof_id=proof.proof_id)
    assert replay.outcome != pb.FINALIZED or image(db) == before  # aucun deuxième E/A, aucune écriture
    assert (len(rows(db, f"SELECT 1 FROM {EVENTS}")), len(rows(db, f"SELECT 1 FROM {ATTRIBUTIONS}"))) == (1, 1)


def test_l07_a_purge_between_the_effect_and_the_observation_is_never_claimed_nor_recreated(db, clock):
    """Effet committé, ACK perdu, puis E/A/R supprimées (FIXTURE PRIVILÉGIÉE,
    simulation d'une purge) AVANT l'observation : issue non démontrable,
    jamais FINALIZED, aucune recréation de E/A/R ni ajout de finalité."""
    proof = _certified(db)
    clock.advance(seconds=1)

    def purged_meanwhile():
        privileged(db, f"DELETE FROM {REGISTRY} WHERE id = :i", i=proof.proof_id)
        privileged(db, f"DELETE FROM {ATTRIBUTIONS}")
        privileged(db, f"DELETE FROM {EVENTS}")
    seen, remove = _lose_commit(db, f"INSERT INTO {EVENTS}", really_commit=True, between=purged_meanwhile)
    try:
        outcome = pb.recover_certified_proof(db, proof_id=proof.proof_id)
    finally:
        remove()
    assert seen == ["lost"] and outcome.outcome != pb.FINALIZED
    assert outcome.outcome in (pb.UNKNOWN, pb.ABSENT)
    assert image(db)[EVENTS] == image(db)[ATTRIBUTIONS] == image(db)[REGISTRY] == []


# --------------------------------------------------------------------------
# A3-L08 — Budget K3 (D4-Q07 local) à chaque point, observation comprise
# --------------------------------------------------------------------------

class Ticks:
    """Horloge MONOTONE scriptée du budget (cl._monotonic, banc) : 0 jusqu'au
    déclenchement, puis au-delà du budget de 10 s."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def trip(self):
        self.now = cl.GLOBAL_SCAN_BUDGET_SECONDS + 1.0


def _k3_with_documents(db, clock, extra=3):
    a = _empty_expired(db, clock)
    for _ in range(extra):
        _outsider_event(db, clock)
    clock.set(_campaign_deadline(db, a))
    return a


def _arm(monkeypatch, ticks, point):
    """Déclenche l'épuisement du budget au point nommé de purge_campaign."""
    calls = {"reference": 0, "scan": 0, "clock": 0}
    if point == "first_scan_entry":
        real = cl._event_scope_scan

        def scan(db, campaign_id, budget):
            calls["scan"] += 1
            if calls["scan"] == 1:
                ticks.trip()
            return real(db, campaign_id, budget)
        monkeypatch.setattr(cl, "_event_scope_scan", scan)
    elif point in ("during_first_scan", "during_second_scan"):
        real_scan, real_reference = cl._event_scope_scan, retention.campaign_reference

        def scan(db, campaign_id, budget):
            calls["scan"] += 1
            return real_scan(db, campaign_id, budget)

        def reference(document, campaign_id):
            calls["reference"] += 1
            if (point == "during_first_scan" and calls["scan"] == 1 and calls["reference"] == 1) or (
                    point == "during_second_scan" and calls["scan"] == 2 and not ticks.now):
                ticks.trip()
            return real_reference(document, campaign_id)
        monkeypatch.setattr(cl, "_event_scope_scan", scan)
        monkeypatch.setattr(retention, "campaign_reference", reference)
    elif point == "before_second_read":
        real = cl._cohort_problem

        def cohort(campaign, cohort_row, seats):
            ticks.trip()
            return real(campaign, cohort_row, seats)
        monkeypatch.setattr(cl, "_cohort_problem", cohort)
    elif point == "before_delete":
        real = proofs.server_clock

        def server_clock(db):
            calls["clock"] += 1
            if calls["clock"] == 2:  # horloge de décision, après la seconde lecture
                ticks.trip()
            return real(db)
        monkeypatch.setattr(proofs, "server_clock", server_clock)
    return calls


BUDGET_POINTS = ("first_scan_entry", "during_first_scan", "before_second_read", "during_second_scan",
                 "before_delete")


@pytest.mark.parametrize("point", BUDGET_POINTS)
def test_l08_an_exhausted_budget_at_each_point_deletes_nothing_and_signals_unknown(db, clock, monkeypatch, point):
    a = _k3_with_documents(db, clock)
    bench = pytest.MonkeyPatch()  # banc annulable sans défaire l'horloge déterministe
    ticks = Ticks()
    bench.setattr(cl, "_monotonic", ticks)
    deletes = []

    def watch(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("DELETE"):
            deletes.append(statement.split()[2])
    sa.event.listen(db, "before_cursor_execute", watch)
    before = image(db)
    calls = _arm(bench, ticks, point)
    try:
        outcome = k3_purge(db, a)
    finally:
        sa.event.remove(db, "before_cursor_execute", watch)
        bench.undo()
    assert (outcome.outcome, outcome.reason) == (cb.UNKNOWN, cl.SCAN_BUDGET_EXCEEDED), (point, outcome)
    assert deletes == [] and image(db) == before  # aucun DELETE L/H/C, aucune approximation
    if point == "during_second_scan":
        assert calls["scan"] == 2
    monkeypatch.setattr(cl, "_monotonic", Ticks())  # unité ultérieure indépendante : budget neuf
    assert k3_purge(db, a) == K3_PURGED


def test_l08_the_server_cursor_is_closed_when_the_budget_interrupts_a_scan(db, clock, monkeypatch):
    a = _k3_with_documents(db, clock)
    ticks = Ticks()
    monkeypatch.setattr(cl, "_monotonic", ticks)
    _arm(monkeypatch, ticks, "during_first_scan")
    with Session(bind=db, autoflush=False) as session:
        decision = cl.purge_campaign(session, campaign_id=a)
        assert decision.reason == cl.SCAN_BUDGET_EXCEEDED
        assert session.execute(sa.text("SELECT count(*) FROM pg_cursors")).scalar_one() == 0
        session.rollback()


@pytest.mark.parametrize("point", ["entry", "during", "after_last"])
def test_l08_an_observation_beyond_its_budget_never_establishes_an_absence(db, clock, monkeypatch, point):
    _k3_with_documents(db, clock)
    gone = uuid.uuid4()  # campagne absente : l'observation atteint le scan global
    bench = pytest.MonkeyPatch()  # banc annulable sans défaire l'horloge déterministe
    ticks = Ticks()
    bench.setattr(cl, "_monotonic", ticks)
    if point == "entry":
        real = cl._dependency_problem

        def dependency(db_, campaign_id, budget):
            ticks.trip()
            return real(db_, campaign_id, budget)
        bench.setattr(cl, "_dependency_problem", dependency)
    elif point == "during":
        _arm(bench, ticks, "during_first_scan")
    else:
        real = cl._campaign

        def last_read(db_, campaign_id, *, mode=None):
            result = real(db_, campaign_id, mode=mode)
            if mode is None:
                ticks.trip()  # après la DERNIÈRE relecture, avant la conclusion
            return result
        bench.setattr(cl, "_campaign", last_read)
    before = image(db)
    try:
        observation = committed(db, lambda s: cl.observe_campaign_purge(s, campaign_id=gone))
    finally:
        bench.undo()
    assert observation == cl.Observation(cl.UNKNOWN, cl.SCAN_BUDGET_EXCEEDED)  # absence non établie
    assert image(db) == before
    assert committed(db, lambda s: cl.observe_campaign_purge(s, campaign_id=gone)) == cl.Observation(cl.ABSENT)


def test_l08_scan_and_unit_durations_are_measured_distinctly(db, clock, monkeypatch, capsys):
    a = _k3_with_documents(db, clock, extra=20)
    real = cl._event_scope_scan
    scans = []

    def timed(session, campaign_id, budget):
        start = time.perf_counter()
        result = real(session, campaign_id, budget)
        scans.append((time.perf_counter() - start, result[1]))
        return result
    monkeypatch.setattr(cl, "_event_scope_scan", timed)
    documents = rows(db, f"SELECT count(*) AS n, coalesce(sum(pg_column_size(retention_scopes)), 0) AS bytes "
                         f"FROM {EVENTS}")[0]
    start = time.perf_counter()
    outcome = k3_purge(db, a)
    unit = time.perf_counter() - start
    _publish(capsys, "l08-measure", f"pg {server_version(db)}\ndocuments {documents['n']} json_bytes "
             f"{documents['bytes']}\nscans {len(scans)} " + " ".join(f"{d * 1000:.2f}ms/{n}docs" for d, n in scans)
             + f"\nunit {unit * 1000:.2f}ms outcome {outcome.outcome}")
    assert outcome == K3_PURGED and len(scans) == 2  # deux lectures globales effectives
    assert all(n == documents["n"] for _, n in scans)
    assert sum(d for d, _ in scans) <= unit  # le scan seul est mesuré distinctement de l'unité


# --------------------------------------------------------------------------
# A3-L09 — Non-régression : les deux écrivains de E gardent P/C S jusqu'au COMMIT
# --------------------------------------------------------------------------

def _probe(observer, statement, **params):
    """Sonde NOWAIT depuis une connexion indépendante, transaction annulée."""
    with observer.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(sa.text(statement), params)
            return "granted"
        except sa.exc.OperationalError as exc:
            return exc.orig.pgcode
        finally:
            transaction.rollback()


def _probes(observer, campaign_id, user_id):
    out = {}
    for label, table, where in (("P", P, "campaign_id = :c AND user_id = :u"), ("C", C, "id = :c")):
        for mode in ("UPDATE", "SHARE"):
            out[f"{label} {mode}"] = _probe(observer, f"SELECT 1 FROM {table} WHERE {where} FOR {mode} NOWAIT",
                                            c=campaign_id, u=user_id)
    return out


HELD = {"P UPDATE": "55P03", "P SHARE": "granted", "C UPDATE": "55P03", "C SHARE": "granted"}
FREE = dict.fromkeys(HELD, "granted")


def test_l09_w20_and_w25_hold_p_and_c_share_until_commit(db, clock, actors, capsys):
    from tests.activity_proof_support import open_wave
    campaign = open_wave(db, USER_A)
    clock.advance(seconds=1)
    now = common.utcnow()
    request = {"user_id": USER_A, "visit_id": uuid.uuid4(), "idempotency_key": uuid.uuid4(),
               "event_type": "coach_used", "surface": "coach", "executed_route": None, "source": "client_signal",
               "source_operation_kind": None, "source_operation_id": None, "outcome": "succeeded",
               "delivery_status": "not_applicable", "occurred_at": now, "resolved_at": now, "delivered_at": None}
    w20 = Holder(db, lambda s: pe.record_event(s, **request))
    held_w20 = _probes(actors.observer, campaign, USER_A)
    w20.commit()
    free_w20 = _probes(actors.observer, campaign, USER_A)
    proof = _certified(db, campaign_id=campaign)
    clock.advance(seconds=1)
    w25 = Holder(db, lambda s: fz.finalize_certified_proof(s, proof_id=proof.proof_id))
    assert w25.value.state == fz.RECORDED
    held_w25 = _probes(actors.observer, campaign, USER_A)
    w25.commit()
    free_w25 = _probes(actors.observer, campaign, USER_A)
    _publish(capsys, "l09-writers-hold-share", f"pg {server_version(db)}\nW20 held {held_w20}\nW25 held {held_w25}")
    assert held_w20 == held_w25 == HELD  # P S et C S tenus jusqu'au COMMIT : P X / C X attendraient
    assert free_w20 == free_w25 == FREE


def test_l09_the_c_writer_keeps_its_historical_order_and_last_clock_inside_the_savepoint():
    """Ordre historique de C au SHA A2 (source) : verrous K, P S, C S, V S, I
    lue, R X, lectures E/A, U KS, horloge ; puis SAVEPOINT : E, A, R, flush,
    DERNIÈRE horloge DANS le SAVEPOINT."""
    lock = (REPO_ROOT / "core" / "product_analytics" / "finalization.py").read_text(encoding="utf-8")
    body = lock[lock.index("def _record("):lock.index("def finalize_certified_proof(")]
    order = ["begin_nested", "_stage_certified_event", "_attribution", "_mark_recorded", "server_clock"]
    positions = [body.index(token) for token in order]
    assert positions == sorted(positions), positions
    locks = lock[lock.index("def _lock("):lock.index("def _recorded_problem(")]
    sequence = ["lock_keys", "ProductCampaignParticipant", "lock_campaign", "ProductActivitySession",
                "with_for_update()", "key_share=True", "server_clock"]
    found = [locks.index(token) for token in sequence]
    assert found == sorted(found), found
    assert "shared=True" in locks


# --------------------------------------------------------------------------
# A3-L07 / L09 — W24 : deux contre-épreuves nominatives non réglables, au
# VÉRITABLE pont (core/_activity_proof_bridge._certify), runner F2 réel.
# Placées EN DERNIER : le schéma F2 complet (fixture `schema` du pont)
# remplace celui des essais précédents de ce module.
# --------------------------------------------------------------------------

from core import _activity_proof_bridge as bridge  # noqa: E402 — section W24
from core import _activity_transactions as tx  # noqa: E402
from tests.activity_proof_support import definitive_rows  # noqa: E402
from tests.authz_f2_support import create_command  # noqa: E402
from tests.test_activity_a2_bridge import UNKNOWN as BRIDGE_UNKNOWN  # noqa: E402
from tests.test_activity_a2_bridge import US, _wave_end, go, settles, the_proof  # noqa: E402,F401
from tests.test_activity_a2_bridge import analytics  # noqa: E402,F401 — fixture
from tests.test_activity_a2_bridge import image as bridge_image  # noqa: E402
from tests.test_activity_proof_bridge import alice, env, exact, run, schema, spy, wave  # noqa: E402,F401


class Invocations:
    """Compte les invocations RÉELLES de proofs._certify_guarded (service A2)."""

    def __init__(self, monkeypatch, after=None):
        self.count, self.real = 0, proofs._certify_guarded
        self.after = after

        def counted(db, **kwargs):
            self.count += 1
            decision = self.real(db, **kwargs)
            if self.after is not None:
                self.after()  # après flush et t1 : refus de garde injecté (banc)
            return decision
        monkeypatch.setattr(proofs, "_certify_guarded", counted)


def _dispositions(monkeypatch):
    spy_ = Calls(bridge._disposition)
    monkeypatch.setattr(bridge, "_disposition", spy_)
    return spy_.results


def test_w24_a2_never_invoked_no_settle_and_the_pending_proof_stays_exact(env, analytics, alice, spy, settles,
                                                                          monkeypatch, capsys):
    """A2 JAMAIS invoquée : après l'inscription pending confirmée, le
    contrôle de frontière (ouverture possédée A1) refuse l'unité de
    certification AVANT attempt.invoke ; 0 _certify_guarded, 0 settle, R
    pending exacte (xmin compris), zéro E/A, F2 exécuté une fois."""
    campaign = wave(analytics)
    invocations = Invocations(monkeypatch)
    dispositions = _dispositions(monkeypatch)
    real_open, opened_units, holder = bridge._open, [], {}

    def owner_refuses(session, engine):
        opened_units.append(1)
        if len(opened_units) == 3:  # A0, inscription, puis l'unité de certification
            holder["image"] = bridge_image(analytics)
            raise tx._NotOwned("refus du propriétaire de transaction (banc)")
        return real_open(session, engine)
    monkeypatch.setattr(bridge, "_open", owner_refuses)
    result = exact(spy, run(env, analytics, alice, create_command(), campaign))  # F2 : un seul appel, tel quel
    _publish(capsys, "w24-never-invoked", f"dispositions {dispositions}\ninvocations {invocations.count}\n"
                                          f"settles {len(settles)}\nreport {result.proof.state}/{result.proof.reason}")
    assert result.proof == BRIDGE_UNKNOWN
    assert invocations.count == 0 and settles == []
    assert dispositions[-1] == bridge.A2_NOT_REACHED
    assert bridge_image(analytics) == holder["image"]  # V/I/R exactes, xmin compris
    row = the_proof(analytics)
    assert (row["status"], row["certified_at"], row["resolved_at"]) == ("pending", None, None)
    assert definitive_rows(analytics) == (0, 0)


def test_w24_a2_invoked_temporal_refusal_after_flush_and_t1_is_never_settled(env, analytics, alice, spy, settles,
                                                                             monkeypatch, capsys):
    """A2 INVOQUÉE, refus _TemporalRefused à t1 (échéance de fenêtre atteinte
    après la promotion flushée) : 1 invocation, 0 settle, promotion annulée,
    R pending inchangée (xmin compris), zéro E/A, F2 unique."""
    campaign, end = _wave_end(analytics)
    holder = {}
    invocations = Invocations(monkeypatch)
    dispositions = _dispositions(monkeypatch)
    real = proofs._certify_guarded

    def before_certification(db, **kwargs):
        holder["image"] = bridge_image(analytics)
        return real(db, **kwargs)
    monkeypatch.setattr(proofs, "_certify_guarded", before_certification)
    invocations = Invocations(monkeypatch)
    result, units, _ = go(env, analytics, alice, campaign, script=[end - US] * 5 + [end])
    assert spy.calls == 1  # F2 exécuté une seule fois
    _publish(capsys, "w24-temporal-refusal", f"dispositions {dispositions}\ninvocations {invocations.count}\n"
                                             f"certification unit {' > '.join(units[2])}")
    assert result.proof == BRIDGE_UNKNOWN and settles == []
    assert invocations.count == 1 and dispositions[-1] == bridge.A2_GUARD_REFUSED
    assert bridge_image(analytics) == holder["image"]
    assert the_proof(analytics)["status"] == "pending"
    assert units[2][-2:] == ["clock", "ROLLBACK"] and "UPDATE R" in units[2]
    assert definitive_rows(analytics) == (0, 0)


@pytest.mark.parametrize("refusal", ["run", "unit"])
def test_w24_a2_invoked_run_or_unit_refusal_after_the_effect_is_never_settled(env, analytics, alice, spy, settles,
                                                                              monkeypatch, refusal):
    """Variantes de point de garde : refus de continuation (_RunRefused) ou
    de liaison d'unité (_UnitRefused) levé APRÈS l'effet du service (banc) :
    rollback de la promotion, 0 settle, R pending exacte."""
    campaign = wave(analytics)
    holder = {}
    error = proofs._RunRefused if refusal == "run" else proofs._UnitRefused

    def refuse():
        raise error("refus de garde injecté après l'effet (banc)")
    real = proofs._certify_guarded

    def capture(db, **kwargs):
        holder["image"] = bridge_image(analytics)
        return real(db, **kwargs)
    monkeypatch.setattr(proofs, "_certify_guarded", capture)
    invocations = Invocations(monkeypatch, after=refuse)
    dispositions = _dispositions(monkeypatch)
    result = exact(spy, run(env, analytics, alice, create_command(), campaign))
    assert result.proof == BRIDGE_UNKNOWN and settles == []
    assert invocations.count == 1 and dispositions[-1] == bridge.A2_GUARD_REFUSED
    assert bridge_image(analytics) == holder["image"]
    assert the_proof(analytics)["status"] == "pending"
    assert definitive_rows(analytics) == (0, 0)
