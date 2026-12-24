"""Automatisation de la chaîne pédagogique (J4-A) : après chaque évaluation,
les profils concernés sont recalculés sans intervention.

    episode finalized
        -> core.evaluation_worker.run_once          (T3, inchangé)
        -> discover_pending_competencies            (lecture seule, ici)
        -> pedagogical_orchestrator.refresh_user_competencies (T5, T6)

Ce module ne contient ni règle pédagogique, ni écriture SQL, ni appel de
modèle : il décide seulement QUAND appeler deux composants existants.

NON BRANCHÉ : aucune route, aucun service, aucune variable d'environnement ne
le démarre ; core/evaluation_worker.py l'ignore. Seuls la démonstration isolée
(tests/demo_f2/automation.py) et les tests l'appellent.

Reprise sans file d'attente. Le travail restant n'est jamais mémorisé : il est
DÉDUIT à chaque cycle de ce qui est commité. Un couple (utilisateur,
compétence) est à recalculer si, et seulement si :

1. new_evidence : une observation admissible manque au dossier T5 actif
   (interruption après la persistance des observations) ;
2. withdrawn_evidence : une observation du dossier T5 actif n'est plus
   admissible (invalidée, évaluation remplacée) ;
3. missing_inference : le dossier T5 actif n'a pas d'inférence T6 active
   (interruption entre T5 et T6, ou pendant T6).

Un arrêt à n'importe quel instant laisse donc l'un de ces trois écarts, ou
aucun ; le premier cycle suivant le voit. Avant la persistance, c'est la lease
du worker qui expire et son recovery qui reprend le même run.

Pas de rattrapage historique. Le cutoff est celui du worker : 1 exige un
événement fermé à partir du cutoff, 2 et 3 un dossier produit à partir du
cutoff. Un changement de version des règles n'est PAS un motif : il ne
provoque jamais de recalcul en masse. Le cutoff doit rester le même d'un
démarrage à l'autre, sinon le travail interrompu avant lui serait ignoré.
Lorsqu'un couple est recalculé, son dossier contient toutes ses observations
admissibles, y compris antérieures : c'est la définition d'un dossier T5.

Boucle. Chaque cycle infère d'abord, évalue ensuite ; un cycle qui a travaillé
est suivi aussitôt d'un autre, sinon la boucle dort poll_seconds. Un couple
qui reste à recalculer après un appel (refus d'un service, preuve sous une
release incompatible, panne) est mis en retrait RETRY_BASE_SECONDS, doublé à
chaque nouvel échec jusqu'à RETRY_MAX_SECONDS : ni boucle active, ni abandon
définitif, ni blocage des autres couples. Ce retrait est en mémoire : un
redémarrage réessaie tout de suite.

Concurrence : plusieurs processus peuvent tourner. Les garanties sont celles
des services (leases T3, clés de déduplication et verrous T5 / T6) ; un couple
découvert deux fois est recalculé une fois, le second appel ne trouve rien.
"""
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import and_, exists, func, or_, select, tuple_, union_all

