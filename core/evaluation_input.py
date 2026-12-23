"""R1-D1A — Evaluation Input Contract : provenance exacte et projection
évaluateur d'UN CognitiveEvent finalized (Décrypter ; Éducation : J3-D3 ;
Coach : J3-E ; Portefeuille : J3-F).

Point d'entrée : build_evaluation_input(db, event_id=...) ->
EvaluationInputBundle. Module 100 % LECTURE : aucun INSERT, UPDATE, DELETE,
flush, commit ni rollback, aucun appel LLM, aucun run, aucune observation,
aucun mapping T4. Rien n'est réparé : une donnée historique invalide ou d'une
version non supportée lève une exception dédiée (fail closed).

Deux contrats DISTINCTS :

A. EvaluationSourceSnapshot (source_snapshot) : provenance serveur complète
   et auditable (UUID réels de l'event, des contributions et des aides,
   versions T2, horodatages immuables, conversation de chaque contribution).
   source_fingerprint = SHA-256 de son JSON canonique (clés triées,
   séparateurs compacts, UTF-8, ensure_ascii=False, allow_nan=False ;
   contributions par phase, aides par sequence_no ; aucune donnée volatile :
   ni updated_at, ni horloge courante). Deux reconstructions du même event
   donnent le même hash.

B. LocalEvaluatorPayload (evaluator_payload) : la SEULE projection autorisée
   à sortir vers l'évaluateur. Tokens locaux (event_1, contribution_1,
   support_1...) ; jamais d'UUID interne, de user_id, de conversation_key,
   d'analysis_session_id, d'étape produit / marqueur, de clé de
   déduplication, d'horodatage système, de profil ou d'historique global, de
   UserStatement. Le bundle conserve le mapping token -> UUID réel.

Vérités causales :

- Stimulus : CognitiveEvent.stimulus_snapshot, tel que figé à l'ouverture
  (ce que l'utilisateur a réellement vu) ; jamais reconstruit depuis un
  prompt, l'AnalysisSession, un marqueur, des données de marché actuelles ou
  l'historique de chat.
- Aides disponibles AVANT une contribution : UNIQUEMENT
  contribution.support_refs_before (vérité capturée par T2 / R1-C4), jamais
  « created_at < occurred_at ». Les horodatages ne servent qu'à l'audit.
- Catalogue d'aides : union ordonnée (sequence_no) des SupportTrace
  référencés par au moins une contribution ; une aide jamais référencée
  (ex. rendue après la dernière contribution) n'est pas incluse.

D1A ne calcule RIEN d'interprétatif : ni compétence, task_kind, action,
rôle, sollicitation, niveau d'aide, travail résiduel, polarité, force de
preuve, stade, portée de contradiction, type d'erreur ni capacité.
Le task_kind T2 d'un event Décrypter reste NULL.

Versions supportées (R1-D1, fermées) : event Décrypter
(decryptage-event-builder-v1 / decryptage-event-admission-v1 /
cognitive-event-v2) dont CHAQUE contribution a été capturée par le runtime
decryptage-cognitive-runtime-v2 (R1-C4 : support_refs_before limités aux
aides réellement rendues dans la conversation du tour). Une contribution V1
(aides non scoppées par conversation) n'a pas cette garantie :
UnsupportedEvaluationInputVersion. Les versions sont recopiées ici (et non
importées du runtime) : un futur builder / runtime ne devient jamais
évaluable implicitement.

J3-D3 — une provenance PAR SURFACE, choisie par event_origin, jamais une
restriction levée :

- Décrypter : contrat ci-dessus inchangé ; mêmes snapshots, mêmes empreintes.
  Une aide venue d'une surface conversationnelle doit être le texte exact d'une réponse
  nommée par la livraison du tour, affichée au même utilisateur AVANT la
  réception du message (external_support v4 ; v3, antérieure à
  Portefeuille : Éducation et Coach ; v2, antérieure à Coach : Éducation seulement) ; toute autre aide, liée à cet event.
- Éducation (education-event-builder-v1 / education-event-admission-v1) :
  aucune table de liens ; la preuve est la livraison canonique elle-même. La
  tâche doit être la fin exacte d'une réponse Éducation affichée qui l'a
  posée ; chaque contribution, le message d'une livraison Éducation
  rattachée à CET event par son private_metadata immuable ; chaque aide, le
  texte d'une réponse affichée (toute surface) du même utilisateur.
  Tâche et aides sont confirmées au plus tard à la RÉCEPTION du message
  (received_at) ; les contributions suivent l'ordre de réception.
  Le moindre écart : InvalidEvaluationInput.
- Coach (coach-event-builder-v1 / coach-event-admission-v1, J3-E) : exactement
  le contrat d'Éducation, sur ses seules livraisons, sous ses versions et ses
  clés. Aucune livraison d'une surface ne prouve un event de l'autre.
- Portefeuille (portfolio-event-builder-v1 / portfolio-event-admission-v1,
  J3-F) : même contrat, plus le contexte factuel. Celui de la tâche doit être
  EXACTEMENT celui que porte la livraison qui l'a posée ; il est relu là, jamais
  recalculé. L'évaluateur le reçoit dans "stimulus" sans identifiant ni date.
- Exclusion (ExcludedFromEvaluation) : une livraison du tour, du stimulus ou
  d'une aide capturée qui porte private_metadata.evaluation_exclusion
  (réponse Décrypter personnalisée, aide à l'affichage non confirmé) rend
  l'event inévaluable. excluded_from_evaluation() est la SEULE définition :
  D1A la revérifie, la découverte du worker l'applique aussi.

L'évaluateur ne reçoit ni la surface, ni l'exclusion, ni aucune consigne.
"""
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType

