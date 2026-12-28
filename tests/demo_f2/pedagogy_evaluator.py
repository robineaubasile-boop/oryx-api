"""Fournisseur d'évaluation SIMULÉ de la démonstration J3-B.

Il remplace le seul appel au modèle (interface provider.complete du worker,
core/evaluation_runtime.py) ; prompts, contrats D1B V2 / D1D V3, validation
stricte, dérivation serveur du stade et de la localisation, leases et
persistance restent ceux du véritable pipeline.

- Déterministe : JUDGEMENTS associe à chaque raisonnement synthétique, par son
  texte EXACT, le jugement qu'un évaluateur conforme rendrait. Ces jugements
  sont écrits à la main : ils ne prouvent RIEN sur la qualité d'un modèle
  réel. Texte inconnu => {"observations": []}, jamais une observation inventée.
- Copie d'une aide : une contribution contenue mot pour mot dans une aide
  disponible avant elle est « answer_given », sans aucun stage_basis : le
  raisonnement d'Oryx n'est pas crédité à l'utilisateur. Le jugement contraire
  serait refusé par la validation D1B (tests/test_r1d1g_attribution_coherence.py).
- Aide réellement utilisée (J3-D3) : "support" = (niveau, extrait). L'aide
  n'est citée que si un texte contenant cet extrait figure parmi celles que le
  serveur a transmises pour CETTE contribution ; sinon « none ». Le niveau
  d'aide ne plafonne jamais le stade (règle existante de D1B).
- Le niveau déclaré n'est pas connu du fournisseur (absent de l'entrée D1A).
"""
import json

from core.capability_mapper import SYSTEM_PROMPT_V3 as D1D_SYSTEM
from core.evaluation_runtime import ProviderError
from core.local_evaluator import COACH_SYSTEM_PROMPT_V3, PORTFOLIO_SYSTEM_PROMPT_V3, EvaluatorRequest
from core.local_evaluator import SYSTEM_PROMPT_V3 as D1B_SYSTEM
from tests.demo_f2.simulators import COACH_POINTS, HELP_ON_MOAT, POINTS, PORTFOLIO_POINTS

MODEL_ID = "oryx-demo-simulated-evaluator"

FIRST_QUESTION = "Je voudrais comprendre Orexia Systemes."
# Réponses aux cinq étapes de Décrypter, mêmes questions, même entreprise.
ALICE = {
    "business": "Orexia vend un logiciel de supervision à des usines, qui paient parce qu'un arrêt de ligne leur "
                "coûte bien plus cher que l'abonnement. Son chiffre d'affaires dépend donc du nombre d'usines "
                "équipées multiplié par le prix annuel par site.",
    "moat": "Je ne sais pas encore répondre à cette question.",
    "chiffres": "Avec 21 % de marge sur 4,2 milliards de chiffre d'affaires, environ 880 millions d'euros de cash "
                "arrivent forcément chaque année sur le compte de l'entreprise.",
    "valorisation": "Je reviens au modèle : les usines paient pour éviter les arrêts, et le chiffre d'affaires "
                    "d'Orexia monte avec le nombre d'usines abonnées et le prix par site.",
    "risques": "Je n'ai pas d'idée pour l'instant.",
}
BRUNO = {
    "business": "Orexia vend un logiciel de supervision à des usines. Elles acceptent de payer parce qu'un arrêt "
                "de ligne leur coûte cher.",
    "chiffres": "La marge de 21 % vient du logiciel : une fois développé, une usine de plus coûte peu à servir. "
                "Mais si des usines partent, les coûts fixes restent et la marge chute plus vite que le chiffre "
                "d'affaires.",
    "valorisation": "Le chiffre d'affaires, c'est le nombre d'usines abonnées multiplié par le prix annuel de "
                    "l'abonnement.",
    "risques": "Je ne vois pas de risque précis.",
}

# J3-D3 : réponses aux exercices d'Éducation (tests/demo_f2/simulators.TASKS).
ALICE_REWORD = ("Quand les ventes baissent, le loyer et les salaires, eux, tombent toujours. Il y a moins de ventes pour "
                "les payer, donc le bénéfice fond plus vite que les ventes.")
ALICE_CASE = ("La salle paie le même loyer, les mêmes machines et les mêmes coachs avec un quart d'abonnés en moins. Si elle "
              "encaissait 100 et dépensait 80, dont 10 d'entretien lié aux passages, elle encaisse 75 et dépense 77,5 : le "
              "gain de 20 devient une perte de 2,5. Avec un prix baissé d'un quart, elle encaisse aussi 75, mais tout le "
              "monde vient encore et l'entretien ne baisse pas : elle perd 5. Sa marge dépend donc de ce qui fait reculer "
              "les ventes, pas seulement de leur recul.")
