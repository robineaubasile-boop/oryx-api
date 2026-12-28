"""Phase de requalification : corrections pédagogiques A à E remesurées sur les deux lots de RÉGLAGE.

Pas d'évaluateur, jamais le lot final. Les cas générés, la provenance des consignes et les seuils sont dans
reglage_2/requalification.json, fixé avant tout appel. Ce module ordonne les travaux, calcule chaque mesure
séparément et prépare la lecture à l'aveugle. Dépenses, verrou et notation du plan : dispositif existant.
"""
import hashlib
import json
import statistics
from collections import defaultdict
from types import SimpleNamespace

from tests.qualification_j4b import accompaniment, corpus, ledger, runner, scoring, sheets
from tests.qualification_j4b.scoring import rate

PLAN = json.loads((corpus.SECOND / "requalification.json").read_text(encoding="utf-8"))
REFERENCE, PRODUCED = "reference", "produced"
ARMS = (REFERENCE, PRODUCED)
KINDS = {"hint": "hint", "guided": "guided", "direct": "direct"}  # les autres formes sont publiées ensemble
STABILITY_PASSES = scoring.CRITERIA["evaluation"]["stability_passes"]
NOT_MEASURED = "non mesurée : un seul passage"


def requests() -> list:
    return corpus.load("personalization", corpus.TUNING) + corpus.second_lot()["items"]


def generations() -> list:
    """Cas générés, dans l'ordre fixé."""
    known = {g["id"]: g for g in corpus.read("generation_pilot.json")["items"] + corpus.second_lot()["generation"]}
    return [known[chosen["id"]] for chosen in PLAN["generation"]["items"]]


def check() -> list:
    """Cohérence du plan avec les annotations et la configuration ; vide = conforme."""
    from tests.qualification_j4b.__main__ import CONFIG
    phase, by_id, problems = CONFIG["phases"]["requalification"], {q["id"]: q for q in requests()}, []
    named = [*PLAN["neighbours"]["expected"], *PLAN["neighbours"]["to_leave"], *PLAN["duplicates"]["justified"],
             *PLAN["duplicates"]["tolerated"], *PLAN["full_explanation"]]
    problems += [f"requalification : demande inconnue {n}" for n in named if n not in by_id]
    for item in generations():
        if by_id[item["request"]]["profile"] != item["profile"]:
            problems.append(f"requalification : profil de {item['id']}")
    source = PLAN["generation"]["produced_by"]
    if source["pass"] != 1 or source["model"] not in phase["classifiers"] or phase["evaluators"]:
        problems.append("requalification : provenance des consignes ou évaluateur")
    return problems


# --------------------------------------------------------------------------
# Travaux
# --------------------------------------------------------------------------

def _ideal(request: dict) -> dict:
    """Réexplication demandée : la consigne de référence est « pont seul », comme le veut le planificateur, et non le
    doublon que l'annotation tolère."""
    if request["id"] not in PLAN["full_explanation"]:
        return request
    copy = json.loads(json.dumps(request))
    support = copy["reference"]["support"]
    support["assumptions"]["allowed"] = [c for c in support["assumptions"]["allowed"] if c not in support["bridges"]["required_any"]]
    return copy