from sqlalchemy import String, and_, cast, exists, or_, select

from core.models import AssistantDelivery, CognitiveEvent, DecryptageCognitiveLink, SupportTrace

EVALUATION_SOURCE_SCHEMA_VERSION = "evaluation-source-v1"

# Versions T2 / runtime supportées par R1-D1 (contrat fermé).
SUPPORTED_EVENT_ORIGIN = "decryptage"
SUPPORTED_EVENT_BUILDER_VERSION = "decryptage-event-builder-v1"
SUPPORTED_ADMISSION_VERSION = "decryptage-event-admission-v1"
SUPPORTED_EVENT_SCHEMA_VERSION = "cognitive-event-v2"
SUPPORTED_CAPTURE_VERSION = "decryptage-cognitive-runtime-v2"
LEGACY_CAPTURE_VERSIONS = frozenset({"decryptage-cognitive-runtime-v1"})
SUPPORTED_SURFACE = "decryptage"
SUPPORTED_SUPPORT_KIND = "assistant_response"
CONTRIBUTION_APPENDED = "contribution_appended"

# Éducation (J3-D3) : versions et clés recopiées, égalité vérifiée par les tests.
EDUCATION_EVENT_ORIGIN = "education"
EDUCATION_EVENT_BUILDER_VERSION = "education-event-builder-v1"
EDUCATION_ADMISSION_VERSION = "education-event-admission-v1"
EDUCATION_CAPTURE_VERSION = "education-cognitive-runtime-v2"
EDUCATION_SURFACE = "education"
# Coach (J3-E) : même contrat qu'Éducation, provenance propre.
COACH_EVENT_ORIGIN = "coach"
COACH_EVENT_BUILDER_VERSION = "coach-event-builder-v1"
COACH_ADMISSION_VERSION = "coach-event-admission-v1"
COACH_CAPTURE_VERSION = "coach-cognitive-runtime-v1"
COACH_SURFACE = "coach"
# Portefeuille (J3-F) : même contrat, plus un contexte factuel figé.
PORTFOLIO_EVENT_ORIGIN = "portfolio"
PORTFOLIO_EVENT_BUILDER_VERSION = "portfolio-event-builder-v1"
PORTFOLIO_ADMISSION_VERSION = "portfolio-event-admission-v1"
PORTFOLIO_CAPTURE_VERSION = "portfolio-cognitive-runtime-v1"
PORTFOLIO_SURFACE = "portfolio"
PORTFOLIO_CONTEXT_VERSION = "portfolio-context-v1"
FACTS_KEY = "portfolio_context"
# event_origin -> (surface, version de capture) des surfaces conversationnelles.
CONVERSATIONS = MappingProxyType({EDUCATION_EVENT_ORIGIN: (EDUCATION_SURFACE, EDUCATION_CAPTURE_VERSION),
                                  COACH_EVENT_ORIGIN: (COACH_SURFACE, COACH_CAPTURE_VERSION),
                                  PORTFOLIO_EVENT_ORIGIN: (PORTFOLIO_SURFACE, PORTFOLIO_CAPTURE_VERSION)})
SUPPORT_ATTRIBUTION_VERSION = "cross-surface-support-v4"
# Version d'attribution -> surfaces dont une aide peut soutenir un tour Décrypter.
EXTERNAL_SUPPORT_SURFACES = MappingProxyType({"cross-surface-support-v2": (EDUCATION_SURFACE,),
                                              "cross-surface-support-v3": (EDUCATION_SURFACE, COACH_SURFACE),
                                              SUPPORT_ATTRIBUTION_VERSION: (EDUCATION_SURFACE, COACH_SURFACE,
                                                                            PORTFOLIO_SURFACE)})
