"""Protocole de tâche d'Éducation (J3-D3), de Coach (J3-E) et de Portefeuille (J3-F) — module PUR, INACTIF PAR DÉFAUT.

Distingue une conversation d'une tâche pédagogique sans jamais interpréter le
message de l'utilisateur : le générateur signale, par un marqueur privé, qu'il
pose une tâche ou qu'il la clôt. Le serveur retire le marqueur, sépare
l'explication de l'énoncé et ne garde que cette segmentation. Le marqueur
n'est ni un jugement ni une preuve ; il n'est jamais affiché ni transmis à
l'évaluateur (core/education_cognitive_runtime.py).

Un marqueur ambigu (plusieurs, inconnu, énoncé vide) ne segmente rien : la
réponse est affichée, aucune tâche n'est ouverte ni close.

Marqueurs, séparation et refus sont communs. Seul le texte donné au générateur
change : Éducation pose des exercices ; Coach, lui, demande de construire une
décision (COACH_PROTOCOL), ce qu'il distingue de sa question finale habituelle,
qui oriente seulement la conversation ; Portefeuille pose UNE question légère,
facultative, sur ce que son rapport n'a pas nommé (PORTFOLIO_PROTOCOL).
"""
import re
from dataclasses import dataclass

from core.authz_f2.decryptage_candidate import ResponseUnusable, validate_response
from core.education_task import TASK_DONE, TASK_NEW, TASK_NONE

PROTOCOL_VERSION = "education-task-protocol-v1"
MARKER_RE = re.compile(r"<!--\s*ORYX_TASK:([a-z_]+)\s*-->")

PROTOCOL = """SUIVI DES EXERCICES (interne : ne jamais le citer)

Ce suivi ne change ni ton rôle, ni le contenu de ta réponse. N'impose jamais d'exercice.
- Si tu poses un exercice précis auquel l'utilisateur doit répondre avec son propre raisonnement (reformuler une idée, traiter un cas nouveau), écris <!--ORYX_TASK:new--> seul sur une ligne, juste avant l'énoncé. L'énoncé termine ta réponse : toute explication vient avant le marqueur.
- Quand un exercice en cours est terminé ou abandonné, écris <!--ORYX_TASK:done--> seul sur la dernière ligne.
- Dans tous les autres cas (réponse à une question, indice sur l'exercice en cours, simple invitation à continuer), n'écris aucun marqueur.
- Jamais plus d'un marqueur par réponse."""


COACH_PROTOCOL = """SUIVI DES RAISONNEMENTS (interne : ne jamais le citer)

Ce suivi ne change ni ton rôle, ni le contenu de ta réponse. N'impose jamais cette étape : si l'utilisateur demande une information ou un cadre, donne-le.
- Si tu demandes à l'utilisateur de construire lui-même une partie de sa décision (ses critères, un arbitrage, ce qui le ferait changer d'avis), écris <!--ORYX_TASK:new--> seul sur une ligne, juste avant cette question. La question termine ta réponse : faits, chiffres et explications viennent avant le marqueur.
- Cette question ne suggère ni conclusion, ni critère attendu : tout critère que tu cites sera considéré comme venant de toi.
- Quand l'utilisateur a répondu à cette question, ou l'abandonne, écris <!--ORYX_TASK:done--> seul sur la dernière ligne de ta réponse.
- Dans tous les autres cas (information, précision sur la question en cours, question finale qui propose seulement la suite), n'écris aucun marqueur.
- Jamais plus d'un marqueur par réponse."""


PORTFOLIO_PROTOCOL = """SUIVI DES RAISONNEMENTS (interne : ne jamais le citer)

Ce suivi ne change ni ton rôle, ni les faits. L'utilisateur peut ne pas répondre : le rapport doit se suffire.
- Après un rapport, tu peux poser UNE question légère, tirée de CE portefeuille (une hypothèse que partagent plusieurs lignes, l'effet d'un scénario sur l'ensemble, le rôle d'une ligne). Écris <!--ORYX_TASK:new--> seul sur une ligne, juste avant elle. La question termine ta réponse : faits et explications viennent avant le marqueur. Jamais de questionnaire.
- Cette question ne contient ni la réponse, ni un indice. Si elle porte sur une hypothèse commune ou un effet indirect, le rapport dit qu'il y a là quelque chose à chercher, sans le nommer. Si l'utilisateur te demande directement cette analyse, donne-la et ne pose pas la question correspondante.
- Quand l'utilisateur a répondu à la question, ou l'abandonne, réagis à son raisonnement puis écris <!--ORYX_TASK:done--> seul sur la dernière ligne.
- Dans tous les autres cas (information, précision sur la question en cours), n'écris aucun marqueur.
- Jamais plus d'un marqueur par réponse."""


@dataclass(frozen=True, slots=True, repr=False)
class TaskReply:
    """text : exactement ce que l'interface affichera ; offset : début de
    l'énoncé dans text (« new » seulement)."""
    text: str
    state: str
    offset: object

    def __repr__(self) -> str:
        return f"TaskReply(state={self.state!r})"

    __str__ = __repr__


def with_protocol(system_prompt: str, protocol: str = PROTOCOL) -> str:
    return f"{system_prompt}\n\n{protocol}"


def with_opening(opening: str, reply: TaskReply) -> TaskReply:
    """Texte écrit par le serveur (faits), placé avant celui du générateur."""
    offset = reply.offset if reply.offset is None else reply.offset + len(opening)
    return TaskReply(opening + reply.text, reply.state, offset)


def split_reply(raw) -> TaskReply:
    """Réponse brute du transport -> TaskReply. Mêmes refus que
    validate_response (ResponseUnusable) : un marqueur résiduel n'est jamais
    affiché."""
    blocks = [b for b in raw["content"] if type(b) is dict and b.get("type") == "text"] \
        if type(raw) is dict and type(raw.get("content")) is list else []
    if len(blocks) != 1 or type(blocks[0].get("text")) is not str:
        raise ResponseUnusable("un seul bloc texte attendu")
    text = blocks[0]["text"]
    markers = list(MARKER_RE.finditer(text))
    state, offset, visible = TASK_NONE, None, MARKER_RE.sub("", text)
    if len(markers) == 1:
        before, after = text[:markers[0].start()].strip(), text[markers[0].end():].strip()
        if markers[0].group(1) == TASK_NEW and after:
            state, visible = TASK_NEW, f"{before}\n\n{after}" if before else after
            offset = len(visible) - len(after)
        elif markers[0].group(1) == TASK_DONE:
            state = TASK_DONE
    if markers:
        visible = visible.strip()
    shown = validate_response({**raw, "content": [{"type": "text", "text": visible}]}).visible_text
    if "ORYX_TASK" in shown or (state == TASK_NEW and shown != visible):
        raise ResponseUnusable("marqueur privé résiduel dans le texte visible")
    return TaskReply(shown, state, offset)
