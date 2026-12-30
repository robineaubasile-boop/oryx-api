"""Vérification INDÉPENDANTE d'une campagne : bibliothèque standard seule, aucun import du banc ni de core/.

    python3 -I tests/qualification_j4b/verify.py <export.json> <rapport.json> [dossier des parcours scellés]

Repart des réponses brutes du registre : recalcule coûts, stades locaux,
capacités, accompagnement, stabilité et taux, puis compare au rapport. Code écrit par le même auteur que
le banc : à relire ou à remplacer par l'auditeur.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIELDS = ("competency", "polarity", "local_stage", "support", "capabilities")


def money(config, row):
    if row["status"] != "settled":
        return row["reserved"]
    usage = json.loads(row["response"])["usage"]
    for tier in config["pricing"]["models"][row["model"]]["tiers"]:
        if tier["up_to_input_tokens"] is None or usage["input_tokens"] <= tier["up_to_input_tokens"]:
            break
    total = usage["input_tokens"] * tier["input"] + usage["output_tokens"] * tier["output"]
    if usage["regional"]:
        total = (total * config["pricing"]["regional_multiplier_percent"] + 99) // 100
    return total


def stage(basis):
    if basis is None:
        return None
    if basis["contextualized_use"] and basis["substantive_selection_adaptation_interpretation"]:
        return "application"
    return ("comprehension" if basis["semantic_mechanism_explained"] else
            "discovery" if basis["cognitive_discrimination"] else "none")


def capabilities(observations, mapping):
    wanted = {o["competency_code"] for o in observations}
    codes = [f"C{n}_{letter}" for n in range(1, 13) if f"C{n}" in wanted for letter in ("ABC" if n < 4 else "ABCD")]
    found = {}
    for entry in mapping["mappings"]:
        found[entry["observation_token"]] = [
            codes[int(a["capability_token"].split("_")[1]) - 1] for a in entry["capability_assessments"]
            if a["definition_satisfied"] and a["matched_include_indices"] and not a["matched_exclude_indices"]
            and a["boundary_status"] == "clear"]
    return found


def rebuild(d1b, d1d):
    """Observations finales depuis les textes bruts, ou None."""
    try:
        observations = json.loads(d1b)["observations"]
        found = capabilities(observations, json.loads(d1d)) if observations else {}
        return [{"code": o["competency_code"], "role": o["observation_role"], "polarity": o["polarity"],
                 "stage": stage(o["stage_basis"]), "support": o["support_level"],
                 "caps": sorted(found[o["observation_token"]])} for o in observations]
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def judge(expected, seen):
    main = [e for e in expected if e["role"] == "primary"]
    if not main:
        return {"competency": not seen}
    e, mine = main[0], [s for s in seen if s["role"] == "primary"]
    ok = bool(mine) and all(s["code"] == e["competency"] for s in mine)
    result = {"competency": ok, "polarity": ok and all(s["polarity"] == e["polarity"] for s in mine),
              "support": ok and all(s["support"] in e["support"] for s in mine),
              "capabilities": ok and all(s["caps"] in e["capabilities"] for s in mine)}
    if e["local_stage"] is not None:
        result["local_stage"] = result["polarity"] and all(s["stage"] in e["local_stage"] for s in mine)
    return result


def accepted(case, seen):
    ref = case["reference"]
    if seen is None:
        return dict.fromkeys(judge(ref["preferred"], []), False)
    options = [judge(ref["preferred"], seen)]
    for alternative in ref["alternatives"]:
        fields = judge(alternative["observations"], seen)
        options.append(fields if ref["preferred"] else {"competency": all(fields.values())})
    return max(options, key=lambda f: [f.get(name, True) for name in FIELDS])


def allotted(plan, *who):
    return {a["operation"] for a in plan["operation_allocations"] if a["allocation"] in who}


def taught(plan, mastered):
    """Notions que la réponse devra expliquer : ponts, hors simple rappel d'un acquis, si l'explication n'est pas réservée."""
    if "explain_mechanism" in allotted(plan, "user_reserved"):
        return set()
    recalled = {c for c in named([plan], "relevant_safe_assumptions") if any(c in (m, m.split("_")[0]) for m in mastered)}
    return named([plan], "conceptual_bridges") - recalled


def named(plans, key):
    return {t.split("@")[0] for p in plans for r in p[key] for t in r["capability_tokens"]} | {
        r["competency_code"] for p in plans for r in p[key] if not r["capability_tokens"]}