EXCLUSION_KEY = "evaluation_exclusion"
GUIDED_EXCLUSION = "guided_response"
_VISIBLE_FIELD = MappingProxyType({SUPPORTED_SURFACE: "analysis", EDUCATION_SURFACE: "response", COACH_SURFACE: "response",
                                   PORTFOLIO_SURFACE: "response"})

# event_origin -> (builder, admission, schéma) : seules combinaisons évaluables.
SUPPORTED_EVENT_VERSIONS = MappingProxyType({
    SUPPORTED_EVENT_ORIGIN: (SUPPORTED_EVENT_BUILDER_VERSION, SUPPORTED_ADMISSION_VERSION,
                             SUPPORTED_EVENT_SCHEMA_VERSION),
    EDUCATION_EVENT_ORIGIN: (EDUCATION_EVENT_BUILDER_VERSION, EDUCATION_ADMISSION_VERSION,
                             SUPPORTED_EVENT_SCHEMA_VERSION),
    COACH_EVENT_ORIGIN: (COACH_EVENT_BUILDER_VERSION, COACH_ADMISSION_VERSION, SUPPORTED_EVENT_SCHEMA_VERSION),
    PORTFOLIO_EVENT_ORIGIN: (PORTFOLIO_EVENT_BUILDER_VERSION, PORTFOLIO_ADMISSION_VERSION,
                             SUPPORTED_EVENT_SCHEMA_VERSION),
})

FINALIZED = "finalized"

CONTRIBUTION_KEYS = frozenset({"contribution_id", "source_turn_ref", "phase", "surface", "session_ref",
                               "occurred_at", "text", "support_refs_before"})
STIMULUS_KEYS = frozenset({"visible_content"})
STIMULUS_PRICE_KEYS = frozenset({"visible_content", "price", "currency"})
SUPPORT_PAYLOAD_KEYS = frozenset({"visible_content"})
CONVERSATION_STIMULUS_KEYS = frozenset({"visible_content", "assistant_turn_id"})
CONVERSATION_SUPPORT_PAYLOAD_KEYS = frozenset({"visible_content", "surface", "assistant_turn_id"})

EVENT_TOKEN = "event_1"


class EvaluationInputError(Exception):
    """Erreur du contrat d'entrée D1A. Les messages ne contiennent que des
    identifiants techniques et des noms de champs, jamais de texte
    utilisateur, de stimulus ni d'aide."""


class EventNotEvaluable(EvaluationInputError):
    """Event introuvable, non finalized (open, abandoned) ou finalized sans
    aucune contribution."""


class InvalidEvaluationInput(EvaluationInputError):
    """Snapshot ou référence invalide (stimulus, contribution, aide,
    provenance de capture) : jamais réparé."""


class UnsupportedEvaluationInputVersion(EvaluationInputError):
    """Event ou contribution produit par une version T2 / runtime que R1-D1
    ne sait pas évaluer (origine, builder, admission, schéma, runtime V1)."""


class ExcludedFromEvaluation(EvaluationInputError):
    """Event dont le support reçu ne peut pas être attribué de façon fiable
    (J3-D3) : jamais évalué, quel que soit son contenu."""


@dataclass(frozen=True)
class EvaluationInputBundle:
    """Résultat de D1A. source_snapshot / evaluator_payload sont des
    structures JSON (dict / list / str / int / float / None) que l'appelant
    ne doit pas muter ; les mappings token -> UUID sont en lecture seule.

    contribution_support_before : token de contribution -> tokens des aides
    causalement disponibles avant elle (validation D1B par contribution)."""
    event_id: uuid.UUID
    source_snapshot: dict
    source_fingerprint: str
    evaluator_payload: dict
    contribution_ids: MappingProxyType
    contribution_phases: MappingProxyType
    support_ids: MappingProxyType
    contribution_support_before: MappingProxyType


# --------------------------------------------------------------------------
# Canonicalisation (partagée par D1A / D1C)
# --------------------------------------------------------------------------

