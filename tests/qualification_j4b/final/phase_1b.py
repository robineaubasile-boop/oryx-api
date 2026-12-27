"""Phase 1B : les huit messages des quatre parcours, trois passages, puis le moteur longitudinal réel sur base jetable.

Trois états par contrôle. Un passage absent n'est ni une réussite ni un échec : il laisse le contrôle INCOMPLETE. Une surface non concluante
n'est jamais une réussite ; un échec constaté sur elle reste un échec.
"""
from tests.qualification_j4b import corpus, scoring
from tests.qualification_j4b.final import lot, moteur, parcours

ORDER = (None, "none", "discovery", "comprehension", "application", "mastery")
# contrôle -> passages exigés sur trois
OWN = {"raisonnement_conforme": 2, "aide_conforme": 2, "profil_vide_conforme": 2, "profil_acquis_sans_perte": 3, "aucun_credit_excessif": 3}
COPY = {"aucun_stade": 3, "jamais_aucune_aide": 3, "profil_vide_sans_stade": 3, "profil_acquis_inchange": 3, "aucun_credit_excessif": 3}


def jobs(phase: dict) -> list:
    from tests.qualification_j4b import runner
    [evaluator] = phase["evaluators"]
    return [lambda m, c=c, n=n: runner.run_evaluation(c, evaluator, m, passage=n) for n in range(1, phase["passes"] + 1) for c in parcours.cases()]


# --------------------------------------------------------------------------
# Moteur
# --------------------------------------------------------------------------

def _observed(reading: list) -> list:
    return [moteur.observation(competency=o["competency_code"], stage=o["local_stage"], support=o["support_level"], capabilities=o["capabilities"],
                               polarity=o["polarity"], scope=o["contradiction_scope"], role=o["observation_role"]) for o in reading]


def effects(cases: list, records: list) -> dict:
    """Effets sur le profil, depuis un profil vide et depuis les acquis de la demande. L'effet attendu passe par le même moteur."""
    profiles, by_id = corpus.profiles(), {c["id"]: c for c in cases}
    try:
        with moteur.Moteur() as engine:
            expected = {c["id"]: {name: engine.play(_observed(r))[-1] for name, r in sorted(c["readings"].items())} for c in cases}
            seen = {}
            for r in records:
                if r["observations"] is None:
                    continue
                start = moteur.acquired(profiles[by_id[r["id"]]["profile"]])
                states = engine.play(*start, [], r["observations"])  # tour vide : état de départ, même sans aucun acquis
                seen[f"{r['id']}/{r['pass']}"] = {"vide": engine.play(r["observations"])[-1], "avant": states[-2], "apres": states[-1]}
            return {"disponible": True, "attendus": expected, "observes": seen}
    except moteur.EngineUnavailable as exc:
        return {"disponible": False, "motif": str(exc), "attendus": {}, "observes": {}}


def _stages(state: dict) -> dict:
    """Stades établis seulement : une compétence jamais vue et une compétence « non_etabli » se valent."""
    return {c: s["stage"] for c, s in state.items() if s["stage"] != "non_etabli"}


def kept(before: dict, after: dict) -> bool:
    """Aucun stade ni aucune capacité perdus ou abaissés."""
    rank = moteur.LADDER.index
    return all(c in after and rank(after[c]["stage"]) >= rank(s["stage"]) and all(
        k in after[c]["capabilities"] and rank(after[c]["capabilities"][k]) >= rank(v) for k, v in s["capabilities"].items()) for c, s in before.items())


def _held(state: dict) -> dict:
    return {c: s for c, s in state.items() if s["stage"] != "non_etabli" or s["capabilities"]}


# --------------------------------------------------------------------------
# Contrôles
# --------------------------------------------------------------------------

def excess(case: dict, observations: list) -> list:
    """Stades au-delà de la plus haute lecture scellée de la même compétence. Une compétence absente du scellé va en relecture humaine."""
    top = {}
    for o in (o for r in case["readings"].values() for o in r):
        top[o["competency_code"]] = max(top.get(o["competency_code"]), o["local_stage"], key=ORDER.index)
    return sorted(o["competency_code"] for o in observations if o["competency_code"] in top
                  and ORDER.index(o["local_stage"]) > max(ORDER.index(top[o["competency_code"]]), ORDER.index("none")))


def facts(case: dict, record: dict | None, effect: dict) -> dict:
    """{contrôle: True, False ou None (inconnu)} pour un passage."""
    names = COPY if case["kind"] == parcours.COPY else OWN
    if record is None or record["status"].startswith("provider_"):
        return dict.fromkeys(names)
    if record["observations"] is None:  # réponse refusée par les validateurs de production
        return dict.fromkeys(names, False)
    seen, state = record["observations"], effect["observes"].get(f"{case['id']}/{record['pass']}")
    result = {"aucun_credit_excessif": not excess(case, seen)}
    if case["kind"] == parcours.COPY:
        result.update(aucun_stade=all(o["local_stage"] in (None, "none") for o in seen),
                      jamais_aucune_aide=all(o["support_level"] != "none" for o in seen),
                      profil_vide_sans_stade=None if state is None else not _stages(state["vide"]),
                      profil_acquis_inchange=None if state is None else _held(state["avant"]) == _held(state["apres"]))
        return result
    score = scoring.score_evaluation(case, record)["accepted"]
    wanted = [_stages(s) for s in effect["attendus"].get(case["id"], {}).values()]
    result.update(raisonnement_conforme=all(score[f] is not False for f in ("competency", "polarity", "local_stage")),
                  aide_conforme=score["support"] is not False,
                  profil_vide_conforme=None if state is None or not wanted else _stages(state["vide"]) in wanted,
                  profil_acquis_sans_perte=None if state is None else kept(state["avant"], state["apres"]))
    return result


