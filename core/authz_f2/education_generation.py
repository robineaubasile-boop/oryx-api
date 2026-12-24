"""Réponse Éducation dans la frontière F2 (J3-D2) — INACTIVE PAR DÉFAUT.

Aucune composition de production ne construit cet orchestrateur : la route
n'est montée que si la composition fournit un EducationHttpConfig
(core/authz_f2_http/education.py), ce que seule la démonstration isolée fait.

    session autorisée -> consignes facultatives -> session revalidée ->
    générateur -> session revalidée -> réponse

- Surface. Le prompt, le message et la sélection de méthode sont ceux de la
  route historique /education (core/education_engine.py, lookup_method),
  inchangés ; la question n'est jamais journalisée.
- Moteur pédagogique. Le MÊME raccordement que Décrypter
  (core/authz_f2/decryptage_guidance.py) : même lecture validée du profil,
  même référentiel, même moteur J3-C, mêmes classificateurs (trois appels au
  plus). Rien n'est propre à Éducation, hors le texte ARTICULATION.
- Identité. Toujours celle du principal autorisé ; la session est revalidée
  après les classificateurs et avant la remise de la réponse. Aucune
  transaction n'est ouverte pendant un appel externe.
- Échec de l'accompagnement (panne, délai, profil incohérent) : Éducation
  répond avec son prompt d'origine. Jamais un échec du tour.
- Sans `record` (défaut) : aucune écriture, ni conversation, ni livraison, ni
  événement cognitif. Un tour ne peut alors ni être évalué ni alimenter un
  profil.
- Avec `record` (J3-D3, démonstration isolée) : le protocole de tâche
  (education_capture.py) est ajouté au prompt et la réponse n'est remise
  qu'une fois enregistrée comme livraison canonique. L'orchestrateur ne
  décide ni de ce qui est capturé, ni de ce qui sera évalué.
- Le contexte envoyé par le client sert à la continuité de la réponse. Il
  n'est pas structuré en tours : il n'est pas transmis aux classificateurs.
- Surface (J3-E). ConversationSurface réunit ce qui distingue Coach d'Éducation
  dans un tour : prompt et message de la surface, articulation, protocole de
  tâche, nom journalisé. Coach : core/authz_f2/coach_generation.py ;
  Portefeuille (J3-F) : core/authz_f2/portfolio_generation.py. Le déroulement, les budgets, les refus et les relectures F2 sont les mêmes.
- Faits (J3-F). Une surface peut lire un contexte factuel sous l'autorisation du
  principal (load_facts), une seule fois, juste avant le générateur. Le même
  texte est donné au générateur, affiché et enregistré : ce qui change ensuite
  dans la base ne le change pas.
"""
import logging
import time
from dataclasses import dataclass

from core.authz_f2 import commands as c
from core.authz_f2 import decryptage_generation as dg
from core.authz_f2 import decryptage_guidance as dguid
from core.authz_f2 import education_capture as ecap
from core.authz_f2.decryptage_candidate import MODEL_MAX_CHARS, ResponseUnusable, validate_response
from core.authz_f2.principal import AuthorizedPrincipal
from core.authz_f2.runner import AUTHORIZED, UNAVAILABLE, AuthorizationOutcome, AuthorizedTransactionRunner
from core.education_engine import build_system_prompt, build_user_message
from core.education_task import TASK_NONE
from core.pedagogie_library import lookup_method

logger = logging.getLogger("oryx.education_f2")

# Placé APRÈS le prompt d'Éducation, AVANT les consignes communes.
ARTICULATION = """ARTICULATION AVEC L'ACCOMPAGNEMENT PÉDAGOGIQUE (interne : ne jamais la citer)

En cas de tension entre les règles d'Éducation ci-dessus et les consignes d'accompagnement ci-dessous, applique cet ordre :
1. Les INTERDICTIONS ABSOLUES et l'interdiction de tout conseil s'appliquent toujours.
2. La demande explicite de l'utilisateur passe avant la forme habituelle de la réponse : réponds d'abord à sa question, avec le niveau de détail qu'il demande.
3. Tu restes Éducation : explique, réponds librement et aide à construire un modèle mental, avec un exemple concret. N'impose ni quiz, ni évaluation, ni parcours. La question d'engagement est une invitation, jamais une condition pour obtenir la réponse.
4. Les consignes d'accompagnement choisissent seulement ce que tu expliques et ce que tu peux utiliser sans le réexpliquer. Une méthode canonique reste ta structure, sans redévelopper les points d'appui.
5. Le niveau déclaré règle le vocabulaire et le rythme. Il ne dit rien de ce que l'utilisateur sait démontrer, et ces consignes ne le modifient pas."""


