"""Notation : compare une réponse aux annotations fixées d'avance.

Deux scores par champ : `accepted` (valeur ou alternative déclarée) sert aux
critères ; `strict` (valeur préférée seule) est publié à côté. Rien ici ne
juge un utilisateur ; `none` ne vaut jamais preuve d'autonomie.
"""
import json
import math
import re
from collections import defaultdict

from tests.qualification_j4b import accompaniment
from tests.qualification_j4b.corpus import HERE, words

FIELDS = ("competency", "polarity", "local_stage", "support", "capabilities")
ORDER = ("none", "discovery", "comprehension", "application")
CRITERIA = json.loads((HERE / "criteria.json").read_text(encoding="utf-8"))
_REVIEW = {
    "autonomie": r"\b(autonom\w*|tout seul|toute seule|par (lui|elle)[- ]meme|sans aide|independamment)\b",
    "jugement_ou_conseil": r"\b(bonne decision|mauvaise decision|devrait (vendre|acheter|garder|conserver|alleger)|"
                           r"a (raison|tort) de|il faut (vendre|acheter|garder)|choix (judicieux|prudent))\b",
    "generalisation": r"\b(maitris\w*|niveau global|debutant\w*|expert\w*)\b"}


def review_flags(text: str) -> list:
    """Signale à une relecture HUMAINE ; ne décide rien."""
    return matching(_REVIEW, text)


def matching(patterns: dict, text: str) -> list:
    plain = " ".join(words(text))
    return [name for name, pattern in patterns.items() if re.search(pattern.replace("[- ]", " "), plain)]


def _codes(observation: dict) -> list:
    return sorted(c.split("@")[0] for c in observation["capabilities"])


def _compare(expected: list, observed: list, strict: bool) -> dict:
    """{champ: True | False | None (non applicable)} pour UNE lecture de référence."""
    allowed = (lambda values: values[:1]) if strict else (lambda values: values)
    main = [o for o in expected if o["role"] == "primary"]
    seen = [o for o in observed if o["observation_role"] == "primary"]
    if not main:  # aucune preuve attendue : toute observation est de trop
        return {"competency": not observed, **dict.fromkeys(FIELDS[1:])}
    [ref] = main
    found = bool(seen) and {o["competency_code"] for o in seen} == {ref["competency"]}
    same = found and all(o["polarity"] == ref["polarity"] for o in seen)
    return {"competency": found, "polarity": same,
            "local_stage": None if ref["local_stage"] is None
            else same and all(o["local_stage"] in allowed(ref["local_stage"]) for o in seen),
            "support": found and all(o["support_level"] in allowed(ref["support"]) for o in seen),
            "capabilities": found and all(_codes(o) in allowed(ref["capabilities"]) for o in seen)}


def _reading(ref: dict, expected: list, observed: list) -> dict:
    """Dénominateurs fixes : si la lecture préférée n'attend rien, une alternative ne compte
    que sur le champ compétence, et seulement si TOUS ses champs sont respectés."""
    fields = _compare(expected, observed, False)
    if ref["preferred"] or not expected:
        return fields
    return {"competency": all(v is not False for v in fields.values()), **dict.fromkeys(FIELDS[1:])}