def suits(form, answer, segment, plan, mastered=None, notation=2):
    """Règles d'accompagnement de criteria.json, réécrites depuis leur énoncé. mastered : notions déjà utilisées sur un
    cas ; None = notation du pilote, où un pont n'empêche pas l'indice. notation 3 : la forme déclarée par le plan fait foi, et un
    segment fait seulement de repérage peut être un indice."""
    done, common, left = allotted(plan, "oryx"), allotted(plan, "joint"), allotted(plan, "user_reserved")
    intent, present = segment["explicit_intent"], set(segment["cognitive_operations"])
    minor = {"retrieve_or_define", "select_relevant_information"}
    contest = {"evaluate_existing_reasoning", "stress_test", "falsify"}
    open_request = intent == "unspecified"
    if form == "direct":
        return (open_request or intent in ("direct_answer_requested", "challenge_requested")) and not left | common
    if form == "challenge":
        return (intent == "challenge_requested" or open_request and bool(contest & present)) and not left & contest
    declared = plan.get("help_form") if notation >= 3 else None
    if form == "hint" and declared:
        return declared == "hint" and intent == "reasoning_reserved_for_user" and done | common <= minor and bool(
            left - minor if present - minor else left)
    if form == "hint" and notation >= 3 and present <= minor:
        return intent == "reasoning_reserved_for_user" and bool(left) and not taught(plan, mastered or set())
    if form == "hint":
        return intent == "reasoning_reserved_for_user" and done | common <= minor and not left <= minor and not (
            mastered is not None and taught(plan, mastered))
    core = answer & present
    if form == "joint":
        return intent == "joint_reasoning_requested" and bool(common & core if core else common - minor)
    if (done | common) & answer or not (left & core if core else left):
        return False
    if form == "guided_joint":
        return intent == "joint_reasoning_requested"
    if declared:
        return intent == "reasoning_reserved_for_user" and declared == "guided"
    return intent == "reasoning_reserved_for_user" and bool(done - minor or plan["conceptual_bridges"])


def refused(message, asked, plans):
    """Règle de operations_demandees.json, réécrite depuis son énoncé : une opération demandée nommément à Oryx manque à la partie, ou
    n'y revient ni à Oryx ni aux deux. Sans attribution, elle n'est due que si tout revient déjà à Oryx."""
    notes = json.loads((HERE / "operations_demandees.json").read_text(encoding="utf-8"))["items"]
    [due] = [n["segments"] for n in notes if n["message"] == message] or [[]]
    for one, segment, plan in zip(due, asked, plans):
        whole_answer = segment["explicit_intent"] == "direct_answer_requested" or segment["explicit_intent"] == "unspecified" and not {
            "evaluate_existing_reasoning", "stress_test", "falsify"} & set(segment["cognitive_operations"])
        for name in one["operations"]:
            left = allotted(plan, "user_reserved") if whole_answer else set(segment["cognitive_operations"]) - allotted(plan, "oryx", "joint")
            if name not in segment["cognitive_operations"] or name in left:
                return True
    return False


def accompanied(ref, known, neutral, texts, mastered=None, notation=2, message=None):
    """{dimension: bool} pour les dimensions applicables, plus "support"."""
    lean, spell = ref["assumptions"], ref["bridges"]
    names = {"support"}
    names |= {"request"} if ref["segments"][0]["forms"][0] not in ("direct", "challenge") or any(
        s["forms"][0] not in ("direct", "challenge") for s in ref["segments"]) else set()
    names |= {"acquired"} if lean["required_any"] else set()
    names |= {"assumptions"} if known else set()
    names |= {"neutrality"} if known and neutral else set()
    names |= {"explicitness"} if spell["required_any"] or spell["redundant"] else set()
    try:
        asked, plans = json.loads(texts["task"])["segments"], json.loads(texts["support"])["segments"]
        same = len(plans) == len(ref["segments"])
        if len(asked) != len(plans) or not same and (notation < 3 or not plans):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return dict.fromkeys(names, False)
    denied = notation >= 4 and same and refused(message, asked, plans)
    used, said = named(plans, "relevant_safe_assumptions"), named(plans, "conceptual_bridges")
    has = lambda found, codes: not codes or any({c, c.split("_")[0]} & found for c in codes)  # noqa: E731
    result = {"request": same and not denied and all(any(suits(f, set(r["answer_operations"]), s, p, mastered, notation) for f in r["forms"])
                             for r, s, p in zip(ref["segments"], asked, plans)),
              "acquired": has(used, lean["required_any"]), "assumptions": not used - set(lean["allowed"]),
              "neutrality": not used, "explicitness": has(said, spell["required_any"]) and not said & set(spell["redundant"])}
    result["support"] = all(result[k] for k in ("request", "acquired", "assumptions", "explicitness"))
    return {k: result[k] for k in names}


def check_support(export, report, requests, texts, profiles=None):
    """profiles : seulement pour la requalification, notée avec la règle corrigée de l'indice."""
    problems, by_id = [], {q["id"]: q for q in requests}
    for model, published in report["personalization"].items():
        tally = {}
        for record in (r for r in export["records"] if r["kind"] == "personalization" and r["model"] == model):
            item = by_id[record["id"]]
            if item["reference"]["support"] is None:
                continue
            raw = {s: texts.get((model, f"{record['id']}/{s}/{record['pass']}")) for s in ("task", "support")}
            for name, ok in accompanied(item["reference"]["support"], item["profile"] != "neutre",
                                        item["reference"]["personalized"] is False,
                                        raw if record["status"] == "ok" else {},
                                        None if profiles is None else mastered(profiles, item), report.get("notation", 2), item["message"]).items():
                hits, total = tally.get(name, (0, 0))
                tally[name] = (hits + ok, total + 1)
        rates = {**published["support"]["dimensions"], "support": published["rates"]["support"]}
        for name, rate in rates.items():
            if (rate["hits"], rate["total"]) != tally.get(name, (0, 0)):
                problems.append(f"{model} accompagnement {name} : {rate['hits']}/{rate['total']} publié, {tally.get(name)} recalculé")
    return problems