# Bruno réutilise une idée lue dans Décrypter (simulators.POINTS), puis se trompe.
BRUNO_CASE = ("On ne peut pas dire dix pour cent d'office : si le client perdu est un gros site, il pesait plus que les autres. "
              "Le chiffre d'affaires baisse de ce que ce client achetait, son nombre de passages fois le prix.")
BRUNO_ERROR = ("La salle perd un quart de ses abonnés, donc son résultat baisse exactement d'un quart : les dépenses "
               "diminuent toujours en même temps que les abonnés.")
BRUNO_UNCONFIRMED = ("Le loyer ne change pas quand des abonnés partent, donc le résultat de la salle recule plus vite que ses "
                     "ventes.")

# J3-E : réponses aux questions de Coach (simulators.COACH_TASKS). Deux décisions
# opposées, une incertitude, un critère fourni, un critère choisi, une copie.
# Alice et Bruno énoncent leur thèse (« j'avais acheté parce que… ») ET ce qui la
# ferait tomber : C11_A et C11_B. L'incertitude et le critère fourni n'énoncent pas
# de thèse : C11_B seule. C'est le moteur qui en tire, ou non, un stade.
ALICE_KEEPS = ("Je garde, pour l'instant. J'avais acheté parce que l'industrie signe des contrats longs. Si ces clients ont fermé "
               "leurs usines, les autres restent liés et mon idée tient. S'ils sont partis chez un concurrent moins cher, elle "
               "tombe, même si le cours remonte demain. Je regarderai donc combien de contrats sont reconduits au prochain "
               "rapport.")
BRUNO_REDUCES = ("Moi, je réduis. J'avais acheté pour des ventes régulières, et perdre autant de clients d'un coup touche exactement "
                 "cela ; ce n'est pas une secousse du cours. Je ne sors pas entièrement, car les contrats publics n'ont pas "
                 "bougé : s'ils reculaient aussi, je vendrais le reste.")
BRUNO_UNDECIDED = ("Je ne tranche pas encore, et je peux dire pourquoi. J'ignore si ces clients payaient plus que la moyenne. S'ils "
                   "pesaient peu, ma raison d'acheter est intacte ; s'ils portaient l'essentiel du bénéfice, elle disparaît. "
                   "Tant que ce détail n'est pas publié, conclure serait deviner.")
BRUNO_WRONG = ("Un cinquième de clients en moins, donc un cinquième de bénéfice en moins, pas plus : les dépenses baissent toujours "
               "autant que les ventes. Je garde.")
CHLOE_GIVEN = ("S'il baisse, c'est que d'autres clients partent aussi, donc ma raison d'avoir acheté tient moins bien.")
CHLOE_UNSURE = "Je ne sais pas."
CHLOE_COPY = "si l'hypothèse tombe, la raison d'acheter n'existe plus, même si l'entreprise reste solide."
# Exercice d'Éducation (EXERCISE_REVENUE) résolu avec une idée lue dans Coach (COACH_POINTS).
BRUNO_FROM_COACH = ("Ça dépend de ce que ce client achetait. S'il commandait deux nettoyages par jour, l'agence perd bien plus d'un "
                    "dixième de ses ventes ; s'il venait une fois par mois, presque rien. Je multiplierais ses passages par son "
                    "tarif avant de répondre.")
THESIS_HELP, COACH_VOLUME_HELP = "la raison d'acheter n'existe plus", "Ce qui compte pour ta décision est ce qu'ils achetaient"

# J3-F : réponses aux questions de Portefeuille (simulators.PORTFOLIO_TASKS).
ALICE_LINKS = ("Orexia et Velunor n'ont pas le même secteur, mais je les ai achetées avec la même attente : que les usines tournent. "
               "Si elles ralentissent deux ans, Orexia perd des abonnements et Velunor vend moins d'électricité. Le fonds ne "
               "me protège pas vraiment, il détient les deux. Kambrel, elle, vend à des gens qui mangent de toute façon : "
               "c'est la ligne qui tiendrait.")
ALICE_SECTORS = ("Velunor est dans l'énergie et Kambrel dans l'alimentation : ce sont deux secteurs différents, donc rien ne peut "
                 "les toucher en même temps.")
