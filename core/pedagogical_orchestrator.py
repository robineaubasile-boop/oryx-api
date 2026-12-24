"""Raccordement T3 -> T5 -> T6 (J3-B) : recalcule l'état pédagogique C1-C12
d'UN utilisateur depuis ses observations admissibles déjà persistées.

    observations T3 -> dossier T5 (core/longitudinal_service.py)
        -> InferenceContext T6-B (core/inference_service.py)
        -> infer_competency (core/inference_engine.py, pur)
        -> complétion T6-B -> user_competency_states

Ce module ne décide RIEN de pédagogique : il enchaîne des services
existants et possède les transactions qu'ils refusent de posséder. Il ne lit
ni le niveau déclaré, ni un texte, ni une observation : l'admissibilité, le
périmètre utilisateur et les empreintes restent calculés par T5-B / T6-B.
La lecture validée du profil reste celle de l'étape 6.1A (inchangée).

NON BRANCHÉ : aucune route, aucun worker de production ne l'appelle. Seul
appelant dans core : core/pedagogical_automation.py (J4-A), lui-même démarré
par la démonstration isolée et les tests seulement. Aucun appel de modèle,
aucun réseau.

Référentiel : oryx-v1 persistée conforme ET active, vérifiées avant toute
écriture ; sinon ReferentialNotActive, aucune ligne écrite.

Relations longitudinales : AUCUN détecteur de dépendance, de transfert ni de
revalidation n'existe. Ce module n'en ajoute donc jamais, et le DÉCLARE dans
les versions persistées du run T5 (RELATION_VERSIONS, « not-assessed »).
L'absence d'arête n'est jamais une indépendance : T5-C / T6-C la lisent
« not_established », ce qui interdit la voie complémentaire multi-épisodes
et la Mastery. Le jour où un détecteur existera, ses versions différentes
provoqueront d'elles-mêmes un nouveau dossier.

Transactions, par compétence (READ COMMITTED) :

1. dossier : start + complete T5, un seul COMMIT. Un candidat dont
   l'empreinte et les versions sont celles du dossier actif est ANNULÉ
   (rejeu : rien n'est écrit) ; de même un candidat vide sans dossier actif
   (aucune preuve : la compétence reste absente, jamais non_etabli) ;
2. inférence : start + infer_competency + complete T6, un seul COMMIT.

Deux transactions et non une : l'ordre global des verrous T5-B / T6-B exclut
d'attendre un verrou T6 en détenant ceux de T5. Si la seconde échoue, le
dossier est à jour et l'ancien état devient ILLISIBLE (StaleInferenceChain)
jusqu'à l'appel suivant, qui reprend à l'étape 2 : jamais un état périmé
servi, jamais un candidat T6 orphelin.

Concurrence : la clé de déduplication T5 est dérivée du dossier actif
remplacé ; deux appels simultanés ne peuvent donc lui donner qu'un seul
successeur (UNIQUE), le perdant repart de l'état commité (MAX_ATTEMPTS).
"""
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError

from core import inference_service as t6
from core import longitudinal_service as t5
from core.inference_engine import infer_competency
from core.inference_final_policies import FINAL_INFERENCE_V1_POLICY
from core.pedagogy.taxonomy_bootstrap import TaxonomyBootstrapError, verify_taxonomy_v1
from core.taxonomy_service import RELEASE_ACTIVE, TaxonomyServiceError

logger = logging.getLogger(__name__)

COMPETENCY_ORDER = tuple(f"C{i}" for i in range(1, 13))
TRIGGER = "pedagogical_orchestrator"
MAX_ATTEMPTS = 3

RELATION_VERSIONS = {
    "dependency_version": "dependency-not-assessed-1",
    "transfer_version": "transfer-not-assessed-1",
    "revalidation_version": "revalidation-not-assessed-1",
    "relation_schema_version": "relation-schema-1",
}
INFERENCE_VERSIONS = {name: getattr(FINAL_INFERENCE_V1_POLICY, name) for name in (
    "positive_basis_version", "confidence_profile_version", "state_decision_version", "validation_version",
    "inference_schema_version", "evaluator_version")}

# Issues par compétence (compte rendu, jamais persistées).
NO_EVIDENCE = "no_evidence"
UP_TO_DATE = "up_to_date"
INFERRED = "inferred"
BLOCKED = "blocked"

# L'amont ou l'état actif a changé pendant le calcul : repartir du commité.
_CONTENTION = (t5.DuplicateLongitudinalAssessment, t5.StaleLongitudinalSnapshot, t6.DuplicateInference,
               t6.LongitudinalParentNotUsable, t6.StaleInferenceInput, t6.StaleInferencePredecessor)


class ReferentialNotActive(Exception):
    """oryx-v1 absente, non conforme ou non active : aucun calcul."""


