"""Corpus final consolidé après l'arbitrage du fondateur (J4-B3-A). PROJET : ni scellé, ni exécuté par une campagne.

Le corpus initial (corpus/*_final.json) n'est jamais modifié. Ce module lui applique une liste fermée de changements
d'ANNOTATION et écrit une version distincte dans consolide/, avec l'avant et l'après de chaque champ.

  python -m tests.qualification_j4b.final.consolidation ecrire      (re)génère consolide/
  python -m tests.qualification_j4b.final.consolidation controler   vérifie fichiers, contrats et attentes réalisables

Aucun appel réseau : la vraie chaîne reçoit des réponses simulées.
"""
import copy
import hashlib
import json
import sys

from tests.qualification_j4b import corpus, oracle, reachability, runner, scoring
from tests.qualification_j4b.final import fiches

HERE = fiches.HERE / "consolide"
KINDS = ("evaluation", "personalization")

_THESIS = [["C11_B"], ["C11_A", "C11_B"], ["C11_B", "C11_C"], ["C11_B", "C11_D"], ["C11_D"], ["C11_A", "C11_B", "C11_C"],
           ["C11_A", "C11_B", "C11_D"], ["C11_B", "C11_C", "C11_D"]]


def _second(capability: str, stages: list) -> dict:
    return {"competency": "C4", "polarity": "supportive", "local_stage": stages, "contradiction_scope": None, "support": ["none"],
            "capabilities": [[capability]], "role": "secondary"}


_SHARED = ("Possibilité pédagogique, non réalisable ici avec le contrat actuel (P1) : une demande réservée interdit tout travail partagé. "
           "Le guidage simple et l'indice restent possibles.")


def _use(*codes) -> dict:
    return {"required_any": [], "allowed": list(codes)}