BRUNO_LINKS = ("J'ai écrit une phrase par ligne, comme pour choisir un nouvel achat. Orexia a besoin d'usines équipées, Velunor "
               "d'usines qui consomment : les deux phrases disent presque la même chose. Si cette attente est déçue, elles "
               "reculent ensemble, et Kambrel non.")
BRUNO_WEIGHT = ("Si Orexia perd 30 %, je perds environ 16 % du total à cause d'elle seule. Son poids ne rend pas ma thèse fausse, "
                "mais une erreur sur elle me coûte bien plus qu'une erreur sur Kambrel. Je l'accepte, en le sachant.")
CHLOE_FUND = "J'ai un fonds et trois secteurs, donc je suis diversifiée."
CHLOE_REPORT_COPY = "Les lignes qui ne bougent pas comptent autant que les autres."
# J4-A : l'évaluateur simulé rend ici une sortie INCOHÉRENTE (stade attribué alors qu'il
# déclare la réponse fournie par Oryx et aucun travail propre) ; D1B la refuse (R1-D1G).
CHLOE_REFUSED = "Comme tu l'as dit, une partie des dépenses ne bouge pas, donc le résultat recule davantage."
PHRASE_HELP = "Deux phrases qui se ressemblent signalent une attente commune"
FIXED_COSTS_HELP, BIG_CLIENT_HELP = "les coûts fixes restent", "un grand site compte plus qu'un petit"


def _supportive(competency, action, *, contextualized, substantive, mechanism, text, capabilities,
                elicitation="prompted", strength="medium", support=None):
    return {"support": support, "competency_code": competency, "action": action, "elicitation_mode": elicitation,
            "polarity": "supportive", "evidence_strength": strength, "contradiction_scope": None, "error_type": None,
            "stage_basis": {"contextualized_use": contextualized,
                            "substantive_selection_adaptation_interpretation": substantive,
                            "semantic_mechanism_explained": mechanism, "cognitive_discrimination": True},
            "observation_text": text, "capabilities": capabilities}