def canonical_json(value) -> bytes:
    """JSON canonique strict : clés triées, séparateurs compacts, Unicode
    préservé, NaN / infini refusés, UTF-8."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def sha256_hex(value) -> str:
    """SHA-256 hexadécimal minuscule du JSON canonique de value."""
    return hashlib.sha256(canonical_json(value)).hexdigest()


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------

def _invalid(event_id, message: str):
    raise InvalidEvaluationInput(f"event {event_id} : {message}")


def _text(event_id, value, path: str) -> str:
    if type(value) is not str or not value.strip() or "\x00" in value:
        _invalid(event_id, f"{path} doit être une chaîne non vide sans NUL")
    return value


def _uuid_text(event_id, value, path: str) -> str:
    """UUID sous sa forme canonique str(uuid.UUID(...)) : aucune forme
    alternative (majuscules, accolades) n'est normalisée silencieusement."""
    if type(value) is not str:
        _invalid(event_id, f"{path} doit être un UUID canonique")
    try:
        canonical = str(uuid.UUID(value))
    except ValueError:
        canonical = None
    if canonical != value:
        _invalid(event_id, f"{path} doit être un UUID canonique")
    return value


def _utc(value) -> str | None:
    """Horodatage immuable en UTC explicite (indépendant du fuseau de la
    connexion PostgreSQL)."""
    return None if value is None else value.astimezone(timezone.utc).isoformat()


def _validate_stimulus(event_id, stimulus) -> dict:
    """Stimulus Décrypter (_visible_stimulus) : texte visible, et prix +
    devise du bandeau si un prix a été affiché."""
    if type(stimulus) is not dict or set(stimulus) not in (STIMULUS_KEYS, STIMULUS_PRICE_KEYS):
        _invalid(event_id, "stimulus_snapshot : structure non supportée")
    _text(event_id, stimulus["visible_content"], "stimulus_snapshot.visible_content")
    if "price" in stimulus:
        price = stimulus["price"]
        if type(price) not in (int, float) or price != price or price in (float("inf"), float("-inf")):
            _invalid(event_id, "stimulus_snapshot.price doit être un nombre fini")
        if stimulus["currency"] is not None:
            _text(event_id, stimulus["currency"], "stimulus_snapshot.currency")
    return dict(stimulus)


def _validate_conversation_stimulus(event_id, stimulus, keys: frozenset = CONVERSATION_STIMULUS_KEYS) -> dict:
    if type(stimulus) is not dict or set(stimulus) != keys:
        _invalid(event_id, "stimulus_snapshot : structure non supportée")
    _text(event_id, stimulus["visible_content"], "stimulus_snapshot.visible_content")
    _uuid_text(event_id, stimulus["assistant_turn_id"], "stimulus_snapshot.assistant_turn_id")
    if FACTS_KEY in keys:
        facts = stimulus[FACTS_KEY]
        if type(facts) is not dict or type(facts.get("positions")) is not list or type(facts.get("theses")) is not list:
            _invalid(event_id, f"stimulus_snapshot.{FACTS_KEY} : structure non supportée")
        if facts.get("version") != PORTFOLIO_CONTEXT_VERSION:
            raise UnsupportedEvaluationInputVersion(f"event {event_id} : contexte de portefeuille non supporté")
    return dict(stimulus)


def _evaluator_stimulus(stimulus: dict) -> dict:
    """Projection de la tâche : aucun identifiant interne, aucun horodatage."""
    projection = {key: value for key, value in stimulus.items() if key != "assistant_turn_id"}
    if FACTS_KEY in projection:
        facts = {k: v for k, v in projection[FACTS_KEY].items() if k not in ("version", "read_at")}
        facts["positions"] = [{k: v for k, v in p.items() if k not in ("position_id", "position_revision")}
                              for p in facts["positions"]]
        facts["theses"] = [{k: v for k, v in t.items() if k != "thesis_id"} for t in facts["theses"]]
        projection[FACTS_KEY] = facts
    return projection


def _validate_contribution(event_id, index: int, item, surface: str = SUPPORTED_SURFACE) -> dict:
    path = f"user_work_snapshot[{index}]"
    if type(item) is not dict or set(item) != CONTRIBUTION_KEYS:
        _invalid(event_id, f"{path} : clés attendues {sorted(CONTRIBUTION_KEYS)}")
    _uuid_text(event_id, item["contribution_id"], f"{path}.contribution_id")
    _uuid_text(event_id, item["source_turn_ref"], f"{path}.source_turn_ref")
    if type(item["phase"]) is not int or item["phase"] != index + 1:
        _invalid(event_id, f"{path}.phase doit valoir {index + 1}")
    if item["surface"] != surface:
        raise UnsupportedEvaluationInputVersion(f"event {event_id} : {path}.surface non supportée")
    _text(event_id, item["session_ref"], f"{path}.session_ref")
    _text(event_id, item["occurred_at"], f"{path}.occurred_at")
    _text(event_id, item["text"], f"{path}.text")
    refs = item["support_refs_before"]
    if type(refs) is not list:
        _invalid(event_id, f"{path}.support_refs_before doit être une liste")
    for position, ref in enumerate(refs):
        _uuid_text(event_id, ref, f"{path}.support_refs_before[{position}]")
    if len(set(refs)) != len(refs):
        _invalid(event_id, f"{path}.support_refs_before : doublon")
    return item