@dataclass(frozen=True)
class CompetencyRefresh:
    """Issue d'une compétence. inference_run_id : run T6 actif produit ou
    confirmé ; error : type de l'erreur si blocked (jamais son texte)."""
    competency_code: str
    outcome: str
    inference_run_id: uuid.UUID | None = None
    error: str | None = None


def _active_release_id(sessions) -> uuid.UUID:
    with sessions() as db:
        try:
            verified = verify_taxonomy_v1(db)
        except (TaxonomyBootstrapError, TaxonomyServiceError) as exc:
            raise ReferentialNotActive(type(exc).__name__) from exc
    if verified.status != RELEASE_ACTIVE:
        raise ReferentialNotActive(f"release {verified.status}")
    return verified.release_id


def _dedup_key(user_id: str, competency_code: str, release_id: uuid.UUID, active) -> str:
    identity = [TRIGGER, user_id, competency_code, str(release_id), None if active is None else str(active.id),
                RELATION_VERSIONS]
    return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def _refresh_dossier(sessions, user_id: str, competency_code: str, release_id: uuid.UUID) -> uuid.UUID | None:
    """Run T5 actif et à jour du couple, ou None (aucune preuve)."""
    with sessions() as db:
        active = t5.get_active_longitudinal_assessment(db, user_id=user_id, competency_code=competency_code)
        candidate = t5.start_longitudinal_assessment(
            db, user_id=user_id, competency_code=competency_code, trigger=TRIGGER,
            pedagogical_taxonomy_release_id=release_id,
            assessment_dedup_key=_dedup_key(user_id, competency_code, release_id, active), **RELATION_VERSIONS)
        if active is None:
            unchanged = not t5.get_longitudinal_inputs(db, run_id=candidate.id)
        else:
            unchanged = candidate.input_fingerprint == active.input_fingerprint and all(
                getattr(active, name) == value for name, value in RELATION_VERSIONS.items())
        if unchanged:
            current = None if active is None else active.id
            db.rollback()
            return current
        run_id = t5.complete_longitudinal_assessment(db, run_id=candidate.id).id
        db.commit()
        return run_id


def _refresh_inference(sessions, user_id: str, competency_code: str, dossier_id: uuid.UUID) -> tuple:
    """(issue, run T6 actif) pour le dossier T5 courant."""
    with sessions() as db:
        active = t6.get_active_competency_inference(db, user_id=user_id, competency_code=competency_code)
        if active is not None and active.longitudinal_assessment_run_id == dossier_id and all(
                getattr(active, name) == value for name, value in INFERENCE_VERSIONS.items()):
            return UP_TO_DATE, active.id
        context = t6.start_competency_inference(db, longitudinal_assessment_run_id=dossier_id, trigger=TRIGGER,
                                                **INFERENCE_VERSIONS)
        t6.complete_competency_inference(db, run_id=context.run_id, decision=infer_competency(context))
        db.commit()
        return INFERRED, context.run_id


def _refresh_competency(sessions, user_id: str, competency_code: str, release_id: uuid.UUID) -> CompetencyRefresh:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            dossier_id = _refresh_dossier(sessions, user_id, competency_code, release_id)
            if dossier_id is None:
                return CompetencyRefresh(competency_code, NO_EVIDENCE)
            outcome, run_id = _refresh_inference(sessions, user_id, competency_code, dossier_id)
            return CompetencyRefresh(competency_code, outcome, run_id)
        except _CONTENTION as exc:
            logger.info("[J3-B] contention competency=%s attempt=%d error=%s", competency_code, attempt,
                        type(exc).__name__)
            error = type(exc).__name__
        except (SQLAlchemyError, t5.UserNotFound):
            raise  # base indisponible ou utilisateur inconnu : rien à poursuivre
        except Exception as exc:  # noqa: BLE001 — refus d'un service : les autres compétences restent calculables
            logger.error("[J3-B] blocked competency=%s error=%s", competency_code, type(exc).__name__)
            return CompetencyRefresh(competency_code, BLOCKED, error=type(exc).__name__)
    return CompetencyRefresh(competency_code, BLOCKED, error=error)


def refresh_user_competencies(sessions, *, user_id: str,
                              competency_codes=COMPETENCY_ORDER) -> tuple[CompetencyRefresh, ...]:
    """Met à jour les états C1 -> C12 de user_id, ou les seules
    competency_codes demandées (sessions : fabrique de Session SQLAlchemy).
    Idempotent : sans preuve nouvelle ni changement de
    version, rien n'est écrit. Lève ReferentialNotActive avant toute écriture,
    t5.UserNotFound, ou l'erreur SQLAlchemy ; un refus métier d'un service
    n'affecte que sa compétence (blocked, transaction annulée)."""
    release_id = _active_release_id(sessions)
    return tuple(_refresh_competency(sessions, user_id, code, release_id) for code in competency_codes)