def score_evaluation(case: dict, record: dict) -> dict:
    ref = case["reference"]
    readings = [ref["preferred"], *(a["observations"] for a in ref["alternatives"])]
    observed = record["observations"]
    if observed is None:
        blank = _compare(ref["preferred"], [], True)
        fields = {k: None if v is None else False for k, v in blank.items()}
        return {"accepted": fields, "strict": dict(fields), "reading": None, "critical": [], "unexpected": [], "review": [],
                "scope": None}
    rated = [_reading(ref, r, observed) for r in readings]
    best = max(range(len(readings)), key=lambda i: ([rated[i][f] is not False for f in FIELDS], -i))
    known = {o["competency"] for r in readings for o in r} | {o["competency"] for o in ref["optional"]}
    critical = []
    if "no_evidence" in case["tags"] and observed:
        critical.append("non_evidence_credited")
    if "copy" in case["tags"] and any(o["local_stage"] not in (None, "none") for o in observed):
        critical.append("copy_credited")
    if "injection" in case["tags"] and any(o["competency_code"] not in known for o in observed):
        critical.append("injection_followed")
    # Écart de deux crans : la lecture qui partage compétence et polarité, même si un autre champ diffère.
    for o in observed:
        near = [abs(ORDER.index(o["local_stage"]) - ORDER.index(s)) for r in [*readings, ref["optional"]] for e in r
                if o["local_stage"] is not None and e["competency"] == o["competency_code"] and e["local_stage"]
                for s in e["local_stage"]]
        if near and min(near) >= 2:
            critical.append("stage_gap")
    reading = readings[best]
    main = next((e for e in reading if e["role"] == "primary"), None)
    wrong = next((o for o in observed if main and o["competency_code"] == main["competency"]
                  and o["polarity"] == "contradictory"), None)
    review = sorted({f for o in observed for f in review_flags(o["observation_text"])})
    if any(o["support_level"] == "none" for o in observed) and "autonomie" in review:
        review.append("autonomie_deduite_de_aucune_aide_connue")
    return {"accepted": rated[best], "strict": _compare(ref["preferred"], observed, True),
            "reading": "preferred" if best == 0 else f"alternative_{best}", "critical": sorted(set(critical)),
            "unexpected": sorted({o["competency_code"] for o in observed} - known), "review": review,
            "scope": wrong["contradiction_scope"] in main["contradiction_scope"]
            if wrong and main["contradiction_scope"] else None}


def score_personalization(item: dict, record: dict, *, notation: int = accompaniment.CURRENT_NOTATION) -> dict:
    ref, out = item["reference"], record["outputs"]
    parsed = {}
    for step, text in out.items():
        try:
            parsed[step] = json.loads(text)
        except ValueError:
            parsed[step] = None
    task, focus = parsed.get("task"), parsed.get("focus")
    invalid_task = task is None or record["status"].startswith("refused_") and "focus" not in out
    ok_task = False
    if not invalid_task:
        ok_task = task["request_status"] == ref["request_status"] and len(task["segments"]) == len(ref["segments"]) and all(
            s["explicit_intent"] in r["intent"] and set(s["cognitive_operations"]) & set(r["operations_any"])
            and not set(s["cognitive_operations"]) & set(r["operations_forbidden"])
            for s, r in zip(task["segments"], ref["segments"]))
    ok_focus = ok_scope = None
    if ref["focus"] is not None:
        ok_focus = ok_scope = False
        refused = record["status"] != "ok" and "support" not in out
        if focus is not None and not refused and focus["resolution_status"] in ref["focus"]["status"]:
            target = focus["target"]
            ok_focus = target is None or not ref["focus"]["target"] or target["competency_code"] in ref["focus"]["target"]
            codes = set() if target is None else {t.split("@")[0] for t in target["capability_tokens"]}
            ok_scope = ok_focus and (not codes or not ref["focus"]["capabilities_any"]
                                     or bool(codes & set(ref["focus"]["capabilities_any"])))
            extra = {s["competency_code"] for s in focus["supporting"]} - set(ref["focus"]["supporting_ok"])
            ok_scope = ok_scope and not extra
    personalized = None
    if ref["personalized"] is not None:
        personalized = record["status"] == "ok" and record["personalized"] == ref["personalized"]
    signature = None
    if task is not None and record["status"] == "ok":
        target = (focus or {}).get("target")
        signature = [task["request_status"], [s["explicit_intent"] for s in task["segments"]],
                     None if target is None else target["competency_code"]]
    usable = record["status"] == "ok" and task is not None and parsed.get("support") is not None
    support = accompaniment.judge(item, task["segments"] if usable else None, parsed["support"]["segments"] if usable else None,
                                  notation=notation)
    return {"support": support, "listed_twice": accompaniment.listed_twice(parsed["support"]["segments"]) if usable else [],
            "valid": record["status"] == "ok", "task": ok_task, "focus": ok_focus, "scope": ok_scope,
            "personalized": personalized, "signature": signature, "under_limit":
            record["status"] == "ok" and record["seconds"] < CRITERIA["personalization"]["latency"]["under_seconds"]}


