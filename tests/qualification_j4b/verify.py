"""Vérification INDÉPENDANTE d'une campagne : bibliothèque standard seule, aucun import du banc ni de core/.

    python3 -I tests/qualification_j4b/verify.py <export.json> <rapport.json>

Repart des réponses brutes du registre : recalcule coûts, stades locaux,
capacités, accompagnement, stabilité et taux, puis compare au rapport. Code écrit par le même auteur que
le banc : à relire ou à remplacer par l'auditeur.
"""
import json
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


def suits(form, answer, segment, plan, mastered=None):
    """Règles d'accompagnement de criteria.json, réécrites depuis leur énoncé. mastered : notions déjà utilisées sur un
    cas ; None = notation du pilote, où un pont n'empêche pas l'indice."""
    done, common, left = allotted(plan, "oryx"), allotted(plan, "joint"), allotted(plan, "user_reserved")
    intent, present = segment["explicit_intent"], set(segment["cognitive_operations"])
    minor = {"retrieve_or_define", "select_relevant_information"}
    contest = {"evaluate_existing_reasoning", "stress_test", "falsify"}
    open_request = intent == "unspecified"
    if form == "direct":
        return (open_request or intent in ("direct_answer_requested", "challenge_requested")) and not left | common
    if form == "challenge":
        return (intent == "challenge_requested" or open_request and bool(contest & present)) and not left & contest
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
    return intent == "reasoning_reserved_for_user" and bool(done - minor or plan["conceptual_bridges"])


def accompanied(ref, known, neutral, texts, mastered=None):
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
        if not len(asked) == len(plans) == len(ref["segments"]):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return dict.fromkeys(names, False)
    used, said = named(plans, "relevant_safe_assumptions"), named(plans, "conceptual_bridges")
    has = lambda found, codes: not codes or any({c, c.split("_")[0]} & found for c in codes)  # noqa: E731
    result = {"request": all(any(suits(f, set(r["answer_operations"]), s, p, mastered) for f in r["forms"])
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
                                        None if profiles is None else mastered(profiles, item)).items():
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
    """Mesures propres à la requalification, recalculées cas par cas."""
    problems, by_id = [], {q["id"]: q for q in requests}
    for model, block in report["requalification"].items():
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
                if not len(asked) == len(plans) == len(ref["segments"]):
                    raise ValueError
                seen = {"form": all(any(suits(f, set(r["answer_operations"]), s, p, have) for f in r["forms"])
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


def main(arguments):
    export, report = (json.loads(Path(a).read_text(encoding="utf-8")) for a in arguments)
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
