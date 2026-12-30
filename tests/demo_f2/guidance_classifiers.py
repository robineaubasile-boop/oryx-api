"""Classificateurs SIMULÉS des démonstrations J3-C et J3-D, derrière les interfaces
existantes de l'étape 6 (complete(system_prompt=, user_message=) -> JSON).

Prompts, bornes, parsing strict et validateurs restent les vrais. Ces sorties
sont écrites à la main : elles ne prouvent RIEN sur la qualité d'un modèle.

- Tâche et focus : une réponse par message synthétique EXACT ; message
  inconnu => erreur. Rien n'y dépend de la personne.
- Support : règle uniforme sur le catalogue reçu, conforme aux exemples du
  prompt 6-2C2 (application ou maîtrise : point d'appui ; compréhension :
  appui et pont ; découverte ou rien : pont). Elle ne connaît que les
  safe_stages fournis par le moteur : ni nom, ni identifiant.
- served_guidance (J3-D1) : les mêmes, pour le serveur de démonstration ;
  respectent la signature attendue par core/authz_f2/decryptage_guidance.py
  (timeout_s), comptent les appels et ne conservent aucune entrée.
"""
import json

from core.adaptation_focus import FOCUS_POLICY_VERSION, FOCUS_SCHEMA_VERSION
from core.adaptation_support import SUPPORT_PLAN_SCHEMA_VERSION, SUPPORT_POLICY_VERSION
from core.adaptation_task import TASK_POLICY_VERSION, TASK_SCHEMA_VERSION
from core.authz_f2.decryptage_guidance import DecryptageGuidance
from core.pedagogical_guidance import GuidanceBackends
from tests.demo_f2.simulators import PORTFOLIO_REPORT

SHOCK = "Si Orexia perdait un cinquième de ses usines clientes, que deviendraient son chiffre d'affaires et sa marge ?"
SHOCK_RESERVED = ("Aide-moi à trouver ce que deviendraient le chiffre d'affaires et la marge d'Orexia si elle perdait "
                  "un cinquième de ses usines clientes, mais ne me donne pas la réponse.")
HORIZON = "Pourquoi l'horizon de placement compte-t-il quand on achète des actions ?"
THANKS = "Merci, c'est noté."
# J3-D1 : demande faite dans Décrypter, puis suite après reprise de session.
VELUNOR = "Si Velunor perdait un cinquième de ses clients industriels, que deviendraient ses ventes et sa marge ?"
VELUNOR_NEXT = "Et si Velunor en perdait la moitié, qu'est-ce qui changerait pour ses ventes et sa marge ?"
# J3-D2 : question libre posée dans Éducation, sans entreprise.
OPERATING = ("Pourquoi le résultat opérationnel d'une entreprise peut-il diminuer plus rapidement que son chiffre "
             "d'affaires ?")
OPERATING_RESERVED = ("Aide-moi à trouver pourquoi le résultat opérationnel d'une entreprise peut diminuer plus "
                      "rapidement que son chiffre d'affaires, mais ne me donne pas la réponse.")
# J3-E : question de décision posée à Coach ; puis demandes comparables, avant et
# après, dans Décrypter et dans Éducation.
COACH_HOLD = ("Velunor a perdu un cinquième de ses clients industriels. Comment raisonner pour décider de ce que je fais de "
              "ma position ?")
VELUNOR_THESIS = "Velunor a perdu un cinquième de ses clients industriels : qu'est-ce que cela change pour une thèse d'achat ?"
NEWS_THESIS = "Comment savoir si une mauvaise nouvelle change vraiment la thèse que j'avais sur une entreprise ?"

# J3-F : demandes comparables, avant et après un raisonnement construit dans Portefeuille.
COMMON_COACH = ("J'envisage d'ajouter une ligne à mon portefeuille. Comment savoir si elle dépend de la même chose que les "
                "autres ?")
COMMON_EDUCATION = "Deux entreprises de secteurs différents peuvent-elles dépendre de la même chose ?"
COMMON_DECRYPTER = "Velunor peut-elle reculer en même temps que mes autres lignes, même dans un autre secteur ?"