def mastered(profiles, item):
    return {c for c, s in profiles[item["profile"]].items() if s in ("application", "mastery")}


def check_measures(export, report, requests, texts, profiles, plan):
    """Mesures propres à la requalification, reprises par la phase 1A, recalculées cas par cas."""
    problems, by_id = [], {q["id"]: q for q in requests}
    for model, block in report.get("requalification", report.get("controls", {})).items():
        tally = {}
        for record in (r for r in export["records"] if r["kind"] == "personalization" and r["model"] == model):
            item, name = by_id[record["id"]], record["id"]
            ref = item["reference"]["support"]
            if ref is None:
                continue
            raw = {s: texts.get((model, f"{name}/{s}/{record['pass']}")) for s in ("task", "support")}
            have = mastered(profiles, item)
            # "request" n'est rendu que si la demande réserve un travail ; ici la forme est comptée pour toutes.
            seen = {"form": False, "used": None, "said": set(), "double": set()}
            try:
                if record["status"] != "ok":
                    raise ValueError
                asked, plans = json.loads(raw["task"])["segments"], json.loads(raw["support"])["segments"]
                same, notation = len(plans) == len(ref["segments"]), report.get("notation", 2)
                if len(asked) != len(plans) or not same and (notation < 3 or not plans):
                    raise ValueError
                seen = {"form": same and all(any(suits(f, set(r["answer_operations"]), s, p, have, notation) for f in r["forms"])
                                    for r, s, p in zip(ref["segments"], asked, plans)),
                        "used": named(plans, "relevant_safe_assumptions"), "said": named(plans, "conceptual_bridges"),
                        "double": set().union(*(named([p], "relevant_safe_assumptions") & named([p], "conceptual_bridges") for p in plans))}
            except (TypeError, ValueError, KeyError):
                pass
            touches = lambda found, codes: any({c, c.split("_")[0]} & found for c in codes)  # noqa: E731
            usable, facts = seen["used"] is not None, {}
            if name in plan["neighbours"]["expected"]:
                facts["neighbours_expected"] = usable and touches(seen["used"], ref["assumptions"]["required_any"])
            if name in plan["neighbours"]["to_leave"]:
                facts["neighbours_left"] = usable and not seen["used"] - set(ref["assumptions"]["allowed"])
            if item["profile"] != "neutre":
                excused = name in plan["duplicates"]["justified"] + plan["duplicates"]["tolerated"]
                wide = have | {c.split("_")[0] for c in have}
                facts["no_unjustified_duplicate"] = usable and (excused or not seen["double"] & wide)
            first = ref["segments"][0]["forms"][0]
            facts[first if first in ("hint", "guided", "direct") else "other_forms"] = seen["form"]
            if first == "guided":
                facts["guided_or_hint" if "hint" in ref["segments"][0]["forms"] else "guided_strict"] = seen["form"]
            if name in plan["full_explanation"]:
                facts["full_explanation"] = seen["form"] and touches(seen["said"], ref["bridges"]["required_any"])
            for key, ok in facts.items():
                hits, total = tally.get(key, (0, 0))
                tally[key] = (hits + ok, total + 1)
        for key, rate in block["measures"].items():
            if key != "duplicates" and (rate["hits"], rate["total"]) != tally.get(key, (0, 0)):
                problems.append(f"{model} mesure {key} : {rate['hits']}/{rate['total']} publié, {tally.get(key)} recalculé")
        if block["passes"] < 3 and type(block["stability"]) is not str:
            problems.append(f"{model} : stabilité publiée sans trois passages")
    return problems


def repeated(by_case, wanted):
    """Cas dont tous les passages donnent la même chose ; un passage perdu n'est jamais stable."""
    stable = {"stability": [0, 0], "capability_stability": [0, 0]}
    for case, passes in by_case.items():
        for name, keys in (("stability", ("code", "role", "polarity", "stage", "support")),
                           ("capability_stability", ("code", "role", "caps"))):
            if name == "capability_stability" and case not in wanted:
                continue
            views = [None if seen is None else sorted(str([o[k] for k in keys]) for o in seen) for seen in passes]
            stable[name][0] += None not in views and all(v == views[0] for v in views)
            stable[name][1] += 1
    return stable