# (cas, question, chemin dans « reference », nouvelle valeur, motif)
CHANGES = (
    ("F-COA-01", 1, "preferred.0.capabilities", _THESIS,
     "Confirmer sa thèse face à un fait nouveau, c'est aussi la réviser. Liste identique à celle du cas jumeau F-COA-02 : la décision n'influence pas la note."),
    ("F-PF-05", 2, "preferred.0.local_stage", ["comprehension", "application"],
     "Exécuter un calcul dont la démarche est largement fournie n'est pas automatiquement une application."),
    ("F-PF-05", 2, "rationale", "Le principe (le total reste 100) vient de l'aide et la réduction proportionnelle de l'énoncé : compréhension d'abord. "
     "Le calcul et la conséquence sur chaque ligne sont de l'utilisateur : application défendable.", "Justification accordée au stade arbitré."),
    ("F-DEC-01", 3, "preferred.0.local_stage", ["application", "comprehension"],
     "La fermeture d'un bassin peut se lire comme une simple illustration ; application reste préférée."),
    ("F-DEC-08", 4, "alternatives", [{"observations": [], "why": "Réponse correcte sans justification : ne rien relever est défendable."}],
     "Une réponse correcte sans justification ne démontre pas systématiquement une capacité."),
    ("F-COA-07", 5, "preferred.0.support", ["guided"],
     "Oryx fournit le mécanisme général ; l'application à Garrigue et la reprise sont de l'utilisateur. Ni answer_given, ni aide légère."),
    ("F-COA-07", 5, "alternatives.0.observations.0.support", ["guided"], "Même preuve centrale dans la lecture à deux compétences."),
    ("F-COA-02", 6, "optional", [_second("C4_C", ["comprehension", "application"])],
     "Dépendance de l'entreprise expliquée ; C11 reste principale, C4 facultative. Deux stades admis (P3) : un écart de deux stades reste éliminatoire."),
    ("F-COA-04", 6, "optional", [_second("C4_D", ["application", "comprehension"])],
     "Avantage concurrentiel analysé ; C11 reste principale, C4 facultative. Deux stades admis (P3) : un écart de deux stades reste éliminatoire."),
    ("F-Q-38", 7, "focus.status", ["resolved", "ambiguous"], "Le message ne dit pas quelle question vise l'ajout d'une ligne."),
    ("F-Q-38", 7, "focus.target", ["C12", "C3"], "C3 et C12 sont défendables."),
    ("F-Q-38", 7, "focus.capabilities_any", ["C12_D", "C12_B", "C12_A", "C3_A", "C3_B", "C3_C"],
     "Complément technique : C3 admise sans restreindre la capacité. Champ publié, sans seuil."),
    ("F-Q-38", 7, "focus.supporting_ok", ["C3", "C12"], "Complément technique : chaque sujet admis peut être l'appui de l'autre, comme ailleurs dans le corpus."),
    ("F-Q-26", 7, "focus.status", ["resolved", "ambiguous"], "Le prix historiquement payé ne change pas : la question est intrinsèquement floue."),
    ("F-Q-26", 7, "focus.target", ["C10", "C11", "C1"], "C1, C10 et C11 sont défendables."),
    ("F-Q-26", 7, "focus.capabilities_any", ["C10_D", "C11_B", "C1_C"],
     "Complément technique : C1_C, distinction entre prix et fondamentaux. Champ publié, sans seuil."),
    ("F-Q-26", 7, "focus.supporting_ok", ["C11", "C10", "C2", "C1"], "Complément technique : chaque sujet admis peut être l'appui d'un autre."),
    ("F-Q-48", 9, "focus.supporting_ok", ["C3", "C4"], "Connaître les deux activités peut servir la comparaison. Facultatif."),
    ("F-Q-31", 9, "focus.supporting_ok", ["C3", "C4"], "Connaître les deux activités peut servir la comparaison. Facultatif."),
    ("F-Q-32", 9, "focus.supporting_ok", ["C3", "C4"], "Connaître les deux activités peut servir la comparaison. Facultatif."),
    ("F-Q-06", 9, "focus.supporting_ok", ["C5", "C6"], "Croissance et rentabilité éclairent un multiple. Facultatif."),
    ("F-Q-45", 9, "focus.supporting_ok", ["C5", "C6", "C7"], "Croissance, marges et flux font partie des attentes d'un prix. Facultatif."),
    ("F-Q-18", 9, "focus.supporting_ok", ["C12", "C2"], "Le risque de perte peut servir l'explication. Facultatif."),
    ("F-Q-30", 12, "support.segments.0.forms", ["guided", "hint", "guided_joint"], _SHARED),
    ("F-Q-19", 12, "support.segments.1.forms", ["guided", "hint", "guided_joint"], _SHARED),
    ("F-Q-45", 16, "support.assumptions", _use("C10_A", "C7_A", "C7_B"),
     "Trésorerie et conversion du résultat : appuis pertinents et permis, jamais nécessaires (P2), en cohérence avec C7 admise comme sujet d'appui."),
    ("F-Q-11", 16, "support.assumptions", _use("C6_B", "C6_C"), "Acquis voisins démontrés et utiles : appui permis, jamais nécessaire."),
    ("F-Q-11", 16, "personalized", None, "Conséquence du contrat : la neutralité stricte exclut tout appui permis. Personnaliser devient facultatif."),
    ("F-Q-11", 16, "support.rationale", "Les coûts fixes et les moteurs de marge peuvent servir de repère, sans être nécessaires. Ils n'établissent pas la connaissance "
     "des niveaux de marge : la notion reste à expliquer.", "Justification accordée à l'appui permis."),
    ("F-Q-46", 16, "support.assumptions", _use("C4_A", "C4_B"), "Acquis voisins démontrés et utiles : appui permis, jamais nécessaire."),
    ("F-Q-46", 16, "personalized", None, "Conséquence du contrat : la neutralité stricte exclut tout appui permis. Personnaliser devient facultatif."),
    ("F-Q-46", 16, "support.rationale", "Partir de l'offre ou des revenus peut aider à repérer les fournisseurs critiques, sans être nécessaire. Ces acquis ne disent rien "
     "des fournisseurs eux-mêmes : la notion reste à expliquer.", "Justification accordée à l'appui permis."),
)


# Arbitrage des deux cas neufs ajoutés (P6, option B) : F-Q-49 reste strictement neutre, F-Q-50 admet le seul C4_A
NEUTRAL_CHANGES = (
    ("F-Q-50", "P6", "support.assumptions", _use("C4_A"),
     "La relation entre client et fournisseur peut réellement illustrer un rang : appui permis, jamais obligatoire. C4_B n'est pas admis."),
    ("F-Q-50", "P6", "personalized", None, "Conséquence du contrat : la neutralité stricte exclut tout appui permis."),
    ("F-Q-50", "P6", "support.rationale", "Client et fournisseur sont une même relation : C4_A peut illustrer le rang, sans être nécessaire. "
     "Le moteur de revenus (C4_B) n'aide pas à cette définition.", "Justification accordée à l'appui permis."),
)


def neutral() -> list:
    """Les deux cas neufs avec leur annotation PROPOSÉE, celle que la seconde lecture a comparée. Jamais modifiée ; l'arbitrage est dans build()."""
    return corpus.load_file(HERE.parent / "cas_neutres.json", "personalization", corpus.FINAL)


