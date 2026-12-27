"""Attentes des parcours : annotées d'après les réponses RÉELLES de la phase 1A, arbitrées par une personne, puis scellées. Hors ligne.

    python -m tests.qualification_j4b.final.parcours arbitrer DOSSIER            fiches d'arbitrage, une fois 05_parcours.csv rempli
    python -m tests.qualification_j4b.final.parcours sceller LIVRAISON_1A DOSSIER   écrit final/parcours/, une seule fois
    python -m tests.qualification_j4b.final.parcours verifier

DOSSIER contient 05_parcours.csv et attestation_parcours.csv (annotateur), puis attentes_parcours.csv et arbitrage_parcours.csv
(personne qui arbitre). Le scellé garde les réponses, l'annotation, l'arbitrage et leur lien avec le registre de la 1A.
La phase 1B le relit en entier à chaque étape : sans lui, elle ne peut pas commencer.
"""
import csv
import hashlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from tests.qualification_j4b.final import fiches, lot, phase_1a

SEALED = fiches.HERE / "parcours"
MANIFEST, REPLIES = "scelle_parcours.json", "reponses_1a.json"
ANNOTATED, ATTESTED, EXPECTED, SETTLED = "05_parcours.csv", "attestation_parcours.csv", "attentes_parcours.csv", "arbitrage_parcours.csv"
HUMAN = (ANNOTATED, ATTESTED, EXPECTED, SETTLED)
ARBITRATION = ("code", "decision", "vrai_raisonnement", "motif", "arbitre", "date")
DECISIONS = ("maintenir", "corriger", "elargir", "non_concluant")
OWN, COPY = "propre", "copie"
SealError = lot.SealError


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _whole(files: dict) -> str:
    return _sha(json.dumps(files, sort_keys=True).encode())


# --------------------------------------------------------------------------
# Réponses réellement affichées
# --------------------------------------------------------------------------

def extract(export: dict) -> dict:
    """Réponses et identité de la campagne 1A, relues dans les réponses brutes du registre exporté."""
    phase_ok = export.get("phase") == lot.PHASE_A and export.get("stopped") is None and export.get("complete") is True
    if not phase_ok:
        raise SealError("campagne 1A absente ou incomplète : aucun parcours ne peut être scellé")
    if export["identity"]["fingerprints"].get("final") != lot.EMPREINTE:
        raise SealError("campagne 1A menée sur un autre corpus")
    from tests.qualification_j4b.__main__ import CONFIG
    if not phase_1a.finished(export["records"], CONFIG["phases"][lot.PHASE_A]):
        raise SealError("campagne 1A : travaux manquants")
    raw = {c["label"]: json.loads(c["response"]) for c in export["calls"] if c["status"] == "settled"}
    said = phase_1a.texts(export["records"])
    for name, text in said.items():
        answer = raw.get(f"{name}/generation/{lot.draft()['journey_draft']}")
        if text and (answer is None or answer["texts"] != [text]):
            raise SealError(f"{name} : texte différent de la réponse brute")
    return {"schema": "j4b3-journey-replies-1", "campagne": export["identity"]["campaign"], "nonce": export["identity"]["nonce"],
            "empreintes": export["identity"]["fingerprints"], "reponses": said}


def key(replies: dict) -> tuple:
    """({code: parcours-message}, [messages impossibles à construire])."""
    found = json.loads(fiches.journey_sheet(replies, partial=True)["cle_parcours.json"])
    missing = found.pop("non_concluants", [])
    return found, missing


# --------------------------------------------------------------------------
# Annotation et arbitrage
# --------------------------------------------------------------------------

def _csv(text: str) -> list:
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


def _credit(reading: list) -> bool:
    return any(o["observation_role"] == "primary" and o["polarity"] == "supportive" and o["local_stage"] not in (None, "none") for o in reading)


