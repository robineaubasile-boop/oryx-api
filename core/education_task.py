"""Vocabulaire PUR d'une tâche Éducation (J3-D3) : ce que la réponse d'Oryx fait
de la tâche en cours. Segmentation seulement : ni preuve, ni jugement."""
TASK_NEW, TASK_DONE, TASK_NONE = "new", "done", "none"
TASK_STATES = (TASK_NEW, TASK_DONE, TASK_NONE)


def valid_task(response: str, state: str, offset) -> bool:
    """offset : début de l'énoncé dans la réponse visible (« new » seulement)."""
    if state != TASK_NEW:
        return state in TASK_STATES and offset is None
    return type(offset) is int and 0 <= offset < len(response) and bool(response[offset:].strip())