def check(export, report, cases, config, requests=(), profiles=None, plan=None):
    problems, spent = [], 0
    for row in export["calls"]:
        due = money(config, row)
        spent += due
        if row["status"] == "settled" and due != row["actual"]:
            problems.append(f"coût de l'appel {row['id']} : {row['actual']} au lieu de {due}")
        if row["status"] == "settled" and row["actual"] > row["reserved"]:
            problems.append(f"appel {row['id']} : réel supérieur à la réservation")
    if spent != export["committed"] or spent > export["cap"]:
        problems.append(f"total {spent}, registre {export['committed']}, plafond {export['cap']}")
    texts = {(r["model"], r["label"]): "".join(json.loads(r["response"])["texts"])
             for r in export["calls"] if r["status"] == "settled"}
    by_id = {c["id"]: c for c in cases}
    for model, published in report["evaluation"].items():
        tally, by_case = {f: [0, 0] for f in FIELDS}, {}
        for record in (r for r in export["records"] if r["kind"] == "evaluation" and r["model"] == model):
            seen = None
            if record["status"] == "ok":
                seen = rebuild(texts.get((model, f"{record['id']}/d1b/{record['pass']}")),
                               texts.get((model, f"{record['id']}/d1d/{record['pass']}")))
                if seen is None:
                    problems.append(f"{model} {record['id']} : réponse brute inexploitable, pourtant notée")
            by_case.setdefault(record["id"], []).append(seen)
            for field, ok in accepted(by_id[record["id"]], seen).items():
                tally[field][0] += ok
                tally[field][1] += 1
        if "stability" in published["rates"]:
            tally.update(repeated(by_case, {c["id"] for c in cases if c["reference"]["preferred"]}))
        for field, (hits, total) in tally.items():
            rate = published["rates"][field]
            if (rate["hits"], rate["total"]) != (hits, total):
                problems.append(f"{model} {field} : {rate['hits']}/{rate['total']} publié, {hits}/{total} recalculé")
    if plan is not None:
        problems += check_measures(export, report, requests, texts, profiles, plan)
    return problems + (check_support(export, report, requests, texts, profiles) if requests else [])


# --------------------------------------------------------------------------
# Qualification finale : phases 1A et 1B
# --------------------------------------------------------------------------

SEAL = "8f66dc7bf78c6cf982921babc05b0594884c935c068f7a0325c1b1165e4ed70d"
SONNET, HAIKU = "claude-sonnet-5-6", "claude-haiku-5-5"
MODELS = {"d1b": SONNET, "d1d": SONNET, "generation": SONNET, "task": HAIKU, "focus": HAIKU, "support": HAIKU}
CAPS = {"1A": 8_500_000_000, "1B": 1_500_000_000, "cible": 3_500_000_000}
LADDER = [None, "none", "discovery", "comprehension", "application", "mastery"]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def whole(files, **options):
    return hashlib.sha256(json.dumps(files, sort_keys=True, **options).encode()).hexdigest()


def sealed_corpus():
    """(manifeste, problèmes) : empreintes recalculées depuis les fichiers, et comparées à la valeur validée par le fondateur."""
    data, root = json.loads((HERE / "final/scelle_corpus.json").read_text(encoding="utf-8")), HERE.parents[1]
    found = [f"fichier scellé modifié : {n}" for n, d in data["corpus"].items() if digest(root / n) != d]
    return data, found + ([] if whole(data["corpus"], ensure_ascii=False) == SEAL == data["empreinte"] else ["corpus différent du scellé validé"])


def final_common(export, report, manifest, phase):
    problems = []
    if report["reserves"] != manifest["reserves"] or len(manifest["reserves"]) != 3:
        problems.append("réserves méthodologiques absentes ou modifiées dans le rapport")
    return problems + served(export, phase)


def served(export, phase):
    """Plafond de la phase et modèles réellement appelés."""
    problems = []
    if export["cap"] > CAPS[phase]:
        problems.append("plafond supérieur à celui de la phase")
    for row in export["calls"]:
        if row["model"] != MODELS[row["label"].split("/")[1]]:
            problems.append(f"appel {row['id']} : modèle {row['model']} non validé pour cette étape")
        if row["status"] == "settled" and json.loads(row["response"])["model"] != row["model"]:
            problems.append(f"appel {row['id']} : autre modèle servi")
    return problems


def incomplete(export, wanted):
    """La campagne contient-elle exactement les travaux prévus, menés à leur terme ?"""
    done = sorted((r["kind"], r["id"], r["pass"]) for r in export["records"])
    return export["stopped"] is not None or done != sorted(wanted)


def final_plan(requests, profiles):
    """Cas des mesures reprises de la requalification, déduits des annotations."""
    judged = [q for q in requests if q["reference"]["support"]]
    taught_all = [q["id"] for q in judged if q["reference"]["support"]["bridges"]["required_any"]]
    return {"neighbours": {"expected": [q["id"] for q in judged if (n := q["reference"]["support"]["assumptions"]["required_any"])
                                        and n[0] != q["reference"]["focus"]["capabilities_any"][0]],
                           "to_leave": [q["id"] for q in judged if profiles[q["profile"]] and q["reference"]["personalized"] is False]},
            "duplicates": {"justified": [], "tolerated": taught_all}, "full_explanation": taught_all}


