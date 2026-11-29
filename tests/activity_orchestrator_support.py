"""Inventaire NOMINATIF des modules dormants de l'orchestrateur (V0-T08
Lot 2C, PR 5), partagé par les tests d'architecture historiques : chaque
exception est nommée et vérifiée (imports analytics exacts, aucun point
d'entrée par candidat ni service appelé), jamais un affaiblissement
générique des contrôles."""
import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ORCHESTRATOR = REPO_ROOT / "core" / "_activity_orchestrator.py"
LOCK = REPO_ROOT / "core" / "_activity_orchestrator_lock.py"
SWEEPS = REPO_ROOT / "core" / "_activity_lifecycle_sweeps.py"
DIAGNOSTICS = REPO_ROOT / "core" / "_activity_lifecycle_diagnostics.py"
OBSERVABILITY = REPO_ROOT / "core" / "_activity_orchestrator_observability.py"
PR5_MODULES = (ORCHESTRATOR, LOCK, SWEEPS, DIAGNOSTICS, OBSERVABILITY)

# Imports EXACTS du paquet core.product_analytics par module PR 5.
PACKAGE_IMPORTS = {
    ORCHESTRATOR: set(),
    LOCK: set(),
    OBSERVABILITY: set(),
    SWEEPS: {"core.product_analytics", "core.product_analytics.campaign_lifecycle",
             "core.product_analytics.event_lifecycle", "core.product_analytics.participation_lifecycle",
             "core.product_analytics.proof_lifecycle", "core.product_analytics.proofs"},
    DIAGNOSTICS: {"core.product_analytics", "core.product_analytics.common", "core.product_analytics.proof_lifecycle",
                  "core.product_analytics.proofs", "core.product_analytics.participation_lifecycle"},
}
# Seules fonctions des frontières PR 1 à PR 4 que l'orchestrateur appelle : les
# dix fonctions de page (par nom, via le registre fermé).
PAGE_FUNCTIONS = ("recover_certified_page", "expire_pending_page", "terminate_campaigns_page",
                  "finalize_sessions_page", "purge_resolved_page", "purge_campaign_proofs_page", "expire_events_page",
                  "purge_participations_page", "purge_campaigns_page", "inspect_events_page")
# Points d'entrée par candidat et services d'écriture : JAMAIS nommés par un module PR 5.
FORBIDDEN_ENTRY_POINTS = (
    "recover_certified_proof", "expire_pending_proof", "purge_proof(", "purge_resolved_proof", "expire_event(",
    "inspect_event(", "expire_event_scopes", "finalize_session(", "finalize_idle_session", "purge_participation(",
    "terminate_campaign(", "terminate_due_campaign", "purge_campaign_proof(", "purge_campaign_expired_proof",
    "purge_campaign(", "finalize_certified_proof", "resolve_expired_pending_proof", "finalize_in_transaction",
    "_resolve(", "record_event", "_stage_certified_event", "certify_pending", "register_pending",
    "pg_advisory_unlock_all", "pg_advisory_xact_lock")

# Marqueurs EXACTS attendus par les inventaires historiques (exceptions nominatives).
PR1_LIFECYCLE_MARKERS = {SWEEPS: ["_activity_proof_lifecycle", "proof_lifecycle", "purge_resolved", "recover_certified",
                                  "expire_pending_page"],
                         DIAGNOSTICS: ["proof_lifecycle"]}  # échéance de finalisation extraite, jamais un point d'entrée
TABLE_MARKERS_0022 = {SWEEPS: ["product_campaign_participants"],  # position SQL des participations (catalogue)
                      DIAGNOSTICS: ["ProductCampaign", "ProductCampaignParticipant", "ProductActivityEvent"]}
TABLE_MARKERS_0024 = {DIAGNOSTICS: ["ProductActivityProof"]}  # agrégats en lecture seule

def imports(path: Path) -> set:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
            if node.module in ("core", "core.product_analytics"):
                found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def check_pr5_module(path: Path) -> None:
    """Exception nominative : module PR 5 connu, imports analytics exacts,
    aucun point d'entrée par candidat, aucun chargement dynamique."""
    assert path in PR5_MODULES, path
    text = path.read_text(encoding="utf-8")
    package = {i for i in imports(path) if i == "core.product_analytics" or i.startswith("core.product_analytics.")}
    assert package == PACKAGE_IMPORTS[path], (path, package)
    assert not [marker for marker in FORBIDDEN_ENTRY_POINTS if marker in text], path
    assert "import_module" not in text and "__import__" not in text, path


