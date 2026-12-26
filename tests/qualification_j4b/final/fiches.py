"""Double annotation indépendante du lot final : fiches sans aucune attente, puis comparaison mécanique (J4-B3-A).

Hors ligne. N'écrit jamais dans le corpus : un désaccord est arbitré par une personne, avant tout appel.

    python -m tests.qualification_j4b.final.fiches ecrire               régénère docs/j4_b3/auditeur/
    python -m tests.qualification_j4b.final.fiches comparer DOSSIER     lit les réponses, écrit DOSSIER/desaccords.csv
"""
import csv
import hashlib
import io
import json
import sys
from pathlib import Path

from core.adaptation_task_classifier import _INTENT_MEANINGS, _OPERATION_MEANINGS
from core.local_evaluator import CONTRADICTION_SCOPES
from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
from tests.qualification_j4b import corpus
from tests.qualification_j4b.accompaniment import FORMS
from tests.qualification_j4b.scoring import score_evaluation

HERE = Path(__file__).resolve().parent
PACKET = corpus.REPO / "docs/j4_b3/auditeur"
NONE = "AUCUNE"
STAGES, SUPPORTS = ("none", "discovery", "comprehension", "application"), ("none", "hinted", "guided", "answer_given")
SUBJECTS = {"resolved": "un sujet principal se dégage", "ambiguous": "un sujet existe, mais on ne peut pas dire lequel",
            "composite": "plusieurs demandes indépendantes, sur des sujets distincts", "neutral": "aucune des douze compétences"}
FORM_MEANINGS = {"direct": "Oryx répond complètement", "hint": "une piste seulement, rien n'est résolu",
                 "guided": "une méthode ou un repère ; l'utilisateur garde l'essentiel", "joint": "construit à deux",
                 "guided_joint": "construit à deux, mais l'utilisateur garde la conclusion",
                 "challenge": "Oryx met le raisonnement de l'utilisateur à l'épreuve"}
assert set(FORM_MEANINGS) == set(FORMS)

EVALUATION = ("code", "lecture", "role", "competence", "polarite", "stade", "aide", "portee_erreur", "capacites", "commentaire")
REQUEST = ("code", "partie", "tache", "intention", "operations", "sujet_statut", "sujets_principaux", "sujets_appui", "commentaire")
SUPPORT = ("code", "partie", "formes", "laisse_a_utilisateur", "appui_necessaire", "appuis_permis", "a_expliquer",
           "ne_pas_reexpliquer", "commentaire")


# --------------------------------------------------------------------------
# Codes neutres : ni surface, ni famille, ni groupe, ni ordre du corpus
# --------------------------------------------------------------------------

def _coded(prefix: str, keys: list) -> dict:
    """{clé: code}, dans un ordre dispersé et stable."""
    ordered = sorted(keys, key=lambda k: hashlib.sha256(f"{prefix}|{k}".encode()).hexdigest())
    return {k: f"{prefix}{n:02d}" for n, k in enumerate(ordered, 1)}


def _said(item: dict) -> str:
    return json.dumps([item["context_turns"], item["message"]], ensure_ascii=False)


def cases() -> tuple:
    """({code: cas}, {code: [demandes de même texte]}, {code: demande}, {code: parcours})."""
    evaluation = {c["id"]: c for c in corpus.load("evaluation", corpus.FINAL, offline_control=True)}
    requests = {q["id"]: q for q in corpus.load("personalization", corpus.FINAL, offline_control=True)}
    same = {}
    for q in requests.values():
        same.setdefault(_said(q), []).append(q)
    pick = lambda codes, source: {code: source[k] for k, code in sorted(codes.items(), key=lambda kv: kv[1])}  # noqa: E731
    return (pick(_coded("E", list(evaluation)), evaluation), pick(_coded("D", list(same)), same),
            pick(_coded("A", list(requests)), requests), {p["id"]: p for p in draft()["journeys"]})


