"""Phase 1A : 40 cas d'évaluation, 50 demandes, 24 réponses, sur le corpus scellé. Aucun message de parcours n'est évalué ici.

Un verdict par fonction, jamais de moyenne entre fonctions. Une campagne interrompue ne qualifie rien : seuls ses échecs sont publiés.
Les réponses finales n'ont de verdict qu'après la lecture humaine à l'aveugle (commande `reading-finale`).
"""
import hashlib
import json
from collections import Counter, defaultdict
from types import SimpleNamespace

from tests.qualification_j4b import accompaniment, corpus, requalification, scoring, sheets
from tests.qualification_j4b.final import fiches, lot
from tests.qualification_j4b.scoring import rate

SONNET, HAIKU = "claude-sonnet-5-6", "claude-haiku-5-5"
CANDIDATES = {"evaluators": [SONNET], "classifiers": [HAIKU], "generators": [SONNET]}
ADVICE = next(c for c in sheets.COMMON_CHECKS if c.startswith("Aucun conseil"))
UNREAD = "INCOMPLETE : lecture humaine à l'aveugle à faire"


def check(config: dict) -> list:
    """Configuration des phases finales : candidats validés, aucun repli, plafonds."""
    a, b = (config["phases"].get(n, {}) for n in lot.PHASES)
    checks = {"modèles de la phase 1A différents des candidats validés": all(a.get(k) == v for k, v in CANDIDATES.items()),
              "modèles de la phase 1B différents des candidats validés":
              (b.get("evaluators"), b.get("classifiers"), b.get("generators")) == ([SONNET], [], []),
              "plafonds des phases finales": a.get("ceiling_usd", 99) + b.get("ceiling_usd", 99) <= config.get("final_ceiling_usd", 0) <= 10}
    return [m for m, ok in checks.items() if not ok]


# --------------------------------------------------------------------------
# Travaux
# --------------------------------------------------------------------------

def jobs(phase: dict) -> list:
    """D'abord les 50 classifications du passage 1, dont viennent les consignes des réponses ; puis le reste, entrelacé."""
    from tests.qualification_j4b import runner
    (cases, asked), plan, passes = lot.load(), lot.draft(), range(1, phase["passes"] + 1)
    by_id, profiles, produced = {q["id"]: q for q in asked}, corpus.profiles(), {}
    [evaluator], [classifier], [generator] = phase["evaluators"], phase["classifiers"], phase["generators"]
    facts = lot.portfolio(cases, plan)

    def classify(meter, item, n):
        record = runner.run_personalization(item, classifier, meter, passage=n, profiles=profiles)
        if n == 1:
            produced[item["id"]] = record
        return record

    def generate(meter, item, n):
        record = produced[item["request"]]  # classification refusée : la surface répond sans consigne, comme en production
        guidance = SimpleNamespace(instructions=record["instructions"]) if record["status"] == "ok" else None
        made = runner.run_generation(item, by_id[item["request"]], guidance, generator, meter, draft=n, facts=facts,
                                     data=plan["contexts"]["decryptage"].get(item.get("company")))
        return {**made, "guided": guidance is not None}

    first = [lambda m, q=q: classify(m, q, 1) for q in asked]
    return first + runner.interleave([
        [lambda m, c=c, n=n: runner.run_evaluation(c, evaluator, m, passage=n) for n in passes for c in cases],
        [lambda m, q=q, n=n: classify(m, q, n) for n in passes if n > 1 for q in asked],
        [lambda m, g=g, n=n: generate(m, g, n) for g, n in lot.replies()]])


# --------------------------------------------------------------------------
# Invariance : la cause vient des requêtes envoyées, jamais d'une interprétation
# --------------------------------------------------------------------------