# --------------------------------------------------------------------------
# Jeu de données SYNTHÉTIQUE (écrivain hors service, contraintes SQL en place)
# pour l'équivalence des sélections et des bornes hautes : jamais présenté
# comme une chaîne F2 réelle.
# --------------------------------------------------------------------------

import json  # noqa: E402
import uuid  # noqa: E402
from datetime import timedelta, timezone  # noqa: E402

import sqlalchemy as sa  # noqa: E402

USER_PREFIX = "v0-p5-"
# Ordres Python et linguistique divergents (collation non binaire) : majuscules,
# tirets, chiffres.
USERS = tuple(USER_PREFIX + suffix for suffix in ("a", "B", "b", "Z", "a-b", "ab", "A", "_x", "z9", "Ab"))


def sql(db, statement, **params):
    """Instruction committée ; résultat tamponné (lisible après la transaction)."""
    with db.begin() as conn:
        result = conn.execute(sa.text(statement), params)
        return result.freeze()() if result.returns_rows else result


def _campaign(db, now, *, status, created, close_by, activated=None, closed=None, policy="v0-retention-v1"):
    campaign_id = uuid.uuid4()
    sql(db, """INSERT INTO product_campaigns (id, code, name, purpose, status, created_at, activated_at, closed_at,
                                             close_by_at, retention_days, retention_policy_version,
                                             measurement_policy_version)
               VALUES (:i, :code, 'Vague 0', 'Mesurer.', :s, :c, :a, :x, :b, 90, :p, 'v0-measurement-v1')""",
        i=campaign_id, code=f"p5-{campaign_id.hex[:12]}", s=status, c=now + created,
        a=None if activated is None else now + activated, x=None if closed is None else now + closed,
        b=now + close_by, p=policy)
    return campaign_id


def _participants(db, campaign_id, users, start, end):
    sql(db, "INSERT INTO product_campaign_participants (campaign_id, user_id, window_start_at, window_end_at, "
            "participation_status, enrolled_at, authorization_recorded_at, notice_version) "
            "SELECT :c, unnest(CAST(:u AS text[])), :s, :e, 'enrolled', :s, :s, 'v0-notice-1'",
        c=campaign_id, u=list(users), s=start, e=end)


def _digest(user):
    import hashlib
    return hashlib.sha256(user.encode()).hexdigest()


def _visit(db, campaign_id, user, last_activity, *, finalized=False, digest=None):
    visit_id = uuid.uuid4()
    sql(db, "INSERT INTO product_activity_sessions (id, campaign_id, user_id, environment_digest, opened_at, "
            "last_activity_at, idle_expires_at, finalized_at, end_reason) "
            "VALUES (:i, :c, :u, :d, :t, :t, :t + interval '30 minutes', :f, :r)",
        i=visit_id, c=campaign_id, u=user, d=digest or _digest(user + str(visit_id)), t=last_activity,
        f=(last_activity + timedelta(minutes=30)) if finalized else None, r="inactivity" if finalized else None)
    return visit_id


def _proof(db, campaign_id, user, visit_id, *, status, created, certified=None, resolved=None):
    [(digest,)] = sql(db, "SELECT environment_digest FROM product_activity_sessions WHERE id = :v", v=visit_id).all()
    key, proof_id = uuid.uuid4(), uuid.uuid4()
    sql(db, "INSERT INTO product_activity_session_interactions (campaign_id, user_id, interaction_key, "
            "interaction_kind, environment_digest, session_id, recorded_at) "
            "VALUES (:c, :u, :k, 'activity', :d, :v, :t)", c=campaign_id, u=user, k=key, d=digest, v=visit_id,
        t=created)
    reason = "not_authorized" if status in ("rejected", "indeterminate") else None
    if status == "indeterminate":
        reason = "finalization_expired"
    sql(db, "INSERT INTO product_activity_proof_registry (id, campaign_id, user_id, visit_id, interaction_key, "
            "interaction_kind, event_type, surface, source_operation_kind, source_operation_id, status, created_at, "
            "certified_at, resolved_at, recorded_event_id, resolution_reason, purge_after_at) "
            "VALUES (:i, :c, :u, :v, :k, 'activity', 'portfolio_used', 'portfolio', 'portfolio_position_create', "
            ":o, :s, :t, :ce, :r, NULL, :reason, CAST(:r AS timestamptz) + interval '168 hours')",
        i=proof_id, c=campaign_id, u=user, v=visit_id, k=key, o=uuid.uuid4(), s=status, t=created, ce=certified,
        r=resolved, reason=reason)
    return proof_id


