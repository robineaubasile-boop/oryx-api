"""Aides réellement affichées à un utilisateur, toutes surfaces (J3-D3, J3-E).

Répond à UNE question factuelle : quelles réponses d'Oryx l'interface a-t-elle
déclaré avoir affichées à cet utilisateur avant une production donnée ? « Avant »
se juge à received_at, l'instant où le serveur a REÇU le message : la réponse
d'Oryx est générée ensuite, et ce qui est affiché ou confirmé pendant cette
génération n'a pas pu aider à écrire le message (v2). Seules
les livraisons canoniques (assistant_deliveries) font foi : jamais
l'historique envoyé par le navigateur, le plan de support ni les consignes.

- Livraison confirmée (ACK) au plus tard à received_at : aide DISPONIBLE. Qu'elle ait servi au
  raisonnement est jugé par l'évaluateur, jamais ici.
- Livraison antérieure à received_at mais `pending`, ou confirmée ensuite :
  affichage inconnu au moment du message. L'autonomie ne peut plus être
  établie : la production est exclue de l'évaluation (UNCONFIRMED_HELP).
- Livraison générée après received_at : ni aide, ni motif d'exclusion.
- Messages enregistrés dans un autre ordre que celui de leur réception :
  chronologie des productions inconnue, exclusion (UNORDERED_TURN).
- Surfaces (v3, J3-E) : Décrypter, Éducation et Coach. Une surface ajoutée ici
  l'est pour toutes : une aide reçue dans Coach compte ensuite dans Éducation et
  dans Décrypter, et réciproquement.
- Bornes : les réponses de la conversation demandée, sans limite d'âge, et
  toutes les autres des WINDOW dernières heures. Au-delà de MAX_HELP aides, le
  catalogue n'est pas tronqué en silence : exclusion (TOO_MUCH_HELP).

Lecture seule ; aucun verrou ; aucun contenu dans les journaux ni les erreurs.
L'exclusion est écrite dans private_metadata (immuable) de la livraison du
tour ; core/evaluation_input.py la fait respecter.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import or_, select

from core.assistant_delivery import COACH_SURFACE, DECRYPTAGE_SURFACE, DELIVERED, EDUCATION_SURFACE
from core.models import AssistantDelivery

SUPPORT_ATTRIBUTION_VERSION = "cross-surface-support-v3"
WINDOW = timedelta(hours=24)
MAX_HELP = 40

# private_metadata[EXCLUSION_KEY] : motifs fermés, liste non vide ; clé absente
# sinon (donc absente de toute livraison antérieure à J3-D3).
EXCLUSION_KEY = "evaluation_exclusion"
GUIDED_RESPONSE = "guided_response"    # Décrypter : réponse personnalisée
UNCONFIRMED_HELP = "unconfirmed_help"
TOO_MUCH_HELP = "too_much_help"
UNORDERED_TURN = "unordered_turn"
EXCLUSIONS = (GUIDED_RESPONSE, UNCONFIRMED_HELP, TOO_MUCH_HELP, UNORDERED_TURN)

# Champ du payload public qui porte le texte affiché.
VISIBLE_FIELD = {DECRYPTAGE_SURFACE: "analysis", EDUCATION_SURFACE: "response", COACH_SURFACE: "response"}
ALL_SURFACES = tuple(VISIBLE_FIELD)


@dataclass(frozen=True, slots=True, repr=False)
class DisplayedHelp:
    delivery_id: uuid.UUID
    surface: str
    text: str

    def __repr__(self) -> str:
        return f"DisplayedHelp(delivery_id={self.delivery_id}, surface={self.surface!r})"


@dataclass(frozen=True, slots=True, repr=False)
class HelpReading:
    """items : aides affichées, de la plus ancienne à la plus récente ;
    exclusion : motif fermé, ou None si l'inventaire est complet et confirmé."""
    items: tuple = ()
    exclusion: object = None

    def __repr__(self) -> str:
        return f"HelpReading(items={len(self.items)}, exclusion={self.exclusion!r})"


def visible_text(delivery: AssistantDelivery) -> str:
    return delivery.response_payload[VISIBLE_FIELD[delivery.surface]]


def confirmed_before(delivery: AssistantDelivery, received_at: datetime) -> bool:
    return delivery.status == DELIVERED and delivery.delivered_at <= received_at


def confirmed_since(db, *, user_id: str, surface: str, conversation_key: str, received_at: datetime) -> bool:
    """Une réponse de cette conversation a été confirmée APRÈS la réception."""
    return db.execute(select(AssistantDelivery.id).where(
        AssistantDelivery.user_id == user_id, AssistantDelivery.surface == surface,
        AssistantDelivery.conversation_key == conversation_key, AssistantDelivery.status == DELIVERED,
        AssistantDelivery.delivered_at > received_at).limit(1)).first() is not None


def displayed_help(db, *, user_id: str, surfaces: tuple, received_at: datetime, conversation_key: str | None = None,
                   exclude: tuple = ()) -> HelpReading:
    """exclude : livraisons déjà représentées autrement (celle qui pose la
    tâche)."""
    reach = AssistantDelivery.generated_at >= received_at - WINDOW
    if conversation_key is not None:
        reach = or_(reach, AssistantDelivery.conversation_key == conversation_key)
    query = select(AssistantDelivery).where(AssistantDelivery.user_id == user_id,
                                            AssistantDelivery.surface.in_(surfaces), reach,
                                            AssistantDelivery.generated_at <= received_at)
    if exclude:
        query = query.where(AssistantDelivery.id.not_in(exclude))
    rows = list(db.execute(query.order_by(AssistantDelivery.generated_at.asc(), AssistantDelivery.id.asc())
                           .limit(MAX_HELP + 1)).scalars())
    if len(rows) > MAX_HELP:
        return HelpReading(exclusion=TOO_MUCH_HELP)
    if not all(confirmed_before(row, received_at) for row in rows):
        return HelpReading(exclusion=UNCONFIRMED_HELP)
    return HelpReading(tuple(DisplayedHelp(row.id, row.surface, visible_text(row)) for row in rows))
