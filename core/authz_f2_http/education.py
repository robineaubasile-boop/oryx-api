"""Route Éducation F2 (J3-D2) — FACULTATIVE, jamais montée en production.

    POST /api/v2/me/education/turns  {"question", "context"} -> 200 {"response"}

Montée seulement par build_isolated_personal_app(education=EducationHttpConfig),
que compose_f2 ne fournit que si F2Resources.education vaut True ; la fabrique
de production ne le fait jamais. Sans elle : 404, comme tout chemin inconnu.

Admission : EXACTEMENT celle des mutations C3 (decryptage.admit : provenance,
cookies, CSRF, génération, corps borné, justificatif). Le client ne transmet
aucune identité, aucun niveau et aucun profil. Réponses fermées :

  200 réponse · 400 invalid_request · 401 session_invalid
  403 origin_refused / csrf_* / identity_link_required
  503 capacity_unavailable / provider_unavailable / temporarily_unavailable

Un tour ne laisse aucune trace durable (hors activité de session) : il n'y a ni
réservation, ni rejeu, ni ACK. Deux tours simultanés au plus par instance,
comptés à part de ceux de Décrypter. Le travail synchrone passe par le
soumetteur de la composition (decryptage._submit).
"""
import logging
import time
from dataclasses import dataclass
from types import MappingProxyType

from fastapi import APIRouter, Request

from core.auth_f2_http.routes import error_response
from core.authz_f2.decryptage_fingerprint import TurnRejected, normalize_texts
from core.authz_f2.decryptage_guidance import DecryptageGuidance
from core.authz_f2.education_generation import ANSWERED, PROVIDER_FAILED, EducationOrchestrator
from core.authz_f2.runner import IDENTITY_LINK_REQUIRED, SESSION_INVALID, AuthorizedTransactionRunner
from core.authz_f2_http import decryptage as c3
from core.authz_f2_http.routes import NAMESPACE, PersonalDependencies, Refusal

logger = logging.getLogger("oryx.authz_f2.http")

TURNS = "/me/education/turns"
TURN_KEYS = frozenset({"question", "context"})
MAX_CONCURRENT_TURNS = 2
PROVIDER_UNAVAILABLE = c3._error(503, "provider_unavailable")
# Tout autre statut du runner n'a pas de sens ici (aucune ressource) : 503.
REFUSALS = MappingProxyType({SESSION_INVALID: c3._error(401, "session_invalid"),
                             IDENTITY_LINK_REQUIRED: c3.IDENTITY_LINK_REPLY})


@dataclass(frozen=True, slots=True, repr=False)
class EducationHttpConfig:
    """claude : transport du générateur ; model : nom explicite (jamais
    client) ; guidance : raccordement pédagogique commun ou None."""
    claude: object
    model: str
    monotonic: object = time.monotonic
    guidance: object = None

    def __post_init__(self):
        if not callable(getattr(self.claude, "create_message", None)):
            raise TypeError("Éducation : transport fournisseur incomplet")
        if not c3.valid_model(self.model):
            raise ValueError("Éducation : modèle explicite et valide attendu")
        if not callable(self.monotonic) or c3._read_clock(self.monotonic) is None:
            raise TypeError("Éducation : horloge monotone attendue")
        if self.guidance is not None and type(self.guidance) is not DecryptageGuidance:
            raise TypeError("Éducation : accompagnement pédagogique hors contrat")

    def __repr__(self) -> str:
        return "EducationHttpConfig(<private>)"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("EducationHttpConfig n'est pas sérialisable")


def turn_texts(body: bytes) -> tuple:
    """(question, contexte) normalisés sous les bornes B1 ; question non vide."""
    data = c3._json_object(body, TURN_KEYS)
    try:
        question, context = normalize_texts(data["question"], data["context"])
    except TurnRejected:
        raise Refusal(400, "invalid_request") from None
    if not question:
        raise Refusal(400, "invalid_request")
    return question, context


def reply_of(outcome) -> c3._Reply:
    if outcome.status == ANSWERED:
        return c3._Reply(200, body={"response": outcome.text})
    if outcome.status == PROVIDER_FAILED:
        return PROVIDER_UNAVAILABLE
    return REFUSALS.get(outcome.reason, c3.UNAVAILABLE_REPLY)


def build_education_router(deps: PersonalDependencies, config: EducationHttpConfig) -> APIRouter:
    if type(config) is not EducationHttpConfig:
        raise TypeError("Éducation : EducationHttpConfig attendue")
    if type(deps) is not PersonalDependencies or type(deps.runner) is not AuthorizedTransactionRunner:
        raise TypeError("Éducation : runner F2 de la composition attendu")
    orchestrator = EducationOrchestrator(deps.runner, claude=config.claude, model=config.model,
                                         clock=config.monotonic, guidance=config.guidance)
    capacity = c3._TurnCapacity(MAX_CONCURRENT_TURNS)
    router = APIRouter(prefix=NAMESPACE)

    @router.post(TURNS, include_in_schema=False)
    async def education_turns(request: Request):
        label = "education.turns"
        try:
            credential, generation_id, (question, context) = await c3.admit(request, deps, c3.TURN_MAX_BODY_BYTES,
                                                                            turn_texts)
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
                return reply_of(orchestrator.answer(credential, generation_id, question, context))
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

    return router