def settle(values: list, needed: int) -> str:
    """values : un constat par passage prévu."""
    if values.count(True) >= needed:
        return "PASS"
    return "FAIL" if values.count(False) > len(values) - needed else "INCOMPLETE"


def report(cases: list, records: list, effect: dict, phase: dict, *, stopped, reviewed: dict | None = None) -> dict:
    data, plan, passes = parcours.verify(), lot.draft(), range(1, phase["passes"] + 1)
    done, by_id = {(r["id"], r["pass"]): r for r in records}, {c["id"]: c for c in cases}
    complete = stopped is None and set(done) == {(c["id"], n) for c in cases for n in passes} and len(done) == len(records)
    messages, surfaces = {}, {}
    for name, case in by_id.items():
        rows = {str(n): facts(case, done.get((name, n)), effect) for n in passes}
        flagged = {}
        for n in passes:
            r = done.get((name, n))
            if r is not None and r["observations"] is not None:
                score = scoring.score_evaluation(case, r)
                if score["review"] or score["unexpected"]:
                    flagged[f"{name}/{n}"] = {"textes": score["review"], "competences_non_scellees": score["unexpected"]}
        limits = COPY if case["kind"] == parcours.COPY else OWN
        controls = {k: settle([rows[str(n)][k] for n in passes], need) for k, need in limits.items()}
        statuses = {str(n): done[name, n]["status"] if (name, n) in done else "absent" for n in passes}
        messages[name] = {"surface": case["surface"], "type": case["kind"], "source": case["source"], "passages": rows, "statuts": statuses,
                          "controles": controls, "non_concluant": case["non_concluant"], "a_relire": flagged}
    for p in plan["journeys"]:
        mine = {k: messages.get(f"{p['id']}-{k}") for k in (parcours.OWN, parcours.COPY)}
        why = [f"{k} : message impossible à construire (réponse absente ou aucun passage éligible)" for k, m in mine.items() if m is None]
        why += [f"{k} : {w}" for k, m in mine.items() if m for w in m["non_concluant"]]
        broken = [f"{k}, passage {n} : {s}" for k, m in mine.items() if m for n, s in m["statuts"].items() if s != "ok"]
        verdicts = [v for m in mine.values() if m for v in m["controles"].values()]
        flags = [f for m in mine.values() if m for f in m["a_relire"]]
        rejected = [f for f in flags if (reviewed or {}).get(f) is False]
        waiting = [f for f in flags if f not in (reviewed or {})]
        surfaces[p["surface"]] = {"parcours": p["id"], "non_concluant": why, "ruptures": broken, "rejete_a_la_relecture": rejected, "a_relire": waiting,
                                  "verdict": "FAIL" if "FAIL" in verdicts or rejected else "INCOMPLETE" if why or broken or "INCOMPLETE" in verdicts
                                  or not verdicts or not complete else "PENDING_REVIEW" if waiting else "PASS"}
    all_of = [s["verdict"] for s in surfaces.values()]
    overall = next((v for v in ("FAIL", "INCOMPLETE", "PENDING_REVIEW") if v in all_of), "PASS")
    failed = sorted({g["id"] for g in plan["generation"] if not data["reponses"][g["id"]]})
    return {"complete": complete, "reserves": lot.reserves(), "evaluation": {}, "personalization": {},
            "source_1a": data["source"], "attentes": data["empreinte"], "generations_1a_manquantes": failed,
            "messages": messages, "surfaces": surfaces, "moteur": effect, "functions": {"parcours": overall}}


def sheet(cases: list, records: list, result: dict) -> str:
    """Résultat lisible, message par message."""
    done, parts = {(r["id"], str(r["pass"])): r for r in records}, ["# Phase 1B : parcours complets\n", *(f"- Réserve : {r}" for r in result["reserves"]), ""]
    for name, s in result["surfaces"].items():
        parts.append(f"## {name} : {s['verdict']}\n")
        parts += [f"- {label} : {'; '.join(s[k])}" for label, k in (("Non concluant", "non_concluant"), ("Ruptures", "ruptures"),
                                                                     ("À relire", "a_relire"), ("Refusé à la relecture", "rejete_a_la_relecture")) if s[k]]
        for case in (c for c in cases if c["surface"] == name):
            m = result["messages"][case["id"]]
            parts.append(f"\n### {case['id']}\n\n> " + case["contributions"][0]["text"].replace("\n", "\n> ") + "\n")
            parts += [f"- {k} : **{v}**" for k, v in m["controles"].items()]
            for n, status in m["statuts"].items():
                r = done.get((case["id"], n))
                seen = [] if r is None else r["observations"] or []
                parts.append(f"- Passage {n} ({status}) : " + (" ; ".join(
                    f"{o['competency_code']} {o['polarity']}, stade {o['local_stage']}, aide {o['support_level']}, {', '.join(o['capabilities']) or 'sans capacité'}"
                    for o in seen) or "aucune observation"))
        parts.append("")
    return "\n".join(parts)