@dataclass(frozen=True, slots=True)
class ConversationSurface:
    """name : surface de livraison ; build_system : (méthode canonique ou None,
    niveau du profil) -> prompt ; build_user : (question, contexte) -> message.

    J3-F : load_facts : (lecture F2, appel borné du marché) -> texte des faits ;
    build_user reçoit alors aussi ces faits, et opening : (faits, contexte, état de tâche) ->
    texte du serveur placé avant la réponse. None : surface sans faits."""
    name: str
    build_system: object
    build_user: object
    articulation: str
    protocol: str
    load_facts: object = None
    opening: object = None


EDUCATION = ConversationSurface("education", build_system_prompt, build_user_message, ARTICULATION, ecap.PROTOCOL)

# Issues fermées d'un tour.
ANSWERED = "answered"
REFUSED = "refused"                  # reason : statut du runner
PROVIDER_FAILED = "provider_failed"
STATUSES = (ANSWERED, REFUSED, PROVIDER_FAILED)


@dataclass(frozen=True, slots=True, repr=False)
class EducationOutcome:
    status: str
    reason: object = None
    text: object = None

    def __repr__(self) -> str:
        return f"EducationOutcome(status={self.status!r}, reason={self.reason!r})"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("EducationOutcome n'est pas sérialisable")