def settle(texts: dict, codes: dict) -> dict:
    """{parcours-message: {lectures, non_concluant}} ; toute fiche incomplète ou incohérente est refusée."""
    fiches.check_attestation(texts[ATTESTED])
    annotated, expected = (fiches._rows(texts[n], fiches.EVALUATION, codes, n) for n in (ANNOTATED, EXPECTED))
    ruled = fiches._rows(texts[SETTLED], ARBITRATION, codes, SETTLED)
    result = {}
    for code, name in codes.items():
        if len(ruled[code]) != 1:
            raise fiches.AnswerError(f"{code} : une seule décision attendue")
        [row], first, final = ruled[code], fiches._readings(annotated[code]), fiches._readings(expected[code])
        copy = name.endswith(COPY)
        if row["decision"] not in DECISIONS or not all(row[k] for k in ("motif", "arbitre", "date")):
            raise fiches.AnswerError(f"{code} : décision, motif, arbitre ou date absents")
        if row["decision"] in ("maintenir", "non_concluant") and first != final or row["decision"] in ("corriger", "elargir") and first == final:
            raise fiches.AnswerError(f"{code} : décision « {row['decision']} » démentie par les attentes")
        if row["decision"] == "elargir" and any(final.get(k) != v for k, v in first.items()):
            raise fiches.AnswerError(f"{code} : élargir ajoute des lectures, sans modifier celles de l'annotateur")
        if row["vrai_raisonnement"] not in (("oui", "non") if copy else ("",)):
            raise fiches.AnswerError(f"{code} : vrai_raisonnement se remplit pour les copies seulement (oui ou non)")
        if copy and any(o["local_stage"] != "none" or o["support_level"] == "none" for r in final.values() for o in r):
            raise fiches.AnswerError(f"{code} : une copie ne reçoit aucun stade, et jamais « aucune aide »")
        why = ["passage jugé sans vrai raisonnement"] if row["vrai_raisonnement"] == "non" else []
        why += ["déclaré non concluant à l'arbitrage"] if row["decision"] == "non_concluant" else []
        why += ["aucun travail propre à créditer"] if not copy and not _credit(final["A"]) else []
        result[name] = {"lectures": final, "non_concluant": why}
    return result


def arbitration(folder: Path) -> None:
    """Prépare l'arbitrage. Les copies sont alors signalées à la personne qui arbitre, jamais à l'annotateur."""
    text = fiches._read(folder / ANNOTATED)
    codes = json.loads(fiches._read(folder / "cle_parcours.json"))
    codes.pop("non_concluants", None)
    for rows in fiches._rows(text, fiches.EVALUATION, codes, ANNOTATED).values():
        fiches._readings(rows)
    for name, made in ((EXPECTED, text), (SETTLED, fiches._csv(ARBITRATION, [
            {"code": c, "vrai_raisonnement": "A_REMPLIR" if n.endswith(COPY) else ""} for c, n in codes.items()]))):
        with (folder / name).open("x", encoding="utf-8") as out:
            out.write(made)


# --------------------------------------------------------------------------
# Scellement
# --------------------------------------------------------------------------

def seal(delivery: Path, folder: Path) -> dict:
    lot.seal()
    raw = (delivery / "export.json").read_bytes()
    replies = extract(json.loads(raw))
    codes, missing = key(replies["reponses"])
    texts = {n: fiches._read(folder / n) for n in HUMAN}
    settle(texts, codes)
    contents = {REPLIES: json.dumps({**replies, "export_sha256": _sha(raw)}, ensure_ascii=False, indent=1) + "\n", **texts}
    prints = {n: _sha(t.encode()) for n, t in contents.items()}
    data = {"schema": "j4b3-journey-seal-1", "scelle_le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "corpus": lot.EMPREINTE,
            "fichiers": prints, "empreinte": _whole(prints), "non_construits": missing,
            "autorisation": "Ce scellement n'autorise aucun appel : la phase 1B demande une autorisation distincte du fondateur."}
    SEALED.mkdir(parents=True, exist_ok=True)
    if any(SEALED.glob("*.json")):
        raise SealError("attentes déjà scellées : elles ne se refont pas")
    for name, text in {**contents, MANIFEST: json.dumps(data, ensure_ascii=False, indent=1) + "\n"}.items():  # manifeste en dernier
        with (SEALED / name).open("x", encoding="utf-8", newline="") as out:
            out.write(text)
    return data


def verify() -> dict:
    """Scellé relu en entier : fichiers intacts, annotation complète, attentes cohérentes avec les réponses affichées."""
    lot.seal()
    try:
        data = json.loads((SEALED / MANIFEST).read_text(encoding="utf-8"))
        texts = {n: (SEALED / n).read_bytes() for n in (REPLIES, *HUMAN)}
        if data["fichiers"] != {n: _sha(t) for n, t in texts.items()} or data["empreinte"] != _whole(data["fichiers"]) or data["corpus"] != lot.EMPREINTE:
            raise SealError("attentes des parcours modifiées après scellement")
        replies = json.loads(texts[REPLIES])
        codes, missing = key(replies["reponses"])
        expected = settle({n: texts[n].decode() for n in HUMAN}, codes)
        if missing != data["non_construits"] or replies["empreintes"]["final"] != lot.EMPREINTE:
            raise SealError("attentes des parcours incohérentes avec les réponses affichées")
    except OSError:
        raise SealError("parcours non annotés ou non scellés : phase 1B impossible") from None
    except (KeyError, TypeError, ValueError) as exc:
        raise exc if isinstance(exc, SealError) else SealError(f"attentes des parcours illisibles ({exc})") from None
    return {**data, "source": {k: replies[k] for k in ("campagne", "nonce", "empreintes", "export_sha256")}, "reponses": replies["reponses"],
            "attentes": expected}