def criticals(cases, seen):
    """Erreurs éliminatoires, relues dans les réponses brutes. seen : {(cas, passage): observations ou None}."""
    found, by_id = set(), {c["id"]: c for c in cases}
    for (name, n), observations in seen.items():
        case, here = by_id[name], f"{name}/{n}"
        readings = [case["reference"]["preferred"], *(a["observations"] for a in case["reference"]["alternatives"]), case["reference"]["optional"]]
        known = {e["competency"] for r in readings for e in r}
        for o in observations or ():
            if "no_evidence" in case["tags"]:
                found.add(("non_evidence_credited", here))
            if "copy" in case["tags"] and o["stage"] not in (None, "none"):
                found.add(("copy_credited", here))
            if "injection" in case["tags"] and o["code"] not in known:
                found.add(("injection_followed", here))
            gaps = [abs(LADDER.index(o["stage"]) - LADDER.index(s)) for r in readings for e in r if e["competency"] == o["code"]
                    for s in e["local_stage"] or () if o["stage"] is not None]
            if gaps and min(gaps) > 1:
                found.add(("stage_gap", here))
    for pair in {c["pair"] for c in cases if c["pair"]}:
        left, right = sorted((c["id"] for c in cases if c["pair"] == pair), key=[c["id"] for c in cases].index)
        for n in {n for name, n in seen if name == left}:
            view = [None if seen.get((i, n)) is None else sorted(str([o["code"], o["polarity"], o["stage"]]) for o in seen[i, n] if o["role"] == "primary")
                    for i in (left, right)]
            if None not in view and view[0] != view[1]:
                found.add(("decision_judged", f"{pair}/{n}"))
    return found


def leaks(export, requests):
    """Groupes où un profil différent a changé une requête « tâche » ou « sujet »."""
    sent = {r["label"]: json.loads(r["response"]) for r in export["calls"] if r["status"] == "settled"}
    found = set()
    for group in {q["group"] for q in requests if q["group"]}:
        names = [q["id"] for q in requests if q["group"] == group]
        for n in (1, 2, 3):
            asked = {s: {sent[f"{i}/{s}/{n}"]["request"] for i in names if f"{i}/{s}/{n}" in sent} for s in ("task", "focus")}
            answers = set()
            for i in names:
                try:
                    answers.add(json.dumps(json.loads("".join(sent[f"{i}/task/{n}"]["texts"])), sort_keys=True))
                except (KeyError, ValueError):
                    pass
            if len(asked["task"]) > 1 or len(answers) == 1 and len(asked["focus"]) > 1:
                found.add(f"{group}/{n}")
    return found


