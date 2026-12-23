"""Protocole de tâche d'Éducation (J3-D3) — module PUR, INACTIF PAR DÉFAUT.

Distingue une conversation d'une tâche pédagogique sans jamais interpréter le
message de l'utilisateur : le générateur signale, par un marqueur privé, qu'il
pose une tâche ou qu'il la clôt. Le serveur retire le marqueur, sépare
l'explication de l'énoncé et ne garde que cette segmentation. Le marqueur
n'est ni un jugement ni une preuve ; il n'est jamais affiché ni transmis à
l'évaluateur (core/education_cognitive_runtime.py).

Un marqueur ambigu (plusieurs, inconnu, énoncé vide) ne segmente rien : la
réponse est affichée, aucune tâche n'est ouverte ni close.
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


def with_protocol(system_prompt: str) -> str:
    return f"{system_prompt}\n\n{PROTOCOL}"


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