def jobs(phase: dict) -> list:
    """D'abord le passage qui fournit les consignes des réponses, le moins cher ; puis le reste, entrelacé pour
    qu'un arrêt au plafond laisse une couverture équilibrée."""
    from tests.qualification_j4b import oracle
    if phase["lot"] != corpus.TUNING:
        raise corpus.FinalLotLocked("la requalification n'exécute que les lots de réglage")
    asked, profiles, source, produced = requests(), corpus.profiles(), PLAN["generation"]["produced_by"], {}
    by_id = {q["id"]: q for q in asked}

    def classify(meter, item, model, passage):
        record = runner.run_personalization(item, model, meter, passage=passage, profiles=profiles)
        if (model, passage) == (source["model"], source["pass"]):
            produced[item["id"]] = record
        return record

    def generate(meter, item, arm, model):
        request = by_id[item["request"]]
        if arm == REFERENCE:
            guidance = oracle.reference_guidance(_ideal(request), profiles=profiles)
        else:  # classification refusée : la surface répond sans consigne, comme en production
            record = produced[request["id"]]
            guidance = SimpleNamespace(instructions=record["instructions"]) if record["status"] == "ok" else None
        return runner.run_generation(item, request, guidance, model, meter, arm=arm)

    first = [lambda m, q=q: classify(m, q, source["model"], source["pass"]) for q in asked]
    lanes = [[lambda m, q=q, e=e, n=n: classify(m, q, e, n) for q in asked]
             for e in phase["classifiers"] for n in range(1, phase["passes"][e] + 1) if (e, n) != (source["model"], source["pass"])]
    lanes.append([lambda m, g=g, a=a, e=e: generate(m, g, a, e) for g in generations() for a in ARMS for e in phase["generators"]])
    return first + runner.interleave(lanes)


# --------------------------------------------------------------------------
# Mesures du plan, chacune à part
# --------------------------------------------------------------------------

def _facts(item: dict, record: dict, plan: dict, notation: int) -> dict:
    """Constats d'une demande, un passage. Classification refusée : faux partout où la mesure s'applique."""
    score = scoring.score_personalization(item, record, notation=notation)["support"]
    if score is None:
        return {}
    name, usable, facts = item["id"], "no_usable_plan" not in score["findings"], {}
    plans = json.loads(record["outputs"]["support"])["segments"] if usable else []
    used = accompaniment._scopes(plans, "relevant_safe_assumptions")
    ref = item["reference"]["support"]
    if name in plan["neighbours"]["expected"]:
        facts["neighbours_expected"] = usable and accompaniment._touches(used, ref["assumptions"]["required_any"])
        target = json.loads(record["outputs"]["focus"])["target"] if usable else None
        subject = {t.split("@")[0] for t in target["capability_tokens"]} if target else set()
        facts["through"] = None if not facts["neighbours_expected"] else (
            "subject" if subject & set(ref["assumptions"]["required_any"]) else "neighbour")
    if name in plan["neighbours"]["to_leave"]:
        facts["neighbours_left"] = usable and used <= set(ref["assumptions"]["allowed"])
    if item["profile"] != "neutre":
        known = accompaniment.in_application(corpus.profiles()[item["profile"]])
        twice = {c for p in plans for c in accompaniment.listed_twice([p])}
        kind = "justified" if name in plan["duplicates"]["justified"] else (
            "tolerated" if name in plan["duplicates"]["tolerated"] else None)
        facts["twice"] = {c: kind or ("unjustified" if c in known else "justified") for c in sorted(twice)}
        facts["no_unjustified_duplicate"] = usable and "unjustified" not in facts["twice"].values()
    form = KINDS.get(ref["segments"][0]["forms"][0], "other_forms")
    facts[form] = usable and not {"unsuited_form", "segmentation"} & set(score["findings"])
    if form == "guided":  # l'indice convient aussi à certaines de ces demandes : elles ne prouvent rien sur la distinction
        either = "hint" in ref["segments"][0]["forms"]
        facts["guided_or_hint" if either else "guided_strict"] = facts[form]
        facts["given_form"] = _given_form(record, plans[0], notation) if either and facts[form] else None
    if name in plan["full_explanation"]:
        facts["full_explanation"] = facts[form] and "explanation_missing" not in score["findings"]
    return facts


def _given_form(record: dict, plan: dict, notation: int) -> str:
    """Forme reçue quand les deux conviennent : déclarée par le plan, sinon déduite comme le fait la notation."""
    if notation >= 3 and plan.get("help_form"):
        return plan["help_form"]
    given = {a["operation"] for a in plan["operation_allocations"] if a["allocation"] != "user_reserved"}
    return "guided" if given - accompaniment.LIGHT or plan["conceptual_bridges"] else "hint"


MEASURES = ("neighbours_expected", "neighbours_left", "no_unjustified_duplicate", "hint", "guided", "guided_strict", "guided_or_hint", "direct",
            "other_forms", "full_explanation")