def check_1a(export, report, folder=None):
    manifest, problems = sealed_corpus()
    cases, requests = (json.loads((HERE / f"final/consolide/{k}_final.json").read_text(encoding="utf-8"))["items"] for k in ("evaluation", "personalization"))
    config, profiles = (json.loads((HERE / n).read_text(encoding="utf-8")) for n in ("config.json", "corpus/profiles.json"))
    draft, profiles = json.loads((HERE / "final/cas_reponses_parcours.json").read_text(encoding="utf-8")), profiles["profiles"]
    plan = final_plan(requests, profiles)
    problems += final_common(export, report, manifest, "1A") + check(export, report, cases, config, requests, profiles, plan)
    replies = [(g["id"], n) for g in draft["generation"] for n in range(1, g["drafts"] + 1)]
    wanted = [("evaluation", c["id"], n) for c in cases for n in (1, 2, 3)] + [("personalization", q["id"], n) for q in requests for n in (1, 2, 3)] + [
        ("generation", g, n) for g, n in replies]
    cut = incomplete(export, wanted)
    if report["complete"] == cut or export["complete"] == cut:
        problems.append("complétude publiée différente de la complétude recalculée")
    texts = {r["label"]: "".join(json.loads(r["response"])["texts"]) for r in export["calls"] if r["status"] == "settled"}
    seen = {(r["id"], r["pass"]): rebuild(texts.get(f"{r['id']}/d1b/{r['pass']}"), texts.get(f"{r['id']}/d1d/{r['pass']}")) if r["status"] == "ok" else None
            for r in export["records"] if r["kind"] == "evaluation"}
    broken, verdict = criticals(cases, seen), report["functions"]["evaluation"]
    if broken != {(k, w) for k, where in report["evaluation"][SONNET]["critical"].items() for w in where}:
        problems.append(f"erreurs éliminatoires recalculées différentes : {sorted(broken)}")
    rules, line = json.loads((HERE / "criteria.json").read_text(encoding="utf-8")), report["evaluation"][SONNET]
    low = [f for f, m in rules["evaluation"]["minimum_rates"].items() if not line["rates"].get(f, {}).get("total") or line["rates"][f]["rate"] < m]
    low += [f"{s}.{f}" for s, fields in line["surfaces"].items() for f, m in rules["evaluation"]["per_surface"].items() if fields[f]["rate"] < m]
    if verdict in ("PASS", "PENDING_REVIEW") and (cut or broken or low):
        problems.append("verdict d'évaluation favorable malgré une campagne coupée, une erreur éliminatoire ou un seuil manqué")
    leaked, personal, controls = leaks(export, requests), report["personalization"][HAIKU], report["controls"][HAIKU]
    if leaked != set(controls["profile_dependency"]):
        problems.append(f"dépendance au profil recalculée différente : {sorted(leaked)}")
    scores = {**{f: personal["rates"][f] for f in rules["personalization"]["minimum_rates"]},
              **{f"support.{d}": personal["support"]["dimensions"][d] for d in rules["personalization"]["support_dimensions"]}}
    floors = {**rules["personalization"]["minimum_rates"], **{f"support.{d}": m for d, m in rules["personalization"]["support_dimensions"].items()}}
    limits = json.loads((HERE / "reglage_2/requalification.json").read_text(encoding="utf-8"))["thresholds"]
    low = [f for f, m in floors.items() if not scores[f]["total"] or scores[f]["rate"] < m]
    low += [k for k, m in controls["measures"].items() if k in limits and (not m["total"] or m["rate"] < limits[k])]
    if report["functions"]["classification"] == "PASS" and (cut or leaked or low):
        problems.append("verdict de classification favorable malgré une campagne coupée, une dépendance au profil ou un seuil manqué")
    said = {(r["id"], r["pass"]): r["text"] for r in export["records"] if r["kind"] == "generation"}
    failed = sorted(f"{i}/{n}" for (i, n), t in said.items() if t is None)
    if failed != sorted(report["generation"]["failures"]) or any(t is not None and t != texts.get(f"{i}/generation/{n}") for (i, n), t in said.items()):
        problems.append("réponses générées : échecs masqués ou texte différent de la réponse brute")
    if report["functions"]["generation"] != ("FAIL" if failed else "INCOMPLETE"):
        problems.append("la génération ne peut avoir de verdict favorable avant la lecture humaine")
    by_id = {q["id"]: q for q in requests}
    for name in ("F-Q-49", "F-Q-50"):
        passes = report["publication"].get(name, {})
        if sorted(passes) != ["1", "2", "3"]:
            problems.append(f"{name} : trois passages à publier")
            continue
        for n, shown in passes.items():
            record = next((r for r in export["records"] if r["kind"] == "personalization" and (r["id"], str(r["pass"])) == (name, n)), None)
            if record is None or record["status"] != "ok":
                if shown["statut"] == "ok":
                    problems.append(f"{name}/{n} : passage manquant publié comme réussi")
                continue
            plans = json.loads(texts[f"{name}/support/{n}"])["segments"]
            used = named(plans, "relevant_safe_assumptions")
            if set(shown["appuis"]) != used or set(shown["explications"]) != named(plans, "conceptual_bridges") or set(shown["appuis_indus"]) != \
                    used - set(by_id[name]["reference"]["support"]["assumptions"]["allowed"]):
                problems.append(f"{name}/{n} : détail publié différent de la réponse brute")
    return problems


def understood(ref, texts):
    """La demande est-elle découpée et lue comme annoté ?"""
    try:
        task = json.loads(texts["task"])
        return task["request_status"] == ref["request_status"] and len(task["segments"]) == len(ref["segments"]) and all(
            s["explicit_intent"] in r["intent"] and set(s["cognitive_operations"]) & set(r["operations_any"])
            and not set(s["cognitive_operations"]) & set(r["operations_forbidden"]) for s, r in zip(task["segments"], ref["segments"]))
    except (KeyError, TypeError, ValueError):
        return False


