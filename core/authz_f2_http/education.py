"""Routes Éducation F2 (J3-D2, J3-D3), Coach F2 (J3-E) et Portefeuille F2 (J3-F) — FACULTATIVES, jamais
montées en production.

    POST /api/v2/me/education/turns  {"question", "context"} -> 200 {"response"}
    POST /api/v2/me/education/ack    {"conversation_key", "assistant_turn_id"}
                                     -> 200 {"assistant_turn_id", "delivery_status"}

J3-D3 — EducationHttpConfig.capture (False par défaut) ajoute au tour
{"conversation_key", "client_turn_id"} et à sa réponse {"assistant_turn_id",
"delivery_status"} : la réponse est une livraison canonique, que l'interface
confirme par l'ACK APRÈS l'avoir affichée. Même client_turn_id et même
demande : même livraison (409 idempotency_conflict sinon). L'instant de
réception est pris par le serveur à l'entrée de la route, avant le corps et
avant toute génération : c'est lui qui date le contexte du message. Sans capture,
rien n'est enregistré et l'ACK ne trouve jamais rien (404).

J3-E — Coach : POST /api/v2/me/coach/turns et /ack, EXACTEMENT le même contrat
(corps, réponses, admission, bornes), par build_education_router(surface=COACH).
La surface vient de la route, jamais du client ; l'ACK d'une surface ne trouve
pas la livraison de l'autre (404). Places comptées par surface.

J3-F — Portefeuille : POST /api/v2/me/portfolio-analysis/turns et /ack, même
contrat encore. Le client n'envoie AUCUN résumé de portefeuille : positions et
thèses sont lues sous l'autorisation du principal, les cours par
EducationHttpConfig.market (facultatif). contexte vide : la réponse commence
par les faits relevés.

Montée seulement par build_isolated_personal_app(education=EducationHttpConfig),
que compose_f2 ne fournit que si F2Resources.education (Coach : coach ;
Portefeuille : portfolio_analysis) vaut True ; la fabrique de production ne le
fait jamais. Sans elle : 404, comme tout chemin inconnu.

Admission : EXACTEMENT celle des mutations C3 (decryptage.admit : provenance,
cookies, CSRF, génération, corps borné, justificatif). Le client ne transmet
aucune identité, aucun niveau et aucun profil. Réponses fermées :

  200 réponse · 400 invalid_request · 401 session_invalid
  403 origin_refused / csrf_* / identity_link_required
  404 not_found · 409 idempotency_conflict (J3-D3)
  503 capacity_unavailable / provider_unavailable / temporarily_unavailable

Sans capture, un tour ne laisse aucune trace durable (hors activité de
session). Deux tours simultanés au plus par instance,
comptés à part de ceux de Décrypter. Le travail synchrone passe par le
soumetteur de la composition (decryptage._submit).
"""
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from core.auth_f2_http.routes import error_response
from core.authz_f2 import commands as c
from core.authz_f2.decryptage_fingerprint import TurnRejected, admit_conversation_key, normalize_texts
from core.authz_f2.decryptage_guidance import DecryptageGuidance
from core.authz_f2.education_generation import (
    ANSWERED,
    EDUCATION,
    PROVIDER_FAILED,
    ConversationSurface,
    EducationOrchestrator,
)
from core.authz_f2.portfolio_generation import valid_market
from core.authz_f2.principal import AuthorizedPrincipal
from core.authz_f2.runner import (
    AUTHORIZED,
    IDEMPOTENCY_CONFLICT,
    IDENTITY_LINK_REQUIRED,
    NOT_FOUND,
    SESSION_INVALID,
    AuthorizationOutcome,
    AuthorizedTransactionRunner,
)
from core.authz_f2_http import decryptage as c3
from core.authz_f2_http.routes import NAMESPACE, PersonalDependencies, Refusal

logger = logging.getLogger("oryx.authz_f2.http")

TURNS = "/me/education/turns"
ACK = "/me/education/ack"
PATHS = MappingProxyType({"education": (TURNS, ACK), "coach": ("/me/coach/turns", "/me/coach/ack"),
                          "portfolio": ("/me/portfolio-analysis/turns", "/me/portfolio-analysis/ack")})