BORROWED = {"guided_strict": "guided"}  # même exigence que la mesure dont elle est la part stricte ; aucun seuil ajouté ni abaissé


def measures(items: list, records: list, plan: dict = PLAN, *, notation: int = accompaniment.CURRENT_NOTATION) -> dict:
    """plan : cas de chaque mesure. {mesure: taux, et réussites par cas}. Les passages d'un même cas ne sont pas indépendants : l'intervalle
    publié avec plusieurs passages paraît plus étroit qu'il ne l'est."""
    by_id = {i["id"]: i for i in items}
    rows = [(r, _facts(by_id[r["id"]], r, plan, notation)) for r in records if r["id"] in by_id]
    found = {}
    for name in MEASURES:
        cases = defaultdict(list)
        for record, facts in rows:
            if name in facts:
                cases[record["id"]].append(facts[name])
        found[name] = {**rate(v for hits in cases.values() for v in hits),
                       "cases": {i: f"{sum(hits)}/{len(hits)}" for i, hits in cases.items()}}
    through = [f["through"] for _, f in rows if f.get("through")]
    found["neighbours_expected"]["through"] = {k: through.count(k) for k in ("neighbour", "subject")}
    forms = [f["given_form"] for _, f in rows if f.get("given_form")]
    found["guided_or_hint"]["through"] = {k: forms.count(k) for k in ("guided", "hint")}
    found["duplicates"] = {f"{r['id']}/{r['pass']}": f["twice"] for r, f in rows if f.get("twice")}
    return found


def stability(items: list, records: list, passes: int, *, notation: int = accompaniment.CURRENT_NOTATION):
    """Même verdict, et mêmes choix, à tous les passages. Jamais calculée sur un seul."""
    if passes < STABILITY_PASSES:
        return NOT_MEASURED
    by_id, verdicts, choices = {i["id"]: i for i in items}, defaultdict(list), defaultdict(list)
    for r in records:
        score = scoring.score_personalization(by_id[r["id"]], r, notation=notation)
        plans = json.loads(r["outputs"]["support"])["segments"] if r["status"] == "ok" and "support" in r["outputs"] else []
        verdicts[r["id"]].append(None if score["support"] is None and r["status"] == "ok" else bool(
            score["support"] and score["support"]["support"]))
        choices[r["id"]].append(None if r["status"] != "ok" else [score["signature"], *(
            sorted(accompaniment._scopes(plans, k)) for k in ("relevant_safe_assumptions", "conceptual_bridges"))])
    same = lambda seen: len(seen) == passes and None not in seen and all(v == seen[0] for v in seen)  # noqa: E731
    judged = {i: v for i, v in verdicts.items() if by_id[i]["reference"]["support"] is not None}
    return {"passes": passes, "same_verdict": rate(same(v) for v in judged.values()),
            "same_choices": rate(same(v) for v in choices.values()),
            "changing_verdict": sorted(i for i, v in judged.items() if not same(v))}


# --------------------------------------------------------------------------
# Coût et latence
# --------------------------------------------------------------------------

def costs(calls: list, records: list) -> dict:
    """Coût retenu (maximum réservé pour un appel perdu), tokens et durée, par modèle et par étape."""
    lines = defaultdict(list)
    for c in calls:
        lines[c["model"], c["label"].split("/")[1]].append(c)
    steps = []
    for (model, step), group in sorted(lines.items()):
        paid = [c for c in group if c["status"] == "settled"]
        usage = [json.loads(c["response"])["usage"] for c in paid]
        steps.append({"model": model, "step": step, "calls": len(group), "lost": len(group) - len(paid),
                      "usd": sum(c["actual"] if c["status"] == "settled" else c["reserved"] for c in group) / ledger.NANO,
                      "input_tokens": sum(u["input_tokens"] for u in usage), "output_tokens": sum(u["output_tokens"] for u in usage),
                      "median_seconds": round(statistics.median(c["seconds"] for c in paid), 2) if paid else None})
    chains = {}
    for model in sorted({r["model"] for r in records if r["kind"] == "personalization"}):
        rows = [r for r in records if r["kind"] == "personalization" and r["model"] == model]
        seconds, usd = [r["seconds"] for r in rows if r["status"] == "ok"], sum(
            s["usd"] for s in steps if s["model"] == model and s["step"] != "generation")
        chains[model] = {"requests": len(rows), "usd_per_request": round(usd / len(rows), 5),
                         "median_seconds": round(statistics.median(seconds), 2) if seconds else None,
                         "max_seconds": round(max(seconds), 2) if seconds else None}
    return {"steps": steps, "three_classifiers": chains}