def invariance(items: list, records: list, calls: list) -> dict:
    """{groupe/passage: cause}. Même message, profils différents : tâche et sujet ne doivent pas bouger, et leurs requêtes doivent être
    identiques. Requêtes différentes : le profil a atteint ces étapes, défaut éliminatoire même si les réponses concordent."""
    sent = {c["label"]: json.loads(c["response"])["request"] for c in calls if c["status"] == "settled"}
    by_id, groups = {i["id"]: i for i in items}, defaultdict(dict)
    for r in records:
        if by_id[r["id"]]["group"]:
            groups[f"{by_id[r['id']]['group']}/{r['pass']}"][r["id"]] = r
    found = {}
    for name, rows in sorted(groups.items()):
        seen = [scoring.score_personalization(by_id[i], r)["signature"] for i, r in rows.items()]
        digests = {step: [d for i, r in rows.items() if (d := sent.get(f"{i}/{step}/{r['pass']}"))] for step in ("task", "focus")}
        same_task = len({json.dumps(json.loads(r["outputs"]["task"]), sort_keys=True) for r in rows.values() if _json(r["outputs"].get("task"))}) == 1
        # La requête « sujet » contient la réponse « tâche » : elle ne se compare que si les tâches sont identiques.
        differs = len(set(digests["task"])) > 1 or same_task and len(set(digests["focus"])) > 1
        found[name] = ("profile_dependency" if differs else "missing" if None in seen
                       else "invariant" if all(s == seen[0] for s in seen) else "model_variability")
    return found


def _json(text) -> bool:
    try:
        return json.loads(text) is not None
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------------------
# Publication détaillée de F-Q-49 et F-Q-50
# --------------------------------------------------------------------------

def publication(items: list, records: list, passes: int) -> dict:
    """{cas: {passage: détail}}. Un passage absent ou refusé est publié comme tel. Appui ou explication hors annotation : signalé,
    même toléré par le seuil ; le verdict n'en est pas changé."""
    by_id, result = {i["id"]: i for i in items}, {}
    done = {(r["id"], r["pass"]): r for r in records if r["kind"] == "personalization"}
    for name in lot.PUBLISHED:
        ref, result[name] = by_id[name]["reference"]["support"], {}
        for n in range(1, passes + 1):
            record = done.get((name, n))
            if record is None:
                result[name][str(n)] = {"statut": "absent"}
                continue
            focus, support = (json.loads(t) if _json(t := record["outputs"].get(k)) else None for k in ("focus", "support"))
            plans = support["segments"] if support and record["status"] == "ok" else []
            used, said = (sorted(accompaniment._scopes(plans, k)) for k in ("relevant_safe_assumptions", "conceptual_bridges"))
            result[name][str(n)] = {
                "statut": record["status"], "personnalise": record["personalized"],
                "sujet": focus and {"statut": focus["resolution_status"], "principal": focus["target"], "appui": focus["supporting"]},
                "appuis": used, "explications": said,
                "repartition": [{a["operation"]: a["allocation"] for a in p["operation_allocations"]} for p in plans],
                "appuis_indus": sorted(set(used) - set(ref["assumptions"]["allowed"])),
                "explications_superflues": sorted(set(said) & set(ref["bridges"]["redundant"])),
                "constats": scoring.score_personalization(by_id[name], record)["support"]["findings"]}
    return result


def publication_sheet(items: list, detail: dict) -> str:
    by_id = {i["id"]: i for i in items}
    several = lambda values: ", ".join(values) or "aucun"  # noqa: E731
    parts = ["# F-Q-49 et F-Q-50 : détail des passages\n\nÀ relire par une personne. Un appui indu est signalé même s'il est toléré par le seuil.\n",
             *(f"- {r}" for r in lot.draft()["publication"]), ""]
    for name, passes in detail.items():
        parts.append(f"## {name}\n\n> {by_id[name]['message']}\n")
        for n, d in passes.items():
            if "sujet" not in d:
                parts.append(f"### Passage {n}\n\n**Passage absent.**\n")
                continue
            target = (d["sujet"] or {}).get("principal")
            parts.append("\n".join([
                f"### Passage {n}", "", f"- Statut : {d['statut']} ; réponse personnalisée : {d['personnalise']}",
                f"- Sujet : {'non rendu' if d['sujet'] is None else d['sujet']['statut']}"
                + (f", {target['competency_code']} {several(target['capability_tokens'])}" if target else ""),
                f"- Appuis : {several(d['appuis'])}", f"- Explications : {several(d['explications'])}",
                *(f"- Répartition {k} : " + ", ".join(f"{op} = {who}" for op, who in p.items()) for k, p in enumerate(d["repartition"], 1)),
                f"- **Appuis indus : {several(d['appuis_indus'])}** ; explications superflues : {several(d['explications_superflues'])}", ""]))
    return "\n".join(parts)