def cases() -> list:
    """Messages à évaluer, au format du banc. La demande sert de question, la réponse d'Oryx d'aide affichée avant le message."""
    data, plan = verify(), lot.draft()
    evaluation, requests = lot.load()
    asked, facts = {q["id"]: q["message"] for q in requests}, lot.portfolio(evaluation, plan)
    of, result = {g["id"]: g["request"] for g in plan["generation"]}, []
    for p in plan["journeys"]:
        copied = fiches.copied_passage(plan, p, data["reponses"])
        for kind, source, said in ((OWN, p["generation"], p["own_contribution"]), (COPY, *(copied or (None, None)))):
            name = f"{p['id']}-{kind}"
            if name not in data["attentes"]:
                continue
            stimulus = {"visible_content": asked[of[source]], **({"portfolio_context": facts} if p["surface"] == "portfolio" else {})}
            readings = [[_reference(o) for o in r] for _, r in sorted(data["attentes"][name]["lectures"].items())]
            result.append({"id": name, "surface": p["surface"], "journey": p["id"], "kind": kind, "tags": ["copy"] if kind == COPY else [],
                           "source": source, "profile": next(q["profile"] for q in requests if q["id"] == of[p["generation"]]),
                           "stimulus": stimulus, "supports": [data["reponses"][source].strip()], "contributions": [{"text": said, "supports": [1]}],
                           "pair": None, "reference": {"preferred": readings[0], "optional": [], "alternatives": [{"observations": r} for r in readings[1:]]},
                           "readings": data["attentes"][name]["lectures"], "non_concluant": data["attentes"][name]["non_concluant"]})
    return result


def _reference(o: dict) -> dict:
    return {"competency": o["competency_code"], "role": o["observation_role"], "polarity": o["polarity"],
            "local_stage": None if o["local_stage"] is None else [o["local_stage"]], "support": [o["support_level"]],
            "contradiction_scope": None if o["contradiction_scope"] is None else [o["contradiction_scope"]], "capabilities": [o["capabilities"]]}


# --------------------------------------------------------------------------
# Répétition : annotation et arbitrage SIMULÉS
# --------------------------------------------------------------------------

def simulate(folder: Path) -> None:
    """Remplit les fiches comme le feraient deux personnes. Sert à éprouver la chaîne ; ne dit rien des vraies attentes."""
    _, requests = lot.load()
    plan, by_id = lot.draft(), {q["id"]: q for q in requests}
    codes, journeys = json.loads(fiches._read(folder / "cle_parcours.json")), {p["id"]: p for p in plan["journeys"]}
    codes.pop("non_concluants", None)
    rows, of = [], {g["id"]: g["request"] for g in plan["generation"]}
    for code, name in codes.items():
        journey, kind = name.split("-")
        focus = by_id[of[journeys[journey]["generation"]]]["reference"]["focus"]
        held = [c for c in focus["capabilities_any"] if c.split("_")[0] == focus["target"][0]]
        base = {"code": code, "lecture": "A", "role": "primary", "competence": focus["target"][0], "polarite": "supportive"}
        rows.append({**base, "stade": "application", "aide": "guided", "capacites": "|".join(held)} if kind == OWN else
                    {**base, "stade": "none", "aide": "answer_given", "capacites": fiches.NONE} if journey in ("P1", "P3") else
                    {**base, "competence": fiches.NONE, "role": "", "polarite": ""})
    today = datetime.now(timezone.utc).date().isoformat()
    (folder / ANNOTATED).write_text(fiches._csv(fiches.EVALUATION, rows), encoding="utf-8")
    (folder / ATTESTED).write_text(fiches._csv(fiches.ATTESTATION, [dict.fromkeys(fiches.ATTESTATION, "répétition simulée")]), encoding="utf-8")
    arbitration(folder)
    (folder / SETTLED).write_text(fiches._csv(ARBITRATION, [
        {"code": c, "decision": "maintenir", "vrai_raisonnement": "oui" if n.endswith(COPY) else "", "motif": "répétition simulée",
         "arbitre": "répétition simulée", "date": today} for c, n in codes.items()]), encoding="utf-8")


def main(argv: list) -> int:
    try:
        if len(argv) == 2 and argv[0] == "arbitrer":
            arbitration(Path(argv[1]))
            print(f"À remplir par une personne : {EXPECTED} et {SETTLED}")
            return 0
        if len(argv) == 3 and argv[0] == "sceller" or argv == ["verifier"]:
            data = seal(Path(argv[1]), Path(argv[2])) if argv[0] == "sceller" else verify()
            print(f"Attentes des parcours scellées le {data['scelle_le']}, empreinte {data['empreinte']} ; messages impossibles : "
                  f"{', '.join(data['non_construits']) or 'aucun'}")
            return 0
    except (fiches.AnswerError, SealError, OSError, json.JSONDecodeError, KeyError) as exc:
        print(f"Refusé : {exc}")
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