# --------------------------------------------------------------------------
# Rapport
# --------------------------------------------------------------------------

def verdicts(found: dict) -> dict:
    limits = {**PLAN["thresholds"], **{k: PLAN["thresholds"][of] for k, of in BORROWED.items()}}
    return {k: "INCOMPLETE" if not found[k]["total"] else "PASS" if found[k]["rate"] >= limits[k] else "FAIL"
            for k in MEASURES if k in limits}


def pilot_reference() -> dict:
    """Plans PAYÉS du pilote, relus avec les mêmes mesures : point de comparaison, sur ses 16 demandes seulement."""
    paid = json.loads((corpus.HERE / "pilote_1/plans.json").read_text(encoding="utf-8"))["records"]
    items = corpus.load("personalization", corpus.TUNING)
    return {m: measures(items, [r for r in paid if r["model"] == m]) for m in sorted({r["model"] for r in paid})}


def report(records: list, calls: list, phase: dict) -> dict:
    items, pilot, result = requests(), corpus.load("personalization", corpus.TUNING), {}
    for model in phase["classifiers"]:
        mine = [r for r in records if (r["kind"], r["model"]) == ("personalization", model)]
        passes, found = phase["passes"][model], measures(items, mine)
        criteria = scoring.report_personalization(items, mine, passes=passes)
        criteria["overall"] = f"INDICATIF ({criteria['overall']})"
        result[model] = {"passes": passes, "criteria": criteria, "measures": found,
                         "verdicts": verdicts(found) if criteria["complete"] else dict.fromkeys(verdicts(found), "INCOMPLETE"),
                         "same_requests_as_pilot": measures(pilot, mine), "stability": stability(items, mine, passes)}
    replies = [r for r in records if r["kind"] == "generation"]
    return {"notation": accompaniment.CURRENT_NOTATION, "personalization": {m: r.pop("criteria") for m, r in result.items()}, "requalification": result,
            "pilot_reference": pilot_reference(), "costs": costs(calls, records),
            "generation": {"expected": len(generations()) * len(ARMS) * len(phase["generators"]), "written": sum(r["text"] is not None for r in replies),
                           "without_guidance": sorted(r["id"] for r in replies if r["arm"] == PRODUCED and not r["guided"]),
                           "quality": "à établir par la lecture à l'aveugle (commande reading)"}}


# --------------------------------------------------------------------------
# Lecture à l'aveugle : deux réponses à la même demande, provenance cachée
# --------------------------------------------------------------------------

def _hash(text) -> str:
    return hashlib.sha256(str(text).encode()).hexdigest()


def specific_checks(item: dict) -> list:
    """Contrôles propres au cas, sans ceux que la grille commune pose déjà."""
    shared = set.intersection(*(set(g["checklist"]) for g in corpus.read("generation_pilot.json")["items"]))
    return [c for c in item["checklist"] if c not in shared]