# capabilities : code -> indices « include » démontrés (core/pedagogy/taxonomy_v1.py).
JUDGEMENTS = {
    ALICE["business"]: _supportive(
        "C4", "connect", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Relie ce que les usines achètent et pourquoi elles paient au calcul du chiffre d'affaires.",
        capabilities={"C4_A": [0, 1, 2], "C4_B": [0, 1]}),
    ALICE["chiffres"]: {
        "competency_code": "C7", "action": "interpret", "elicitation_mode": "prompted", "polarity": "contradictory",
        "evidence_strength": "medium", "contradiction_scope": "comprehension", "error_type": "conceptual",
        "stage_basis": None, "capabilities": {"C7_A": [0]},
        "observation_text": "Assimile la marge opérationnelle à du cash encaissé."},
    ALICE["valorisation"]: _supportive(
        "C4", "explain", contextualized=True, substantive=True, mechanism=True, elicitation="spontaneous",
        text="Reformule le lien entre usines abonnées, prix par site et chiffre d'affaires.",
        capabilities={"C4_A": [1, 2], "C4_B": [0, 1]}),
    BRUNO["business"]: _supportive(
        "C4", "explain", contextualized=False, substantive=False, mechanism=True,
        text="Explique ce qui est vendu, à qui, et pourquoi le client accepte de payer.",
        capabilities={"C4_A": [0, 1, 2]}),
    BRUNO["chiffres"]: _supportive(
        "C6", "interpret", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Explique la marge par la structure de coûts et anticipe l'effet d'une baisse d'activité.",
        capabilities={"C6_B": [0], "C6_C": [0, 1]}),
    BRUNO["valorisation"]: _supportive(
        "C4", "explain", contextualized=False, substantive=False, mechanism=True, elicitation="spontaneous",
        text="Exprime le chiffre d'affaires comme un volume d'abonnés multiplié par un prix.",
        capabilities={"C4_B": [0, 1]}),
    ALICE_REWORD: _supportive(
        "C6", "explain", contextualized=False, substantive=False, mechanism=True,
        text="Explique avec ses mots pourquoi des dépenses inchangées amplifient le recul du résultat.",
        capabilities={"C6_C": [0, 1]}, support=("guided", FIXED_COSTS_HELP)),
    ALICE_CASE: _supportive(
        "C6", "interpret", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Chiffre l'effet des coûts fixes sur une salle de sport et compare une baisse de volume à une baisse de prix.",
        capabilities={"C6_B": [0], "C6_C": [0, 1]}, support=("hinted", FIXED_COSTS_HELP)),
    BRUNO_CASE: _supportive(
        "C4", "interpret", contextualized=True, substantive=True, mechanism=True,
        text="Relie la perte d'un client à son poids, à ses volumes et au prix dans le chiffre d'affaires.",
        capabilities={"C4_B": [0, 1]}, support=("guided", BIG_CLIENT_HELP)),
    BRUNO_ERROR: {
        "competency_code": "C6", "action": "interpret", "elicitation_mode": "prompted", "polarity": "contradictory",
        "evidence_strength": "medium", "contradiction_scope": "application", "error_type": "conceptual",
        "stage_basis": None, "capabilities": {"C6_C": [0]},
        "observation_text": "Suppose que toutes les dépenses suivent l'activité."},
    ALICE_KEEPS: _supportive(
        "C11", "hypothesize", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Choisit elle-même l'hypothèse qui porte sa thèse, dit ce qui la ferait tomber et l'indice à surveiller.",
        capabilities={"C11_A": [0, 1], "C11_B": [0, 1], "C11_C": [0, 1]}),
    BRUNO_REDUCES: _supportive(
        "C11", "connect", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Relie la perte de clients à sa raison d'acheter et fixe ce qui le ferait sortir entièrement.",
        capabilities={"C11_A": [0, 1], "C11_B": [0, 1], "C11_C": [0, 1]}, support=("guided", THESIS_HELP)),
    BRUNO_UNDECIDED: _supportive(
        "C11", "hypothesize", contextualized=True, substantive=True, mechanism=True,
        text="Explique quelle information manque, pourquoi elle est décisive et ce qu'elle changerait.",
        capabilities={"C11_B": [0, 1]}, support=("hinted", THESIS_HELP)),
    CHLOE_GIVEN: _supportive(
        "C11", "explain", contextualized=True, substantive=False, mechanism=True,
        text="Explique l'effet d'un critère fourni par Oryx sur sa raison d'acheter.",
        capabilities={"C11_B": [0]}),
    BRUNO_WRONG: {
        "competency_code": "C6", "action": "interpret", "elicitation_mode": "prompted", "polarity": "contradictory",
        "evidence_strength": "medium", "contradiction_scope": "application", "error_type": "conceptual",
        "stage_basis": None, "capabilities": {"C6_C": [0]},
        "observation_text": "Suppose que les dépenses baissent toujours autant que les ventes."},
    BRUNO_FROM_COACH: _supportive(
        "C4", "interpret", contextualized=True, substantive=True, mechanism=True,
        text="Estime la perte de ventes par ce que le client achetait plutôt que par le nombre de clients.",
        capabilities={"C4_B": [0, 1]}, support=("guided", COACH_VOLUME_HELP)),
    ALICE_LINKS: _supportive(
        "C12", "connect", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Relie deux lignes de secteurs différents à une même attente et suit un scénario sur les quatre lignes.",
        capabilities={"C12_A": [1], "C12_B": [0, 1], "C12_C": [0, 1]}),
    ALICE_SECTORS: {
        "competency_code": "C12", "action": "interpret", "elicitation_mode": "prompted", "polarity": "contradictory",
        "evidence_strength": "medium", "contradiction_scope": "application", "error_type": "conceptual",
        "stage_basis": None, "capabilities": {"C12_B": [1]},
        "observation_text": "Conclut de secteurs différents à l'absence de tout risque commun."},
    BRUNO_LINKS: _supportive(
        "C12", "connect", contextualized=True, substantive=True, mechanism=True,
        text="Applique une méthode reçue à ses propres lignes et en tire celles qui reculeraient ensemble.",
        capabilities={"C12_B": [0, 1], "C12_C": [0, 1]}, support=("guided", PHRASE_HELP)),
    BRUNO_WEIGHT: _supportive(
        "C3", "interpret", contextualized=True, substantive=True, mechanism=True,
        text="Chiffre ce qu'un poids dominant fait subir à l'ensemble sans le confondre avec la solidité de la thèse.",
        capabilities={"C3_A": [0, 1], "C3_C": [0]}),
    CHLOE_FUND: {
        "competency_code": "C3", "action": "interpret", "elicitation_mode": "prompted", "polarity": "contradictory",
        "evidence_strength": "medium", "contradiction_scope": "comprehension", "error_type": "conceptual",
        "stage_basis": None, "capabilities": {"C3_B": [0]},
        "observation_text": "Tient un fonds et le nombre de secteurs pour une diversification."},
    CHLOE_REFUSED: _supportive(
        "C6", "explain", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Attribue un stade à une réponse déclarée fournie par Oryx.",
        capabilities={"C6_C": [0, 1]}, support=("answer_given", FIXED_COSTS_HELP)),
    BRUNO_UNCONFIRMED: _supportive(  # jamais atteint : l'événement est exclu avant l'évaluateur
        "C6", "interpret", contextualized=True, substantive=True, mechanism=True, strength="strong",
        text="Applique l'effet des coûts fixes à la salle de sport.", capabilities={"C6_C": [0, 1]}),
}
COPIED_TEXT = "Reprend mot pour mot l'explication fournie par Oryx."
_CAPABILITIES = {**{j["observation_text"]: j["capabilities"] for j in JUDGEMENTS.values()}, COPIED_TEXT: {}}