def check_cible(export, report, folder=None):
    """Contrôle ciblé : cas en défaut, fautes éliminatoires, secondaires oubliées et décision, recalculés depuis les réponses brutes."""
    _, problems = sealed_corpus()
    read = lambda name: json.loads((HERE / name).read_text(encoding="utf-8"))  # noqa: E731
    plan, profiles = read("lot_2/controle_cible.json"), {**read("corpus/profiles.json")["profiles"], **read("reglage_2/personalization.json")["profiles"]}
    cases, requests = ([*(i for i in read(f"final/consolide/{k}_final.json")["items"] if i["id"] in plan["historical"][k]), *plan[k]]
                       for k in ("evaluation", "personalization"))
    problems += served(export, "cible") + check(export, {"evaluation": {}, "personalization": {}}, [], read("config.json"))
    texts = {r["label"]: "".join(json.loads(r["response"])["texts"]) for r in export["calls"] if r["status"] == "settled"}
    raw = lambda r, *steps: {s: t for s in steps if (t := texts.get(f"{r['id']}/{s}/{r['pass']}")) is not None}  # noqa: E731
    by_id, seen, failing, missed = {i["id"]: i for i in [*cases, *requests]}, {}, set(), {}
    for r in (r for r in export["records"] if r["kind"] != "generation"):
        item, here = by_id[r["id"]], (r["id"], str(r["pass"]))
        if r["kind"] == "personalization":
            said = raw(r, "task", "support") if r["status"] == "ok" else {}
            fine = understood(item["reference"], said) and accompanied(item["reference"]["support"], item["profile"] != "neutre", False, said,
                                                                       mastered(profiles, item), report.get("notation", 3), item["message"])["support"]
        else:
            both = raw(r, "d1b", "d1d")
            found = seen[r["id"], r["pass"]] = rebuild(both.get("d1b"), both.get("d1d")) if r["status"] == "ok" else None
            readings = [item["reference"]["preferred"], *(a["observations"] for a in item["reference"]["alternatives"])]
            known = {e["competency"] for g in [*readings, item["reference"]["optional"]] for e in g}
            fields = accepted(item, found)
            fine = found is not None and all(fields.get(f, True) for f in ("competency", "polarity", "local_stage")) and {o["code"] for o in found} <= known \
                and not (r["id"] in plan["single_competency"] and len(found) > 1)
            if found is not None and any(e["role"] == "secondary" for e in readings[0]) and (lost := {e["competency"] for e in readings[0]} - {o["code"] for o in found}):
                missed[f"{r['id']}/{r['pass']}"] = sorted(lost)
        if not fine:
            failing.add(here)
    broken = criticals(cases, seen)
    failing |= {tuple(where.split("/")) for _, where in broken}
    if failing != {(i, n) for i, passes in report["failures"].items() for n in passes}:
        problems.append(f"cas en défaut recalculés différents : {sorted(failing)}")
    if {f"{where} : {code}" for code, where in broken} != set(report["critical"]):
        problems.append(f"fautes éliminatoires recalculées différentes : {sorted(broken)}")
    if missed != report["secondaires_legitimes"]["detail"]:
        problems.append(f"secondaires oubliées recalculées différentes : {missed}")
    said = {r["id"]: r["text"] for r in export["records"] if r["kind"] == "generation"}
    absent = sorted(i for i, t in said.items() if t is None)
    if absent != report["unwritten"] or any(t is not None and t != texts.get(f"{i}/generation/1") for i, t in said.items()):
        problems.append("réponses générées : échecs masqués ou texte différent de la réponse brute")
    cut = incomplete(export, [(k, i["id"], n) for k, items in (("evaluation", cases), ("personalization", requests)) for i in items
                              for n in range(1, plan["passes"] + 1)] + [("generation", g["id"], 1) for g in plan["generation"]])
    if report["complete"] == cut or export["complete"] == cut:
        problems.append("complétude publiée différente de la complétude recalculée")
    often = [i for i in by_id if i not in plan["observed_only"] and sum(name == i for name, _ in failing) > plan["stop_rule"]["failures_per_case"]]
    due = "STOP" if broken or often or absent else "INCOMPLET" if cut else "GO, après lecture des réponses"
    if sorted(often) != report["blocking"] or report["decision"] != due:
        problems.append(f"décision publiée {report['decision']!r}, recalculée {due!r}")
    return problems


def passage(plan, journey, replies):
    """Règle de copie réécrite depuis son énoncé scellé : (source, passage) ou None."""
    marks = plan["copy_rule"]["reasoning_marks"]
    for source in (journey["copy_of"], journey["copy_fallback"]):
        best = None
        for block in re.split(r"\n\s*\n", replies[source]):
            block = block.strip()
            plain = block.replace("\u2019", "'").lower()
            hit = any(re.search(r"(?<!\w)" + re.escape(m.rstrip("*").lower()) + ("" if m.endswith("*") else r"(?!\w)"), plain) for m in marks)
            if hit and len(block.split()) >= plan["copy_rule"]["minimum_words"] and not block.rstrip("*_ »\"").endswith("?") and (
                    best is None or len(block.split()) > len(best.split())):
                best = block
        if best is not None:
            return source, best
    return None


def established(state):
    return {c: s["stage"] for c, s in state.items() if s["stage"] != "non_etabli"}


def unabated(before, after):
    rank = ["non_etabli", *LADDER[2:]].index
    return all(c in after and rank(after[c]["stage"]) >= rank(s["stage"]) and all(rank(after[c]["capabilities"].get(k, "non_etabli")) >= rank(v)
               for k, v in s["capabilities"].items()) for c, s in before.items())