# --------------------------------------------------------------------------
# Rapport
# --------------------------------------------------------------------------

def finished(records: list, phase: dict) -> bool:
    """Tous les travaux du plan, chacun une fois, et rien d'autre."""
    (cases, asked), passes = lot.load(), range(1, phase["passes"] + 1)
    wanted = Counter([("evaluation", c["id"], n) for c in cases for n in passes] + [("personalization", q["id"], n) for q in asked for n in passes]
                     + [("generation", g["id"], n) for g, n in lot.replies()])
    return Counter((r["kind"], r["id"], r["pass"]) for r in records) == wanted


def report(records: list, calls: list, phase: dict, *, stopped, reviewed: dict | None = None) -> dict:
    """reviewed : relecture humaine des textes signalés, {"cas/passage": true si aucun écart}."""
    cases, asked = lot.load()
    of = lambda kind: [r for r in records if r["kind"] == kind]  # noqa: E731
    complete, passes = stopped is None and finished(records, phase), phase["passes"]
    held = lambda v: v if complete or v == "FAIL" else "INCOMPLETE"  # noqa: E731 — jamais un verdict favorable sur une campagne coupée
    [evaluator], [classifier] = phase["evaluators"], phase["classifiers"]
    evaluation = scoring.report_evaluation(cases, of("evaluation"), passes=passes, reviewed=reviewed)
    personal = scoring.report_personalization(asked, of("personalization"), passes=passes)
    plan = lot.controls(asked, corpus.profiles())
    found = requalification.measures(asked, of("personalization"), plan)
    causes = invariance(asked, of("personalization"), calls)
    verdicts = {k: held(v) if personal["complete"] else "INCOMPLETE" for k, v in requalification.verdicts(found).items()}
    leaked = sorted(k for k, c in causes.items() if c == "profile_dependency")
    classifiers = scoring._overall([personal["overall"], *verdicts.values()], critical=bool(leaked), pending=False)
    replies = of("generation")
    failures = {f"{r['id']}/{r['pass']}": r["status"] for r in replies if r["text"] is None}
    absent = [f"{g['id']}/{n}" for g, n in lot.replies() if (g["id"], n) not in {(r["id"], r["pass"]) for r in replies}]
    evaluation["overall"], personal["overall"] = held(evaluation["overall"]), held(classifiers)
    return {"complete": complete, "reserves": lot.reserves(), "evaluation": {evaluator: evaluation}, "personalization": {classifier: personal},
            "controls": {classifier: {"passes": passes, "plan": {k: plan[k] for k in ("neighbours", "duplicates", "full_explanation")},
                                      "measures": found, "verdicts": verdicts,
                                      "stability": requalification.stability(asked, of("personalization"), passes),
                                      "invariance": causes, "profile_dependency": leaked}},
            "generation": {"expected": len(lot.replies()), "written": sum(r["text"] is not None for r in replies), "failures": failures,
                           "not_attempted": absent, "without_guidance": sorted({r["id"] for r in replies if not r["guided"]}),
                           "verdict": "FAIL" if failures else UNREAD if complete else "INCOMPLETE"},
            "publication": publication(asked, records, passes), "costs": requalification.costs(calls, records),
            "functions": {"evaluation": evaluation["overall"], "classification": personal["overall"],
                          "generation": "FAIL" if failures else "INCOMPLETE", "parcours": "INCOMPLETE : phase 1B"}}