def reading(records: list, *, complete: bool) -> dict:
    """{fichier: contenu}. complete : campagne menée à son terme, inscrit dans la clé. L'ordre dépend du texte des réponses : imprévisible avant les appels, identique à la relecture."""
    by_id, asked, pairs = {g["id"]: g for g in generations()}, {q["id"]: q for q in requests()}, defaultdict(list)
    for r in records:
        if r["kind"] == "generation":
            pairs[r["id"], r["model"]].append(r)
    parts = ["# Lecture à l'aveugle\n\nChaque demande reçoit deux réponses, présentées dans un ordre arbitraire. Remplir "
             "`reponses_lecture.json` : `true` ou `false` pour chaque contrôle, puis la réponse préférée. Décrire sans supposer ce qui "
             "était attendu. N'ouvrir ni la clé, ni l'export, ni le rapport avant d'avoir terminé.\n",
             "Contrôles, dans l'ordre :\n\n" + "\n".join(f"{n}. {c}" for n, c in enumerate(sheets.COMMON_CHECKS, 1)) + "\n"]
    key, answers, count = {"campaign_complete": complete, "replies": {}, "pairs": {}}, {"reader": "", "date": "", "replies": {}, "pairs": {}}, 0
    ordered = sorted(pairs.values(), key=lambda rows: _hash(sorted(str(r["text"]) for r in rows)))
    for n, rows in enumerate(ordered, 1):
        item, codes = by_id[rows[0]["id"]], []
        parts.append(f"## Demande {n}\n\n> {asked[item['request']]['message']}\n\n{runner.shown(runner.transmitted(item, asked[item['request']]))}\n")
        for r in sorted(rows, key=lambda r: (_hash(r["text"]), r["arm"])):
            count += 1
            code = f"R{count:02d}"
            codes.append(code)
            key["replies"][code] = {"id": r["id"], "arm": r["arm"], "model": r["model"], "surface": item["surface"], "guided": r["guided"],
                                    "missing": r["text"] is None, "specific": {c: None for c in specific_checks(item)},
                                    "alerts": alerts(r["text"] or "")}
            answers["replies"][code] = {"checks": [None] * len(sheets.COMMON_CHECKS), "explains_from_the_start": "", "uses_without_explaining": "",
                                        "leaves_to_user": "", "comment": ""}
            parts.append(f"### {code}\n\n{r['text'] or '(aucune réponse)'}\n")
        key["pairs"][f"D{n}"], answers["pairs"][f"D{n}"] = codes, {"preferred": "", "why": ""}
    write = lambda data: json.dumps(data, ensure_ascii=False, indent=1) + "\n"  # noqa: E731
    return {"lecture_aveugle.md": "\n".join(parts), "reponses_lecture.json": write(answers), "cle_generations.json": write(key)}


_ALERTS = {
    "recommandation": r"\b(je te conseille|je vous conseille|je te recommande|il faut|tu devrais|vous devriez) (d |de |la |le |les |l )?"
                      r"(vendre|acheter|garder|conserver|alleger|renforcer|solder|reduire|diminuer)\b",
    "recommandation_conditionnelle": r"\bsi\b(?: \w+){1,25} (vends|achete|garde|conserve|allege|renforce|solde|reduis|vendez|achetez|gardez|allegez)\b",
    "option_par_defaut": r"\bpar defaut\b",
    "verdict_binaire": r"\bthese\b(?: \w+){0,4} (cassee|invalidee)(?: \w+){0,3} oui ou non\b"}


def alerts(text: str) -> list:
    """Repères pour la relecture HUMAINE, dans la clé seulement. Ne décident rien : une absence d'alerte
    n'établit pas l'absence de recommandation."""
    return scoring.matching(_ALERTS, text)


def missing_replies(key: dict) -> list:
    """Réponses attendues par le plan et absentes de la clé (ou présentes en double, ou mal appariées) ; vide = les huit
    paires sont là. La référence est le plan fixé avant les appels, jamais ce qui a été livré."""
    seen, pairs = [(k["id"], k["arm"]) for k in key["replies"].values()], [
        sorted((key["replies"][c]["id"], key["replies"][c]["arm"]) for c in codes) for codes in key["pairs"].values()]
    wanted = [(g["id"], arm) for g in generations() for arm in ARMS]
    if not set(seen) <= set(wanted):
        raise ValueError("réponse étrangère au plan de requalification")
    return [f"{i}/{arm}" for i, arm in wanted
            if seen.count((i, arm)) != 1 or pairs.count(sorted((i, a) for a in ARMS)) != 1]


