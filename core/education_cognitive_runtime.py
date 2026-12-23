"""Capture cognitive d'Éducation (J3-D3) — INACTIVE PAR DÉFAUT.

Équivalent, pour Éducation, de core/decryptage_cognitive_runtime.py : mêmes
primitives (core/cognitive_capture.py), même livraison canonique
(core/assistant_delivery.py), même règle « rien n'est capturé avant l'ACK ».
Aucune table nouvelle : la provenance vit dans private_metadata (immuable) de
la livraison et dans les charges des aides.

Ce qui compte comme production pédagogique. Éducation est une conversation
libre : une question de l'utilisateur ne démontre rien. Un événement ne
s'ouvre que si Oryx a POSÉ une tâche (task_state « new », décidé par le
serveur depuis un marqueur privé de la réponse) ET que l'interface a déclaré
avoir affiché cette réponse. Les messages suivants de la même conversation
sont alors des contributions, jusqu'à ce qu'Oryx close la tâche (« done ») ou
en pose une autre. L'évaluateur décide seul si une contribution démontre
quelque chose : « j'ai compris » ou une demande de définition est transmise
comme n'importe quel texte.

Le marqueur ne fait que SEGMENTER : il n'est ni une preuve, ni un jugement,
et n'est jamais transmis à l'évaluateur.

Aides. Avant chaque contribution, toutes les réponses réellement affichées
(core/cross_surface_support.py : Éducation ET Décrypter) deviennent des
SupportTrace de l'événement ; la partie explicative de la réponse qui pose la
tâche aussi. Inventaire incertain : exclusion de l'évaluation, jamais une
autonomie supposée.

Transactions : mute et flush, jamais de commit. L'appelant (pont ORM F2)
détient le verrou du profil : deux tours d'un même utilisateur sont
sérialisés. Journaux : identifiants techniques seulement.
"""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from core import cognitive_capture
from core.assistant_delivery import DECRYPTAGE_SURFACE, EDUCATION_SURFACE, PENDING
from core.cross_surface_support import EXCLUSION_KEY, HelpReading, displayed_help
from core.education_task import TASK_DONE, TASK_NONE
from core.models import AssistantDelivery, CognitiveEvent, SupportTrace

logger = logging.getLogger(__name__)

CAPTURE_VERSION = "education-cognitive-runtime-v1"
EVENT_ORIGIN = "education"
EVENT_BUILDER_VERSION = "education-event-builder-v1"
ADMISSION_VERSION = "education-event-admission-v1"
SEGMENTATION_ORDINAL = 1
SUPPORT_KIND = "assistant_response"

VERSION_KEY = "education_capture_version"
TASK_STATE_KEY = "education_task_state"
TASK_OFFSET_KEY = "education_task_offset"
INPUT_EVENT_KEY = "input_event_id"

# Effet de l'ACK (journaux et tests).
OPENED, CLOSED, UNCHANGED, STALE = "opened", "closed", "unchanged", "stale"


class EducationCaptureError(RuntimeError):
    """Invariant de capture rompu : la transaction doit être annulée."""


def _task_statement(delivery: AssistantDelivery) -> str:
    return delivery.response_payload["response"][delivery.private_metadata[TASK_OFFSET_KEY]:].strip()


def _open_event(db, *, user_id: str, conversation_key: str) -> CognitiveEvent | None:
    events = list(db.execute(
        select(CognitiveEvent)
        .where(CognitiveEvent.user_id == user_id, CognitiveEvent.conversation_key == conversation_key,
               CognitiveEvent.event_origin == EVENT_ORIGIN, CognitiveEvent.status == cognitive_capture.OPEN)
        .order_by(CognitiveEvent.id.asc()).with_for_update().execution_options(populate_existing=True)).scalars())
    if len(events) > 1:
        raise EducationCaptureError("plusieurs tâches ouvertes dans une conversation Éducation")
    return events[0] if events else None


@dataclass(frozen=True, slots=True)
class PreparedTurn:
    """Contexte du message AVANT la livraison de sa réponse."""
    event_id: object      # tâche ouverte à laquelle le message répond, ou None
    help: HelpReading

    def private_metadata(self, task_state: str, task_offset) -> dict:
        metadata = {VERSION_KEY: CAPTURE_VERSION, TASK_STATE_KEY: task_state, TASK_OFFSET_KEY: task_offset,
                    INPUT_EVENT_KEY: None if self.event_id is None else str(self.event_id)}
        if self.help.exclusion is not None:
            metadata[EXCLUSION_KEY] = [self.help.exclusion]
        return metadata


