"""Vérification INDÉPENDANTE d'une campagne : bibliothèque standard seule, aucun import du banc ni de core/.

    python3 -I tests/qualification_j4b/verify.py <export.json> <rapport.json>

Repart des réponses brutes du registre : recalcule coûts, stades locaux,
capacités et taux, puis compare au rapport. Code écrit par le même auteur que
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


def check(export, report, cases, config):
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
        tally = {f: [0, 0] for f in FIELDS}
        for record in (r for r in export["records"] if r["kind"] == "evaluation" and r["model"] == model):
            seen = None
            if record["status"] == "ok":
                seen = rebuild(texts.get((model, f"{record['id']}/d1b/{record['pass']}")),
                               texts.get((model, f"{record['id']}/d1d/{record['pass']}")))
                if seen is None:
                    problems.append(f"{model} {record['id']} : réponse brute inexploitable, pourtant notée")
            for field, ok in accepted(by_id[record["id"]], seen).items():
                tally[field][0] += ok
                tally[field][1] += 1
        for field, (hits, total) in tally.items():
            rate = published["rates"][field]
            if (rate["hits"], rate["total"]) != (hits, total):
                problems.append(f"{model} {field} : {rate['hits']}/{rate['total']} publié, {hits}/{total} recalculé")
    return problems


def main(arguments):
    export, report = (json.loads(Path(a).read_text(encoding="utf-8")) for a in arguments)
    cases = json.loads((HERE / "corpus" / f"evaluation_{export['lot']}.json").read_text(encoding="utf-8"))["items"]
    config = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    problems = check(export, report, cases, config)
    print("\n".join(problems) or "Aucun écart : coûts et taux recalculés à l'identique.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
