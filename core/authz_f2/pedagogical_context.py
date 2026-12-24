"""Vues FERMÉES de la lecture pédagogique F2 (J3-D1) — module PUR.

Résultats de ReadPedagogicalGuidanceContext, construits par le pont ORM et
consommés par core/authz_f2/decryptage_guidance.py et, depuis J3-G, par
core/authz_f2_http/progression.py, qui n'en expose que la projection 6.4A.
Aucune Session, aucun SQL, aucun réseau. repr() ne révèle ni propriétaire ni
contenu : ces vues restent côté serveur (jamais telles quelles dans une
réponse HTTP, un journal ou un snapshot).
"""
from dataclasses import dataclass

from core.adaptation_focus import CurrentFocusTaxonomy
from core.adaptation_state import AdaptationStateSnapshot

STALE = "StaleAdaptationState"
# Types d'erreur des lecteurs de l'étape 6 (jamais leur texte).
REFUSAL_REASONS = (STALE, "InvalidAdaptationState", "AdaptationUserNotFound", "InvalidAdaptationArgument",
                   "FocusTaxonomyUnavailable", "UnsupportedFocusPolicy", "InvalidFocusTaxonomy")


@dataclass(frozen=True, slots=True, repr=False)
class PedagogicalContextView:
    """Taxonomie active OU état validé du propriétaire, jamais les deux."""
    owner_user_id: str
    taxonomy: object = None
    state: object = None

    def __post_init__(self):
        if type(self.owner_user_id) is not str or not self.owner_user_id:
            raise ValueError("contexte pédagogique : propriétaire attendu")
        if self.state is None:
            ok = type(self.taxonomy) is CurrentFocusTaxonomy
        else:
            ok = (self.taxonomy is None and type(self.state) is AdaptationStateSnapshot
                  and self.state.user_id == self.owner_user_id)
        if not ok:
            raise ValueError("contexte pédagogique hors contrat")

    def __repr__(self) -> str:
        return "PedagogicalContextView(<private>)"

    __str__ = __repr__


@dataclass(frozen=True, slots=True, repr=False)
class PedagogicalContextRefused:
    """Profil ou taxonomie inexploitable : motif fermé, aucune donnée."""
    owner_user_id: str
    reason: str

    def __post_init__(self):
        if type(self.owner_user_id) is not str or not self.owner_user_id or self.reason not in REFUSAL_REASONS:
            raise ValueError("refus pédagogique hors contrat")

    def __repr__(self) -> str:
        return f"PedagogicalContextRefused(reason={self.reason!r})"

    __str__ = __repr__
