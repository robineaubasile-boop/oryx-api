"""Lecture de la progression pédagogique du principal (J3-G) — FACULTATIVE,
jamais montée en production.

    GET /api/v2/me/progression -> 200 {"competencies": [douze cartes]}

    ReadPedagogicalGuidanceContext(C1..C12)      lecture validée 6.1A, par F2
      -> project_current_progress                6.4A
      -> compose_progression_view                6.4D, sans Académie ni Rallye
      -> carte publique

Rien n'est calculé ici : stades, libellés et périmètres sont ceux de la
projection. Une carte, dans l'ordre C1..C12, ne porte que :

  label         libellé canonique de la compétence ;
  status        not_observed (aucun dossier évalué), without_stage (dossier
                évalué, aucun acquis établi) ou stage ;
  stage_label   libellé 6.4A ;
  coverage      none / localized / competency_only / mixed (6.4A) ;
  capabilities  libellés des seules capacités positivement représentées.

Ni code, ni identifiant, ni version, ni confiance, ni tension, ni preuve, ni
texte de l'utilisateur, ni niveau déclaré. Aucun total.

Contrôles, refus et en-têtes : EXACTEMENT ceux des lectures de R1 PR 8
(consultation.run / respond) ; aucun paramètre n'est accepté, l'identité vient
de la session. Profil périmé, incohérent ou illisible : 503
temporarily_unavailable, jamais des cartes vides ; seul le journal porte le
motif fermé. Aucune inférence, aucune écriture (hors activité de session, comme
toute lecture F2).
"""
import logging

from fastapi import APIRouter, Request

from core.authz_f2.commands import COMPETENCY_CODES, ReadPedagogicalGuidanceContext
from core.authz_f2.pedagogical_context import PedagogicalContextRefused, PedagogicalContextView
from core.authz_f2_http import consultation
from core.authz_f2_http.consultation_codec import canonical_json
from core.authz_f2_http.routes import NAMESPACE, PersonalDependencies, Refusal
from core.progress_projection import NON_ETABLI, ProgressProjectionError, project_current_progress
from core.progression_view import ProgressionViewError, compose_progression_view

logger = logging.getLogger("oryx.authz_f2.http")

PROGRESSION = "/me/progression"
NOT_OBSERVED, WITHOUT_STAGE, STAGE = "not_observed", "without_stage", "stage"


def _command(request: Request, raw: bytes) -> ReadPedagogicalGuidanceContext:
    if raw:
        raise Refusal(400, "invalid_request")
    return ReadPedagogicalGuidanceContext(COMPETENCY_CODES)


def _status(card) -> str:
    if not card.state_present:
        return NOT_OBSERVED
    return WITHOUT_STAGE if card.stage_code == NON_ETABLI else STAGE


def progression_body(view, command) -> bytes:
    """Corps public ; ValueError (donc 503) pour tout profil inexploitable."""
    if type(view) is PedagogicalContextRefused:
        logger.info("authz_f2 http progression refused reason=%s", view.reason)
        raise ValueError("profil refusé")
    if type(view) is not PedagogicalContextView or view.state is None:
        raise ValueError("vue pédagogique hors contrat")
    try:
        composed = compose_progression_view(current=project_current_progress(state=view.state))
    except (ProgressProjectionError, ProgressionViewError) as exc:
        logger.warning("authz_f2 http progression refused reason=%s", type(exc).__name__)
        raise ValueError("projection refusée") from None
    return canonical_json({"competencies": [{
        "label": card.competency_label,
        "status": _status(card),
        "stage_label": card.stage_label,
        "coverage": card.coverage_mode,
        "capabilities": [capability.label for capability in card.represented_capabilities],
    } for card in composed.competencies]})


def build_progression_router(deps: PersonalDependencies) -> APIRouter:
    router = APIRouter(prefix=NAMESPACE)

    @router.get(PROGRESSION, include_in_schema=False)
    async def progression(request: Request):
        label = "progression"
        return consultation.respond(label, await consultation.run(deps, label, request, _command), progression_body)

    return router
