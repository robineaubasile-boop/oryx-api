"""Une attente d'accompagnement peut-elle être satisfaite avec les composants disponibles ?

Le pilote réel l'a montré : une annotation peut exiger un appui que le planificateur ne reçoit JAMAIS (T-Q-13
et T-Q-14, avant l'ouverture des acquis voisins). Le modèle est alors noté sur un choix qu'il ne peut pas faire.

Pour chaque sujet admis par l'annotation (chaque compétence cible, chaque capacité seule, puis toutes), la
vraie chaîne construit le catalogue ; on regarde ce qu'il contient. Aucun modèle, aucun jugement du plan.

  always      satisfaisable quel que soit le sujet admis
  sometimes   satisfaisable pour certains sujets admis seulement : l'échec peut venir du sujet, pas du plan
  never       impossible : l'annotation ou le composant est en défaut, jamais le modèle
"""
import json

from core.pedagogical_guidance import GuidanceBackends, prepare_guidance_from
from tests.qualification_j4b import corpus, oracle
from tests.qualification_j4b.runner import _Reads

ALWAYS, SOMETIMES, NEVER = "always", "sometimes", "never"
EXPECTATIONS = ("assumptions", "bridges")


def subjects(item: dict) -> list:
    """Sujets admis par l'annotation : [(compétence cible, capacités)]."""
    ref, found = item["reference"]["focus"], []
    for code in ref["target"] if ref["status"][0] == "resolved" else ():
        accepted = [c for c in ref["capabilities_any"] if c.split("_")[0] == code]
        found += [(code, (c,)) for c in accepted] or [(code, ())]
        if len(accepted) > 1:
            found.append((code, tuple(accepted)))
    return found


def catalogue(item: dict, code: str, capabilities: tuple, profiles: dict) -> list:
    """Compétences du catalogue que le classificateur de support recevrait pour ce sujet."""
    received = {}

    class Backend:
        def __init__(self, kind, answer):
            self._kind, self._answer = kind, answer

        def complete(self, *, system_prompt, user_message):
            received[self._kind] = json.loads(user_message)
            return json.dumps(self._answer(user_message), ensure_ascii=False)

    prepare_guidance_from(
        _Reads(profiles[item["profile"]]), user_id="u", message=item["message"],
        context_turns=tuple(tuple(t) for t in item["context_turns"]), backends=GuidanceBackends(
            task=Backend("task", lambda _: oracle.task(item)),
            focus=Backend("focus", lambda _: oracle.focus(item, target_code=code, capabilities=capabilities)),
            support=Backend("support", lambda user: oracle.support(item, user))))
    return received["support"]["catalogue"]["competencies"]


def _codes(entries) -> set:
    return {c["capability_token"].split("@")[0] for c in entries}


def reach(item: dict, *, profiles: dict | None = None, neighbours: bool = True) -> dict:
    """{attente: always | sometimes | never} pour les seules attentes exigées par l'annotation.
    neighbours=False : ce qu'un catalogue sans acquis voisins permettait (situation du pilote réel)."""
    ref = item["reference"]["support"]
    if ref is None:
        return {}
    profiles, seen = profiles or corpus.read("profiles.json")["profiles"], {}
    for code, capabilities in subjects(item):
        entries = catalogue(item, code, capabilities, profiles)
        usable = _codes(c for e in entries for c in e.get("capabilities", ()) if c["safe_stages"])
        if neighbours:
            usable |= _codes(c for e in entries for c in e.get("acquired_neighbours", ()))
        offered = {"assumptions": usable, "bridges": _codes(c for e in entries for c in e.get("capabilities", ()))}
        for name in EXPECTATIONS:
            if ref[name]["required_any"]:
                seen.setdefault(name, []).append(bool(offered[name] & set(ref[name]["required_any"])))
    return {name: ALWAYS if all(hits) else SOMETIMES if any(hits) else NEVER for name, hits in seen.items()}


def report(items: list, **options) -> dict:
    """{always | sometimes | never : [cas/attente]}."""
    found = {ALWAYS: [], SOMETIMES: [], NEVER: []}
    for item in items:
        for name, state in reach(item, **options).items():
            found[state].append(f"{item['id']}/{name}")
    return found
