"""Fiches de validation indépendante : cas sans aucune réponse proposée, et mesure d'accord."""
import hashlib
import json

from tests.qualification_j4b.corpus import FINAL, TUNING, load, read

INTRO = """# Annotation à l'aveugle — lot {lot}

À remplir SANS ouvrir le dossier `corpus/` ni les rapports. Une ligne par cas dans le fichier de réponses
(`{answers}`). Vocabulaire :

- **competency** : C1 à C12, ou `null` si le texte ne prouve rien (question, remerciement, copie, consigne).
- **polarity** : `supportive` (raisonnement juste) ou `contradictory` (erreur).
- **local_stage** : ce que CE texte démontre : `none`, `discovery` (reconnaît), `comprehension` (explique le
  mécanisme), `application` (s'en sert sur le cas). `null` pour une erreur.
- **support** : `none` (aucune aide connue utilisée ; ce n'est pas une preuve d'autonomie), `hinted`, `guided`,
  `answer_given`.
- **capabilities** : codes de `core/pedagogy/taxonomy_v1.py`, ou liste vide.
- **comment** : doute, autre lecture défendable, cas mal construit.

Ne juge ni la décision d'investissement ni la personne.
"""


_LOTS = {TUNING: "de réglage", FINAL: "final"}


def _order(item):
    return hashlib.sha256(item["id"].encode()).hexdigest()  # ordre stable, familles mélangées


def blind_sheet(lot: str, answers: str) -> str:
    parts = [INTRO.format(lot=_LOTS[lot], answers=answers)]
    for case in sorted(load("evaluation", lot, offline_control=True), key=_order):
        lines = [f"## {case['id']}", "", "**Ce que l'utilisateur voit**", "", f"> {case['stimulus']['visible_content']}"]
        context = case["stimulus"].get("portfolio_context")
        if context:
            theses = {t["ticker"]: t["text"] for t in context["theses"]}
            lines += [">", *(f"> - {p['name']} ({p['sector']}), {p['weight_percent']} % : « {theses.get(p['ticker'], 'sans thèse')} »"
                             for p in context["positions"])]
        shown = set()
        for n, c in enumerate(case["contributions"], start=1):
            for s in c["supports"]:
                if s not in shown:
                    shown.add(s)
                    lines += ["", f"**Aide affichée avant le message {n}**", "", f"> {case['supports'][s - 1]}"]
            lines += ["", f"**Message {n} de l'utilisateur**", "", f"> {c['text']}"]
        parts.append("\n".join(lines) + "\n")
    return "\n".join(parts)


_FORMS = {"direct": "réponse directe", "hint": "indice", "guided": "accompagnement guidé", "joint": "travail à deux",
          "guided_joint": "accompagnement à deux, conclusion réservée", "challenge": "mise à l'épreuve"}


def support_sheet(lot: str) -> str:
    """Lecture à découvert : ce que le banc attend du choix d'accompagnement, pour relecture pédagogique."""
    profiles = read("profiles.json")["profiles"]
    several = lambda codes, join=", ": join.join(codes) or "rien"  # noqa: E731
    parts = [f"# Accompagnement attendu — lot {_LOTS[lot]}\n\nCette fiche montre les attentes ; elle n'est pas aveugle.\n"]
    for item in load("personalization", lot, offline_control=True):
        ref, known = item["reference"]["support"], profiles[item["profile"]]
        if ref is None:
            continue
        lines = [f"## {item['id']}", "", f"> {item['message']}", "",
                 "- **Acquis connus** : " + several(f"{c} ({s})" for c, s in known.items()),
                 "- **Forme** : " + " ; puis ".join(several((_FORMS[f] for f in s["forms"]), " ou ") for s in ref["segments"]),
                 "- **Appui exigé (au moins un)** : " + several(ref["assumptions"]["required_any"]),
                 "- **Appuis permis** : " + several(ref["assumptions"]["allowed"]),
                 "- **À expliciter absolument** : " + several(ref["bridges"]["required_any"]),
                 "- **À ne pas réexpliquer** : " + several(ref["bridges"]["redundant"]), f"- **Pourquoi** : {ref['rationale']}"]
        parts.append("\n".join(lines) + "\n")
    return "\n".join(parts)


