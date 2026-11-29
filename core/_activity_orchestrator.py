"""Orchestrateur transversal, synchrone et séquentiel du cycle de vie des
données analytiques (V0-T08 Lot 2C, PR 5) — DORMANT.

AUCUN appelant de production (ni api.py, ni route F2, ni worker
d'évaluation, ni script, ni service Railway ; tests/test_activity_orchestrator*.py) ;
aucune variable d'activation lue ; aucun thread, aucun gestionnaire de
signal, aucune connexion à l'import ni à la construction ; aucun démarrage
implicite. Futur raccordement : hors périmètre (docs/v0_t08_2c_pr5.md).

Responsabilités EXCLUSIVES : ordonnancement, priorisation équitable,
cadences, balayages à borne haute, pagination, reprise après échec,
coordination exclusive, budgets, diagnostics temporels, rapports, alertes,
arrêt propre et redémarrage depuis l'état réel de PostgreSQL. AUCUNE
décision métier : chaque page est celle d'une frontière PR 1 à PR 4,
propriétaire de ses transactions (sélection distincte, une transaction par
candidat, relecture d'un COMMIT incertain, aucun retry automatique) ;
l'orchestrateur ne possède aucune transaction englobant une page, ne
transmet que l'Engine validé (jamais une Session, une Connection, la
connexion de coordination, une horloge, une date ni un paramètre de
décision), et n'a aucun chemin alternatif de certification, finalisation,
résolution ou suppression.

État EXCLUSIVEMENT en mémoire (curseurs, bornes, compteurs, alertes) :
perdu au redémarrage (L18) ; PostgreSQL reste l'unique source de vérité.

Machine d'état : CREATED -> ACQUIRING -> RUNNING | STANDBY ; STANDBY ->
ACQUIRING ; RUNNING -> STOPPING -> STOPPED ; RUNNING | STOPPING ->
COORDINATION_LOST (terminal, jamais de retour à RUNNING : nouvelle instance
requise) ; CREATED | STANDBY -> STOPPED.

Anneau pondéré de treize positions (une unité au plus par opportunité,
position conservée entre les cycles, avance après chaque opportunité
consommée, même en échec) : voir RING.

Deux horloges strictement distinctes : PostgreSQL pour toute échéance
métier ou de conservation (dans les frontières et les diagnostics) ;
monotone pour les cadences, backoff, durées, budgets, heartbeat et seuils
techniques — jamais pour l'admissibilité métier d'une donnée.
"""
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from core import _activity_lifecycle_diagnostics as diagnostics
from core import _activity_lifecycle_sweeps as sweeps
from core import _activity_orchestrator_lock as coordination
from core import _activity_orchestrator_observability as observability
from core._activity_transactions import _require_engine

# --------------------------------------------------------------------------
# Vocabulaires et configuration figés
# --------------------------------------------------------------------------

CREATED = "created"
ACQUIRING = "acquiring"
STANDBY = "standby"
RUNNING = "running"
STOPPING = "stopping"
STOPPED = "stopped"
COORDINATION_LOST = "coordination_lost"
STATES = (CREATED, ACQUIRING, STANDBY, RUNNING, STOPPING, STOPPED, COORDINATION_LOST)
TERMINAL_STATES = (STOPPED, COORDINATION_LOST)
TRANSITIONS = {
    CREATED: (ACQUIRING, STOPPED),
    ACQUIRING: (RUNNING, STANDBY, STOPPED),
    STANDBY: (ACQUIRING, STOPPED),
    RUNNING: (STOPPING, COORDINATION_LOST),
    STOPPING: (STOPPED, COORDINATION_LOST),
    STOPPED: (),
    COORDINATION_LOST: (),
}

# Issues de cycle (distinctes des issues des candidats).
IDLE = "idle"
UNIT_BUDGET_REACHED = "unit_budget_reached"
TIME_BUDGET_REACHED = "time_budget_reached"
STOP_REQUESTED = "stop_requested"
CYCLE_COORDINATION_LOST = "coordination_lost"
TECHNICAL_FAILURE = "technical_failure"
CYCLE_OUTCOMES = (IDLE, UNIT_BUDGET_REACHED, TIME_BUDGET_REACHED, STOP_REQUESTED, CYCLE_COORDINATION_LOST,
                  TECHNICAL_FAILURE)

# Budgets et temporisations (secondes, horloge monotone).
CYCLE_TIME_BUDGET = 30.0  # souple : une unité lancée n'est jamais interrompue
CYCLE_UNIT_BUDGET = 10
MIN_ACTIVE_PAUSE = 1.0
IDLE_VERIFICATION = 5.0
STANDBY_RETRY = 5.0
HEAD_CADENCE = 30.0
HEAD_PAGE_SIZE = 5
DIAGNOSTIC_CADENCE = 60.0
DIAGNOSTIC_SWEEP_STALL = 15 * 60.0
BACKOFF_BASE, BACKOFF_CAP = 5.0, 60.0

# Opportunités de l'anneau.
CERTIFIED_HEAD = "certified_head"  # réexamen de tête : pas un onzième parcours métier
HEAD_OR_CERTIFIED = "certified_head_or_principal"
DIAGNOSTICS = "diagnostics"
RING = (sweeps.CERTIFIED, sweeps.TERMINATION, sweeps.PENDING, sweeps.PROOF_PURGE, sweeps.CAMPAIGN_PROOF_PURGE,
        sweeps.EVENTS, sweeps.CERTIFIED, sweeps.PARTICIPATIONS, sweeps.SESSIONS, sweeps.CAMPAIGNS, HEAD_OR_CERTIFIED,
        sweeps.INTEGRITY, DIAGNOSTICS)