def _events(db, user, instants):
    for instant in instants:
        sql(db, "INSERT INTO product_activity_events (id, user_id, visit_id, idempotency_key, event_type, surface, "
                "source, outcome, delivery_status, occurred_at, recorded_at, updated_at, retention_scopes, "
                "next_scope_expires_at, purge_after_at, schema_version) "
                "VALUES (gen_random_uuid(), :u, gen_random_uuid(), gen_random_uuid(), 'coach_used', 'coach', "
                "'client_signal', 'succeeded', 'not_applicable', :o, :o, :o, CAST(:d AS jsonb), :x, :x, "
                "'product-activity-event-v1')", u=user, o=instant - timedelta(days=90), x=instant,
            d=json.dumps({"version": "retention-scopes-v1", "scopes": [
                {"kind": "campaign", "campaign_id": str(uuid.uuid4()), "policy_version": "v0-retention-v1",
                 "expires_at": instant.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}]}))


def forge_users(db, users=USERS):
    sql(db, "INSERT INTO users (id, level) SELECT unnest(CAST(:u AS text[])), 'debutant' ON CONFLICT DO NOTHING",
        u=list(users))


def forge_lifecycle_dataset(db, now) -> dict:
    """Candidats ET non-candidats des dix sélections, avec égalités de
    position (départage par identifiant) ; `now` : horloge PostgreSQL
    simulée des sélections."""
    d = timedelta(days=1)
    forge_users(db)
    open_ = _campaign(db, now, status="active", created=-20 * d, activated=-20 * d, close_by=30 * d)
    due_active = _campaign(db, now, status="active", created=-40 * d, activated=-40 * d, close_by=-1 * d)
    due_planned = _campaign(db, now, status="planned", created=-40 * d, close_by=-2 * d)
    expired = _campaign(db, now, status="closed", created=-200 * d, activated=-200 * d, closed=-150 * d,
                        close_by=-150 * d)
    anomaly = _campaign(db, now, status="active", created=-10 * d, activated=-10 * d, close_by=30 * d,
                        policy="v0-retention-unknown")
    recent = _campaign(db, now, status="closed", created=-30 * d, activated=-30 * d, closed=-1 * d, close_by=-1 * d)
    _participants(db, open_, USERS, now - 20 * d, now - 8 * d)
    _participants(db, expired, USERS, now - 200 * d, now - 188 * d)
    _participants(db, anomaly, USERS[:4], now - 10 * d, now + 5 * d)
    _participants(db, recent, USERS[:3], now - 30 * d, now - 18 * d)
    tie = now - timedelta(hours=5)
    for index, user in enumerate(USERS):
        _visit(db, open_, user, now - timedelta(hours=2))  # inactive : candidate A
        _visit(db, open_, user, now - timedelta(hours=3) if index % 2 else now - timedelta(hours=2))  # égalités
        _visit(db, open_, user, now)  # active : non candidate
        _visit(db, expired, user, now - 160 * d)  # inactive, autre campagne
        finalized = _visit(db, open_, user, now - 15 * d, finalized=True)
        for k in range(2):
            _proof(db, open_, user, finalized, status="certified", created=tie, certified=tie)
            _proof(db, open_, user, finalized, status="pending", created=tie - timedelta(minutes=k))
        _proof(db, open_, user, finalized, status="rejected", created=now - 15 * d, resolved=now - timedelta(hours=200))
        _proof(db, open_, user, finalized, status="indeterminate", created=now - 15 * d,
               resolved=now - timedelta(hours=1))  # 168 h non atteintes : non candidate
        if index < 4:
            anomaly_visit = _visit(db, anomaly, user, now - 5 * d, finalized=True)
            _proof(db, anomaly, user, anomaly_visit, status="pending", created=now - 5 * d)  # échéance future
        old = _visit(db, expired, user, now - 190 * d, finalized=True)
        _proof(db, expired, user, old, status="certified", created=now - 190 * d, certified=now - 190 * d)
        _proof(db, expired, user, old, status="rejected", created=now - 190 * d, resolved=now - 189 * d)
    _events(db, USERS[0], [now - timedelta(hours=h) for h in (1, 1, 2, 3, 3)] + [now + d, now + 2 * d])
    _events(db, USERS[1], [now - timedelta(hours=1), now - 10 * d])
    return {"open": open_, "due_active": due_active, "due_planned": due_planned, "expired": expired,
            "anomaly": anomaly, "recent": recent}