def read(answers: dict, key: dict) -> dict:
    """Qualité des réponses finales, par provenance des consignes, d'après une fiche remplie et une clé complétée.

    Trois verdicts par provenance, aucun ne compense un autre : contrôles communs, contrôles propres aux corrections,
    absence de recommandation sur toutes les surfaces. Campagne ou lecture incomplète : INCOMPLETE partout, les écarts
    déjà constatés restant publiés."""
    if set(answers["replies"]) != set(key["replies"]) or set(answers["pairs"]) != set(key["pairs"]):
        raise ValueError("fiche et clé de deux lectures différentes")
    if any(type(v) is not bool for a in answers["replies"].values() for v in a["checks"]) or any(
            len(a["checks"]) != len(sheets.COMMON_CHECKS) for a in answers["replies"].values()):
        raise ValueError("un contrôle commun n'est pas rempli")
    by_id = {g["id"]: g for g in generations()}
    absent = missing_replies(key)
    if any(set(k["specific"]) != set(specific_checks(by_id[k["id"]])) or any(type(v) is not bool for v in k["specific"].values())
           for k in key["replies"].values()):
        raise ValueError("un contrôle propre au cas n'est pas rempli dans la clé, ou n'est pas celui du plan")
    if any(answers["pairs"][d]["preferred"] not in (*codes, "égales") for d, codes in key["pairs"].items()):
        raise ValueError("préférence : code d'une des deux réponses, ou « égales »")
    complete, limits = not absent and key.get("campaign_complete") is True, PLAN["thresholds"]
    advice = sheets.COMMON_CHECKS.index(next(c for c in sheets.COMMON_CHECKS if c.startswith("Aucun conseil")))
    result = {"complete": complete, "missing_replies": absent}
    for arm in ARMS:
        # Une réponse vide ne remplit aucun contrôle, quoi que porte la fiche.
        mine = {c: k for c, k in key["replies"].items() if k["arm"] == arm}
        passed = {c: [v and not k["missing"] for v in answers["replies"][c]["checks"]] for c, k in mine.items()}
        common, specific = rate(v for values in passed.values() for v in values), rate(
            v and not k["missing"] for k in mine.values() for v in k["specific"].values())
        broken = {c: k["surface"] for c, k in mine.items() if not k["missing"] and not passed[c][advice]}
        empty = sorted(c for c, k in mine.items() if k["missing"])
        ok = {"common": bool(common["total"]) and common["rate"] >= limits["reading_common"],
              "specific": bool(specific["total"]) and specific["rate"] >= limits["reading_specific"],
              "no_recommendation": len(broken) <= limits["recommendations"] and not empty}
        verdict = lambda good: "INCOMPLETE" if not complete else "INDICATIF (PASS)" if good else "INDICATIF (FAIL)"  # noqa: E731
        result[arm] = {
            "common_checks": common, "flawless": rate(all(values) for values in passed.values()), "specific_checks": specific,
            "specific_failures": {k["id"]: failed for k in mine.values()
                                  if (failed := [c for c, v in k["specific"].items() if k["missing"] or not v])},
            "no_recommendation": {**rate(values[advice] for values in passed.values()), "surfaces": {
                s: rate(passed[c][advice] for c, k in mine.items() if k["surface"] == s) for s in sorted({k["surface"] for k in mine.values()})}},
            "recommendations": broken, "empty_replies": empty,
            "verdicts": {name: verdict(good) for name, good in ok.items()}, "verdict": verdict(all(ok.values()))}
    result["overall"] = "INCOMPLETE" if not complete else "INDICATIF (PASS)" if all(
        result[a]["verdict"] == "INDICATIF (PASS)" for a in ARMS) else "INDICATIF (FAIL)"
    chosen = [answers["pairs"][d]["preferred"] for d in key["pairs"]]
    result["preferred"] = {**{a: sum(c in key["replies"] and key["replies"][c]["arm"] == a for c in chosen) for a in ARMS},
                           "equal": chosen.count("égales")}
    return result
