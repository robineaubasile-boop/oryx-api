"""Raccordement de l'adaptation pédagogique J3-C à la génération Décrypter F2
(J3-D1) — INACTIF PAR DÉFAUT.

L'orchestrateur B2 (core/authz_f2/decryptage_generation.py) appelle ce module
seulement si la composition lui fournit un DecryptageGuidance. Aucune
composition de production n'en fournit (F2Resources.guidance vaut None) : le
prompt de Décrypter est alors identique, octet pour octet, à celui d'avant
J3-D1. Seule la démonstration isolée l'active. J3-D2 : Éducation
(core/authz_f2/education_generation.py) utilise le MÊME raccordement, avec sa
propre articulation.

    profil validé (lecture F2) + demande -> consignes -> prompt système

- Identité et données. Ce module n'ouvre rien : `read` exécute UNE commande
  ReadPedagogicalGuidanceContext par AuthorizedTransactionRunner (transaction
  courte, principal autorisé, close au retour) ; l'identité vient du bail
  autorisé, jamais du client. Aucune transaction n'est ouverte pendant un
  classificateur.
- Temps. `call` place chaque appel à un classificateur (trois au plus) sous
  le budget facultatif de l'orchestrateur ; le classificateur reçoit
  timeout_s, qu'il doit respecter, comme les autres transports.
- Demande. Le message classé est celui que reçoit le générateur. Le texte de
  contexte envoyé par le client n'est pas structuré en tours : il n'est pas
  transmis aux classificateurs.
- Échec. GuidanceUnavailable, budget ou dépassement : la surface répond avec
  ses propres règles, sans consignes. Jamais un échec du tour.
- Support PRÉVU. Les consignes n'entrent ni dans le candidat, ni dans le
  snapshot, ni dans la livraison, ni dans une trace de support : elles disent
  ce qui est demandé au générateur, jamais ce que la réponse a fourni ni ce
  que l'utilisateur a accompli.
"""
from core.adaptation_state import StaleAdaptationState
from core.authz_f2 import commands as c
from core.authz_f2 import pedagogical_context as pc
from core.pedagogical_guidance import (GuidanceBackends, GuidanceResult, GuidanceUnavailable, prepare_guidance_from,
                                       with_guidance)

# Placé APRÈS les règles et les données de Décrypter, AVANT les consignes.
# Tranche les seuls conflits possibles entre les deux textes ; ne modifie ni
# l'un ni l'autre.
ARTICULATION = """ARTICULATION AVEC L'ACCOMPAGNEMENT PÉDAGOGIQUE (interne : ne jamais la citer)

En cas de tension entre les règles de Décrypter ci-dessus et les consignes d'accompagnement ci-dessous, applique cet ordre :
1. Les données financières fournies, les RÈGLES ABSOLUES et l'interdiction de tout conseil s'appliquent toujours.
2. La demande explicite de l'utilisateur passe avant le déroulé : réponds d'abord à sa question. L'étape ouverte reste ensuite disponible ; propose-la sans l'imposer.
3. Le déroulé de Décrypter est conservé : une seule question à la fois, étape ouverte inchangée tant que l'utilisateur n'y a pas répondu. « À faire dans la réponse » n'autorise jamais à calculer un ratio des étapes Chiffres et Valorisation à la place de l'utilisateur, ni à conclure sa thèse. En revanche, quand les consignes te confient la conclusion d'une analyse que l'utilisateur te demande, donne-la : ce que les données établissent, ce qui reste incertain et ce qui manque. Des données absentes en limitent la portée, elles n'en dispensent pas. Ce n'est ni un verdict sur l'action, ni un avis d'achat ou de vente : la règle « transforme en question » vise ces verdicts et sa thèse, pas cette conclusion-là.
4. Les consignes d'accompagnement choisissent seulement ce que tu expliques et ce que tu peux utiliser sans le réexpliquer.
5. Le niveau déclaré règle le vocabulaire et le rythme. Il ne dit rien de ce que l'utilisateur sait démontrer, et ces consignes ne le modifient pas."""


class _F2Reads:
    """Lectures attendues par prepare_guidance_from, par la frontière F2."""

    __slots__ = ("_owner", "_read")

    def __init__(self, owner: str, read):
        self._owner, self._read = owner, read

    def _view(self, codes: tuple) -> pc.PedagogicalContextView:
        view = self._read(c.ReadPedagogicalGuidanceContext(codes))
        if type(view) is pc.PedagogicalContextRefused and view.owner_user_id == self._owner:
            if view.reason == pc.STALE:
                raise StaleAdaptationState("profil périmé")  # écarté en entier : consignes neutres
            raise GuidanceUnavailable(view.reason)
        if type(view) is not pc.PedagogicalContextView or view.owner_user_id != self._owner:
            raise GuidanceUnavailable("PedagogicalContextMismatch")
        return view

    def taxonomy(self):
        return self._view(()).taxonomy

    def state(self, competency_codes: tuple):
        return self._view(tuple(competency_codes)).state


class _Bounded:
    """Classificateur de l'étape 6 sous le budget de l'orchestrateur."""

    __slots__ = ("_backend", "_call")

    def __init__(self, backend, call):
        self._backend, self._call = backend, call

    def complete(self, *, system_prompt: str, user_message: str) -> str:
        return self._call(lambda allowance: self._backend.complete(
            system_prompt=system_prompt, user_message=user_message, timeout_s=allowance))


class DecryptageGuidance:
    """backends : GuidanceBackends dont chaque complete() accepte en plus
    timeout_s (transports injectés, aucun fournisseur ici)."""

    __slots__ = ("_backends",)

    def __init__(self, backends: GuidanceBackends):
        if type(backends) is not GuidanceBackends or not all(
                callable(getattr(b, "complete", None)) for b in (backends.task, backends.focus, backends.support)):
            raise TypeError("trois classificateurs attendus")
        self._backends = backends

    def __repr__(self) -> str:
        return "DecryptageGuidance(<private>)"

    def __reduce__(self):
        raise TypeError("DecryptageGuidance n'est pas sérialisable")

    def prepare(self, *, owner: str, message: str, read, call) -> GuidanceResult:
        """Consignes du tour courant. Lève GuidanceUnavailable ; toute
        exception de read est propagée telle quelle."""
        backends = GuidanceBackends(**{name: _Bounded(getattr(self._backends, name), call)
                                       for name in ("task", "focus", "support")})
        return prepare_guidance_from(_F2Reads(owner, read), user_id=owner, message=message, backends=backends)


def guided_prompt(system_prompt: str, guidance, articulation: str = ARTICULATION) -> str:
    """Prompt de la surface conservé à l'identique, suivi de son articulation
    (défaut : celle de Décrypter) puis des consignes ; inchangé sans consignes
    (None ou "")."""
    if guidance is None or not guidance.instructions:
        return system_prompt
    return with_guidance(f"{system_prompt}\n\n{articulation}", guidance)