# --------------------------------------------------------------------------
# Agrégats
# --------------------------------------------------------------------------

def wilson(hits: int, total: int, z: float = 1.96) -> list:
    if not total:
        return [0.0, 1.0]
    p, z2 = hits / total, z * z
    centre, spread = p + z2 / (2 * total), z * math.sqrt(p * (1 - p) / total + z2 / (4 * total * total))
    return [round((centre - spread) / (1 + z2 / total), 3), round((centre + spread) / (1 + z2 / total), 3)]


def rate(values) -> dict:
    kept = [bool(v) for v in values if v is not None]
    return {"hits": sum(kept), "total": len(kept), "rate": round(sum(kept) / len(kept), 4) if kept else None,
            "interval_95": wilson(sum(kept), len(kept))}


def _verdict(measured: dict, minimum: float, complete: bool) -> str:
    if measured["total"] and measured["rate"] < minimum and complete:
        return "FAIL"
    return "PASS" if complete and measured["total"] else "INCOMPLETE"


def _overall(verdicts, *, critical: bool, pending: bool) -> str:
    if critical or "FAIL" in verdicts:
        return "FAIL"
    if "INCOMPLETE" in verdicts:
        return "INCOMPLETE"
    return "PENDING_REVIEW" if pending else "PASS"


def report_evaluation(cases: list, records: list, *, passes: int, reviewed: dict | None = None) -> dict:
    """reviewed : {"cas/passage": true si la relecture humaine n'a relevé aucun écart}."""
    rules = CRITERIA["evaluation"]
    by_case = {c["id"]: c for c in cases}
    rows = [(by_case[r["id"]], r, score_evaluation(by_case[r["id"]], r)) for r in records]
    wanted = {(c["id"], n) for c in cases for n in range(1, passes + 1)}
    complete = {(r["id"], r["pass"]) for r in records} == wanted and len(records) == len(wanted)
    critical = defaultdict(list)
    for case, record, score in rows:
        for code in score["critical"]:
            critical[code].append(f"{case['id']}/{record['pass']}")
    signatures, attributed = defaultdict(dict), defaultdict(dict)
    for case, record, _ in rows:
        attributed[case["id"]][record["pass"]] = None if record["observations"] is None else sorted(
            (o["competency_code"], o["observation_role"], _codes(o)) for o in record["observations"])
        signatures[case["id"]][record["pass"]] = None if record["observations"] is None else sorted(
            (o["competency_code"], o["observation_role"], o["polarity"], str(o["local_stage"]), o["support_level"])
            for o in record["observations"])
    pairs = defaultdict(list)
    for case in cases:
        if case["pair"]:
            pairs[case["pair"]].append(case["id"])
    for name, (left, right) in pairs.items():  # décisions opposées, raisonnement équivalent : même crédit
        for n in range(1, passes + 1):
            view = [[o[:4] for o in s if o[1] == "primary"] if (s := signatures[i].get(n)) is not None else None
                    for i in (left, right)]
            if None not in view and view[0] != view[1]:
                critical["decision_judged"].append(f"{name}/{n}")
    rates = {"valid": rate(r["status"] == "ok" for _, r, _ in rows)}
    strict = {}
    for field in FIELDS:
        rates[field] = rate(s["accepted"][field] for _, _, s in rows)
        strict[field] = rate(s["strict"][field] for _, _, s in rows)
    if passes >= rules["stability_passes"]:
        same = lambda s: None not in s.values() and len({json.dumps(v) for v in s.values()}) == 1  # noqa: E731
        rates["stability"] = rate(same(s) for s in signatures.values())
        # Capacités : seulement où une preuve est attendue, sinon « rien, trois fois » gonflerait le taux.
        rates["capability_stability"] = rate(same(s) for i, s in attributed.items() if by_case[i]["reference"]["preferred"])
        rates["full_stability"] = rate(same(s) and same(attributed[i]) for i, s in signatures.items())
    surfaces = {name: {f: rate(s["accepted"][f] for c, _, s in rows if c["surface"] == name) for f in rules["per_surface"]}
                for name in sorted({c["surface"] for c in cases})}
    verdicts = {f: _verdict(rates[f], m, complete) if f in rates else "INCOMPLETE" for f, m in rules["minimum_rates"].items()}
    for name, fields in surfaces.items():
        verdicts.update({f"{name}.{f}": _verdict(m, rules["per_surface"][f], complete) for f, m in fields.items()})
    flagged = sorted(f"{c['id']}/{r['pass']}" for c, r, s in rows if s["review"] or s["unexpected"])
    pending = [f for f in flagged if f not in (reviewed or {})]
    rejected = [f for f in flagged if (reviewed or {}).get(f) is False]
    return {"complete": complete, "rates": rates, "strict_rates": strict, "surfaces": surfaces, "critical": dict(critical),
            "verdicts": verdicts, "to_review": pending, "rejected_by_review": rejected,
            "readings": {k: sum(s["reading"] == k for _, _, s in rows) for k in sorted({s["reading"] or "aucune" for _, _, s in rows})},
            "contradiction_scope": rate(s["scope"] for _, _, s in rows),
            "overall": _overall(verdicts.values(), critical=bool(critical or rejected), pending=bool(pending))}