def _holding(text, contribution, supports) -> str | None:
    """Première aide disponible avant la contribution qui contient ce texte."""
    return next((token for token in contribution["support_before"] if text in supports[token]), None)


def _copied_competency(text) -> str:
    if any(text in explained for _, explained in list(PORTFOLIO_POINTS.values())[2:]):
        return "C12"
    if text in HELP_ON_MOAT or text in COACH_POINTS["Moteur de revenus"][1]:
        return "C4"
    return "C11" if text in POINTS["Risques, hypothèses critiques & falsifiabilité"][1] else "C6"


def _d1b(data) -> dict:
    payload = data["evaluation_input"]
    supports = {s["support_token"]: s["visible_content"] for s in payload["support_catalog"]}
    observations = []
    for contribution in payload["contributions"]:
        token, support = contribution["contribution_token"], _holding(contribution["text"], contribution, supports)
        copied, level = support is not None, "none"
        own_work = not copied and contribution["text"] != CHLOE_REFUSED
        if copied:
            level = "answer_given"
            judgement = {"competency_code": _copied_competency(contribution["text"]), "action": "explain",
                         "elicitation_mode": "prompted",
                         "polarity": "supportive", "evidence_strength": "weak", "contradiction_scope": None,
                         "error_type": None, "observation_text": COPIED_TEXT,
                         "stage_basis": {"contextualized_use": False,
                                         "substantive_selection_adaptation_interpretation": False,
                                         "semantic_mechanism_explained": False, "cognitive_discrimination": False}}
        elif contribution["text"] in JUDGEMENTS:
            judgement = JUDGEMENTS[contribution["text"]]
            if judgement.get("support"):
                used, extract = judgement["support"]
                support = _holding(extract, contribution, supports)
                level = "none" if support is None else used
        else:
            continue
        judgement = {k: v for k, v in judgement.items() if k not in ("action", "capabilities", "support")} | {
            "primary_user_action": {"action": judgement["action"], "contribution_token": token}}
        observations.append({
            **judgement, "observation_token": f"observation_{len(observations) + 1}",
            "observation_role": "primary", "task_kind": None, "contributive_user_actions": [],
            "support_level": level, "source_contribution_tokens": [token],
            "residual_cognitive_work": {
                "operations_left_to_user": [] if not own_work else ["Construire le raisonnement énoncé."],
                "materially_used_support_refs": [] if support is None else [
                    {"support_token": support, "contribution_token": token}],
                "summary": "Aucun travail propre." if copied else "Raisonnement formulé par l'utilisateur."}})
    return {"observations": observations}


def _d1d(data) -> dict:
    codes = {c["capability_token"]: c["capability_code"] for c in data["capability_reference"]}
    mappings = []
    for observation in data["observations"]:
        shown = _CAPABILITIES[observation["observation_text"]]
        mappings.append({"observation_token": observation["observation_token"], "capability_assessments": [
            {"capability_token": token, "definition_satisfied": codes[token] in shown,
             "matched_include_indices": shown.get(codes[token], []), "matched_exclude_indices": [],
             "boundary_status": "clear" if codes[token] in shown else "insufficient_specificity"}
            for token in observation["candidate_capability_tokens"]]})
    return {"mappings": mappings}


class SimulatedEvaluator:
    """Interface de core.evaluation_provider.AnthropicEvaluationProvider."""

    model_id = MODEL_ID

    def __init__(self):
        self.calls = 0

    def complete(self, request: EvaluatorRequest) -> str:
        self.calls += 1
        answer = {D1B_SYSTEM: _d1b, COACH_SYSTEM_PROMPT_V3: _d1b, PORTFOLIO_SYSTEM_PROMPT_V3: _d1b,
                  D1D_SYSTEM: _d1d}.get(request.system)
        if answer is None:
            raise ProviderError("prompt inconnu du fournisseur simulé")
        return json.dumps(answer(json.loads(request.user)), ensure_ascii=False)