TURN_KEYS = frozenset({"question", "context"})
CAPTURED_TURN_KEYS = TURN_KEYS | {"conversation_key", "client_turn_id"}
ACK_KEYS = frozenset({"conversation_key", "assistant_turn_id"})
MAX_CONCURRENT_TURNS = 2
PROVIDER_UNAVAILABLE = c3._error(503, "provider_unavailable")
# Tout autre statut du runner n'a pas de sens ici (aucune ressource) : 503.
REFUSALS = MappingProxyType({SESSION_INVALID: c3._error(401, "session_invalid"),
                             IDENTITY_LINK_REQUIRED: c3.IDENTITY_LINK_REPLY,
                             NOT_FOUND: c3._error(404, "not_found"),
                             IDEMPOTENCY_CONFLICT: c3._error(409, "idempotency_conflict")})


@dataclass(frozen=True, slots=True, repr=False)
class EducationHttpConfig:
    """claude : transport du générateur ; model : nom explicite (jamais
    client) ; guidance : raccordement pédagogique commun ou None ; capture
    (J3-D3) : livraisons canoniques et capture cognitive, False par défaut ;
    market (J3-F) : source de cours, Portefeuille seulement
    (core/authz_f2/portfolio_generation.py), None par défaut."""
    claude: object
    model: str
    monotonic: object = time.monotonic
    guidance: object = None
    capture: bool = False
    market: object = None

    def __post_init__(self):
        if not callable(getattr(self.claude, "create_message", None)):
            raise TypeError("Éducation : transport fournisseur incomplet")
        if not c3.valid_model(self.model):
            raise ValueError("Éducation : modèle explicite et valide attendu")
        if not callable(self.monotonic) or c3._read_clock(self.monotonic) is None:
            raise TypeError("Éducation : horloge monotone attendue")
        if self.guidance is not None and type(self.guidance) is not DecryptageGuidance:
            raise TypeError("Éducation : accompagnement pédagogique hors contrat")
        if type(self.capture) is not bool:
            raise TypeError("Éducation : capture booléenne attendue")
        if self.market is not None and not valid_market(self.market):
            raise TypeError("Éducation : source de cours hors contrat")

    def __repr__(self) -> str:
        return "EducationHttpConfig(<private>)"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("EducationHttpConfig n'est pas sérialisable")


def _texts(data) -> tuple:
    try:
        question, context = normalize_texts(data["question"], data["context"])
    except TurnRejected:
        raise Refusal(400, "invalid_request") from None
    if not question:
        raise Refusal(400, "invalid_request")
    return question, context


def turn_texts(body: bytes, received_at: datetime, surface: str) -> tuple:
    """(question, contexte, None) normalisés sous les bornes B1 ; question non vide."""
    return *_texts(c3._json_object(body, TURN_KEYS)), None


def captured_turn(body: bytes, received_at: datetime, surface: str) -> tuple:
    """(question, contexte, (TaskReply, faits) -> commande d'enregistrement)."""
    data = c3._json_object(body, CAPTURED_TURN_KEYS)
    turn_id, conversation = c3._uuid(data["client_turn_id"]), data["conversation_key"]
    question, context = _texts(data)
    try:
        admit_conversation_key(conversation)
    except TurnRejected:
        raise Refusal(400, "invalid_request") from None

    def record(reply, facts) -> c.RecordEducationTurn:
        return c.RecordEducationTurn(conversation, turn_id, received_at, question, context, reply.text, reply.state,
                                     reply.offset, surface, facts)

    return question, context, record


def ack_command(body: bytes, surface: str) -> c.AcknowledgeEducationDelivery:
    data = c3._json_object(body, ACK_KEYS)
    try:
        return c.AcknowledgeEducationDelivery(data["conversation_key"], c3._uuid(data["assistant_turn_id"]),
                                              surface)
    except (TypeError, ValueError):
        raise Refusal(400, "invalid_request") from None


def _delivery(view) -> dict:
    return {"assistant_turn_id": str(view.assistant_turn_id), "delivery_status": view.delivery_status}