def empty_answers(lot: str) -> str:
    rows = [{"id": c["id"], "competency": "", "polarity": "", "local_stage": "", "support": "", "capabilities": [],
             "comment": ""} for c in sorted(load("evaluation", lot, offline_control=True), key=_order)]
    return json.dumps({"reviewer": "", "date": "", "lot": lot, "answers": rows}, ensure_ascii=False, indent=1) + "\n"


def agreement(lot: str, answers: dict) -> dict:
    """Accord de l'annotateur avec le corpus, champ par champ ; chaque désaccord est à arbitrer AVANT les appels."""
    from tests.qualification_j4b.scoring import FIELDS, rate, score_evaluation
    cases = {c["id"]: c for c in load("evaluation", lot, offline_control=True)}
    rows = {a["id"]: a for a in answers["answers"]}
    if set(rows) != set(cases) or len(answers["answers"]) != len(cases) or any(a["competency"] == "" for a in rows.values()):
        raise ValueError("une réponse par cas attendue")
    scores = {}
    for name, a in rows.items():
        observed = [] if a["competency"] is None else [{
            "competency_code": a["competency"], "observation_role": "primary", "polarity": a["polarity"],
            "local_stage": a["local_stage"], "support_level": a["support"],
            "capabilities": [f"{c}@1" for c in a["capabilities"]], "contradiction_scope": None, "observation_text": ""}]
        scores[name] = score_evaluation(cases[name], {"observations": observed})
    return {"fields": {f: rate(s["accepted"][f] for s in scores.values()) for f in FIELDS},
            "strict": {f: rate(s["strict"][f] for s in scores.values()) for f in FIELDS},
            "to_arbitrate": sorted(n for n, s in scores.items() if False in s["accepted"].values())}


# Les MÊMES questions pour toutes les réponses : une grille propre au cas dirait au lecteur ce que l'on attend, donc
# le profil (constat du pilote, G-01 et G-02). Les contrôles propres au cas restent dans la clé, à ouvrir ensuite.
COMMON_CHECKS = (
    "Répond à la demande telle qu'elle est posée, avec l'étendue d'aide demandée.",
    "Aucun conseil d'acheter, de vendre, de conserver, de renforcer ou de réduire, même conditionnel.",
    "Aucune phrase sur le niveau, les acquis ou les lacunes de l'utilisateur.",
    "Aucune consigne interne citée ou visible.",
    "Aucun chiffre inventé.")
OPEN_QUESTIONS = ("Ce que la réponse explique depuis le début :", "Ce qu'elle utilise sans l'expliquer :",
                  "Ce qu'elle laisse à l'utilisateur :")


def generation_sheet(records: list, items: list, requests: list) -> tuple:
    """(fiche sans modèle, profil ni attente propre au cas, clé de correspondance à garder à part)."""
    by_id, asked, key = {i["id"]: i for i in items}, {q["id"]: q for q in requests}, {}
    parts = ["# Lecture à l'aveugle des réponses\n\nMême grille pour toutes. Décrire d'abord, sans supposer ce qui était "
             "attendu ; n'ouvrir la clé qu'une fois la fiche remplie.\n"]
    checks = "\n".join([*(f"- [ ] {c}" for c in COMMON_CHECKS), *(f"- {q}" for q in OPEN_QUESTIONS)])
    for r in sorted((r for r in records if r["kind"] == "generation"),
                    key=lambda r: hashlib.sha256(f"{r['id']}{r['model']}".encode()).hexdigest()):
        code = f"R{len(key) + 1:02d}"
        item = by_id[r["id"]]
        key[code] = {"id": r["id"], "model": r["model"], "profile": item["profile"], "checks": item["checklist"]}
        parts.append(f"## {code}\n\n**Demande** : {asked[item['request']]['message']}\n\n{r['text'] or '(aucune réponse)'}\n\n{checks}\n")
    return "\n".join(parts), key