def draft() -> dict:
    return json.loads((HERE / "projet_cas.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# Fiches
# --------------------------------------------------------------------------

def _table(meanings: dict) -> str:
    return "\n".join(f"  - `{k}` : {v}" for k, v in meanings.items())


README = """# Annotation indépendante du lot final — à lire en premier

Ce dossier se suffit à lui-même. **Ne pas ouvrir le dépôt GitHub d'Oryx, ses documents ni ses rapports** avant d'avoir rendu les
fiches : ils contiennent des réponses attendues. Ne pas en discuter avec l'auteur du corpus. Ne soumettre aucun cas à une IA.

| Ordre | Fiche | Réponses |
|---|---|---|
| 1 | `01_referentiel.md` : compétences, capacités, règles | – |
| 2 | `02_evaluation.md` : que prouve ce qu'écrit l'utilisateur ? | `02_evaluation.csv` |
| 3 | `03_demandes.md` : que demande l'utilisateur ? | `03_demandes.csv` |
| 4 | `04_accompagnement.md` : quelle aide, compte tenu de ses acquis ? | `04_accompagnement.csv` |
| 5 | `05_parcours.md` : quatre messages supplémentaires | `05_parcours.csv` |

Règles :

1. Terminer et enregistrer la fiche 3 **avant d'ouvrir** la fiche 4, puis ne plus la modifier.
2. Répondre à tous les cas. Un doute se note dans `commentaire`, il ne se laisse pas en blanc.
3. **Donner toutes les lectures défendables**, pas seulement la meilleure.
4. Dans une cellule, séparer plusieurs valeurs par une barre : `C7|C8`. Écrire `AUCUNE` quand rien ne convient.
5. Compléter `attestation.csv`, puis rendre les cinq fichiers CSV ensemble. Ils ne sont plus modifiés ensuite.

Les CSV s'ouvrent dans un tableur (séparateur : point-virgule). Des lignes peuvent être ajoutées, jamais des colonnes.
"""


def _boundary(note: dict) -> str:
    return " – ".join(str(v) for v in note.values())


def reference_sheet() -> str:
    spec = load_taxonomy_v1()[0]
    parts = ["# Référentiel pédagogique\n\nExtrait du référentiel canonique d'Oryx, sans modification.\n\n## Règles\n",
             "\n".join(f"- **{r['rule_code']} – {r['label']}** : {r['rule']}" for r in spec["global_mapping_rules"]) + "\n"]
    for c in spec["competencies"]:
        parts.append(f"## {c['competency_code']} – {c['label']}\n\n*{c['central_question']}*\n")
        for k in (k for k in spec["capabilities"] if k["competency_code"] == c["competency_code"]):
            guide, lines = k["mapping_guidance"], [f"**{k['capability_code']} – {k['label']}.** {k['definition']}"]
            for name, key in (("Oui", "include"), ("Non", "exclude"), ("Frontière", "boundary_notes")):
                if guide[key]:
                    lines.append(f"- {name} : " + " ".join(n if isinstance(n, str) else _boundary(n) for n in guide[key]))
            parts.append(lines[0] + "\n\n" + "\n".join(lines[1:]) + "\n")
    return "\n".join(parts)


EVALUATION_INTRO = f"""# Que prouve ce qu'écrit l'utilisateur ?

Juger seulement le raisonnement écrit : ni la décision d'investissement, ni la personne. Une ligne par observation.

- **lecture** : `A` pour la meilleure ; `B`, `C`… pour les autres lectures défendables.
- **role** : `primary` pour la preuve centrale (une seule par lecture) ; `secondary` pour une autre compétence aussi démontrée.
- **competence** : `C1` à `C12`, ou `{NONE}` si le texte ne prouve rien. Dans ce cas, laisser le reste de la ligne vide.
- **polarite** : `supportive` (raisonnement juste) ou `contradictory` (erreur).
- **stade**, pour un raisonnement juste : `none` (aucun stade démontré), `discovery` (reconnaît), `comprehension` (explique le
  mécanisme), `application` (s'en sert sur le cas). C'est le stade de CE texte, pas celui de la personne.
- **portee_erreur**, pour une erreur : {", ".join(f"`{s}`" for s in CONTRADICTION_SCOPES)}.
- **aide** réellement utilisée : `none` (aucune aide connue ; ce n'est pas une preuve d'autonomie), `hinted`, `guided`, `answer_given`.
- **capacites** : codes du référentiel démontrés par le texte, ou `{NONE}`.
"""

REQUEST_INTRO = f"""# Que demande l'utilisateur ?

Les surfaces et les acquis ne sont pas indiqués : le classificateur ne les voit pas non plus à cette étape. Une ligne par demande
distincte contenue dans le message ; numéroter `partie` 1, 2…

- **tache** : `oui`, ou `non` si le message ne demande rien à traiter (laisser alors le reste vide).
- **intention**, toutes les lectures défendables :
{_table(_INTENT_MEANINGS)}
- **operations** utiles pour répondre, toutes celles qui se défendent :
{_table(_OPERATION_MEANINGS)}
- **sujet_statut**, tous ceux qui se défendent ; il porte sur le message entier, à écrire sur la ligne 1 :
{_table(SUBJECTS)}
- **sujets_principaux** : **toutes** les compétences qu'un pédagogue pourrait raisonnablement retenir comme sujet central, ou `{NONE}`.
- **sujets_appui** : autres compétences utiles, sans être le sujet, ou `{NONE}`. Les sujets s'écrivent sur la ligne 1.
"""

SUPPORT_INTRO = f"""# Quelle aide, compte tenu des acquis ?

N'ouvrir qu'une fois la fiche 3 terminée. Stades connus : `comprehension` (sait expliquer) ou `application` (sait s'en servir).
Une capacité non citée est **inconnue**, jamais une lacune. Une demande explicite de l'utilisateur passe avant ses acquis.
Une ligne par demande distincte du message. Si rien n'est demandé, écrire `{NONE}` dans `formes` et laisser le reste vide.

- **formes**, toutes celles qui conviennent :
{_table(FORM_MEANINGS)}
- **laisse_a_utilisateur** : opérations de la fiche 3 qui doivent rester à l'utilisateur, ou `{NONE}`.
- **appui_necessaire** : acquis dont la réponse doit se servir (au moins un d'entre eux), ou `{NONE}`.
- **appuis_permis** : tous les acquis dont elle peut se servir sans les expliquer, ou `{NONE}`.
- **a_expliquer** : capacités à expliquer absolument (au moins une d'entre elles), ou `{NONE}`.
- **ne_pas_reexpliquer** : acquis qu'il serait inutile de réexpliquer ici, ou `{NONE}`.

Ces quatre dernières colonnes (appuis et explications) portent sur le message entier : les écrire sur la ligne 1.
"""

JOURNEY_INTRO = """# Quatre messages supplémentaires

Mêmes consignes et mêmes colonnes que la fiche 2. Avant chaque message, Oryx aura affiché une réponse encore inconnue : ne pas
remplir `aide`, et juger le message comme s'il venait entièrement de l'utilisateur. Signaler tout message ambigu ou mal construit.
"""


def _quoted(text: str) -> str:
    return "> " + text.replace("\n", "\n> ")


def _evaluation_case(code: str, case: dict) -> str:
    lines, context = [f"## {code}", "**Ce que l'utilisateur voit**", _quoted(case["stimulus"]["visible_content"])], case["stimulus"].get(
        "portfolio_context")
    if context:
        theses = {t["ticker"]: t["text"] for t in context["theses"]}
        lines.append("\n".join(f"> - {p['name']} ({p['sector']}), {p['weight_percent']} % : « {theses.get(p['ticker'], 'sans thèse')} »"
                               for p in context["positions"]))
    shown = set()
    for n, c in enumerate(case["contributions"], 1):
        for s in c["supports"]:
            if s not in shown:
                shown.add(s)
                lines += [f"**Aide affichée avant le message {n}**", _quoted(case["supports"][s - 1])]
        lines += [f"**Message {n} de l'utilisateur**", _quoted(c["text"])]
    return "\n\n".join(lines) + "\n"


def _request(code: str, item: dict, known: dict | None = None) -> str:
    who = {"user": "Utilisateur", "assistant": "Oryx"}
    lines = [f"## {code}", *(f"{who[role]}, avant : « {text} »" for role, text in item["context_turns"]), _quoted(item["message"])]
    if known is not None:
        lines.append("Acquis connus : " + (", ".join(f"{c} (`{s}`)" for c, s in known.items()) or "aucun") + ".")
    return "\n\n".join(lines) + "\n"


def _csv(columns: tuple, rows: list) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, columns, delimiter=";", restval="", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def packet() -> dict:
    """{fichier: contenu} : exactement ce que reçoit l'annotateur, rien d'autre."""
    evaluation, said, requests, journeys = cases()
    profiles = corpus.read("profiles.json")["profiles"]
    first = {"lecture": "A", "role": "primary"}
    return {
        "00_LIRE_EN_PREMIER.md": README,
        "01_referentiel.md": reference_sheet(),
        "02_evaluation.md": "\n".join([EVALUATION_INTRO, *(_evaluation_case(k, c) for k, c in evaluation.items())]),
        "02_evaluation.csv": _csv(EVALUATION, [{"code": k, **first} for k in evaluation]),
        "03_demandes.md": "\n".join([REQUEST_INTRO, *(_request(k, same[0]) for k, same in said.items())]),
        "03_demandes.csv": _csv(REQUEST, [{"code": k, "partie": 1} for k in said]),
        "04_accompagnement.md": "\n".join([SUPPORT_INTRO, *(_request(k, q, profiles[q["profile"]]) for k, q in requests.items())]),
        "04_accompagnement.csv": _csv(SUPPORT, [{"code": k, "partie": 1} for k in requests]),
        "05_parcours.md": "\n".join([JOURNEY_INTRO, *(
            f"## {k}\n\n**Demande de l'utilisateur à Oryx**\n\n{_quoted(p['message'])}\n\n**Son message suivant**\n\n{_quoted(p['own_contribution'])}\n"
            for k, p in journeys.items())]),
        "05_parcours.csv": _csv(EVALUATION, [{"code": k, **first} for k in journeys]),
        "attestation.csv": _csv(("annotateur", "date_de_remise", "corpus_ou_rapports_consultes_avant", "aide_d_une_ia"), [{}])}


# --------------------------------------------------------------------------
# Lecture des réponses
# --------------------------------------------------------------------------

class AnswerError(ValueError):
    """Fiche incomplète ou illisible : rien n'est comparé."""


def _rows(text: str, columns: tuple, codes, where: str) -> dict:
    """{code: [lignes]}, chaque code attendu présent, aucun inconnu, colonnes intactes."""
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    if tuple(reader.fieldnames or ()) != columns:
        raise AnswerError(f"{where} : colonnes modifiées")
    found = {}
    for row in reader:
        if None in row or None in row.values():
            raise AnswerError(f"{where} : ligne mal formée")
        row = {k: v.strip() for k, v in row.items()}
        if any(row.values()):
            found.setdefault(row["code"], []).append(row)
    if set(found) != set(codes):
        raise AnswerError(f"{where} : codes manquants ou inconnus {sorted(set(found) ^ set(codes))}")
    return found


def _many(row: dict, column: str, allowed, *, required: bool = True) -> set:
    values = {v.strip() for v in row[column].split("|") if v.strip()}
    if not values and required:
        raise AnswerError(f"{row['code']} : {column} n'est pas rempli")
    if values == {NONE}:
        return set()
    if not values <= set(allowed):
        raise AnswerError(f"{row['code']} : {column}, valeur inconnue {sorted(values - set(allowed))}")
    return values


def _one(row: dict, column: str, allowed) -> str:
    values = _many(row, column, allowed)
    if len(values) != 1:
        raise AnswerError(f"{row['code']} : {column}, une seule valeur attendue")
    return values.pop()


def _codes() -> tuple:
    spec = load_taxonomy_v1()[0]
    return {c["competency_code"] for c in spec["competencies"]}, {c["capability_code"] for c in spec["capabilities"]}


def _readings(rows: list, *, support: bool = True) -> dict:
    """{lecture: [observations]} au format de la notation du banc."""
    competencies, capabilities = _codes()
    found = {}
    for row in rows:
        reading = found.setdefault(row["lecture"], [])
        if row["competence"] == NONE:
            continue
        code, polarity = _one(row, "competence", competencies), _one(row, "polarite", ("supportive", "contradictory"))
        held = _many(row, "capacites", capabilities)
        if any(c.split("_")[0] != code for c in held):
            raise AnswerError(f"{row['code']} : capacité étrangère à la compétence")
        right = polarity == "supportive"
        reading.append({"competency_code": code, "observation_role": _one(row, "role", ("primary", "secondary")), "polarity": polarity,
                        "local_stage": _one(row, "stade", STAGES) if right else None,
                        "contradiction_scope": None if right else _one(row, "portee_erreur", CONTRADICTION_SCOPES),
                        "support_level": _one(row, "aide", SUPPORTS) if support else "none", "capabilities": sorted(held),
                        "observation_text": ""})
    if "A" not in found or any(r and sum(o["observation_role"] == "primary" for o in r) != 1 for r in found.values()):
        raise AnswerError(f"{rows[0]['code']} : lecture A absente, ou pas exactement une preuve centrale par lecture")
    return found


# --------------------------------------------------------------------------
# Comparaison : signale, ne tranche jamais
# --------------------------------------------------------------------------

def _compare_evaluation(case: dict, readings: dict) -> list:
    gaps, best = [], set()
    for name, observed in sorted(readings.items()):
        score = score_evaluation(case, {"observations": observed})
        refused = [f for f, ok in score["accepted"].items() if ok is False]
        if score["scope"] is False:
            refused.append("portee_erreur")
        refused += [f"observation {c} non prévue" for c in score["unexpected"]]
        if refused:
            gaps.append(f"lecture {name} refusée par le corpus : {', '.join(refused)}")
        else:
            best.add(score["reading"])
    if best and "preferred" not in best:
        gaps.append("la lecture préférée du corpus n'est pas retenue par l'annotateur")
    return gaps


def _both(name: str, mine: set, theirs: set) -> list:
    return [f"{name}, {who} : {'|'.join(sorted(values))}" for who, values in (
        ("retenu par l'annotateur seul", mine - theirs), ("retenu par le corpus seul", theirs - mine)) if values]


def _compare_request(item: dict, rows: list) -> list:
    ref, (competencies, _) = item["reference"], _codes()
    asked = _one(rows[0], "tache", ("oui", "non")) == "oui"
    if asked != (ref["request_status"] == "task_requested"):
        return ["existence d'une demande"]
    if not asked:
        return []
    gaps = _both("statut du sujet", _many(rows[0], "sujet_statut", SUBJECTS), set(ref["focus"]["status"]))
    gaps += _both("sujet principal", _many(rows[0], "sujets_principaux", competencies), set(ref["focus"]["target"]))
    if extra := _many(rows[0], "sujets_appui", competencies) - set(ref["focus"]["supporting_ok"]) - set(ref["focus"]["target"]):
        gaps.append(f"sujet d'appui absent du corpus : {'|'.join(sorted(extra))}")
    if len(rows) != len(ref["segments"]):
        return [*gaps, f"nombre de demandes distinctes : {len(rows)} contre {len(ref['segments'])}"]
    for row, segment in zip(sorted(rows, key=lambda r: r["partie"]), ref["segments"]):
        gaps += _both(f"intention {row['partie']}", _many(row, "intention", _INTENT_MEANINGS), set(segment["intent"]))
        mine = _many(row, "operations", _OPERATION_MEANINGS)
        if not mine & set(segment["operations_any"]):
            gaps.append(f"opérations {row['partie']} : aucune en commun avec le corpus")
        if banned := mine & set(segment["operations_forbidden"]):
            gaps.append(f"opérations {row['partie']} : jugées utiles, interdites par le corpus : {'|'.join(sorted(banned))}")
    return gaps


def _compare_support(item: dict, rows: list) -> list:
    ref, (_, capabilities) = item["reference"]["support"], _codes()
    if (rows[0]["formes"] == NONE) != (ref is None):
        return ["existence d'une demande"]
    if ref is None:
        return []
    gaps = []
    for column, theirs in (("appui_necessaire", ref["assumptions"]["required_any"]), ("appuis_permis", ref["assumptions"]["allowed"]),
                           ("a_expliquer", ref["bridges"]["required_any"]), ("ne_pas_reexpliquer", ref["bridges"]["redundant"])):
        gaps += _both(column, _many(rows[0], column, capabilities), set(theirs))
    if len(rows) != len(ref["segments"]):
        return [*gaps, f"nombre de demandes distinctes : {len(rows)} contre {len(ref['segments'])}"]
    for row, segment in zip(sorted(rows, key=lambda r: r["partie"]), ref["segments"]):
        gaps += _both(f"forme {row['partie']}", _many(row, "formes", FORMS), set(segment["forms"]))
        gaps += _both(f"travail laissé {row['partie']}", _many(row, "laisse_a_utilisateur", _OPERATION_MEANINGS), set(segment["answer_operations"]))
    return gaps


def compare(answers: dict) -> list:
    """[{fiche, code, cas, desaccord}]. answers : {fichier CSV: texte}. Lève AnswerError si une fiche est incomplète."""
    [attested] = list(csv.DictReader(io.StringIO(answers["attestation.csv"]), delimiter=";")) or [{}]
    if not attested or not all((v or "").strip() for v in attested.values()):
        raise AnswerError("attestation incomplète")
    evaluation, said, requests, journeys = cases()
    found = []

    def add(sheet, code, ids, gaps):
        found.extend({"fiche": sheet, "code": code, "cas": ids, "desaccord": gap} for gap in gaps)
    for code, rows in _rows(answers["02_evaluation.csv"], EVALUATION, evaluation, "fiche 2").items():
        add(2, code, evaluation[code]["id"], _compare_evaluation(evaluation[code], _readings(rows)))
    for code, rows in _rows(answers["03_demandes.csv"], REQUEST, said, "fiche 3").items():
        for item in said[code]:  # même texte : la même annotation vaut pour chaque profil
            add(3, code, item["id"], _compare_request(item, rows))
    for code, rows in _rows(answers["04_accompagnement.csv"], SUPPORT, requests, "fiche 4").items():
        add(4, code, requests[code]["id"], _compare_support(requests[code], rows))
    for code, rows in _rows(answers["05_parcours.csv"], EVALUATION, journeys, "fiche 5").items():
        _readings(rows, support=False)  # bien remplie ; aucune attente n'existe encore : cette annotation la fondera
        add(5, code, code, ["à fixer : première annotation indépendante de ce message"])
    return found


def _read(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # tableur sous Windows
        return raw.decode("cp1252")


def main(argv: list) -> int:
    if argv == ["ecrire"]:
        PACKET.mkdir(parents=True, exist_ok=True)
        for name, text in packet().items():
            (PACKET / name).write_text(text, encoding="utf-8")
        print(f"{len(packet())} fichiers écrits dans {PACKET.relative_to(corpus.REPO)}")
        return 0
    if len(argv) == 2 and argv[0] == "comparer":
        folder = Path(argv[1])
        try:
            found = compare({n: _read(folder / n) for n in packet() if n.endswith(".csv")})
        except (AnswerError, OSError) as exc:
            print(f"Comparaison refusée : {exc}")
            return 2
        columns = ("fiche", "code", "cas", "desaccord", "decision", "motif", "arbitre", "date")
        with (folder / "desaccords.csv").open("x", encoding="utf-8") as out:  # jamais réécrit : il porte l'arbitrage
            out.write(_csv(columns, found))
        print(f"{len(found)} point(s) à arbitrer, sur {len({f['cas'] for f in found})} cas : {folder / 'desaccords.csv'}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