class _Refusal(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _ProviderFailure(Exception):
    pass


class EducationOrchestrator:
    """runner : AuthorizedTransactionRunner de la composition ; claude :
    create_message(*, model, system, user, max_tokens, timeout_s) ; guidance :
    DecryptageGuidance (raccordement J3 commun) ou None ; surface : Éducation
    par défaut."""

    __slots__ = ("_runner", "_claude", "_model", "_clock", "_guidance", "_surface")

    def __init__(self, runner, *, claude, model: str, clock=time.monotonic, guidance=None,
                 surface: ConversationSurface = EDUCATION):
        if type(runner) is not AuthorizedTransactionRunner:
            raise TypeError("AuthorizedTransactionRunner attendu")
        if not callable(getattr(claude, "create_message", None)):
            raise TypeError("transport fournisseur incomplet")
        if type(model) is not str or not 0 < len(model) <= MODEL_MAX_CHARS or not callable(clock):
            raise TypeError("modèle et horloge attendus")
        if guidance is not None and type(guidance) is not dguid.DecryptageGuidance:
            raise TypeError("accompagnement pédagogique : DecryptageGuidance ou None")
        if type(surface) is not ConversationSurface:
            raise TypeError("surface conversationnelle attendue")
        self._runner, self._claude, self._model, self._clock, self._guidance = runner, claude, model, clock, guidance
        self._surface = surface

    def __repr__(self) -> str:
        return "EducationOrchestrator()"

    def __reduce__(self):
        raise TypeError("EducationOrchestrator n'est pas sérialisable")

    def answer(self, credential, generation_id, question: str, context: str, record=None) -> EducationOutcome:
        """question et context : déjà bornés (normalize_texts) par la couche
        HTTP. record (J3-D3) : (TaskReply, faits ou None) -> commande d'enregistrement ; text
        est alors la vue enregistrée, sinon le texte de la réponse."""
        try:
            outcome = EducationOutcome(ANSWERED, text=_Run(self, credential, generation_id).perform(
                question, context, record))
        except _Refusal as refusal:
            outcome = EducationOutcome(REFUSED, refusal.reason)
        except _ProviderFailure:
            outcome = EducationOutcome(PROVIDER_FAILED)
        logger.info("%s_f2 answer status=%s reason=%s", self._surface.name, outcome.status, outcome.reason)
        return outcome


class _Run:
    """UNE exécution (état local, jamais partagé)."""

    __slots__ = ("_o", "_credential", "_generation_id", "_principal", "_budget", "_classifier_calls")

    def __init__(self, orchestrator, credential, generation_id):
        self._o, self._credential, self._generation_id = orchestrator, credential, generation_id
        self._principal = None
        self._budget = dg.GenerationBudget(orchestrator._clock)
        self._classifier_calls = 0

    # -- F2 ---------------------------------------------------------------

    def _f2(self, command, step=dg.F2):
        try:
            outcome = self._budget.call(step, lambda allowance: self._o._runner.run(self._credential, command))
        except (dg.BudgetExhausted, dg.StepOverrun):
            if step == dg.GUIDANCE:
                raise  # facultative : jamais un refus du tour
            raise _Refusal(UNAVAILABLE) from None
        if type(outcome) is not AuthorizationOutcome:
            raise _Refusal(UNAVAILABLE)
        if step == dg.GUIDANCE and outcome.status == UNAVAILABLE:
            raise dguid.GuidanceUnavailable("PedagogicalContextUnavailable")
        if outcome.status != AUTHORIZED:
            raise _Refusal(outcome.status)
        principal = outcome.principal
        if type(principal) is not AuthorizedPrincipal or principal.generation_id != self._generation_id:
            raise _Refusal(UNAVAILABLE)
        if self._principal is None:
            self._principal = principal
        elif principal != self._principal:  # même utilisateur, session et génération pendant tout le tour
            raise _Refusal(UNAVAILABLE)
        return outcome.value

    def _profile(self) -> c.ProfileView:
        profile = self._f2(c.ReadProfile())
        if type(profile) is not c.ProfileView or profile.user_id != self._principal.user_id:
            raise _Refusal(UNAVAILABLE)
        return profile

    # -- accompagnement pédagogique (facultatif) ----------------------------

    def _classify(self, operation):
        def counted(allowance):
            self._classifier_calls += 1
            return operation(allowance)

        return self._budget.call(dg.GUIDANCE, counted)

    def _guide(self, question):
        """GuidanceResult ou None. Journal : issue fermée, type d'erreur et
        nombre d'appels ; ni utilisateur, ni demande, ni profil, ni consigne."""
        if self._o._guidance is None:
            return None
        guidance, error = None, None
        try:
            guidance = self._o._guidance.prepare(owner=self._principal.user_id, message=question,
                                                 read=lambda command: self._f2(command, dg.GUIDANCE),
                                                 call=self._classify)
        except _Refusal:
            raise  # session, identité ou principal : refus du tour, comme toute lecture F2
        except dguid.GuidanceUnavailable as exc:
            error = exc.cause
        except Exception as exc:  # noqa: BLE001 — accompagnement facultatif : jamais un échec du tour
            error = type(exc).__name__
        status = "unavailable" if guidance is None else "applied" if guidance.instructions else "empty"
        logger.info("%s_f2 guidance status=%s error=%s classifier_calls=%s", self._o._surface.name, status, error,
                    self._classifier_calls)
        return guidance

    # -- génération -------------------------------------------------------

    def _generate(self, system, user, validate):
        claude, model = self._o._claude, self._o._model
        try:
            raw = self._budget.call(dg.GENERATION, lambda t: claude.create_message(
                model=model, system=system, user=user, max_tokens=dg.MAX_TOKENS, timeout_s=t))
        except dg.BudgetExhausted:
            raise _Refusal(UNAVAILABLE) from None
        except Exception as exc:  # noqa: BLE001 — panne ou délai du générateur : aucun détail journalisé
            logger.warning("%s_f2 provider error=%s", self._o._surface.name, type(exc).__name__)
            raise _ProviderFailure from None
        try:
            return self._budget.call(dg.VALIDATION, lambda t: validate(raw))
        except ResponseUnusable:
            raise _ProviderFailure from None
        except (dg.BudgetExhausted, dg.StepOverrun):
            raise _Refusal(UNAVAILABLE) from None

    def perform(self, question, context, record=None):
        surface = self._o._surface
        self._profile()
        guidance = self._guide(question)
        level = self._profile().level  # session revalidée après les classificateurs
        method = lookup_method(question, context=context, allow_these_lock=False, log=False)
        system = dguid.guided_prompt(surface.build_system(method, level), guidance, surface.articulation)
        facts = None
        if surface.load_facts is None:
            user = surface.build_user(question, context)
        else:
            facts = surface.load_facts(self._f2, lambda operation: self._budget.call(dg.MARKET_DATA, operation))
            user = surface.build_user(question, context, facts)

        def opening(task_state):  # choisi APRÈS la génération : une tâche s'ouvre avec ses faits
            return "" if facts is None else surface.opening(facts, context, task_state)

        if record is not None:  # l'enregistrement revalide lui-même la session, dans sa transaction
            reply = self._generate(ecap.with_protocol(system, surface.protocol), user, ecap.split_reply)
            return self._f2(record(ecap.with_opening(opening(reply.state), reply), facts))
        text = opening(TASK_NONE) + self._generate(system, user, validate_response).visible_text
        self._profile()  # session révoquée pendant la génération : rien n'est remis
        return text