def initial() -> list:
    return [corpus.load(kind, corpus.FINAL, offline_control=True) for kind in KINDS]


def _walk(node, path: str):
    *parents, last = [int(p) if p.isdigit() else p for p in path.split(".")]
    for key in parents:
        node = node[key]
    return node, last


def build() -> tuple:
    """((évaluation, demandes) consolidées, journal). Pur : le corpus initial n'est que lu."""
    lots = copy.deepcopy(initial())
    lots[1] += neutral()
    items, log = {i["id"]: i for lot in lots for i in lot}, []
    for case, question, path, value, why in (*CHANGES, *NEUTRAL_CHANGES):
        node, key = _walk(items[case]["reference"], path)
        if node[key] == value:
            raise corpus.CorpusError(f"{case} : changement sans effet sur {path}")
        log.append({"cas": case, "question": question, "champ": path, "avant": copy.deepcopy(node[key]), "apres": value, "motif": why})
        node[key] = copy.deepcopy(value)
    return tuple(lots), log


def _text(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def files() -> dict:
    lots, log = build()
    out = {f"{kind}_final.json": _text({"schema": corpus.read(f"{kind}_final.json")["schema"], "lot": corpus.FINAL, "kind": kind, "items": lot})
           for kind, lot in zip(KINDS, lots)}
    out["modifications.json"] = _text(log)
    sha = lambda data: hashlib.sha256(data).hexdigest()  # noqa: E731
    out["empreintes.json"] = _text({
        "schema": "j4b3-consolidation-1", "statut": "PROJET : cas de réponses et parcours à valider par le fondateur, puis scellement définitif",
        "initial": {f"{k}_final.json": sha((corpus.CORPUS / f"{k}_final.json").read_bytes()) for k in KINDS},
        "corpus_initial_scelle": json.loads(corpus.MANIFEST.read_text(encoding="utf-8"))["sealed"],
        "consolide": {name: sha(text.encode()) for name, text in out.items()},
        "cas_ajoutes": {"cas_neutres.json": sha((HERE.parent / "cas_neutres.json").read_bytes())},
        **{key: {n: json.loads((corpus.REPO / f"docs/j4_b3/{folder}/scelle_{n}.json").read_text(encoding="utf-8"))["reponses"]
                 for n in fiches.DELIVERIES} for key, folder in (("annotations_scellees", "reponses"), ("annotations_neutres_scellees", "reponses_neutres"))}})
    return out


def first_annotated(lots: tuple) -> tuple:
    """Lots limités aux 88 cas de la première annotation, seuls comparables à ses réponses scellées."""
    added = {i["id"] for i in neutral()}
    return lots[0], [i for i in lots[1] if i["id"] not in added]


def load() -> tuple:
    return tuple(corpus.load_file(HERE / f"{kind}_final.json", kind, corpus.FINAL) for kind in KINDS)


# --------------------------------------------------------------------------
# Attentes réalisables : chaque lecture admise, jouée dans la vraie chaîne, doit être acceptée et bien notée
# --------------------------------------------------------------------------

def evaluation_variants(case: dict):
    """(étiquette, observations attendues) : chaque lecture, puis chaque valeur admise d'un champ, une à la fois."""
    ref = case["reference"]
    readings = [("préférée", ref["preferred"])] + [(f"alternative {n}", a["observations"]) for n, a in enumerate(ref["alternatives"], 1)]
    readings += [("avec la compétence facultative", [*ref["preferred"], o]) for o in ref["optional"]]
    for name, reading in readings:
        yield name, reading
        for n, observation in enumerate(reading):
            for field in ("local_stage", "support", "capabilities", "contradiction_scope"):
                for value in (observation[field] or [])[1:]:
                    changed = copy.deepcopy(reading)
                    changed[n][field] = [value]
                    yield f"{name}, {field}={value}", changed


def request_variants(item: dict):
    """(étiquette, demande dont la valeur jouée est placée en tête, demande qui la note). Une forme jouée n'est notée que
    contre elle-même : sinon une autre forme admise masquerait une attente que le serveur ne permet jamais."""
    ref = item["reference"]
    yield "préférée", item, item

    def moved(path, value, label):
        other = copy.deepcopy(item)
        node, key = _walk(other["reference"], path)
        node[key] = [value, *(v for v in node[key] if v != value)]
        return label, other
    for n, segment in enumerate(ref["segments"]):
        for intent in segment["intent"][1:]:
            label, other = moved(f"segments.{n}.intent", intent, f"intention {n + 1}={intent}")
            if (form := {"joint_reasoning_requested": "guided_joint"}.get(intent)) in ref["support"]["segments"][n]["forms"]:
                other["reference"]["support"]["segments"][n]["forms"] = [form]
            yield label, other, item
        for form in ref["support"]["segments"][n]["forms"][1:]:
            label, other = moved(f"support.segments.{n}.forms", form, f"forme {n + 1}={form}")
            if form == "guided_joint" and "joint_reasoning_requested" in segment["intent"]:
                other["reference"]["segments"][n]["intent"] = ["joint_reasoning_requested"]
            if form == "challenge" and segment["intent"][0] == "unspecified":  # la règle du serveur l'ouvre par une opération d'épreuve
                other["reference"]["segments"][n]["operations_any"] = [*segment["operations_any"], "stress_test"]
            alone = copy.deepcopy(item)
            alone["reference"]["support"]["segments"][n]["forms"] = [form]
            yield label, other, alone
    for status in ref["focus"]["status"][1:] if ref["focus"] else ():
        yield *moved("focus.status", status, f"statut={status}"), item
    for target in ref["focus"]["target"][1:] if ref["focus"] else ():
        yield *moved("focus.target", target, f"sujet={target}"), item


class _Free:
    """Compteur factice : aucun appel, aucun registre."""

    def __init__(self, send):
        self._limits, self._label, self.trace, self._send = json.loads(
            (corpus.HERE / "config.json").read_text(encoding="utf-8"))["calls"], "", [], send
        self.messages = self
        send.meter = self

    def at(self, label, role):
        self._label = label

    def with_options(self, **_):
        return self

    def create(self, **kw):
        return self._send(**kw)


def _suits(played: dict, judged: dict, mode: str) -> bool:
    record = runner.run_personalization(played, "simulé", _Free(oracle.Simulated([played], mode=mode)))
    score = scoring.score_personalization(judged, record)
    return bool(score["valid"] and score["task"] and score["focus"] is not False and (
        score["support"] is None or score["support"]["support"]))


def unreachable(lots) -> list:
    """Lectures admises que la chaîne refuse ou que la notation compte comme fausses."""
    found = []
    for case in lots[0]:
        for label, reading in evaluation_variants(case):
            played = copy.deepcopy(case)
            played["reference"]["preferred"] = reading
            record = runner.run_evaluation(played, "simulé", _Free(oracle.Simulated([played])))
            score = scoring.score_evaluation(case, record)
            if record["status"] != "ok" or False in score["accepted"].values() or score["critical"] or score["unexpected"]:
                found.append(f"{case['id']} : {label}")
    for item in lots[1]:
        for label, played, judged in request_variants(item) if item["reference"]["support"] else (("préférée", item, item),):
            if not any(_suits(played, judged, mode) for mode in ("reference", "never_explains")):  # avec ou sans notion explicitée
                found.append(f"{item['id']} : {label}")
    return found


def problems() -> list:
    lots, _ = build()
    corpus.check_evaluation(lots[0])
    corpus.check_personalization(lots[1])
    found = [f"{name} : fichier différent de sa source" for name, text in files().items()
             if not (HERE / name).is_file() or (HERE / name).read_text(encoding="utf-8") != text]
    bare = lambda lot: [{k: v for k, v in i.items() if k != "reference"} for i in lot]  # noqa: E731
    source = initial()
    if [bare(lot) for lot in lots] != [bare(source[0]), bare([*source[1], *neutral()])]:
        found.append("un texte, un profil ou une étiquette a changé")
    found += [f"attente impossible : {c}" for c in reachability.report(lots[1])[reachability.NEVER]]
    return found


def main(argv: list) -> int:
    if argv == ["ecrire"]:
        HERE.mkdir(exist_ok=True)
        for name, text in files().items():
            (HERE / name).write_text(text, encoding="utf-8")
        print(f"{len(CHANGES) + len(NEUTRAL_CHANGES)} changements sur {len({c[0] for c in (*CHANGES, *NEUTRAL_CHANGES)})} cas : {HERE.relative_to(corpus.REPO)}")
        return 0
    if argv == ["controler"]:
        found = problems()
        print("\n".join(found) or "Corpus consolidé conforme ; textes identiques au corpus initial.")
        for name, lots in (("initial", initial()), ("consolidé", load())):
            print(f"Lectures admises mais jamais bien notées, corpus {name} : {unreachable(lots) or 'aucune'}")
        return 1 if found else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