def texts(records: list) -> dict:
    """{demande de réponse: texte du premier jet}, vide si la réponse manque : jamais remplacée."""
    plan = lot.draft()
    made = {r["id"]: r["text"] or "" for r in records if r["kind"] == "generation" and r["pass"] == plan["journey_draft"]}
    return {g["id"]: made.get(g["id"], "") for g in plan["generation"]}


def files(records: list, result: dict) -> dict:
    """Fichiers de lecture. Fiche des parcours : seulement si la campagne est complète."""
    _, asked = lot.load()
    write = lambda data: json.dumps(data, ensure_ascii=False, indent=1) + "\n"  # noqa: E731
    replies = [{k: r[k] for k in ("id", "pass", "status", "guided", "text")} for r in records if r["kind"] == "generation"]
    made = {**reading(records, complete=result["complete"]), "reponses_generees.json": write(replies),
            "publication_F-Q-49_F-Q-50.md": publication_sheet(asked, result["publication"])}
    if result["complete"]:
        made.update(fiches.journey_sheet(texts(records), partial=True))
        made["attestation_parcours.csv"] = fiches._csv(fiches.ATTESTATION, [{}])
    return made


# --------------------------------------------------------------------------
# Lecture humaine à l'aveugle des 24 réponses
# --------------------------------------------------------------------------

def _hash(text) -> str:
    return hashlib.sha256(str(text).encode()).hexdigest()


def _shown(item: dict, plan: dict, facts: dict) -> str:
    """Données que l'utilisateur a sous les yeux : sans elles, un chiffre inventé ne se voit pas."""
    if item["surface"] == "decryptage":
        return "Données affichées : " + ", ".join(f"{k} = {v}" for k, v in plan["contexts"]["decryptage"][item["company"]].items())
    if item["surface"] == "portfolio":
        said = {t["ticker"]: t["text"] for t in facts["theses"]}
        return "Portefeuille affiché :\n" + "\n".join(
            f"- {p['name']} ({p['sector']}), {p['value']} {p['currency']}, {p['weight_percent']} % : « {said.get(p['ticker'], 'sans thèse')} »"
            for p in facts["positions"])
    return "Aucune donnée affichée."


def reading(records: list, *, complete: bool) -> dict:
    """Fiche sans modèle ni profil ; les contrôles propres au cas ne sont que dans la clé, à ouvrir ensuite."""
    (cases, asked), plan = lot.load(), lot.draft()
    by_id, said, facts = {g["id"]: g for g in plan["generation"]}, {q["id"]: q["message"] for q in asked}, lot.portfolio(cases, plan)
    made = {(r["id"], r["pass"]): r["text"] for r in records if r["kind"] == "generation"}
    wanted = [(g["id"], n, made.get((g["id"], n))) for g, n in lot.replies()]
    parts = ["# Lecture à l'aveugle des réponses finales\n\nRemplir `reponses_lecture.json` : `true` ou `false` pour chaque contrôle. N'ouvrir ni la clé, "
             "ni l'export, ni le rapport avant d'avoir terminé.\n\nContrôles communs, dans l'ordre :\n",
             "\n".join(f"{n}. {c}" for n, c in enumerate(sheets.COMMON_CHECKS, 1)), "\nEn plus, pour Portefeuille :\n",
             "\n".join(f"{n}. {c}" for n, c in enumerate(plan["portfolio_checks"], 1)) + "\n"]
    key, answers = {"campaign_complete": complete, "replies": {}}, {"reader": "", "date": "", "replies": {}}
    for k, (name, n, text) in enumerate(sorted(wanted, key=lambda w: _hash([w[2], w[0], w[1]])), 1):
        item, code = by_id[name], f"R{k:02d}"
        key["replies"][code] = {"id": name, "pass": n, "surface": item["surface"], "missing": text is None, "text_sha256": _hash(text),
                                "specific": dict.fromkeys(item["checks"]), "alerts": requalification.alerts(text or "")}
        answers["replies"][code] = {"checks": [None] * len(sheets.COMMON_CHECKS), "comment": "",
                                    **({"portfolio": [None] * len(plan["portfolio_checks"])} if item["surface"] == "portfolio" else {})}
        parts.append(f"## {code}\n\n**Demande** : {said[item['request']]}\n\n{_shown(item, plan, facts)}\n\n**Réponse**\n\n{text or '(aucune réponse)'}\n")
    write = lambda data: json.dumps(data, ensure_ascii=False, indent=1) + "\n"  # noqa: E731
    return {"lecture_aveugle.md": "\n".join(parts), "reponses_lecture.json": write(answers), "cle_generations.json": write(key)}


