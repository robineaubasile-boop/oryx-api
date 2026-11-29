"""Supervision agrégée de l'orchestrateur du cycle de vie analytique : alertes
structurées, déduplication, récupération, heartbeat et événements de session
(V0-T08 Lot 2C, PR 5) — DORMANTE.

AUCUN appelant de production ; aucun système externe (ni e-mail, ni
notification, ni surveillance raccordée) ; état EXCLUSIVEMENT en mémoire,
perdu au redémarrage (L18, L21). Les décisions d'ouverture et de
récupération sont prises par l'orchestrateur à partir d'observations
établies ; ce module garantit le vocabulaire fermé, la confidentialité et
la déduplication.

Alertes (codes et gravités FIGÉS) : integrity_anomaly, technical_failures,
partial_degradation, selection_stalled, certified_deadline_near,
business_deadline_overdue, retention_overdue, retention_overdue_severe,
cycle_budget_overrun, sweep_stalled, coordination_lost.

Déduplication par (parcours, code) — jamais par identifiant de candidat ;
répétition d'une alerte active au plus toutes les cinq minutes (horloge
monotone), sauf aggravation de gravité (émise aussitôt). Une récupération
n'est émise que sur observation pertinente établie (décidée par
l'orchestrateur) ; son message est factuel (« non retrouvée lors du dernier
balayage applicable »), jamais une attestation de conformité.

Confidentialité : portées, événements, champs et valeurs textuelles listés
NOMINATIVEMENT (correctif R1, R4 : jamais une chaîne libre de forme
plausible), valeurs numériques ou booléennes selon le champ ; aucune exception, aucun curseur, aucune borne,
aucun identifiant ni contenu métier, aucun PID, aucune URL.
"""
import logging
from collections import deque
from dataclasses import dataclass

logger = logging.getLogger("oryx.activity_orchestrator")

INTEGRITY_ANOMALY = "integrity_anomaly"
TECHNICAL_FAILURES = "technical_failures"
PARTIAL_DEGRADATION = "partial_degradation"
SELECTION_STALLED = "selection_stalled"
CERTIFIED_DEADLINE_NEAR = "certified_deadline_near"
BUSINESS_DEADLINE_OVERDUE = "business_deadline_overdue"
RETENTION_OVERDUE = "retention_overdue"
RETENTION_OVERDUE_SEVERE = "retention_overdue_severe"
CYCLE_BUDGET_OVERRUN = "cycle_budget_overrun"
SWEEP_STALLED = "sweep_stalled"
COORDINATION_LOST = "coordination_lost"
ALERT_CODES = (INTEGRITY_ANOMALY, TECHNICAL_FAILURES, PARTIAL_DEGRADATION, SELECTION_STALLED,
               CERTIFIED_DEADLINE_NEAR, BUSINESS_DEADLINE_OVERDUE, RETENTION_OVERDUE, RETENTION_OVERDUE_SEVERE,
               CYCLE_BUDGET_OVERRUN, SWEEP_STALLED, COORDINATION_LOST)

WARNING, CRITICAL = "warning", "critical"
SEVERITIES = (WARNING, CRITICAL)
_RANK = {WARNING: 0, CRITICAL: 1}

OPENED, REPEATED, ESCALATED, RECOVERED = "opened", "repeated", "escalated", "recovered"

# Seuils figés.
TECHNICAL_FAILURE_THRESHOLD = 3
DEGRADATION_PAGES = 3
DEGRADATION_RATE = 0.5
BUDGET_OVERRUN_CYCLES = 3
CERTIFIED_NEAR_SECONDS = 300.0
RETENTION_SEVERE_SECONDS = 900.0  # strictement au-delà
REPEAT_SECONDS = 300.0
HEARTBEAT_SECONDS = 30.0

# --------------------------------------------------------------------------
# Vocabulaire fermé NOMINATIF (correctif R1, R4) : une chaîne n'est jamais
# admise parce qu'elle a une forme syntaxique plausible ; seuls les portées,
# événements, champs et valeurs textuelles listés ci-dessous sont acceptés.
# --------------------------------------------------------------------------

ROUTE_SCOPES = ("certified", "pending", "termination", "sessions", "proof_purge", "campaign_proof_purge", "events",
                "participations", "campaigns", "integrity")  # égalité avec sweeps.ROUTE_NAMES testée
DIAGNOSTIC_NAMES = ("certified", "pending", "termination", "sessions", "proof_purge", "campaign_proof_purge",
                    "events", "participations", "campaigns")  # égalité avec diagnostics.DIAGNOSTICS testée
SCOPES = ("orchestrator", "certified_head", "diagnostics")
ALLOWED_SCOPES = frozenset(ROUTE_SCOPES + SCOPES + tuple(f"diagnostic_{name}" for name in DIAGNOSTIC_NAMES))
EVENT_NAMES = frozenset({"session_started", "coordination_attempt", "coordination_acquired", "stopped", "heartbeat"})

# Champs numériques (entiers, flottants, None) et booléens.
NUMERIC_FIELDS = frozenset({
    "consecutive", "count", "rate", "consecutive_pages", "seconds", "duration_seconds", "overdue",
    "max_overdue_seconds", "near", "min_margin_seconds", "anomalies", "indeterminate", "retention_anomaly",
    "canonical_incoherence", "clock_anomaly", "session_seconds", "last_cycle_seconds", "cycles", "units",
    "active_alerts"})
BOOLEAN_FIELDS = frozenset({"contract_violation", "cursors_reset", "counters_reset", "alerts_reset",
                            "restart_is_recovery"})