from core import evaluation_worker as worker
from core import longitudinal_service as t5
from core import pedagogical_orchestrator as orchestrator
from core.cognitive_capture import FINALIZED
from core.models import (
    CognitiveEvent,
    CompetencyInferenceRun,
    LongitudinalAssessmentInput,
    LongitudinalAssessmentRun,
    ObservationEvaluationRun,
    PedagogicalObservation,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
RETRY_BASE_SECONDS = 5
RETRY_MAX_SECONDS = 300


@dataclass
class AutomationState:
    """Mémoire du processus, jamais nécessaire à la reprise.
    retries : {(user_id, competency_code): (échecs, instant de reprise)}."""
    evaluation: worker.WorkerState = field(
        default_factory=lambda: worker.WorkerState(excluded_events=set(), excluded_runs=set()))
    retries: dict = field(default_factory=dict)


def _admissible():
    """Observation admissible au sens de T5-B, hors compatibilité de release
    (vérifiée par T5-B seul)."""
    return and_(PedagogicalObservation.integrity_status == t5.VALID,
                ObservationEvaluationRun.execution_status == t5.COMPLETED,
                ObservationEvaluationRun.interpretation_status == t5.ACTIVE,
                CognitiveEvent.status == FINALIZED)


def discover_pending_competencies(db, *, cutoff: datetime, limit: int, exclude=frozenset()) -> list:
    """[(user_id, competency_code)] à recalculer, les plus anciens d'abord.
    Lecture seule, sans verrou."""
    dossier, inference = LongitudinalAssessmentRun, CompetencyInferenceRun
    active_dossier = and_(dossier.execution_status == t5.COMPLETED, dossier.interpretation_status == t5.ACTIVE)
    taken = (exists()
             .where(LongitudinalAssessmentInput.observation_id == PedagogicalObservation.id,
                    LongitudinalAssessmentInput.run_id == dossier.id, active_dossier)
             .correlate(PedagogicalObservation))
    new_evidence = (
        select(CognitiveEvent.user_id, PedagogicalObservation.competency_code,
               ObservationEvaluationRun.completed_at.label("since"))
        .select_from(PedagogicalObservation)
        .join(ObservationEvaluationRun, ObservationEvaluationRun.id == PedagogicalObservation.evaluation_run_id)
        .join(CognitiveEvent, CognitiveEvent.id == ObservationEvaluationRun.event_id)
        .where(_admissible(), ObservationEvaluationRun.pedagogical_taxonomy_release_id.is_not(None),
               CognitiveEvent.closed_at >= cutoff, ~taken))
    withdrawn = (exists()
                 .where(LongitudinalAssessmentInput.run_id == dossier.id,
                        PedagogicalObservation.id == LongitudinalAssessmentInput.observation_id,
                        ObservationEvaluationRun.id == PedagogicalObservation.evaluation_run_id,
                        CognitiveEvent.id == ObservationEvaluationRun.event_id, ~_admissible())
                 .correlate(dossier))
    inferred = (exists()
                .where(inference.longitudinal_assessment_run_id == dossier.id,
                       inference.execution_status == t5.COMPLETED, inference.interpretation_status == t5.ACTIVE)
                .correlate(dossier))
    unfinished = (select(dossier.user_id, dossier.competency_code, dossier.completed_at.label("since"))
                  .where(active_dossier, dossier.completed_at >= cutoff, or_(withdrawn, ~inferred)))
    pending = union_all(new_evidence, unfinished).subquery("pending")
    query = (select(pending.c.user_id, pending.c.competency_code)
             .group_by(pending.c.user_id, pending.c.competency_code)
             .order_by(func.min(pending.c.since), pending.c.user_id, pending.c.competency_code)
             .limit(limit))
    if exclude:
        query = query.where(tuple_(pending.c.user_id, pending.c.competency_code).not_in(sorted(exclude)))
    return [tuple(row) for row in db.execute(query).all()]


def _postpone(state: AutomationState, couple: tuple, now: float) -> None:
    failures = state.retries.get(couple, (0, 0.0))[0] + 1
    delay = min(RETRY_BASE_SECONDS * 2 ** min(failures - 1, 16), RETRY_MAX_SECONDS)
    state.retries[couple] = (failures, now + delay)


def refresh_pending(sessions, cutoff: datetime, state: AutomationState, stop: threading.Event) -> int:
    """Recalcule les couples en écart. Retourne le nombre de couples traités
    (ceux en retrait n'en font pas partie : jamais de boucle active)."""
    now = time.monotonic()
    waiting = {couple for couple, (_, due) in state.retries.items() if due > now}
    with sessions() as db:
        pending = discover_pending_competencies(db, cutoff=cutoff, limit=BATCH_SIZE, exclude=waiting)
    if len(pending) < BATCH_SIZE:  # liste complète : les retraits échus qui n'y sont plus sont réglés
        state.retries = {c: r for c, r in state.retries.items() if c in waiting or c in pending}
    processed = 0
    for user_id, code in pending:
        if stop.is_set():
            break
        try:
            [result] = orchestrator.refresh_user_competencies(sessions, user_id=user_id, competency_codes=(code,))
        except orchestrator.ReferentialNotActive as exc:
            logger.error("[J4-A] referential_not_active reason=%s", exc)
            break  # rien n'est calculable : prochain cycle après la pause
        except Exception as exc:  # noqa: BLE001 — un couple en panne ne bloque pas les autres
            logger.error("[J4-A] refresh_error competency=%s error=%s", code, type(exc).__name__)
            _postpone(state, (user_id, code), time.monotonic())
        else:
            logger.info("[J4-A] refreshed competency=%s outcome=%s", code, result.outcome)
            if result.outcome == orchestrator.INFERRED:
                state.retries.pop((user_id, code), None)
            else:  # refus, ou écart que l'orchestrateur ne voit pas (ou plus)
                _postpone(state, (user_id, code), time.monotonic())
        processed += 1
    return processed


def run_cycle(sessions, config: worker.WorkerConfig, provider, state: AutomationState, stop: threading.Event) -> int:
    """Inférences en attente, puis un cycle du vrai worker d'évaluation. L'échec
    d'une étape n'empêche pas l'autre. Retourne le nombre d'éléments traités."""
    processed = 0
    for name, step in (("inference", lambda: refresh_pending(sessions, config.cutoff, state, stop)),
                       ("evaluation", lambda: worker.run_once(sessions, config, provider, state.evaluation, stop))):
        if stop.is_set():
            break
        try:
            processed += step()
        except Exception as exc:  # noqa: BLE001 — la boucle survit ; aucun détail de donnée journalisé
            logger.error("[J4-A] cycle_error step=%s error=%s", name, type(exc).__name__)
    return processed


def run_forever(sessions, config: worker.WorkerConfig, provider, stop: threading.Event) -> None:
    """Boucle jusqu'à stop. Un arrêt demandé laisse finir l'élément en cours."""
    state = AutomationState()
    logger.info("[J4-A] automation_started cutoff=%s poll=%ss", config.cutoff.isoformat(), config.poll_seconds)
    while not stop.is_set():
        if not run_cycle(sessions, config, provider, state, stop):
            stop.wait(config.poll_seconds)
    logger.info("[J4-A] automation_stopped")