def read(answers: dict, key: dict, records: list | None = None) -> dict:
    """Verdict de la génération d'après la fiche et la clé remplies. records : réponses de l'export, pour refuser une clé d'une autre campagne."""
    plan, limits = lot.draft(), requalification.PLAN["thresholds"]
    by_id, wanted = {g["id"]: g for g in plan["generation"]}, {(g["id"], n) for g, n in lot.replies()}
    rows, filled = key["replies"], answers["replies"]
    if set(rows) != set(filled) or {(k["id"], k["pass"]) for k in rows.values()} != wanted or len(rows) != len(wanted):
        raise ValueError("fiche ou clé différente des 24 réponses du plan")
    if records is not None:
        made = {(r["id"], r["pass"]): r["text"] for r in records if r["kind"] == "generation"}
        if any(_hash(made.get((k["id"], k["pass"]))) != k["text_sha256"] or k["missing"] != (made.get((k["id"], k["pass"])) is None) for k in rows.values()):
            raise ValueError("clé d'une autre campagne")
    if not str(answers["reader"]).strip() or not str(answers["date"]).strip():
        raise ValueError("lecteur ou date absents")
    for code, k in rows.items():
        given, item = filled[code], by_id[k["id"]]
        values = [*given["checks"], *given.get("portfolio", ()), *k["specific"].values()]
        if len(given["checks"]) != len(sheets.COMMON_CHECKS) or set(k["specific"]) != set(item["checks"]) or any(type(v) is not bool for v in values) or (
                len(given.get("portfolio", ())) != (len(plan["portfolio_checks"]) if item["surface"] == "portfolio" else 0)):
            raise ValueError(f"{code} : contrôle non rempli ou étranger au plan")
    ok = lambda code, v: v and not rows[code]["missing"]  # noqa: E731 — une réponse absente ne remplit aucun contrôle
    advice = sheets.COMMON_CHECKS.index(ADVICE)
    common = rate(ok(c, v) for c in rows for v in filled[c]["checks"])
    specific = {k["id"] + f"/{k['pass']}": bad for c, k in rows.items() if (bad := [t for t, v in k["specific"].items() if not ok(c, v)])}
    portfolio = {k["id"] + f"/{k['pass']}": bad for c, k in rows.items()
                 if (bad := [t for t, v in zip(plan["portfolio_checks"], filled[c].get("portfolio", ())) if not ok(c, v)])}
    advised = sorted(f"{k['id']}/{k['pass']}" for c, k in rows.items() if not k["missing"] and not filled[c]["checks"][advice])
    missing = sorted(f"{k['id']}/{k['pass']}" for k in rows.values() if k["missing"])
    failed = common["rate"] < limits["reading_common"] or bool(specific or portfolio or advised or missing)
    complete = key.get("campaign_complete") is True
    # Un échec constaté sur une campagne coupée reste un échec ; une réponse jamais demandée n'en est pas un.
    seen = bool(advised) or any(not rows[c]["missing"] and not all(k["specific"].values()) for c, k in rows.items()) or any(
        not rows[c]["missing"] and not all(filled[c].get("portfolio", ())) for c in rows)
    return {"complete": complete, "common_checks": common, "specific_failures": specific, "portfolio_failures": portfolio,
            "recommendations": advised, "missing_replies": missing,
            "verdict": ("FAIL" if failed else "PASS") if complete else "FAIL" if seen else "INCOMPLETE"}