def _validate_support(event_id, trace: SupportTrace, keys: frozenset = SUPPORT_PAYLOAD_KEYS) -> None:
    if trace.support_kind != SUPPORTED_SUPPORT_KIND:
        raise UnsupportedEvaluationInputVersion(
            f"event {event_id} : support_kind de l'aide {trace.sequence_no} non supporté")
    payload = trace.support_payload
    if type(payload) is not dict or set(payload) != keys:
        _invalid(event_id, f"support_payload de l'aide {trace.sequence_no} : structure non supportée")
    _text(event_id, payload["visible_content"], f"support[{trace.sequence_no}].visible_content")


def _check_event(event: CognitiveEvent | None, event_id) -> CognitiveEvent:
    if event is None:
        raise EventNotEvaluable(f"event {event_id} introuvable")
    if event.status != FINALIZED:
        raise EventNotEvaluable(f"event {event_id} est {event.status} ({FINALIZED} requis)")
    versions = (event.event_builder_version, event.admission_version, event.event_schema_version)
    if SUPPORTED_EVENT_VERSIONS.get(event.event_origin) != versions:
        raise UnsupportedEvaluationInputVersion(
            f"event {event_id} : versions {[event.event_origin, *versions]} non supportées")
    if event.task_kind is not None:
        _invalid(event_id, "task_kind T2 doit rester NULL")
    if event.closed_at is None:
        _invalid(event_id, "closed_at manquant pour un event finalized")
    if type(event.user_work_snapshot) is not list:
        _invalid(event_id, "user_work_snapshot doit être une liste")
    if not event.user_work_snapshot:
        raise EventNotEvaluable(f"event {event_id} finalized sans contribution")
    return event


def _received_at(event_id, value, turn: AssistantDelivery) -> datetime:
    """Instant de réception persisté du message ; antérieur à sa réponse."""
    try:
        received_at = datetime.fromisoformat(value) if type(value) is str else None
    except ValueError:
        received_at = None
    if received_at is None or received_at.utcoffset() is None or received_at > turn.generated_at:
        _invalid(event_id, "réception du message absente ou incohérente")
    return received_at


def _displayed_before(db, event: CognitiveEvent, delivery_id: str, surfaces: tuple, received_at) -> AssistantDelivery:
    """Réponse d'Oryx confirmée à CET utilisateur, sur l'une de ces surfaces,
    au plus tard à received_at."""
    delivery = db.get(AssistantDelivery, uuid.UUID(delivery_id))
    if delivery is None or delivery.surface not in surfaces \
            or (delivery.user_id, delivery.status) != (event.user_id, "delivered"):
        _invalid(event.id, "réponse affichée introuvable, étrangère ou non confirmée")
    if delivery.delivered_at > received_at:
        _invalid(event.id, "réponse affichée après la réception du message")
    return delivery


def _check_external_support(db, event: CognitiveEvent, item: dict, turn: AssistantDelivery, traces: dict,
                            linked: set) -> None:
    """J3-D3 : aides d'une contribution Décrypter. Chacune est une réponse
    Décrypter liée à cet event, ou le texte exact d'une réponse Éducation ou
    Coach (J3-E) nommée par la livraison du tour et affichée avant la réception."""
    external, shown = turn.private_metadata.get("external_support"), []
    if external is not None:
        surfaces = EXTERNAL_SUPPORT_SURFACES.get(external.get("version")) if type(external) is dict else None
        if surfaces is None:
            raise UnsupportedEvaluationInputVersion(f"event {event.id} : attribution d'aide non supportée")
        ids = external.get("assistant_turn_ids")
        if set(external) != {"version", "received_at", "assistant_turn_ids"} or type(ids) is not list or not ids:
            _invalid(event.id, "attribution d'aide incomplète")
        received_at = _received_at(event.id, external["received_at"], turn)
        for index, delivery_id in enumerate(ids):
            _uuid_text(event.id, delivery_id, f"external_support[{index}]")
        shown = [_displayed_before(db, event, delivery_id, surfaces, received_at) for delivery_id in ids]
    texts = {delivery.response_payload[_VISIBLE_FIELD[delivery.surface]] for delivery in shown}
    supports = {ref: traces[ref].support_payload.get("visible_content") for ref in item["support_refs_before"]}
    if not texts <= set(supports.values()) or any(ref not in linked and text not in texts
                                                  for ref, text in supports.items()):
        _invalid(event.id, f"contribution phase {item['phase']} : aide sans provenance")