CLEANUP = ("product_activity_proof_registry", "product_activity_event_attributions", "product_activity_events",
           "product_activity_session_interactions", "product_activity_sessions", "product_cohort_seats",
           "product_campaign_cohorts", "product_campaign_participants", "product_campaigns")


def cleanup(db):
    with db.begin() as conn:
        for table in CLEANUP:
            conn.execute(sa.text(f"DELETE FROM {table}"))
        conn.execute(sa.text(f"DELETE FROM users WHERE id LIKE '{USER_PREFIX}%'"))


# --------------------------------------------------------------------------
# Harnais de planification PURE (horloge monotone déterministe, coordination
# simulée) : jamais une preuve de possession PostgreSQL (voir les tests de
# concurrence pour la possession réelle).
# --------------------------------------------------------------------------

from datetime import datetime  # noqa: E402

from core import _activity_campaign_lifecycle as cb  # noqa: E402
from core import _activity_event_lifecycle as eb  # noqa: E402
from core import _activity_lifecycle_diagnostics as diagnostics  # noqa: E402
from core import _activity_lifecycle_sweeps as sweeps  # noqa: E402
from core import _activity_orchestrator as orchestrator  # noqa: E402
from core import _activity_orchestrator_lock as coordination  # noqa: E402
from core import _activity_participation_lifecycle as sb  # noqa: E402
from core import _activity_proof_lifecycle as pb  # noqa: E402
from core.product_analytics import campaign_lifecycle as cl  # noqa: E402
from core.product_analytics import event_lifecycle as el  # noqa: E402
from core.product_analytics import participation_lifecycle as sl  # noqa: E402
from core.product_analytics import proof_lifecycle as pl  # noqa: E402

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds
        return self.now


class FakeHandle:
    """Coordination SIMULÉE : acquire / verify / release scriptables."""
    instances = []
    acquire_outcome = coordination.ACQUIRED
    verify_hook = None  # callable() -> bool, ou None (toujours vrai)

    def __init__(self, engine):
        self.engine, self.verifications, self.released, self.destroyed = engine, 0, False, False
        self.acquisitions = 0
        FakeHandle.instances.append(self)

    @property
    def held(self):
        return not self.destroyed and not self.released

    def acquire(self):
        self.acquisitions += 1
        return FakeHandle.acquire_outcome

    def verify(self):
        self.verifications += 1
        return True if FakeHandle.verify_hook is None else FakeHandle.verify_hook()

    def release(self):
        self.released = True
        return coordination.RELEASED

    def destroy(self):
        self.destroyed = True


def cursor_for(route, n: int):
    """n-ième position strictement croissante du parcours (type exact)."""
    instant = BASE + timedelta(seconds=n)
    ident = uuid.UUID(int=n + 1)
    builders = {
        pl.ProofCursor: lambda: pl.ProofCursor(route.selection, instant, ident),
        el.ExpiryCursor: lambda: el.ExpiryCursor(instant, ident),
        el.IntegrityCursor: lambda: el.IntegrityCursor(ident),
        sl.SessionCursor: lambda: sl.SessionCursor(uuid.UUID(int=1), instant, ident),
        sl.ParticipationCursor: lambda: sl.ParticipationCursor(uuid.UUID(int=1), f"user-{n:06d}"),
        cl.TerminationCursor: lambda: cl.TerminationCursor(instant, ident),
        cl.CampaignProofCursor: lambda: cl.CampaignProofCursor(uuid.UUID(int=1), ident),
        cl.CampaignPurgeCursor: lambda: cl.CampaignPurgeCursor(ident),
    }
    return builders[route.cursor_type]()