# Natures d'unité de travail (une unité de budget chacune).
UNIT_BOUND, UNIT_PAGE, UNIT_COMPARISON, UNIT_HEAD, UNIT_DIAGNOSTIC = (
    "upper_bound", "page", "comparison", "head_page", "diagnostic")
UNIT_KINDS = (UNIT_BOUND, UNIT_PAGE, UNIT_COMPARISON, UNIT_HEAD, UNIT_DIAGNOSTIC)

_PAGE, _AUX = "page", "auxiliary"


def backoff_seconds(failures: int) -> float:
    """min(60, 5 * 2 ** (n - 1)) : 5, 10, 20, 40, 60, 60... ; exposant borné
    (aucun calcul exponentiel sur un compteur très grand)."""
    n = max(1, min(int(failures), 5))
    return min(BACKOFF_CAP, BACKOFF_BASE * 2 ** (n - 1))


class OrchestratorStateError(RuntimeError):
    """Utilisation refusée dans l'état courant (message fermé)."""


class OrchestratorReentrancy(RuntimeError):
    """Appel réentrant refusé (depuis une unité en cours du même fil)."""


# --------------------------------------------------------------------------
# État interne (privé ; représentations sans curseur ni borne)
# --------------------------------------------------------------------------

def _add(target: dict, key, value: int = 1) -> None:
    target[key] = target.get(key, 0) + value


def _flat(counters: dict) -> dict:
    """Compteurs agrégés à clés textuelles fermées (« outcome/purged/- »)."""
    return {"/".join("-" if part is None else str(part) for part in key): value
            for key, value in sorted(counters.items(), key=lambda item: tuple(str(p) for p in item[0]))}


@dataclass(eq=False, repr=False)
class _RouteState:
    route: sweeps.Route
    cursor: object = None
    upper_bound: object = None
    pending_progress: object = None  # position proposée en attente de comparaison SQL (privée)
    comparison_failed: bool = False  # progress_pending : comparaison SQL échouée, réexamen après backoff
    sweep_started_at: float | None = None
    last_selection_success_at: float | None = None
    first_selection_failure_at: float | None = None
    last_sweep_completed_at: float | None = None
    next_eligible_at: float = 0.0
    backoff_until: float = 0.0
    page_failures: int = 0
    aux_failures: int = 0
    violation: bool = False
    degraded_page_streak: int = 0
    sweeps_completed: int = 0
    sweep_anomalies: int = 0
    sweep_uncertain: int = 0
    sweep_counters: dict = field(default_factory=dict)
    last_sweep_counters: dict = field(default_factory=dict)
    session_counters: dict = field(default_factory=dict)

    @property
    def in_sweep(self) -> bool:
        return self.upper_bound is not None or self.pending_progress is not None

    @property
    def progress_pending(self) -> bool:
        return self.pending_progress is not None and self.comparison_failed

    def __repr__(self) -> str:
        return (f"_RouteState({self.route.name} in_sweep={self.in_sweep} progress_pending={self.progress_pending} "
                f"page_failures={self.page_failures} aux_failures={self.aux_failures})")


@dataclass(eq=False, repr=False)
class _HeadState:
    next_eligible_at: float = 0.0
    backoff_until: float = 0.0
    failures: int = 0
    degraded_page_streak: int = 0
    pages: int = 0
    counters: dict = field(default_factory=dict)

    def __repr__(self) -> str:
        return f"_HeadState(failures={self.failures} pages={self.pages})"


@dataclass(eq=False, repr=False)
class _DiagnosticState:
    """État de la tâche diagnostique. failures : échecs consécutifs PROPRES à
    chaque diagnostic (correctif R1, B2) : la réussite d'un diagnostic ne
    réinitialise jamais le compteur d'un autre."""
    index: int = 0
    sweep_started_at: float | None = None
    next_eligible_at: float = 0.0
    backoff_until: float = 0.0
    failures: dict = field(default_factory=dict)
    sweeps_completed: int = 0
    last: dict = field(default_factory=dict)

    def __repr__(self) -> str:
        return f"_DiagnosticState(index={self.index} failing={sum(1 for n in self.failures.values() if n)})"


@dataclass(frozen=True, slots=True)
class CycleReport:
    """Bilan agrégé d'un cycle : issue (CYCLE_OUTCOMES), unités consommées
    par nature, durée monotone, dépassement effectif du budget souple,
    candidats examinés, mutations établies et issues non établies des pages
    du cycle. Aucun identifiant, aucune position."""
    outcome: str
    units: int
    unit_kinds: tuple
    duration: float
    budget_exceeded: bool
    examined: int
    established: int
    uncertain: int


# --------------------------------------------------------------------------
# Orchestrateur
# --------------------------------------------------------------------------