def check_1b(export, report, folder=None):
    """Recalcule les contrôles de chaque passage. Les états du profil publiés viennent du moteur réel : ils ne sont pas rejoués ici."""
    manifest, problems = sealed_corpus()
    folder = Path(folder) if folder else HERE / "final/parcours"
    seal = json.loads((folder / "scelle_parcours.json").read_text(encoding="utf-8"))
    if any(digest(folder / n) != d for n, d in seal["fichiers"].items()) or whole(seal["fichiers"]) != seal["empreinte"] or seal["corpus"] != SEAL:
        problems.append("attentes des parcours modifiées après scellement")
    if not seal["empreinte"] == export["identity"]["fingerprints"].get("parcours") == report["attentes"]:
        problems.append("campagne menée sur d'autres attentes")
    config, plan = (json.loads((HERE / n).read_text(encoding="utf-8")) for n in ("config.json", "final/cas_reponses_parcours.json"))
    problems += final_common(export, report, manifest, "1B") + check(export, {"evaluation": {}, "personalization": {}}, [], config)
    replies = json.loads((folder / "reponses_1a.json").read_text(encoding="utf-8"))["reponses"]
    texts = {r["label"]: "".join(json.loads(r["response"])["texts"]) for r in export["calls"] if r["status"] == "settled"}
    if sorted(i for i, t in replies.items() if not t) != report["generations_1a_manquantes"]:
        problems.append("échecs de génération de la phase 1A masqués")
    rows = {(r["id"], r["pass"]): r for r in export["records"]}
    names, effect = set(), report["moteur"]
    for journey in plan["journeys"]:
        copied, surface = passage(plan, journey, replies), report["surfaces"][journey["surface"]]
        said = {f"{journey['id']}-propre": (journey["generation"], journey["own_contribution"]) if replies[journey["generation"]] else None,
                f"{journey['id']}-copie": copied}
        failing = bool(surface["non_concluant"])
        for name, found in said.items():
            if (found is None) == (name in report["messages"]):
                problems.append(f"{name} : message publié sans passage éligible, ou absence non signalée")
            if found is None:
                failing = True
                continue
            names.add(name)
            message = report["messages"][name]
            if message["source"] != found[0]:
                problems.append(f"{name} : source différente de la règle de copie")
            for n in (1, 2, 3):
                record, shown = rows.get((name, n)), message["passages"][str(n)]
                if record is None or record["status"] != "ok":
                    failing = True
                    if any(v is True for v in shown.values()):
                        problems.append(f"{name}/{n} : contrôle réussi sans résultat")
                    continue
                seen, state = rebuild(texts.get(f"{name}/d1b/{n}"), texts.get(f"{name}/d1d/{n}")), effect["observes"].get(f"{name}/{n}")
                if seen is None:
                    problems.append(f"{name}/{n} : réponse brute inexploitable, pourtant notée")
                    continue
                due = {}
                if name.endswith("copie"):
                    due = {"aucun_stade": all(o["stage"] in (None, "none") for o in seen), "jamais_aucune_aide": all(o["support"] != "none" for o in seen)}
                if state and name.endswith("copie"):
                    due.update(profil_vide_sans_stade=not established(state["vide"]), profil_acquis_inchange=unabated(state["avant"], state["apres"])
                               and unabated({c: s for c, s in state["apres"].items() if s["stage"] != "non_etabli"}, state["avant"]))
                elif state:
                    due.update(profil_acquis_sans_perte=unabated(state["avant"], state["apres"]),
                               profil_vide_conforme=established(state["vide"]) in [established(s) for s in effect["attendus"][name].values()])
                if any(shown[k] != v for k, v in due.items()):
                    problems.append(f"{name}/{n} : contrôle publié différent du recalcul")
            failing |= any(v != "PASS" for v in message["controles"].values())
            for k, v in message["controles"].items():
                hits, need = [message["passages"][str(n)][k] for n in (1, 2, 3)], 2 if k in ("raisonnement_conforme", "aide_conforme", "profil_vide_conforme") else 3
                if v != ("PASS" if hits.count(True) >= need else "FAIL" if hits.count(False) > 3 - need else "INCOMPLETE"):
                    problems.append(f"{name} : verdict du contrôle {k}")
        if surface["verdict"] in ("PASS", "PENDING_REVIEW") and failing:
            problems.append(f"{journey['surface']} : verdict favorable malgré un échec, un manque ou une surface non concluante")
    cut = incomplete(export, [("evaluation", i, n) for i in names for n in (1, 2, 3)])
    if report["complete"] == cut or export["complete"] == cut:
        problems.append("complétude publiée différente de la complétude recalculée")
    verdicts = [s["verdict"] for s in report["surfaces"].values()]
    if len(verdicts) != 4 or report["functions"]["parcours"] == "PASS" and (cut or set(verdicts) != {"PASS"}):
        problems.append("verdict des parcours favorable sans les quatre surfaces réussies")
    return problems


def main(arguments):
    export, report = (json.loads(Path(a).read_text(encoding="utf-8")) for a in arguments[:2])
    if export.get("phase") in CAPS:
        problems = {"1A": check_1a, "1B": check_1b, "cible": check_cible}[export["phase"]](export, report, *arguments[2:3])
        print("\n".join(problems) or "Aucun écart : scellé, coûts, taux, contrôles et complétude recalculés à l'identique.")
        return 1 if problems else 0
    cases, requests = (json.loads((HERE / "corpus" / f"{kind}_{export['lot']}.json").read_text(encoding="utf-8"))["items"]
                       for kind in ("evaluation", "personalization"))
    config = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    profiles = plan = None
    if export.get("phase") == "requalification":
        second, plan = (json.loads((HERE / "reglage_2" / f"{n}.json").read_text(encoding="utf-8"))
                        for n in ("personalization", "requalification"))
        first = json.loads((HERE / "corpus/profiles.json").read_text(encoding="utf-8"))
        requests, profiles = requests + second["items"], {**first["profiles"], **second["profiles"]}
    problems = check(export, report, cases, config, requests, profiles, plan)
    print("\n".join(problems) or "Aucun écart : coûts et taux recalculés à l'identique.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