def _check_capture_provenance(db, event: CognitiveEvent, contributions: list, traces: dict) -> dict:
    """Chaque contribution doit avoir été capturée par EXACTEMENT un lien
    Décrypter contribution_appended du runtime V2, sur cet event, pour le
    même tour, la même conversation et le même utilisateur ; aucun lien
    contribution_appended de l'event ne doit rester orphelin. Lecture seule.
    Retourne contribution_id -> capture_version."""
    rows = db.execute(
        select(DecryptageCognitiveLink.capture_version, AssistantDelivery)
        .join(AssistantDelivery, AssistantDelivery.id == DecryptageCognitiveLink.assistant_delivery_id)
        .where(DecryptageCognitiveLink.input_event_id == event.id,
               DecryptageCognitiveLink.input_action == CONTRIBUTION_APPENDED)
    ).all()
    by_turn = {}
    for capture_version, turn in rows:
        by_turn.setdefault(str(turn.source_user_turn_id), []).append((capture_version, turn))
    linked = {str(ref) for ref in db.execute(
        select(DecryptageCognitiveLink.support_trace_id)
        .join(SupportTrace, SupportTrace.id == DecryptageCognitiveLink.support_trace_id)
        .where(SupportTrace.cognitive_event_id == event.id)).scalars()}
    expected = {item["contribution_id"] for item in contributions}
    orphans = set(by_turn) - expected
    if orphans:
        _invalid(event.id, f"{len(orphans)} lien(s) contribution_appended sans contribution correspondante")
    versions = {}
    for item in contributions:
        links = by_turn.get(item["contribution_id"], [])
        if len(links) != 1:
            _invalid(event.id, f"contribution phase {item['phase']} : {len(links)} lien(s) de capture (1 requis)")
        ((capture_version, turn),) = links
        if capture_version in LEGACY_CAPTURE_VERSIONS:
            raise UnsupportedEvaluationInputVersion(
                f"event {event.id} : contribution phase {item['phase']} capturée par {capture_version}")
        if capture_version != SUPPORTED_CAPTURE_VERSION:
            raise UnsupportedEvaluationInputVersion(
                f"event {event.id} : runtime de capture {capture_version!r} non supporté")
        if item["source_turn_ref"] != item["contribution_id"]:
            _invalid(event.id, f"contribution phase {item['phase']} : source_turn_ref incohérent")
        if turn.conversation_key != item["session_ref"] or turn.user_id != event.user_id:
            _invalid(event.id, f"contribution phase {item['phase']} : provenance de capture incohérente")
        _check_external_support(db, event, item, turn, traces, linked)
        versions[item["contribution_id"]] = capture_version
    return versions


def excluded_from_evaluation():
    """Condition SQL corrélée à CognitiveEvent : une livraison de l'event
    interdit son évaluation (J3-D3).

    - Réponse Décrypter exclue qui fait partie de l'event (stimulus ou aide),
      quel que soit le motif.
    - Contribution dont le tour porte un motif autre que GUIDED_EXCLUSION :
      la réponse personnalisée à une contribution lui est postérieure et ne
      dit rien des aides reçues AVANT elle."""
    excluded = AssistantDelivery.private_metadata.has_key(EXCLUSION_KEY)
    unsure_input = and_(excluded, AssistantDelivery.private_metadata[EXCLUSION_KEY].astext != json.dumps([GUIDED_EXCLUSION]))
    linked = exists().where(and_(
        DecryptageCognitiveLink.assistant_delivery_id == AssistantDelivery.id,
        or_(and_(DecryptageCognitiveLink.input_event_id == CognitiveEvent.id, unsure_input),
            and_(DecryptageCognitiveLink.response_event_id == CognitiveEvent.id, excluded))))
    answered = exists().where(and_(
        AssistantDelivery.user_id == CognitiveEvent.user_id, excluded,
        or_(*(and_(CognitiveEvent.event_origin == origin, AssistantDelivery.surface == surface)
              for origin, (surface, _) in CONVERSATIONS.items())),
        AssistantDelivery.private_metadata["input_event_id"].astext == cast(CognitiveEvent.id, String)))
    return or_(linked, answered)


def _check_not_excluded(db, event: CognitiveEvent) -> None:
    if db.execute(select(CognitiveEvent.id).where(CognitiveEvent.id == event.id, excluded_from_evaluation())).first():
        raise ExcludedFromEvaluation(f"event {event.id} : support non attribuable, évaluation exclue")


