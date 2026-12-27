"""Seconde annotation des deux cas neutres candidats, en deux envois scellés comme le lot principal (J4-B3-A). Hors ligne.

    python -m tests.qualification_j4b.final.neutres ecrire             régénère docs/j4_b3/annotateur_neutres/
    python -m tests.qualification_j4b.final.neutres sceller DOSSIER 1  fige l'envoi 1 (sans profils), puis « 2 »
    python -m tests.qualification_j4b.final.neutres comparer DOSSIER   après les deux scellements seulement

Quatre demandes déjà arbitrées accompagnent les deux candidats : l'annotateur ne sait pas lesquelles sont jugées. Leurs
réponses servent de témoins et ne rouvrent aucun arbitrage.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from tests.qualification_j4b import corpus
from tests.qualification_j4b.final import consolidation, fiches

PACKET = corpus.REPO / "docs/j4_b3/annotateur_neutres"
WITNESSES = ("F-Q-02", "F-Q-04", "F-Q-24", "F-Q-32")
DELIVERIES = {1: ("03_demandes.csv",), 2: ("04_accompagnement.csv", "attestation.csv")}


def cases() -> tuple:
    """({code: demande} de l'envoi 1, {code: demande} de l'envoi 2)."""
    items = {i["id"]: i for i in [*consolidation.load()[1], *consolidation.neutral()]}  # candidats : annotation proposée
    chosen = [*(i["id"] for i in consolidation.neutral()), *WITNESSES]
    return tuple({code: items[k] for k, code in sorted(fiches._coded(prefix, chosen).items(), key=lambda kv: kv[1])} for prefix in ("R", "S"))


def packet() -> dict:
    asked, helped = cases()
    profiles = corpus.read("profiles.json")["profiles"]
    return {"envoi_1/00_consignes.md": fiches.README,
            "envoi_1/01_referentiel.md": fiches._neutral(fiches.reference_sheet()),
            "envoi_1/03_demandes.md": "\n".join([fiches.REQUEST_INTRO, *(fiches._request(k, q) for k, q in asked.items())]),
            "envoi_1/03_demandes.csv": fiches._csv(fiches.REQUEST, [{"code": k, "partie": 1} for k in asked]),
            "envoi_2/04_accompagnement.md": "\n".join([fiches.SUPPORT_INTRO, *(
                fiches._request(k, q, profiles[q["profile"]]) for k, q in helped.items())]),
            "envoi_2/04_accompagnement.csv": fiches._csv(fiches.SUPPORT, [{"code": k, "partie": 1} for k in helped])}


def _fingerprint() -> str:
    return fiches._sha(json.dumps(packet(), sort_keys=True, ensure_ascii=False).encode())


def _parsed(folder: Path, delivery: int) -> dict:
    """{code: lignes}, entièrement contrôlé."""
    asked, helped = cases()
    if delivery == 1:
        rows = fiches._rows(fiches._read(folder / "03_demandes.csv"), fiches.REQUEST, asked, "fiche 3")
        check = fiches._check_request
    else:
        rows, check = fiches._rows(fiches._read(folder / "04_accompagnement.csv"), fiches.SUPPORT, helped, "fiche 4"), fiches._check_support
        fiches.check_attestation(fiches._read(folder / "attestation.csv"))
    for found in rows.values():
        check(found)
    return rows


def check_seal(folder: Path, delivery: int) -> dict:
    try:
        seal = json.loads((folder / f"scelle_{delivery}.json").read_text(encoding="utf-8"))
    except OSError:
        raise fiches.AnswerError(f"envoi {delivery} non scellé") from None
    if seal["paquet"] != _fingerprint() or seal["reponses"] != {n: fiches._sha((folder / n).read_bytes()) for n in DELIVERIES[delivery]}:
        raise fiches.AnswerError(f"envoi {delivery} : paquet ou réponses modifiés après scellement")
    return seal


def seal(folder: Path, delivery: int) -> dict:
    """Une seule fois, sans jamais regarder l'annotation proposée. L'envoi 2 exige l'envoi 1 scellé et intact."""
    if delivery == 2:
        check_seal(folder, 1)
    _parsed(folder, delivery)
    data = {"schema": "j4b3-seal-neutral-1", "envoi": delivery, "scelle_le": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "paquet": _fingerprint(), "reponses": {n: fiches._sha((folder / n).read_bytes()) for n in DELIVERIES[delivery]}}
    with (folder / f"scelle_{delivery}.json").open("x", encoding="utf-8") as out:
        out.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    return data


def compare(folder: Path) -> list:
    """Écarts des deux candidats et des témoins ; ne tranche rien."""
    for delivery in DELIVERIES:
        check_seal(folder, delivery)
    candidates, found = {i["id"] for i in consolidation.neutral()}, []
    for delivery, (known, against) in enumerate(zip(cases(), (fiches._compare_request, fiches._compare_support)), 1):
        for code, rows in _parsed(folder, delivery).items():
            found += [{"nature": "candidat" if known[code]["id"] in candidates else "témoin", "code": code, "cas": known[code]["id"],
                       "desaccord": gap} for gap in against(known[code], rows)]
    return found


def main(argv: list) -> int:
    try:
        if argv == ["ecrire"]:
            for name, text in {**packet(), "attestation.csv": fiches._csv(fiches.ATTESTATION, [{}])}.items():
                (PACKET / name).parent.mkdir(parents=True, exist_ok=True)
                (PACKET / name).write_text(text, encoding="utf-8")
            return 0
        if len(argv) == 3 and argv[0] == "sceller" and argv[2] in ("1", "2"):
            print(json.dumps(seal(Path(argv[1]), int(argv[2])), ensure_ascii=False, indent=1))
            return 0
        if len(argv) == 2 and argv[0] == "comparer":
            for gap in compare(Path(argv[1])):
                print("{nature} {code} {cas} : {desaccord}".format(**gap))
            return 0
    except (fiches.AnswerError, OSError) as exc:
        print(f"Refusé : {exc}")
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