def reply_of(outcome) -> c3._Reply:
    if outcome.status == ANSWERED:
        if type(outcome.text) is c.EducationDeliveryView:
            return c3._Reply(200, body={"response": outcome.text.response, **_delivery(outcome.text)})
        return c3._Reply(200, body={"response": outcome.text})
    if outcome.status == PROVIDER_FAILED:
        return PROVIDER_UNAVAILABLE
    return REFUSALS.get(outcome.reason, c3.UNAVAILABLE_REPLY)


def build_education_router(deps: PersonalDependencies, config: EducationHttpConfig,
                           surface: ConversationSurface = EDUCATION) -> APIRouter:
    if type(config) is not EducationHttpConfig:
        raise TypeError("Éducation : EducationHttpConfig attendue")
    if type(deps) is not PersonalDependencies or type(deps.runner) is not AuthorizedTransactionRunner:
        raise TypeError("Éducation : runner F2 de la composition attendu")
    orchestrator = EducationOrchestrator(deps.runner, claude=config.claude, model=config.model,
                                         clock=config.monotonic, guidance=config.guidance, surface=surface)
    name, (turns_path, ack_path) = surface.name, PATHS[surface.name]
    parse_turn = captured_turn if config.capture else turn_texts
    capacity = c3._TurnCapacity(MAX_CONCURRENT_TURNS)
    router = APIRouter(prefix=NAMESPACE)

    @router.post(turns_path, include_in_schema=False)
    async def education_turns(request: Request):
        label, received_at = f"{name}.turns", datetime.now(timezone.utc)
        try:
            credential, generation_id, (question, context, record) = await c3.admit(
                request, deps, c3.TURN_MAX_BODY_BYTES, lambda body: parse_turn(body, received_at, name))
            slot = capacity.try_acquire()
            if slot is None:
                raise Refusal(503, "capacity_unavailable")
        except Refusal as refusal:
            logger.info("authz_f2 http %s status=%s code=%s", label, refusal.http_status, refusal.code)
            return error_response(refusal.http_status, refusal.code)

        def work():
            if not slot.start():
                return None  # soumission abandonnée avant démarrage : aucun effet
            try:
                return reply_of(orchestrator.answer(credential, generation_id, question, context, record))
            except Exception as exc:  # refus fermé : aucun détail, aucun contenu
                logger.warning("authz_f2 http %s worker_error type=%s", label, type(exc).__name__)
                return c3.UNAVAILABLE_REPLY
            finally:
                slot.finish()

        try:
            reply = await c3._submit(work, deps.submit)
        except Exception as exc:  # noqa: BLE001 — soumission impossible : refus fermé
            logger.warning("authz_f2 http %s submit_error type=%s", label, type(exc).__name__)
            reply = c3.UNAVAILABLE_REPLY
        finally:
            slot.abandon()  # sans effet si le fil a démarré : il rendra la place
        return c3._response(label, reply)

    def acknowledge(credential, generation_id, command) -> c3._Reply:
        outcome = deps.runner.run(credential, command)
        if type(outcome) is not AuthorizationOutcome:
            return c3.UNAVAILABLE_REPLY
        if outcome.status != AUTHORIZED:
            return REFUSALS.get(outcome.status, c3.UNAVAILABLE_REPLY)
        if type(outcome.principal) is not AuthorizedPrincipal or outcome.principal.generation_id != generation_id:
            return c3.UNAVAILABLE_REPLY
        return c3._Reply(200, body=_delivery(outcome.value))

    @router.post(ack_path, include_in_schema=False)
    async def education_ack(request: Request):
        label = f"{name}.ack"
        try:
            admitted = await c3.admit(request, deps, c3.IDENTITY_MAX_BODY_BYTES,
                                      lambda body: ack_command(body, name))
        except Refusal as refusal:
            logger.info("authz_f2 http %s status=%s code=%s", label, refusal.http_status, refusal.code)
            return error_response(refusal.http_status, refusal.code)
        try:
            reply = await (run_in_threadpool if deps.submit is None else deps.submit)(acknowledge, *admitted)
        except Exception as exc:  # refus fermé : aucun détail
            logger.warning("authz_f2 http %s runner_error type=%s", label, type(exc).__name__)
            reply = c3.UNAVAILABLE_REPLY
        return c3._response(label, reply)

    return router