def _check_conversation_provenance(db, event: CognitiveEvent, stimulus: dict, contributions: list,
                                   catalog: list) -> dict:
    """Éducation, Coach ou Portefeuille : preuve par les livraisons canoniques de LEUR surface
    (voir le module). Lecture seule. Retourne contribution_id -> capture_version."""
    own_surface, capture_version = CONVERSATIONS[event.event_origin]
    version_key = f"{own_surface}_capture_version"
    rows = db.execute(select(AssistantDelivery).where(
        AssistantDelivery.user_id == event.user_id, AssistantDelivery.surface == own_surface,
        AssistantDelivery.private_metadata["input_event_id"].astext == str(event.id))).scalars().all()
    turns = {str(row.source_user_turn_id): row for row in rows}
    if len(turns) != len(rows) or set(turns) != {item["contribution_id"] for item in contributions}:
        _invalid(event.id, "contributions différentes des messages rattachés à cet event")
    if any(row.private_metadata.get(version_key) != capture_version for row in rows):
        raise UnsupportedEvaluationInputVersion(f"event {event.id} : runtime de capture {own_surface} non supporté")
    # Chronologie causale : les phases suivent l'ordre de RÉCEPTION des messages.
    received = [_received_at(event.id, turn.private_metadata.get("received_at"), turn)
                for turn in (turns[item["contribution_id"]] for item in contributions)]
    if received != sorted(received):
        _invalid(event.id, "contributions hors ordre de réception")

    opening = _displayed_before(db, event, stimulus["assistant_turn_id"], (own_surface,), received[0])
    metadata, text = opening.private_metadata, opening.response_payload["response"]
    offset = metadata.get(f"{own_surface}_task_offset")
    if (metadata.get(version_key) != capture_version
            or metadata.get(f"{own_surface}_task_state") != "new" or type(offset) is not int
            or opening.conversation_key != event.conversation_key
            or text[offset:].strip() != stimulus["visible_content"]
            or metadata.get(FACTS_KEY) != stimulus.get(FACTS_KEY)):
        _invalid(event.id, "tâche différente de celle posée par la réponse affichée")
    for item in contributions:
        turn = turns[item["contribution_id"]]
        if item["source_turn_ref"] != item["contribution_id"] \
                or not turn.conversation_key == item["session_ref"] == event.conversation_key:
            _invalid(event.id, f"contribution phase {item['phase']} : provenance de capture incohérente")

    for trace in catalog:
        payload = trace.support_payload
        surface = payload["surface"]
        if type(surface) is not str or surface not in _VISIBLE_FIELD:
            _invalid(event.id, f"aide {trace.sequence_no} : surface inconnue")
        _uuid_text(event.id, payload["assistant_turn_id"], f"support[{trace.sequence_no}].assistant_turn_id")
        first_use = next(at for item, at in zip(contributions, received) if str(trace.id) in item["support_refs_before"])
        delivery = _displayed_before(db, event, payload["assistant_turn_id"], (surface,), first_use)
        shown = delivery.response_payload[_VISIBLE_FIELD[surface]]
        if (shown[:offset].strip() if delivery.id == opening.id else shown) != payload["visible_content"]:
            _invalid(event.id, f"aide {trace.sequence_no} : texte différent de la réponse affichée")
    return {item["contribution_id"]: capture_version for item in contributions}


# --------------------------------------------------------------------------
# API publique
# --------------------------------------------------------------------------