def report_for(route, outcomes=None, *, next_cursor=None, selected=True, page_size=None, resolutions=(), **extra):
    """Rapport du TYPE EXACT de la frontière du parcours. outcomes :
    {(issue, motif) : nombre} ou {issue : nombre}."""
    outcomes = dict(outcomes or {})
    pairs = {}
    for key, count in outcomes.items():
        outcome, reason = key if isinstance(key, tuple) else (key, None)
        pairs[(outcome, reason)] = pairs.get((outcome, reason), 0) + count
    counts = dict.fromkeys(route.outcomes, 0)
    for (outcome, _), count in pairs.items():
        counts[outcome] += count
    examined = sum(counts.values())
    reason_counts = pb._reason_counts(pairs, route.outcomes)
    absent_unconfirmed = pairs.get(("absent", "unconfirmed_commit"), 0)
    if route.report_type is pb.PageReport:
        return pb.PageReport(route.selection, selected, examined, next_cursor=next_cursor,
                             absent_unconfirmed=absent_unconfirmed, reason_counts=reason_counts, **counts)
    if route.report_type is eb.ExpiryPageReport:
        return eb.ExpiryPageReport(route.selection, selected, examined, next_cursor=next_cursor,
                                   absent_unconfirmed=absent_unconfirmed, reason_counts=reason_counts, **counts)
    if route.report_type is eb.IntegrityPageReport:
        return eb.IntegrityPageReport(route.selection, selected, examined, next_cursor=next_cursor,
                                      reason_counts=reason_counts, **counts)
    if route.report_type is sb.FinalizationPageReport:
        return sb.FinalizationPageReport(route.selection, selected, examined, absent_unconfirmed=absent_unconfirmed,
                                         next_cursor=next_cursor, reason_counts=reason_counts, **counts)
    if route.report_type is sb.PurgePageReport:
        return sb.PurgePageReport(route.selection, selected, examined, absent_unconfirmed=absent_unconfirmed,
                                  interactions=extra.get("interactions", 0), sessions=extra.get("sessions", 0),
                                  next_cursor=next_cursor, reason_counts=reason_counts, **counts)
    return cb.PageReport(route.selection, selected, examined, tuple(counts.items()), absent_unconfirmed,
                         extra.get("seats", 0), extra.get("cohorts", 0), next_cursor, reason_counts,
                         tuple(resolutions))


class Pages:
    """Pages simulées : par parcours, une liste d'actions (rapport, exception
    ou callable(after) -> rapport) consommées dans l'ordre ; à défaut, page
    vide épuisée. Journal des appels (parcours, limit, after)."""

    def __init__(self, monkeypatch):
        self.scripts = {route.name: [] for route in sweeps.ROUTES}
        self.calls = []
        for route in sweeps.ROUTES:
            if route.name == sweeps.CERTIFIED:
                continue
            monkeypatch.setattr(route.boundary, route.function, self._page(route))
        certified = sweeps.ROUTES_BY_NAME[sweeps.CERTIFIED]
        monkeypatch.setattr(certified.boundary, certified.function, self._page(certified))
        self.head = []

    def _page(self, route):
        def page(engine, *, limit, after):
            self.calls.append((route.name, limit, after))
            script = self.scripts[route.name]
            action = script.pop(0) if script else report_for(route)
            if isinstance(action, BaseException):
                raise action
            return action(after) if callable(action) else action
        return page

    def endless(self, name, *, outcome=None, step=None):
        """Page pleine progressive indéfiniment (afflux permanent)."""
        route = sweeps.ROUTES_BY_NAME[name]
        state = {"n": 0}
        # Issue neutre RÉELLEMENT possible pour le parcours (vocabulaire commun de la PR 1 compris).
        outcome = outcome or next(o for o in ("not_admissible", "not_due", "valid") if o in (route.possible or
                                                                                            route.outcomes))

        def action(after):
            state["n"] += 1
            if step:
                step()
            return report_for(route, {outcome: route.page_size}, next_cursor=cursor_for(route, state["n"]))
        self.scripts[name] = _Endless(action)
        return state

    def names(self):
        return [name for name, _, _ in self.calls]


class _Endless(list):
    def __init__(self, action):
        super().__init__()
        self.action = action

    def __bool__(self):
        return True

    def pop(self, index=-1):
        return self.action