def prepare_user_turn(db, *, user_id: str, conversation_key: str) -> PreparedTurn:
    """À appeler AVANT claim_delivery. N'écrit rien."""
    event = _open_event(db, user_id=user_id, conversation_key=conversation_key)
    if event is None:
        return PreparedTurn(None, HelpReading())
    opening = uuid.UUID(event.stimulus_snapshot["assistant_turn_id"])
    return PreparedTurn(event.id, displayed_help(
        db, user_id=user_id, surfaces=(EDUCATION_SURFACE, DECRYPTAGE_SURFACE), now=datetime.now(timezone.utc),
        conversation_key=conversation_key, exclude=(opening,)))


def capture_user_turn(db, *, delivery: AssistantDelivery, prepared: PreparedTurn, user_text: str) -> None:
    """Contribution du message à la tâche ouverte, avec toutes les aides
    affichées avant lui. Livraison créée par CET appel uniquement (un rejeu ne
    crée jamais de seconde contribution)."""
    if delivery.status != PENDING or delivery.private_metadata.get(VERSION_KEY) != CAPTURE_VERSION:
        raise EducationCaptureError("livraison Éducation non capturable")
    if prepared.event_id is None:
        return
    traces = _traces(db, prepared.event_id)
    known = {trace.support_payload["assistant_turn_id"] for trace in traces}
    for item in prepared.help.items:
        if str(item.delivery_id) not in known:
            _add_trace(db, prepared.event_id, delivery_id=item.delivery_id, surface=item.surface, text=item.text)
    refs = tuple(trace.id for trace in _traces(db, prepared.event_id))
    cognitive_capture.append_user_contribution(
        db, event_id=prepared.event_id, contribution_id=delivery.source_user_turn_id,
        source_turn_ref=delivery.source_user_turn_id, surface=EDUCATION_SURFACE,
        session_ref=delivery.conversation_key, text_excerpt=user_text, support_refs_before=refs)
    logger.info("[J3-D3] education contribution event=%s supports=%d excluded=%s", prepared.event_id, len(refs),
                prepared.help.exclusion)


def _traces(db, event_id) -> list:
    return list(db.execute(select(SupportTrace).where(SupportTrace.cognitive_event_id == event_id)
                           .order_by(SupportTrace.sequence_no.asc())).scalars())


def _add_trace(db, event_id, *, delivery_id, surface: str, text: str) -> None:
    cognitive_capture.add_support_trace(db, event_id=event_id, support_kind=SUPPORT_KIND, support_payload={
        "visible_content": text, "surface": surface, "assistant_turn_id": str(delivery_id)})


def _close(db, event: CognitiveEvent) -> None:
    if event.user_work_snapshot:
        cognitive_capture.finalize_event(db, event_id=event.id)
    else:
        cognitive_capture.abandon_event(db, event_id=event.id)


def capture_delivered_response(db, *, delivery: AssistantDelivery) -> str:
    """Transaction ACK, livraison verrouillée et encore pending, AVANT le
    passage à delivered. Une réponse confirmée après qu'une autre a été
    produite dans la conversation n'ouvre ni ne ferme rien : l'utilisateur a
    pu répondre à l'une ou à l'autre."""
    if delivery.status != PENDING or delivery.private_metadata.get(VERSION_KEY) != CAPTURE_VERSION:
        raise EducationCaptureError("livraison Éducation non capturable")
    later = db.execute(
        select(AssistantDelivery.id)
        .where(AssistantDelivery.user_id == delivery.user_id, AssistantDelivery.surface == EDUCATION_SURFACE,
               AssistantDelivery.conversation_key == delivery.conversation_key, AssistantDelivery.id != delivery.id,
               AssistantDelivery.generated_at >= delivery.generated_at).limit(1)).first()
    if later is not None:
        return STALE
    state = delivery.private_metadata[TASK_STATE_KEY]
    if state == TASK_NONE:
        return UNCHANGED
    current = _open_event(db, user_id=delivery.user_id, conversation_key=delivery.conversation_key)
    if current is not None:
        _close(db, current)
    if state == TASK_DONE:
        return CLOSED if current is not None else UNCHANGED
    event = cognitive_capture.open_event_idempotent(
        db, user_id=delivery.user_id, conversation_key=delivery.conversation_key, source_turn_refs=(delivery.id,),
        segmentation_ordinal=SEGMENTATION_ORDINAL, event_origin=EVENT_ORIGIN,
        stimulus_snapshot={"visible_content": _task_statement(delivery), "assistant_turn_id": str(delivery.id)},
        event_builder_version=EVENT_BUILDER_VERSION, admission_version=ADMISSION_VERSION)
    explanation = delivery.response_payload["response"][:delivery.private_metadata[TASK_OFFSET_KEY]].strip()
    if explanation:
        _add_trace(db, event.id, delivery_id=delivery.id, surface=EDUCATION_SURFACE, text=explanation)
    logger.info("[J3-D3] education task opened event=%s", event.id)
    return OPENED