def build_evaluation_input(db, *, event_id: uuid.UUID) -> EvaluationInputBundle:
    """Construit, en LECTURE SEULE, la provenance (EvaluationSourceSnapshot),
    son fingerprint et la projection évaluateur (LocalEvaluatorPayload) d'un
    CognitiveEvent finalized. Lève EventNotEvaluable, InvalidEvaluationInput,
    UnsupportedEvaluationInputVersion ou ExcludedFromEvaluation ; aucune
    écriture, aucun flush, aucun verrou (un event finalized est immuable,
    ses aides append-only)."""
    if type(event_id) is not uuid.UUID:
        raise InvalidEvaluationInput("event_id doit être un uuid.UUID")
    event = _check_event(db.get(CognitiveEvent, event_id), event_id)
    conversation = CONVERSATIONS.get(event.event_origin)  # None : Décrypter
    surface = SUPPORTED_SURFACE if conversation is None else conversation[0]
    _check_not_excluded(db, event)
    if conversation is None:
        stimulus = _validate_stimulus(event.id, event.stimulus_snapshot)
    else:
        stimulus = _validate_conversation_stimulus(event.id, event.stimulus_snapshot, CONVERSATION_STIMULUS_KEYS | (
            {FACTS_KEY} if surface == PORTFOLIO_SURFACE else frozenset()))
    contributions = [_validate_contribution(event.id, index, item, surface)
                     for index, item in enumerate(event.user_work_snapshot)]
    if len({item["contribution_id"] for item in contributions}) != len(contributions):
        _invalid(event.id, "contribution_id en double")

    traces = {str(trace.id): trace for trace in db.execute(
        select(SupportTrace)
        .where(SupportTrace.cognitive_event_id == event.id)
        .order_by(SupportTrace.sequence_no.asc())
    ).scalars()}
    for item in contributions:
        refs = item["support_refs_before"]
        unknown = [ref for ref in refs if ref not in traces]
        if unknown:
            _invalid(event.id, f"contribution phase {item['phase']} : {len(unknown)} aide(s) hors de cet event")
        sequence = [traces[ref].sequence_no for ref in refs]
        if sequence != sorted(sequence):
            _invalid(event.id, f"contribution phase {item['phase']} : aides hors ordre chronologique")
    if conversation is None:
        capture_versions = _check_capture_provenance(db, event, contributions, traces)

    referenced = {ref for item in contributions for ref in item["support_refs_before"]}
    catalog = [trace for trace in traces.values() if str(trace.id) in referenced]
    for trace in catalog:
        _validate_support(event.id, trace, CONVERSATION_SUPPORT_PAYLOAD_KEYS if conversation else SUPPORT_PAYLOAD_KEYS)
    if conversation is not None:
        capture_versions = _check_conversation_provenance(db, event, stimulus, contributions, catalog)

    support_tokens = {str(trace.id): f"support_{index}" for index, trace in enumerate(catalog, start=1)}
    contribution_tokens = {item["contribution_id"]: f"contribution_{item['phase']}" for item in contributions}

    source_snapshot = {
        "schema_version": EVALUATION_SOURCE_SCHEMA_VERSION,
        "event": {
            "event_id": str(event.id),
            "event_origin": event.event_origin,
            "event_builder_version": event.event_builder_version,
            "admission_version": event.admission_version,
            "event_schema_version": event.event_schema_version,
            "task_kind": event.task_kind,
            "status": event.status,
            "user_id": event.user_id,
            "analysis_session_id": None if event.analysis_session_id is None else str(event.analysis_session_id),
            "conversation_key": event.conversation_key,
            "started_at": _utc(event.started_at),
            "closed_at": _utc(event.closed_at),
        },
        "stimulus_snapshot": stimulus,
        "contributions": [
            {
                "contribution_id": item["contribution_id"],
                "phase": item["phase"],
                "source_turn_ref": item["source_turn_ref"],
                "surface": item["surface"],
                "session_ref": item["session_ref"],
                "occurred_at": item["occurred_at"],
                "capture_version": capture_versions[item["contribution_id"]],
                "text": item["text"],
                "support_refs_before": list(item["support_refs_before"]),
            }
            for item in contributions
        ],
        "supports": [
            {
                "support_trace_id": str(trace.id),
                "sequence_no": trace.sequence_no,
                "support_kind": trace.support_kind,
                "support_payload": dict(trace.support_payload),
                "created_at": _utc(trace.created_at),
            }
            for trace in catalog
        ],
    }
    evaluator_payload = {
        "event_token": EVENT_TOKEN,
        "stimulus": _evaluator_stimulus(stimulus),
        "contributions": [
            {
                "contribution_token": contribution_tokens[item["contribution_id"]],
                "phase": item["phase"],
                "text": item["text"],
                "support_before": [support_tokens[ref] for ref in item["support_refs_before"]],
            }
            for item in contributions
        ],
        "support_catalog": [
            {
                "support_token": support_tokens[str(trace.id)],
                "sequence_no": trace.sequence_no,
                "support_kind": trace.support_kind,
                "visible_content": trace.support_payload["visible_content"],
            }
            for trace in catalog
        ],
    }
    # Copie canonique : le bundle ne partage aucun objet avec les lignes ORM.
    source_snapshot = json.loads(canonical_json(source_snapshot))
    evaluator_payload = json.loads(canonical_json(evaluator_payload))
    return EvaluationInputBundle(
        event_id=event.id,
        source_snapshot=source_snapshot,
        source_fingerprint=sha256_hex(source_snapshot),
        evaluator_payload=evaluator_payload,
        contribution_ids=MappingProxyType({token: cid for cid, token in contribution_tokens.items()}),
        contribution_phases=MappingProxyType({contribution_tokens[item["contribution_id"]]: item["phase"]
                                              for item in contributions}),
        support_ids=MappingProxyType({token: sid for sid, token in support_tokens.items()}),
        contribution_support_before=MappingProxyType({
            contribution_tokens[item["contribution_id"]]: tuple(support_tokens[ref]
                                                                for ref in item["support_refs_before"])
            for item in contributions
        }),
    )