class Bounds:
    """Lecture de borne simulée : par parcours, BoundRead scriptés ; à défaut
    une borne très haute (balayage poursuivi) ou vide."""

    def __init__(self, monkeypatch, *, default_empty=True):
        self.scripts, self.calls, self.default_empty = {}, [], default_empty
        monkeypatch.setattr(sweeps, "read_upper_bound", self._read)

    def _read(self, engine, route):
        self.calls.append(route.name)
        script = self.scripts.get(route.name)
        if script:
            return script.pop(0)
        if self.default_empty:
            return sweeps.BoundRead(sweeps.BOUND_EMPTY)
        return sweeps.BoundRead(sweeps.BOUND_ESTABLISHED, cursor_for(route, 10 ** 9))

    def far(self, name, count=1):
        route = sweeps.ROUTES_BY_NAME[name]
        self.scripts.setdefault(name, []).extend(
            [sweeps.BoundRead(sweeps.BOUND_ESTABLISHED, cursor_for(route, 10 ** 9))] * count)

    def at(self, name, n):
        route = sweeps.ROUTES_BY_NAME[name]
        self.scripts.setdefault(name, []).append(sweeps.BoundRead(sweeps.BOUND_ESTABLISHED, cursor_for(route, n)))


def quiet_report(name, **values):
    expected = diagnostics.EXPECTED[name]
    observed = {n: 0 for n in expected}
    observed.update({n: None for n in expected if n in (diagnostics.MAX_OVERDUE_SECONDS,
                                                         diagnostics.MIN_MARGIN_SECONDS)})
    if name == diagnostics.EVENTS:
        observed[diagnostics.ANOMALIES] = None
    observed.update(values)
    return diagnostics.DiagnosticReport(name, diagnostics.KINDS[name], diagnostics.SUCCEEDED, diagnostics.NOMINAL,
                                        tuple((n, observed[n]) for n in expected))


class Diagnostics:
    def __init__(self, monkeypatch):
        self.scripts, self.calls = {}, []
        monkeypatch.setattr(diagnostics, "run_diagnostic", self._run)

    def _run(self, engine, name):
        self.calls.append(name)
        script = self.scripts.get(name)
        if script:
            return script.pop(0)
        return quiet_report(name)


def fake_engine():
    return sa.create_engine("postgresql+psycopg2://oryx@127.0.0.1:1/oryx_unreachable_test")


class Harness:
    def __init__(self, monkeypatch, *, default_empty=True):
        FakeHandle.instances, FakeHandle.acquire_outcome, FakeHandle.verify_hook = [], coordination.ACQUIRED, None
        monkeypatch.setattr(coordination, "CoordinationHandle", FakeHandle)
        self.clock = FakeClock()
        self.pages = Pages(monkeypatch)
        self.bounds = Bounds(monkeypatch, default_empty=default_empty)
        self.diagnostics = Diagnostics(monkeypatch)
        self.compares = []
        monkeypatch.setattr(sweeps, "compare_in_sql", self._compare)  # simulation : positions de test ordonnées
        self.waits = []
        self.orchestrator = orchestrator.ActivityOrchestrator(fake_engine(), _monotonic=self.clock,
                                                              _wait=self._wait)
        self.on_wait = None

    def _wait(self, timeout):
        self.waits.append(timeout)
        self.clock.advance(timeout)
        if self.on_wait is not None:
            self.on_wait(timeout)
        return self.orchestrator.stop_requested

    def _compare(self, engine, route, proposed, previous, bound):
        """Comparaison SIMULÉE (positions de test dont l'ordre Python est
        celui voulu) ; la comparaison réelle sous collation est testée sur
        PostgreSQL."""
        self.compares.append(route.name)
        key = route.cursor_key
        return sweeps.Comparison(sweeps.COMPARED, previous is None or key(proposed) > key(previous),
                                 key(proposed) >= key(bound))

    def tasks(self, monkeypatch):
        """Journal des tâches réellement lancées (ordre de l'anneau)."""
        log = []
        real = orchestrator.ActivityOrchestrator._run_unit

        def run_unit(this, task, totals):
            log.append(task)
            return real(this, task, totals)
        monkeypatch.setattr(orchestrator.ActivityOrchestrator, "_run_unit", run_unit)
        return log
