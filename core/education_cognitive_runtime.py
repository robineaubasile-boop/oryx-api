"""Capture cognitive d'Éducation (J3-D3), de Coach (J3-E) et de Portefeuille (J3-F) — INACTIVE PAR DÉFAUT.

Équivalent, pour Éducation, de core/decryptage_cognitive_runtime.py : mêmes
primitives (core/cognitive_capture.py), même livraison canonique
(core/assistant_delivery.py), même règle « rien n'est capturé avant l'ACK ».
Aucune table nouvelle : la provenance vit dans private_metadata (immuable) de
la livraison et dans les charges des aides.

Trois surfaces, une seule mécanique. ConversationCapture porte ce qui les
distingue : surface, origine des événements, versions et clés de
provenance. Un événement Coach n'est jamais lisible comme un événement
Éducation, ni l'inverse ; une conversation, une tâche ou un ACK de l'une n'a
aucun effet sur celles de l'autre. Tout ce qui suit vaut pour toutes.

Portefeuille (J3-F) : chaque livraison porte en plus le contexte factuel que le
serveur a lu et donné au générateur. L'événement ouvert recopie celui de la
réponse qui a POSÉ la question : modifier le portefeuille ensuite ne le change
pas. Ces faits ne sont ni une aide, ni une production.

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

Contexte causal (v2). Un message répond à ce qui était affiché quand le serveur
l'a REÇU (received_at, pris avant la génération), jamais à ce qui l'est quand sa
réponse est enregistrée : une tâche confirmée entre-temps ne reçoit pas le
message, une tâche close entre-temps ne le reçoit plus, et une réponse « done »
ne clôt que la tâche à laquelle son message a été rattaché. Un message
enregistré après un autre, reçu plus tard que lui, est exclu de l'évaluation.

Aides. Pour chaque contribution, toutes les réponses affichées avant received_at
(core/cross_surface_support.py : toutes les surfaces) deviennent des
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
from datetime import datetime
from types import MappingProxyType

from sqlalchemy import select

from core import cognitive_capture
from core.assistant_delivery import COACH_SURFACE, EDUCATION_SURFACE, PENDING, PORTFOLIO_SURFACE
from core.cross_surface_support import (
    ALL_SURFACES,
    EXCLUSION_KEY,
    UNORDERED_TURN,
    HelpReading,
    confirmed_before,
    displayed_help,
)
from core.education_task import TASK_DONE, TASK_NONE
from core.models import AssistantDelivery, CognitiveEvent, SupportTrace

logger = logging.getLogger(__name__)

SEGMENTATION_ORDINAL = 1
SUPPORT_KIND = "assistant_response"
INPUT_EVENT_KEY = "input_event_id"
RECEIVED_KEY = "received_at"
FACTS_KEY = "portfolio_context"  # private_metadata et stimulus_snapshot, Portefeuille seulement


@dataclass(frozen=True, slots=True)
class ConversationCapture:
    """Provenance PROPRE à une surface (recopiée par core/evaluation_input.py,
    égalité vérifiée par les tests)."""
    surface: str
    event_origin: str
    capture_version: str
    event_builder_version: str
    admission_version: str
    factual: bool = False  # la livraison et la tâche portent un contexte factuel (FACTS_KEY)

    @property
    def version_key(self) -> str:
        return f"{self.surface}_capture_version"

    @property
    def task_state_key(self) -> str:
        return f"{self.surface}_task_state"

    @property
    def task_offset_key(self) -> str:
        return f"{self.surface}_task_offset"


EDUCATION = ConversationCapture(EDUCATION_SURFACE, "education", "education-cognitive-runtime-v2",
                                "education-event-builder-v1", "education-event-admission-v1")
COACH = ConversationCapture(COACH_SURFACE, "coach", "coach-cognitive-runtime-v1",
                            "coach-event-builder-v1", "coach-event-admission-v1")
PORTFOLIO = ConversationCapture(PORTFOLIO_SURFACE, "portfolio", "portfolio-cognitive-runtime-v1",
                                "portfolio-event-builder-v1", "portfolio-event-admission-v1", factual=True)
CAPTURES = MappingProxyType({capture.surface: capture for capture in (EDUCATION, COACH, PORTFOLIO)})

# Effet de l'ACK (journaux et tests).
OPENED, CLOSED, UNCHANGED, STALE = "opened", "closed", "unchanged", "stale"


class EducationCaptureError(RuntimeError):
    """Invariant de capture rompu : la transaction doit être annulée."""


def _capture_of(delivery: AssistantDelivery) -> ConversationCapture:
    """Règles de la surface de CETTE livraison, encore pending et capturée par
    elles ; toute autre livraison est refusée."""
    capture = CAPTURES.get(delivery.surface)
    if capture is None or delivery.status != PENDING \
            or delivery.private_metadata.get(capture.version_key) != capture.capture_version:
        raise EducationCaptureError("livraison conversationnelle non capturable")
    return capture


def _open_event(db, capture: ConversationCapture, *, user_id: str, conversation_key: str) -> CognitiveEvent | None:
    events = list(db.execute(
        select(CognitiveEvent)
        .where(CognitiveEvent.user_id == user_id, CognitiveEvent.conversation_key == conversation_key,
               CognitiveEvent.event_origin == capture.event_origin, CognitiveEvent.status == cognitive_capture.OPEN)
        .order_by(CognitiveEvent.id.asc()).with_for_update().execution_options(populate_existing=True)).scalars())
    if len(events) > 1:
        raise EducationCaptureError("plusieurs tâches ouvertes dans une conversation")
    return events[0] if events else None


@dataclass(frozen=True, slots=True)
class PreparedTurn:
    """Contexte du message à sa réception."""
    capture: ConversationCapture
    received_at: datetime
    event_id: object = None  # tâche affichée à la réception et encore ouverte, ou None
    help: HelpReading = HelpReading()
    unordered: bool = False  # un message reçu plus tard est déjà une contribution de la tâche

    def private_metadata(self, task_state: str, task_offset, facts: dict | None = None) -> dict:
        capture = self.capture
        metadata = {capture.version_key: capture.capture_version, capture.task_state_key: task_state,
                    capture.task_offset_key: task_offset,
                    INPUT_EVENT_KEY: None if self.event_id is None else str(self.event_id),
                    RECEIVED_KEY: self.received_at.isoformat()}
        if (facts is not None) is not capture.factual:
            raise EducationCaptureError("contexte factuel absent ou inattendu")
        if capture.factual:
            metadata[FACTS_KEY] = facts
        exclusions = ([self.help.exclusion] if self.help.exclusion is not None else []) \
            + ([UNORDERED_TURN] if self.unordered else [])
        if exclusions:
            metadata[EXCLUSION_KEY] = exclusions
        return metadata


def _received_later(db, capture: ConversationCapture, event: CognitiveEvent, received_at: datetime) -> bool:
    return any(datetime.fromisoformat(value) > received_at for value in db.execute(
        select(AssistantDelivery.private_metadata[RECEIVED_KEY].astext)
        .where(AssistantDelivery.user_id == event.user_id, AssistantDelivery.surface == capture.surface,
               AssistantDelivery.private_metadata[INPUT_EVENT_KEY].astext == str(event.id),
               AssistantDelivery.private_metadata.has_key(RECEIVED_KEY))).scalars())


def prepare_user_turn(db, *, user_id: str, conversation_key: str, received_at: datetime,
                      capture: ConversationCapture = EDUCATION) -> PreparedTurn:
    """À appeler AVANT claim_delivery. N'écrit rien. received_at : instant
    SERVEUR de réception du message, antérieur à toute génération."""
    event = _open_event(db, capture, user_id=user_id, conversation_key=conversation_key)
    if event is None:
        return PreparedTurn(capture, received_at)
    opening = db.get(AssistantDelivery, uuid.UUID(event.stimulus_snapshot["assistant_turn_id"]))
    if opening is None:
        raise EducationCaptureError("tâche ouverte sans réponse d'origine")
    if not confirmed_before(opening, received_at):  # tâche affichée après l'envoi du message
        return PreparedTurn(capture, received_at)
    return PreparedTurn(capture, received_at, event.id, displayed_help(
        db, user_id=user_id, surfaces=ALL_SURFACES, received_at=received_at,
        conversation_key=conversation_key, exclude=(opening.id,)), _received_later(db, capture, event, received_at))


def capture_user_turn(db, *, delivery: AssistantDelivery, prepared: PreparedTurn, user_text: str) -> None:
    """Contribution du message à la tâche ouverte, avec toutes les aides
    affichées avant lui. Livraison créée par CET appel uniquement (un rejeu ne
    crée jamais de seconde contribution)."""
    if _capture_of(delivery) is not prepared.capture:
        raise EducationCaptureError("livraison d'une autre surface")
    if prepared.event_id is None:
        return
    traces = _traces(db, prepared.event_id)
    known = {trace.support_payload["assistant_turn_id"] for trace in traces}
    for item in prepared.help.items:
        if str(item.delivery_id) not in known:
            _add_trace(db, prepared.event_id, delivery_id=item.delivery_id, surface=item.surface, text=item.text)
    event = db.get(CognitiveEvent, prepared.event_id)
    # Seules les aides connues de CE message : une trace de l'event peut venir d'un autre message.
    available = {str(item.delivery_id) for item in prepared.help.items} | {event.stimulus_snapshot["assistant_turn_id"]}
    refs = tuple(trace.id for trace in _traces(db, prepared.event_id)
                 if trace.support_payload["assistant_turn_id"] in available)
    cognitive_capture.append_user_contribution(
        db, event_id=prepared.event_id, contribution_id=delivery.source_user_turn_id,
        source_turn_ref=delivery.source_user_turn_id, surface=delivery.surface,
        session_ref=delivery.conversation_key, text_excerpt=user_text, support_refs_before=refs)
    logger.info("[J3-D3] %s contribution event=%s supports=%d excluded=%s unordered=%s", delivery.surface,
                prepared.event_id, len(refs), prepared.help.exclusion, prepared.unordered)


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
    capture = _capture_of(delivery)
    later = db.execute(
        select(AssistantDelivery.id)
        .where(AssistantDelivery.user_id == delivery.user_id, AssistantDelivery.surface == capture.surface,
               AssistantDelivery.conversation_key == delivery.conversation_key, AssistantDelivery.id != delivery.id,
               AssistantDelivery.generated_at >= delivery.generated_at).limit(1)).first()
    if later is not None:
        return STALE
    state = delivery.private_metadata[capture.task_state_key]
    if state == TASK_NONE:
        return UNCHANGED
    current = _open_event(db, capture, user_id=delivery.user_id, conversation_key=delivery.conversation_key)
    if state == TASK_DONE and (current is None
                               or str(current.id) != delivery.private_metadata[INPUT_EVENT_KEY]):
        return UNCHANGED  # la réponse parlait d'une autre tâche que celle affichée depuis
    if current is not None:
        _close(db, current)
    if state == TASK_DONE:
        return CLOSED
    offset = delivery.private_metadata[capture.task_offset_key]
    statement = delivery.response_payload["response"][offset:].strip()
    stimulus = {"visible_content": statement, "assistant_turn_id": str(delivery.id)}
    if capture.factual:
        stimulus[FACTS_KEY] = delivery.private_metadata[FACTS_KEY]
    event = cognitive_capture.open_event_idempotent(
        db, user_id=delivery.user_id, conversation_key=delivery.conversation_key, source_turn_refs=(delivery.id,),
        segmentation_ordinal=SEGMENTATION_ORDINAL, event_origin=capture.event_origin,
        stimulus_snapshot=stimulus,
        event_builder_version=capture.event_builder_version, admission_version=capture.admission_version)
    explanation = delivery.response_payload["response"][:offset].strip()
    if explanation:
        _add_trace(db, event.id, delivery_id=delivery.id, surface=capture.surface, text=explanation)
    logger.info("[J3-D3] %s task opened event=%s", capture.surface, event.id)
    return OPENED