# Champs textuels et leurs valeurs fermées.
TEXT_FIELDS = {
    "kind": frozenset({"page_unestablished", "upper_bound_failed", "selection_failed", "page_all_unestablished",
                       "position_incoherent", "invalid_report", "cursor_incomparable", "cursor_not_progressing",
                       "comparison_failed", "unclassified_outcome"}),
    "mechanism": frozenset({"page", "auxiliary"}),
    "cause": frozenset({"not_executed", "selection_failed", "progress_suspended"}),
    "execution": frozenset({"succeeded", "incomplete", "failed"}),
    "finding": frozenset({"anomaly_not_found_in_last_applicable_sweep", "no_nominal_overdue_observed"}),
    "qualification": frozenset({"l15_indistinguishable"}),
    "coordination": frozenset({"acquired", "busy", "failed", "held", "not_held", "lost"}),
    "release": frozenset({"released", "not_held", "uncertain", "none"}),
    "state": frozenset({"created", "acquiring", "standby", "running", "stopping", "stopped", "coordination_lost"}),
    "last_cycle": frozenset({"idle", "unit_budget_reached", "time_budget_reached", "stop_requested",
                             "coordination_lost", "technical_failure", "none"}),
}
DETAIL_FIELDS = BOOLEAN_FIELDS | NUMERIC_FIELDS | frozenset(TEXT_FIELDS)


def _safe(name: str, value):
    if name in BOOLEAN_FIELDS:
        if type(value) is bool:
            return value
    elif name in NUMERIC_FIELDS:
        if value is None:
            return None
        if type(value) is int:
            return value
        if type(value) is float:
            return round(value, 3)
    elif name in TEXT_FIELDS:
        if type(value) is str and value in TEXT_FIELDS[name]:
            return value
    raise TypeError("détail d'alerte non autorisé")


def _details(details) -> tuple:
    items = []
    for name, value in sorted(dict(details or {}).items()):
        if type(name) is not str or name not in DETAIL_FIELDS:
            raise TypeError("nom de détail non autorisé")
        items.append((name, _safe(name, value)))
    return tuple(items)


@dataclass(frozen=True, slots=True)
class Alert:
    """Alerte émise : code fermé, portée (parcours, diagnostic ou portée
    fermée), gravité, transition (opened / repeated / escalated / recovered),
    détails agrégés. Aucun identifiant."""
    code: str
    scope: str
    severity: str
    transition: str
    details: tuple

    def message(self) -> str:
        details = "".join(f" {name}={value}" for name, value in self.details)
        return (f"activity_orchestrator_alert code={self.code} scope={self.scope} severity={self.severity} "
                f"transition={self.transition}{details}")


@dataclass(slots=True)
class _Active:
    severity: str
    opened_at: float
    last_emitted_at: float
    details: tuple


def _log(level, message: str) -> None:
    try:
        logger.log(level, message)
    except Exception:  # noqa: BLE001
        pass


class Supervisor:
    """État local des alertes actives (dédupliquées par (portée, code)) et
    journal borné des émissions (inspection en test ; aucune persistance)."""

    def __init__(self, monotonic, *, journal_size: int = 512):
        self._monotonic = monotonic
        self._active = {}
        self.emitted = deque(maxlen=journal_size)

    def __repr__(self) -> str:
        return f"Supervisor(active={len(self._active)})"

    def _emit(self, alert: Alert) -> None:
        self.emitted.append(alert)
        level = logging.INFO if alert.transition == RECOVERED else (
            logging.CRITICAL if alert.severity == CRITICAL else logging.WARNING)
        _log(level, alert.message())

    def raise_alert(self, scope: str, code: str, severity: str, **details) -> Alert | None:
        """Ouvre, répète (au plus toutes les cinq minutes) ou aggrave une
        alerte ; None si la répétition est dédupliquée."""
        if code not in ALERT_CODES or severity not in SEVERITIES or scope not in ALLOWED_SCOPES:
            raise ValueError("alerte hors vocabulaire")
        now, frozen = self._monotonic(), _details(details)
        active = self._active.get((scope, code))
        if active is None:
            self._active[(scope, code)] = _Active(severity, now, now, frozen)
            alert = Alert(code, scope, severity, OPENED, frozen)
        elif _RANK[severity] > _RANK[active.severity]:
            active.severity, active.last_emitted_at, active.details = severity, now, frozen
            alert = Alert(code, scope, severity, ESCALATED, frozen)
        elif now - active.last_emitted_at >= REPEAT_SECONDS:
            active.last_emitted_at, active.details = now, frozen
            alert = Alert(code, scope, active.severity, REPEATED, frozen)
        else:
            active.details = frozen
            return None
        self._emit(alert)
        return alert

    def recover(self, scope: str, code: str, **details) -> Alert | None:
        """Clôture une alerte ACTIVE (décision de l'orchestrateur fondée sur
        une observation pertinente établie) ; None si aucune n'est active."""
        active = self._active.pop((scope, code), None)
        if active is None:
            return None
        alert = Alert(code, scope, active.severity, RECOVERED, _details(details))
        self._emit(alert)
        return alert

    def is_active(self, scope: str, code: str) -> bool:
        return (scope, code) in self._active

    def opened_at(self, scope: str, code: str) -> float | None:
        active = self._active.get((scope, code))
        return None if active is None else active.opened_at

    def active(self) -> tuple:
        """((portée, code, gravité), ...) des alertes actives, ordonnées."""
        return tuple(sorted((scope, code, a.severity) for (scope, code), a in self._active.items()))


def event(name: str, **details) -> str:
    """Événement structuré (démarrage, heartbeat, arrêt...) : nom et détails
    du vocabulaire fermé nominatif seulement ; rend le message journalisé."""
    if name not in EVENT_NAMES:
        raise ValueError("événement hors vocabulaire")
    message = f"activity_orchestrator_{name}" + "".join(f" {k}={v}" for k, v in _details(details))
    _log(logging.INFO, message)
    return message