_COMMON = (("C12", ("C12_B@r1", "C12_C@r1")), ())
_MARGIN = (("C6", ("C6_C@r1",)), (("C4", ("C4_B@r1",)),))
_THESIS = (("C11", ("C11_B@r1", "C11_C@r1")), ())
# message -> (intention, opérations, caractéristiques, (cible, supports)) ; None : aucune tâche.
_REQUESTS = {
    SHOCK: ("unspecified", ("explain_mechanism", "construct_reasoning"),
            ("multi_step", "domain_specialized", "user_specific_application"), _MARGIN),
    SHOCK_RESERVED: ("reasoning_reserved_for_user", ("explain_mechanism", "construct_reasoning"),
                     ("multi_step", "domain_specialized", "user_specific_application"), _MARGIN),
    VELUNOR: ("unspecified", ("explain_mechanism", "construct_reasoning"),
              ("multi_step", "domain_specialized", "user_specific_application"), _MARGIN),
    VELUNOR_NEXT: ("unspecified", ("explain_mechanism", "construct_reasoning"),
                   ("multi_step", "domain_specialized", "user_specific_application"), _MARGIN),
    OPERATING: ("unspecified", ("explain_mechanism",), ("multi_step", "domain_specialized"), _MARGIN),
    OPERATING_RESERVED: ("reasoning_reserved_for_user", ("explain_mechanism", "construct_reasoning"),
                         ("multi_step", "domain_specialized"), _MARGIN),
    COACH_HOLD: ("unspecified", ("explain_mechanism", "construct_reasoning"),
                 ("multi_step", "domain_specialized", "user_specific_application"), _MARGIN),
    VELUNOR_THESIS: ("unspecified", ("explain_mechanism", "construct_reasoning"),
                     ("multi_step", "domain_specialized", "user_specific_application"), _THESIS),
    NEWS_THESIS: ("unspecified", ("explain_mechanism",), ("multi_step", "domain_specialized"), _THESIS),
    PORTFOLIO_REPORT: ("unspecified", ("explain_mechanism", "construct_reasoning"),
                       ("multi_step", "domain_specialized", "user_specific_application"),
                       (_COMMON[0], (("C4", ("C4_B@r1",)), ("C6", ("C6_C@r1",))))),
    COMMON_COACH: ("unspecified", ("explain_mechanism", "construct_reasoning"),
                   ("multi_step", "domain_specialized", "user_specific_application"), _COMMON),
    COMMON_EDUCATION: ("unspecified", ("explain_mechanism",), ("multi_step", "domain_specialized"), _COMMON),
    COMMON_DECRYPTER: ("unspecified", ("explain_mechanism", "construct_reasoning"),
                       ("multi_step", "domain_specialized", "user_specific_application"), _COMMON),
    HORIZON: ("unspecified", ("explain_mechanism",), (), (("C2", ("C2_A@r1",)), ())),
    THANKS: None,
}


def _focus(entry) -> dict:
    code, tokens = entry
    return {"competency_code": code, "scope_mode": "localized", "capability_tokens": list(tokens)}


class _Recorder:
    """Conserve chaque entrée reçue, pour contrôler ce qui est transmis."""

    def __init__(self):
        self.received = []

    def complete(self, *, system_prompt: str, user_message: str) -> str:
        self.received.append(system_prompt + "\n" + user_message)
        return json.dumps(self.answer(json.loads(user_message)), ensure_ascii=False)


class SimulatedTask(_Recorder):
    def answer(self, data) -> dict:
        message = data["current_message"]
        request = _REQUESTS[message]
        return {"schema_version": TASK_SCHEMA_VERSION, "policy_version": TASK_POLICY_VERSION,
                "request_status": "task_requested" if request else "no_task",
                "segments": [{"source_excerpt": message, "explicit_intent": request[0],
                              "cognitive_operations": list(request[1]),
                              "requested_operations": [], "task_characteristics": list(request[2])}] if request else []}


class SimulatedFocus(_Recorder):
    def answer(self, data) -> dict:
        target, supporting = _REQUESTS[data["current_message"]][3]
        return {"schema_version": FOCUS_SCHEMA_VERSION, "policy_version": FOCUS_POLICY_VERSION,
                "resolution_status": "resolved", "target": _focus(target),
                "supporting": [_focus(entry) for entry in supporting]}


class SimulatedSupport(_Recorder):
    def answer(self, data) -> dict:
        assumptions, bridges = [], []
        for competency in data["catalogue"]["competencies"]:
            stages = {c["capability_token"]: set(c["safe_stages"]) for c in competency["capabilities"]}
            relied = [t for t, s in stages.items() if s & {"comprehension", "application", "mastery"}]
            explained = [t for t, s in stages.items() if not s & {"application", "mastery"}]
            assumptions += [_focus((competency["competency_code"], relied))] if relied else []
            bridges += [_focus((competency["competency_code"], explained))] if explained else []
        return {"schema_version": SUPPORT_PLAN_SCHEMA_VERSION, "policy_version": SUPPORT_POLICY_VERSION, "segments": [{
            "segment_index": segment["segment_index"], "relevant_safe_assumptions": assumptions,
            "help_form": "guided" if segment["posture"] == "guide" else None,
            "conceptual_bridges": bridges,
            "operation_allocations": [{"operation": operation, "allocation": self._allocation(segment, operation)}
                                      for operation in segment["cognitive_operations"]],
        } for segment in data["segments"]]}

    @staticmethod
    def _allocation(segment, operation) -> str:
        if segment["posture"] == "guide" and operation == "construct_reasoning":
            return "user_reserved"
        return "joint" if segment["posture"] == "co_reason" else "oryx"


def simulated_backends() -> GuidanceBackends:
    return GuidanceBackends(task=SimulatedTask(), focus=SimulatedFocus(), support=SimulatedSupport())


class _Served:
    """Classificateur simulé côté serveur : aucune entrée conservée."""

    def __init__(self, name, simulated, hit):
        self._name, self._simulated, self._hit = name, simulated, hit

    def complete(self, *, system_prompt: str, user_message: str, timeout_s: float) -> str:
        self._hit(f"pedagogy.{self._name}")
        return json.dumps(self._simulated.answer(json.loads(user_message)), ensure_ascii=False)


def served_guidance(hit) -> DecryptageGuidance:
    """hit(nom) : compteur d'appels du serveur de démonstration."""
    return DecryptageGuidance(GuidanceBackends(task=_Served("task", SimulatedTask(), hit),
                                               focus=_Served("focus", SimulatedFocus(), hit),
                                               support=_Served("support", SimulatedSupport(), hit)))