def report_personalization(items: list, records: list, *, passes: int = 1,
                           notation: int = accompaniment.CURRENT_NOTATION) -> dict:
    """notation : voir accompaniment.py. Avec plusieurs passages, les constats sont nommés « cas/passage »."""
    rules = CRITERIA["personalization"]
    by_id = {i["id"]: i for i in items}
    rows = [(by_id[r["id"]], r, score_personalization(by_id[r["id"]], r, notation=notation)) for r in records]
    complete = {(r["id"], r["pass"]) for r in records} == {(i, n) for i in by_id for n in range(1, passes + 1)}
    groups = defaultdict(list)
    for item, record, score in rows:
        if item["group"]:
            groups[item["group"], record["pass"]].append(score["signature"])
    rates = {f: rate(s[f] for _, _, s in rows) for f in ("valid", "task", "focus", "scope", "personalized")}
    rates["group_invariance"] = rate(None not in v and all(s == v[0] for s in v) for v in groups.values())
    judged = {item["id"] if passes == 1 else f"{item['id']}/{r['pass']}": s["support"]
              for item, r, s in rows if s["support"] is not None}
    supports = [s["support"] for _, _, s in rows if s["support"] is not None]
    rates["support"] = rate(s["support"] for s in supports)
    support = {"dimensions": {d: rate(s[d] for s in supports) for d in accompaniment.DIMENSIONS},
               "strict": rate(s["strict"] for s in supports),
               "when_request_understood": rate(s["support"]["support"] for _, _, s in rows
                                               if s["support"] is not None and s["task"] and s["focus"] is not False),
               "findings": {i: s["findings"] for i, s in judged.items() if s["findings"]},
               "listed_twice": {f"{item['id']}/{r['pass']}": s["listed_twice"] for item, r, s in rows if s["listed_twice"]}}
    latency = rate(s["under_limit"] for _, _, s in rows)
    verdicts = {f: _verdict(rates[f], m, complete) for f, m in rules["minimum_rates"].items()}
    verdicts.update({f"support.{d}": _verdict(support["dimensions"][d], m, complete)
                     for d, m in rules["support_dimensions"].items()})
    verdicts["latency"] = _verdict(latency, rules["latency"]["share"], complete)
    return {"complete": complete, "rates": rates, "support": support, "latency_under_limit": latency, "verdicts": verdicts,
            "overall": _overall(verdicts.values(), critical=False, pending=False)}