class ActivityOrchestrator:
    """Voir l'en-tête. Le constructeur n'ouvre aucune connexion ; aucun
    démarrage implicite. `_monotonic` / `_wait` : horloge monotone et attente
    interruptible remplaçables pour les seuls tests de planification pure
    (jamais une horloge métier)."""

    def __init__(self, engine, *, _monotonic=None, _wait=None):
        self._engine = coordination._require_coordination_engine(_require_engine(engine))
        self._monotonic = _monotonic or time.monotonic
        self._stop = threading.Event()
        self._wait = _wait or self._stop.wait
        self._op_lock = threading.Lock()
        self._op_owner = None
        self._state_lock = threading.Lock()
        self._state = CREATED
        self._looping = False
        self._handle = None
        self._ring_position = 0
        self._routes = {route.name: _RouteState(route) for route in sweeps.ROUTES}
        self._head = _HeadState()
        self._diagnostics = _DiagnosticState()
        self.supervisor = observability.Supervisor(self._monotonic)
        self._session_started_at = None
        self._last_heartbeat_at = None
        self._last_cycle = None
        self._cycles = 0
        self._units = 0
        self._consecutive_overruns = 0
        self._announced = False
        self._release_outcome = None

    def __repr__(self) -> str:
        return f"ActivityOrchestrator(state={self.state})"

    # ------------------------------------------------------------------
    # État et sérialisation
    # ------------------------------------------------------------------

    @property
    def state(self) -> str:
        with self._state_lock:
            return self._state

    def _set_state(self, target: str) -> None:
        with self._state_lock:
            if target not in TRANSITIONS[self._state]:
                raise OrchestratorStateError(f"transition refusée : {self._state} -> {target}")
            self._state = target

    @contextmanager
    def _operation(self):
        me = threading.get_ident()
        if self._op_owner == me:
            raise OrchestratorReentrancy("appel réentrant refusé")
        self._op_lock.acquire()
        self._op_owner = me
        try:
            yield
        finally:
            self._op_owner = None
            self._op_lock.release()

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()

    def request_stop(self) -> None:
        """Enregistre l'arrêt ; NON bloquante ; ne touche jamais à la
        connexion de coordination ; reste enregistrable pendant une unité."""
        self._stop.set()
        with self._state_lock:
            if self._state == RUNNING:
                self._state = STOPPING

    # ------------------------------------------------------------------
    # Coordination
    # ------------------------------------------------------------------

    def start(self) -> str:
        """Tente d'acquérir la coordination (une tentative non bloquante) ;
        RUNNING, STANDBY ou STOPPED (arrêt déjà demandé). Répété en RUNNING :
        sans effet (jamais de réacquisition)."""
        with self._operation():
            state = self.state
            if state == RUNNING:
                return RUNNING
            if state not in (CREATED, STANDBY):
                raise OrchestratorStateError(f"start refusé dans l'état {state}")
            if self._stop.is_set():
                self._set_state(STOPPED)
                return STOPPED
            self._set_state(ACQUIRING)
            handle = coordination.CoordinationHandle(self._engine)
            outcome = handle.acquire()
            first = not self._announced
            if not self._announced:
                self._announced = True
                observability.event("session_started", coordination=outcome, cursors_reset=True,
                                    counters_reset=True, alerts_reset=True, restart_is_recovery=False)
            if outcome != coordination.ACQUIRED:
                self._set_state(STANDBY)
                if not first:
                    observability.event("coordination_attempt", coordination=outcome)
                return STANDBY
            self._handle = handle
            self._session_started_at = self._monotonic()
            self._set_state(RUNNING)
            if not first:
                observability.event("coordination_acquired", coordination=outcome)
            if self._stop.is_set():  # arrêt demandé pendant l'acquisition
                with self._state_lock:
                    self._state = STOPPING
                self._finish_stop()
            return self.state

    def _verify(self) -> bool:
        return self._handle is not None and self._handle.verify()

    def _lose(self) -> None:
        """Perte de possession après acquisition : terminal, ressources
        fermées, aucune reconnexion, aucun ancien curseur repris."""
        with self._state_lock:
            if self._state not in (RUNNING, STOPPING):
                return
            self._state = COORDINATION_LOST
        handle, self._handle = self._handle, None
        if handle is not None:
            handle.destroy()
        self.supervisor.raise_alert("orchestrator", observability.COORDINATION_LOST, observability.CRITICAL)

    def _finish_stop(self) -> None:
        """Vérification de sécurité, libération si possible, fermeture
        physique, état terminal approprié."""
        if self.state != STOPPING:
            return
        if self._handle is not None and not self._handle.verify():
            self._lose()
            return
        handle, self._handle = self._handle, None
        self._release_outcome = handle.release() if handle is not None else None
        self._set_state(STOPPED)
        observability.event("stopped", release=self._release_outcome or "none")

    def close(self) -> str:
        """Fermeture cohérente et idempotente : arrêt demandé (non
        bloquant), puis, une fois l'unité éventuellement en cours rendue
        (sérialisation, aucune attente circulaire), libération et fermeture.
        Réentrante (depuis une unité en cours) : refusée SANS effet."""
        if self._op_owner == threading.get_ident():
            raise OrchestratorReentrancy("close réentrant refusé")
        self.request_stop()
        with self._operation():
            state = self.state
            if state in TERMINAL_STATES:
                return state
            if state == STOPPING:
                self._finish_stop()
            else:
                self._set_state(STOPPED)
            return self.state

    # ------------------------------------------------------------------
    # Admissibilité et anneau
    # ------------------------------------------------------------------

    def _route_admissible(self, state: _RouteState, now: float) -> bool:
        return now >= state.backoff_until and (state.in_sweep or now >= state.next_eligible_at)

    def _head_admissible(self, now: float) -> bool:
        return now >= self._head.next_eligible_at and now >= self._head.backoff_until

    def _diagnostics_admissible(self, now: float) -> bool:
        d = self._diagnostics
        return now >= d.backoff_until and (d.index > 0 or now >= d.next_eligible_at)

    def _task_at(self, position: int, now: float):
        slot = RING[position]
        if slot == HEAD_OR_CERTIFIED:
            if self._head_admissible(now):
                return CERTIFIED_HEAD
            slot = sweeps.CERTIFIED
        if slot == DIAGNOSTICS:
            return DIAGNOSTICS if self._diagnostics_admissible(now) else None
        return slot if self._route_admissible(self._routes[slot], now) else None

    def _next_opportunity(self, now: float):
        """(position, tâche) de la prochaine opportunité admissible à partir
        de la position conservée ; None après un tour complet sans tâche."""
        for offset in range(len(RING)):
            position = (self._ring_position + offset) % len(RING)
            task = self._task_at(position, now)
            if task is not None:
                return position, task
        return None

    def next_wakeup(self) -> float:
        """Prochain instant monotone d'admissibilité (attente d'inactivité)."""
        instants = [max(s.backoff_until, s.next_eligible_at) if not s.in_sweep else s.backoff_until
                    for s in self._routes.values()]
        instants.append(max(self._head.next_eligible_at, self._head.backoff_until))
        d = self._diagnostics
        instants.append(d.backoff_until if d.index > 0 else max(d.next_eligible_at, d.backoff_until))
        return min(instants)

    # ------------------------------------------------------------------
    # Cycle
    # ------------------------------------------------------------------

    def run_cycle(self) -> CycleReport:
        """UN cycle borné (budgets souples : 30 s, 10 unités)."""
        with self._operation():
            state = self.state
            if state == COORDINATION_LOST:
                return CycleReport(CYCLE_COORDINATION_LOST, 0, (), 0.0, False, 0, 0, 0)
            if state not in (RUNNING, STOPPING):
                raise OrchestratorStateError(f"run_cycle refusé dans l'état {state}")
            return self._cycle()

    def _cycle(self) -> CycleReport:
        started = self._monotonic()
        totals = {"units": 0, "kinds": {}, "examined": 0, "established": 0, "uncertain": 0}
        outcome = None
        try:
            if self._stop.is_set():
                outcome = STOP_REQUESTED
            elif not self._verify():
                outcome = CYCLE_COORDINATION_LOST
            while outcome is None:
                if self._stop.is_set():
                    outcome = STOP_REQUESTED
                    break
                if totals["units"] >= CYCLE_UNIT_BUDGET:
                    outcome = UNIT_BUDGET_REACHED
                    break
                if self._monotonic() - started >= CYCLE_TIME_BUDGET:
                    outcome = TIME_BUDGET_REACHED
                    break
                opportunity = self._next_opportunity(self._monotonic())
                if opportunity is None:
                    outcome = IDLE
                    break
                if not self._verify():  # avant l'unité ; sans unité de budget, durée comptée
                    outcome = CYCLE_COORDINATION_LOST
                    break
                if self._stop.is_set():
                    outcome = STOP_REQUESTED
                    break
                if self._monotonic() - started >= CYCLE_TIME_BUDGET:
                    outcome = TIME_BUDGET_REACHED  # unité non lancée, progression préservée, anneau intact
                    break
                position, task = opportunity
                kind = self._run_unit(task, totals)
                totals["units"] += 1
                _add(totals["kinds"], kind)
                self._ring_position = (position + 1) % len(RING)  # même en échec
                if not self._verify():  # après l'unité : obligatoire, même budget dépassé
                    outcome = CYCLE_COORDINATION_LOST
                    break
        except OrchestratorReentrancy:
            raise
        except Exception:  # noqa: BLE001 — défaut interne : jamais une issue nominale
            outcome = TECHNICAL_FAILURE
            if not self._verify():
                outcome = CYCLE_COORDINATION_LOST
        if outcome == CYCLE_COORDINATION_LOST:
            self._lose()
        elif self._stop.is_set():
            outcome = STOP_REQUESTED  # jamais masquée par une fin de cycle nominale
        duration = self._monotonic() - started
        exceeded = duration > CYCLE_TIME_BUDGET
        report = CycleReport(outcome, totals["units"], tuple(sorted(totals["kinds"].items())), duration, exceeded,
                             totals["examined"], totals["established"], totals["uncertain"])
        self._cycles += 1
        self._units += totals["units"]
        self._last_cycle = report
        self._supervise_cycle(report)
        if outcome == STOP_REQUESTED:
            with self._state_lock:
                if self._state == RUNNING:
                    self._state = STOPPING
            self._finish_stop()
        self._maybe_heartbeat()
        return report

    def _supervise_cycle(self, report: CycleReport) -> None:
        if report.budget_exceeded:
            self._consecutive_overruns += 1
            if self._consecutive_overruns >= observability.BUDGET_OVERRUN_CYCLES:
                self.supervisor.raise_alert("orchestrator", observability.CYCLE_BUDGET_OVERRUN,
                                            observability.WARNING, consecutive=self._consecutive_overruns,
                                            duration_seconds=report.duration)
        else:
            self._consecutive_overruns = 0
            self.supervisor.recover("orchestrator", observability.CYCLE_BUDGET_OVERRUN)
        self._evaluate_stalls(self._monotonic())

    # ------------------------------------------------------------------
    # Unités de travail
    # ------------------------------------------------------------------

    def _run_unit(self, task: str, totals: dict) -> str:
        if task == CERTIFIED_HEAD:
            return self._head_unit(totals)
        if task == DIAGNOSTICS:
            return self._diagnostic_unit()
        state = self._routes[task]
        if state.sweep_started_at is None:
            state.sweep_started_at = self._monotonic()  # première opportunité du balayage
        if state.pending_progress is not None:
            return self._comparison_unit(state)
        if state.upper_bound is None:
            return self._bound_unit(state)
        return self._page_unit(state, totals)

    def _fail(self, state: _RouteState, mechanism: str, kind: str) -> None:
        now = self._monotonic()
        if mechanism == _PAGE:
            state.page_failures += 1
            failures = state.page_failures
        else:
            state.aux_failures += 1
            failures = state.aux_failures
        state.backoff_until = max(state.backoff_until, now + backoff_seconds(failures))
        if failures >= observability.TECHNICAL_FAILURE_THRESHOLD:
            self.supervisor.raise_alert(state.route.name, observability.TECHNICAL_FAILURES, observability.WARNING,
                                        mechanism=mechanism, consecutive=failures, kind=kind)

    def _selection_failed(self, state: _RouteState) -> None:
        if state.first_selection_failure_at is None:
            state.first_selection_failure_at = self._monotonic()

    def _selection_succeeded(self, state: _RouteState) -> None:
        state.last_selection_success_at = self._monotonic()
        state.first_selection_failure_at = None
        self.supervisor.recover(state.route.name, observability.SELECTION_STALLED)

    def _violation(self, state: _RouteState, kind: str) -> None:
        """Violation de contrat (rapport invalide, curseur non progressif,
        position incohérente) : progression refusée, dernier curseur valide
        conservé, temporisation, alerte technique immédiate."""
        state.violation = True
        self._fail(state, _PAGE if kind != "position_incoherent" else _AUX, kind)
        self.supervisor.raise_alert(state.route.name, observability.TECHNICAL_FAILURES, observability.CRITICAL,
                                    kind=kind, contract_violation=True)

    def _technical_recovered(self, state: _RouteState) -> None:
        if state.page_failures == 0 and state.aux_failures == 0 and not state.violation:
            self.supervisor.recover(state.route.name, observability.TECHNICAL_FAILURES)

    def _bound_unit(self, state: _RouteState) -> str:
        read = sweeps.read_upper_bound(self._engine, state.route)
        if read.outcome == sweeps.BOUND_FAILED:
            self._selection_failed(state)
            self._fail(state, _AUX, "upper_bound_failed")
            return UNIT_BOUND
        if read.outcome == sweeps.BOUND_INCOHERENT:
            self._violation(state, "position_incoherent")
            return UNIT_BOUND
        state.aux_failures = 0
        self._selection_succeeded(state)
        if read.outcome == sweeps.BOUND_EMPTY:
            self._complete_sweep(state)  # lecture auxiliaire : aucun candidat inventé
        else:
            state.upper_bound, state.cursor = read.bound, None
        self._technical_recovered(state)
        return UNIT_BOUND

    def _record_page(self, counters: dict, facts) -> None:
        for outcome, reason, count in facts.reason_counts:
            _add(counters, ("outcome", outcome, reason), count)
        for name, value in facts.descendants:
            _add(counters, ("descendants", name), value)
        for resolution_state, reason, count in facts.resolutions:
            _add(counters, ("resolution", resolution_state, reason), count)
        _add(counters, ("pages",))

    def _supervise_page(self, scope: str, state, facts) -> None:
        """Dégradation partielle (R3) : seule une page non vide valide compte ;
        une page vide ne réinitialise jamais la série."""
        if facts.examined == 0:
            return
        rate = facts.uncertain / facts.examined
        if rate >= observability.DEGRADATION_RATE:
            state.degraded_page_streak += 1
            if state.degraded_page_streak >= observability.DEGRADATION_PAGES:
                self.supervisor.raise_alert(scope, observability.PARTIAL_DEGRADATION, observability.WARNING,
                                            consecutive_pages=state.degraded_page_streak, rate=rate)
        else:
            state.degraded_page_streak = 0
            self.supervisor.recover(scope, observability.PARTIAL_DEGRADATION)

    def _anomalies(self, scope: str, facts) -> int:
        found = {category: count for category, count in facts.categories if category in sweeps.ANOMALY_CATEGORIES}
        unclassified = dict(facts.categories).get(sweeps.UNCLASSIFIED, 0)
        if found:
            self.supervisor.raise_alert(scope, observability.INTEGRITY_ANOMALY, observability.WARNING, **found)
        if unclassified:
            self.supervisor.raise_alert(scope, observability.TECHNICAL_FAILURES, observability.CRITICAL,
                                        kind="unclassified_outcome", count=unclassified)
        return sum(found.values()) + unclassified

    def _page_unit(self, state: _RouteState, totals: dict) -> str:
        route = state.route
        try:
            report = route.page()(self._engine, limit=route.page_size, after=state.cursor)
        except OrchestratorReentrancy:
            raise
        except Exception:  # noqa: BLE001 — issue de page NON ÉTABLIE (mutations antérieures possibles)
            self._selection_failed(state)
            self._fail(state, _PAGE, "page_unestablished")
            state.sweep_uncertain += 1
            return UNIT_PAGE
        try:
            facts = sweeps.validate_report(route, report, page_size=route.page_size)
        except sweeps.InvalidReport:
            self._selection_failed(state)
            self._violation(state, "invalid_report")
            state.sweep_uncertain += 1
            return UNIT_PAGE
        # Rapport valide : compté UNE seule fois, quoi qu'il advienne de la progression.
        for counters in (state.sweep_counters, state.session_counters):
            self._record_page(counters, facts)
        totals["examined"] += facts.examined
        totals["established"] += facts.established
        totals["uncertain"] += facts.uncertain
        if not facts.selected:
            self._selection_failed(state)
            self._fail(state, _PAGE, "selection_failed")
            return UNIT_PAGE
        self._selection_succeeded(state)
        self._supervise_page(route.name, state, facts)
        state.sweep_anomalies += self._anomalies(route.name, facts)
        state.sweep_uncertain += facts.uncertain
        if facts.examined > 0 and facts.uncertain == facts.examined:
            self._fail(state, _PAGE, "page_all_unestablished")  # progression valide néanmoins préservée
        else:
            state.page_failures = 0
        self._advance(state, facts.next_cursor)
        return UNIT_PAGE

    def _advance(self, state: _RouteState, proposed) -> None:
        """Progression fondée sur la position rendue par la sélection
        initiale de la frontière, jamais sur l'état des objets traités."""
        route = state.route
        if proposed is None:
            self._complete_sweep(state)
            return
        if route.sql_compare:
            state.pending_progress, state.comparison_failed = proposed, False  # unité de comparaison suivante
            return
        try:
            comparison = sweeps.compare_in_python(route, proposed, state.cursor, state.upper_bound)
        except Exception:  # noqa: BLE001
            self._violation(state, "cursor_incomparable")
            return
        self._apply_comparison(state, proposed, comparison)

    def _apply_comparison(self, state: _RouteState, proposed, comparison) -> None:
        state.pending_progress, state.comparison_failed = None, False
        if not comparison.progressed:
            self._violation(state, "cursor_not_progressing")  # dernier curseur valide conservé
            return
        state.cursor, state.violation = proposed, False
        if comparison.reached:
            self._complete_sweep(state)
        else:
            self._technical_recovered(state)

    def _comparison_unit(self, state: _RouteState) -> str:
        comparison = sweeps.compare_in_sql(self._engine, state.route, state.pending_progress, state.cursor,
                                           state.upper_bound)
        if comparison.outcome != sweeps.COMPARED:
            state.comparison_failed = True  # progress_pending : aucune nouvelle page de ce balayage
            self._fail(state, _AUX, "comparison_failed")
            return UNIT_COMPARISON
        state.aux_failures = 0
        self._apply_comparison(state, state.pending_progress, comparison)
        return UNIT_COMPARISON

    def _complete_sweep(self, state: _RouteState) -> None:
        now = self._monotonic()
        route, started = state.route, state.sweep_started_at
        clean = state.sweep_anomalies == 0 and state.sweep_uncertain == 0
        opened = self.supervisor.opened_at(route.name, observability.INTEGRITY_ANOMALY)
        if clean and opened is not None and started is not None and started > opened:
            self.supervisor.recover(route.name, observability.INTEGRITY_ANOMALY,
                                    finding="anomaly_not_found_in_last_applicable_sweep")
        self.supervisor.recover(route.name, observability.SWEEP_STALLED)
        state.cursor = state.upper_bound = state.pending_progress = None
        state.comparison_failed, state.violation = False, False
        state.last_sweep_completed_at = now
        state.next_eligible_at = now + route.cadence
        state.sweeps_completed += 1
        state.last_sweep_counters, state.sweep_counters = state.sweep_counters, {}
        state.sweep_anomalies = state.sweep_uncertain = 0
        state.sweep_started_at = None
        self._technical_recovered(state)

    def _head_unit(self, totals: dict) -> str:
        """Réexamen de tête certified : UNE page after=None, curseur rendu
        ignoré après validation ; jamais le curseur ni la borne principaux ;
        état, cadence, backoff et compteurs indépendants."""
        head, route = self._head, sweeps.ROUTES_BY_NAME[sweeps.CERTIFIED]
        try:
            report = route.page()(self._engine, limit=HEAD_PAGE_SIZE, after=None)
            facts = sweeps.validate_report(route, report, page_size=HEAD_PAGE_SIZE)
        except OrchestratorReentrancy:
            raise
        except Exception:  # noqa: BLE001
            facts = None
        now = self._monotonic()
        if facts is not None:
            self._record_page(head.counters, facts)
            head.pages += 1
            totals["examined"] += facts.examined
            totals["established"] += facts.established
            totals["uncertain"] += facts.uncertain
        if facts is None or not facts.selected or (facts.examined and facts.uncertain == facts.examined):
            head.failures += 1
            head.backoff_until = now + backoff_seconds(head.failures)
            if head.failures >= observability.TECHNICAL_FAILURE_THRESHOLD:
                self.supervisor.raise_alert(CERTIFIED_HEAD, observability.TECHNICAL_FAILURES, observability.WARNING,
                                            consecutive=head.failures)
        else:
            head.failures = 0
            self.supervisor.recover(CERTIFIED_HEAD, observability.TECHNICAL_FAILURES)
        if facts is not None and facts.selected:
            self._supervise_page(CERTIFIED_HEAD, head, facts)
            self._anomalies(sweeps.CERTIFIED, facts)  # même périmètre : clôture par un balayage principal
        head.next_eligible_at = now + HEAD_CADENCE
        return UNIT_HEAD

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def _diagnostic_unit(self) -> str:
        d = self._diagnostics
        if d.index == 0 and d.sweep_started_at is None:
            d.sweep_started_at = self._monotonic()
        name = diagnostics.DIAGNOSTICS[d.index]
        report = diagnostics.run_diagnostic(self._engine, name)
        d.last[name] = report
        self._supervise_diagnostic(report)
        now = self._monotonic()
        scope = f"diagnostic_{name}"
        if report.execution != diagnostics.SUCCEEDED:
            failures = d.failures[name] = d.failures.get(name, 0) + 1
            d.backoff_until = now + backoff_seconds(failures)
            if failures >= observability.TECHNICAL_FAILURE_THRESHOLD:
                self.supervisor.raise_alert(scope, observability.TECHNICAL_FAILURES, observability.WARNING,
                                            consecutive=failures, execution=report.execution)
        else:
            d.failures[name] = 0  # seule la réussite de CE diagnostic remet son compteur à zéro
            self.supervisor.recover(scope, observability.TECHNICAL_FAILURES)
        d.index += 1  # un diagnostic échoué n'empêche jamais les suivants
        if d.index == len(diagnostics.DIAGNOSTICS):
            d.index, d.sweep_started_at = 0, None
            d.next_eligible_at = now + DIAGNOSTIC_CADENCE
            d.sweeps_completed += 1
            self.supervisor.recover(DIAGNOSTICS, observability.SWEEP_STALLED)
        return UNIT_DIAGNOSTIC

    def _supervise_diagnostic(self, report) -> None:
        """Ouverture sur observation positive (même partielle) des données
        fiables ; récupération seulement sur absence ÉTABLIE ET CONCLUSIVE
        (diagnostic réussi du même périmètre, couverture nominale, 0 observé,
        aucune échéance indéterminable : correctif R1, B1) — jamais sur None,
        échec, lecture partielle ni échéance indéterminable."""
        scope = f"diagnostic_{report.diagnostic}"
        overdue, worst = report.value(diagnostics.OVERDUE), report.value(diagnostics.MAX_OVERDUE_SECONDS)
        conclusive = report.conclusive()
        if report.kind == diagnostics.BUSINESS:
            if overdue:
                self.supervisor.raise_alert(scope, observability.BUSINESS_DEADLINE_OVERDUE, observability.WARNING,
                                            overdue=overdue, max_overdue_seconds=worst)
            elif report.absence_established(diagnostics.OVERDUE):
                self.supervisor.recover(scope, observability.BUSINESS_DEADLINE_OVERDUE)
        else:
            if overdue:
                self.supervisor.raise_alert(scope, observability.RETENTION_OVERDUE, observability.WARNING,
                                            overdue=overdue, max_overdue_seconds=worst)
                if worst is not None and worst > observability.RETENTION_SEVERE_SECONDS:
                    self.supervisor.raise_alert(scope, observability.RETENTION_OVERDUE_SEVERE,
                                                observability.CRITICAL, overdue=overdue, max_overdue_seconds=worst)
                elif worst is not None and conclusive and report.established(diagnostics.MAX_OVERDUE_SECONDS):
                    self.supervisor.recover(scope, observability.RETENTION_OVERDUE_SEVERE)
            elif report.absence_established(diagnostics.OVERDUE):
                self.supervisor.recover(scope, observability.RETENTION_OVERDUE,
                                        finding="no_nominal_overdue_observed")
                self.supervisor.recover(scope, observability.RETENTION_OVERDUE_SEVERE,
                                        finding="no_nominal_overdue_observed")
        if report.diagnostic == diagnostics.CERTIFIED:
            near, margin = report.value(diagnostics.NEAR_DEADLINE), report.value(diagnostics.MIN_MARGIN_SECONDS)
            if near and margin is not None and margin <= observability.CERTIFIED_NEAR_SECONDS:
                self.supervisor.raise_alert(scope, observability.CERTIFIED_DEADLINE_NEAR, observability.WARNING,
                                            near=near, min_margin_seconds=margin)
            elif report.absence_established(diagnostics.NEAR_DEADLINE):
                self.supervisor.recover(scope, observability.CERTIFIED_DEADLINE_NEAR)
        anomalies = report.value(diagnostics.ANOMALIES)
        indeterminate = report.value(diagnostics.INDETERMINATE)
        if anomalies or indeterminate:
            self.supervisor.raise_alert(scope, observability.INTEGRITY_ANOMALY, observability.WARNING,
                                        anomalies=anomalies, indeterminate=indeterminate)
        elif conclusive and (report.absence_established(diagnostics.ANOMALIES)
                             or report.diagnostic in diagnostics.ANOMALIES_UNOBSERVABLE):
            self.supervisor.recover(scope, observability.INTEGRITY_ANOMALY,
                                    finding="anomaly_not_found_in_last_applicable_sweep")

    # ------------------------------------------------------------------
    # Stagnations et heartbeat
    # ------------------------------------------------------------------

    def _evaluate_stalls(self, now: float) -> None:
        for state in self._routes.values():
            route = state.route
            if state.first_selection_failure_at is not None and \
                    now - state.first_selection_failure_at >= route.selection_stall:
                self.supervisor.raise_alert(route.name, observability.SELECTION_STALLED, observability.WARNING,
                                            seconds=now - state.first_selection_failure_at)
            if state.sweep_started_at is not None and now - state.sweep_started_at >= route.sweep_stall:
                self.supervisor.raise_alert(route.name, observability.SWEEP_STALLED, observability.WARNING,
                                            seconds=now - state.sweep_started_at)
        d = self._diagnostics
        if d.sweep_started_at is not None and now - d.sweep_started_at >= DIAGNOSTIC_SWEEP_STALL:
            self.supervisor.raise_alert(DIAGNOSTICS, observability.SWEEP_STALLED, observability.WARNING,
                                        seconds=now - d.sweep_started_at)

    def _coordination_label(self) -> str:
        state = self.state
        if state == COORDINATION_LOST:
            return "lost"
        return "held" if self._handle is not None and self._handle.held else "not_held"

    def _maybe_heartbeat(self, *, force: bool = False) -> str | None:
        """Émis seulement par l'exécution principale lorsqu'elle rend la main
        (jamais par un fil indépendant) ; aucun PID ni identifiant."""
        now = self._monotonic()
        if not force and self._last_heartbeat_at is not None and \
                now - self._last_heartbeat_at < observability.HEARTBEAT_SECONDS:
            return None
        self._last_heartbeat_at = now
        last = self._last_cycle
        return observability.event(
            "heartbeat", state=self.state, coordination=self._coordination_label(),
            session_seconds=0.0 if self._session_started_at is None else now - self._session_started_at,
            last_cycle=last.outcome if last is not None else "none",
            last_cycle_seconds=last.duration if last is not None else 0.0,
            cycles=self._cycles, units=self._units, active_alerts=len(self.supervisor.active()))

    # ------------------------------------------------------------------
    # Boucle
    # ------------------------------------------------------------------

    def run_until_stopped(self) -> str:
        """Répète explicitement les cycles selon les cadences, jusqu'à l'arrêt
        ou la perte de coordination ; STANDBY : nouvelle tentative toutes les
        cinq secondes, aucune opération métier ; attente interruptible, aucune
        boucle active à vide ; aucun gestionnaire de signal installé."""
        if self._op_owner == threading.get_ident() or self._looping:
            raise OrchestratorReentrancy("boucle déjà en cours")
        self._looping = True
        try:
            if self.state == CREATED:
                self.start()
            while self.state not in TERMINAL_STATES:
                state = self.state
                if state == STANDBY:
                    if self._stop.is_set():
                        return self.close()
                    self._maybe_heartbeat()
                    self._wait(STANDBY_RETRY)
                    if not self._stop.is_set():
                        self.start()
                    continue
                report = self.run_cycle()
                if report.outcome in (STOP_REQUESTED, CYCLE_COORDINATION_LOST):
                    continue
                if report.outcome == IDLE:
                    self._idle_wait()
                else:
                    self._wait(MIN_ACTIVE_PAUSE)
            return self.state
        finally:
            self._looping = False

    def _idle_wait(self) -> None:
        """Attente jusqu'à la prochaine admissibilité, interrompue par l'arrêt,
        avec vérification de coordination toutes les cinq secondes et
        heartbeat ; au moins la pause minimale entre deux cycles."""
        until = max(self.next_wakeup(), self._monotonic() + MIN_ACTIVE_PAUSE)
        while not self._stop.is_set():
            remaining = until - self._monotonic()
            if remaining <= 0:
                return
            next_heartbeat = observability.HEARTBEAT_SECONDS
            if self._last_heartbeat_at is not None:
                next_heartbeat = max(0.0, self._last_heartbeat_at + observability.HEARTBEAT_SECONDS
                                     - self._monotonic())
            self._wait(max(0.0, min(remaining, IDLE_VERIFICATION, next_heartbeat)))
            if self._stop.is_set():
                return
            with self._operation():
                if self.state == RUNNING and not self._verify():
                    self._lose()
                    return
            self._maybe_heartbeat()

    # ------------------------------------------------------------------
    # Supervision agrégée (lecture seule, sans position ni identifiant)
    # ------------------------------------------------------------------

    def snapshot(self) -> dict:
        now = self._monotonic()
        routes = {}
        for name, s in self._routes.items():
            routes[name] = {
                "in_sweep": s.in_sweep, "progress_pending": s.progress_pending, "sweeps_completed": s.sweeps_completed,
                "page_failures": s.page_failures, "aux_failures": s.aux_failures,
                "degraded_page_streak": s.degraded_page_streak,
                "eligible_in": max(0.0, (s.backoff_until if s.in_sweep else max(s.backoff_until, s.next_eligible_at))
                                   - now),
                "session_counters": _flat(s.session_counters), "last_sweep_counters": _flat(s.last_sweep_counters)}
        d = self._diagnostics
        return {
            "state": self.state, "coordination": self._coordination_label(), "cycles": self._cycles,
            "units": self._units, "ring_position": self._ring_position, "routes": routes,
            "head": {"pages": self._head.pages, "failures": self._head.failures,
                     "counters": _flat(self._head.counters)},
            "diagnostics": {"index": d.index, "sweeps_completed": d.sweeps_completed, "failures": dict(d.failures),
                            "last": {name: (r.execution, r.coverage, r.observations) for name, r in d.last.items()}},
            "alerts": self.supervisor.active(),
        }
