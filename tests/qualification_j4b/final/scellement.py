"""Scellement définitif du corpus final J4-B3 : cas, réponses, parcours et preuves de leur arbitrage. Hors ligne.

    python -m tests.qualification_j4b.final.scellement sceller    écrit scelle_corpus.json, une seule fois
    python -m tests.qualification_j4b.final.scellement verifier   refuse tout fichier scellé modifié

Le corpus initial et manifest.json restent ceux du banc : la lecture de cette version par une campagne relève de J4-B3-B.
"""
import hashlib
import json
import sys
from datetime import datetime, timezone

from tests.qualification_j4b import corpus
from tests.qualification_j4b.final import consolidation, fiches, neutres

SEAL = fiches.HERE / "scelle_corpus.json"
_FINAL, _DOCS = "tests/qualification_j4b/final", "docs/j4_b3"
CASES = (f"{_FINAL}/consolide/evaluation_final.json", f"{_FINAL}/consolide/personalization_final.json",
         f"{_FINAL}/cas_reponses_parcours.json", "tests/qualification_j4b/corpus/profiles.json", "tests/qualification_j4b/criteria.json")
EVIDENCE = (f"{_FINAL}/consolide/modifications.json", f"{_FINAL}/consolide/empreintes.json", f"{_FINAL}/cas_neutres.json",
            f"{_DOCS}/arbitrage/arbitrage.csv", f"{_DOCS}/reponses_neutres/desaccords.csv",
            *(f"{_DOCS}/{folder}/{name}" for folder in ("reponses", "reponses_neutres")
              for name in ("scelle_1.json", "scelle_2.json", "attestation.csv", "RESERVES.md")))


class SealError(ValueError):
    pass


def _digests(names) -> dict:
    return {n: hashlib.sha256((corpus.REPO / n).read_bytes()).hexdigest() for n in names}


def _whole(files: dict) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def counts() -> dict:
    plan, lots = fiches.draft(), consolidation.load()
    return {"evaluation": len(lots[0]), "personnalisation": len(lots[1]), "demandes_de_reponse": len(plan["generation"]),
            "reponses": sum(g["drafts"] for g in plan["generation"]), "parcours": len(plan["journeys"])}


def ready() -> list:
    """Incohérences qui interdisent le scellement."""
    found = list(consolidation.problems())
    if counts() != {"evaluation": 40, "personnalisation": 50, "demandes_de_reponse": 18, "reponses": 24, "parcours": 4}:
        found.append(f"effectifs inattendus : {counts()}")
    sealed = json.loads(corpus.MANIFEST.read_text(encoding="utf-8"))["sealed"]
    if any(corpus.fingerprints()[k] != v for k, v in sealed.items()):
        found.append("corpus initial ou seuils modifiés")
    for check, folder in ((fiches.check_seal, "reponses"), (neutres.check_seal, "reponses_neutres")):
        for delivery in fiches.DELIVERIES:
            try:
                check(corpus.REPO / _DOCS / folder, delivery)
            except fiches.AnswerError as exc:
                found.append(f"{folder} : {exc}")
    return found


def seal() -> dict:
    if found := ready():
        raise SealError(" ; ".join(found))
    now, prints = corpus.fingerprints(), _digests(CASES)
    data = {"schema": "j4b3-corpus-seal-1", "statut": "SCELLÉ. Toute modification impose un nouveau lot final ou une décision écrite du fondateur.",
            "scelle_le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "valide_par": "Fondateur, le 27 décembre 2026",
            "empreinte": _whole(prints), "effectifs": counts(), "corpus": prints, "preuves": _digests(EVIDENCE),
            "contexte_au_scellement": {"note": "Moteur, prompts et banc au moment du scellement, pour information.",
                                       "pipeline": now["pipeline"], "bench": now["bench"]},
            "reserves": [
                "Seconde lecture par IA à l'isolement non établi, arbitrée par le fondateur : pas de double annotation humaine indépendante.",
                "Neutralité : un seul cas, F-Q-49, peut révéler une présomption indue. Un PASS exclut un défaut systématique, pas un défaut fréquent.",
                "Attentes des parcours non fixées : annotées et scellées après les réponses réelles, avant tout appel aux évaluateurs candidats."],
            "autorisation": "Ce scellement n'autorise aucun appel payant. J4-B3-B reste soumis à la validation du fondateur."}
    with SEAL.open("x", encoding="utf-8") as out:
        out.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    return data


def verify() -> dict:
    data = json.loads(SEAL.read_text(encoding="utf-8"))
    changed = [n for part, names in (("corpus", CASES), ("preuves", EVIDENCE)) for n, digest in _digests(names).items()
               if data[part].get(n) != digest]
    if changed or data["empreinte"] != _whole(data["corpus"]):
        raise SealError(f"modifié après scellement : {', '.join(changed) or 'manifeste'}")
    return data


def main(argv: list) -> int:
    try:
        if argv in (["sceller"], ["verifier"]):
            data = seal() if argv == ["sceller"] else verify()
            print(f"Corpus scellé le {data['scelle_le']}, empreinte {data['empreinte']}")
            return 0
    except (SealError, OSError) as exc:
        print(f"Refusé : {exc}")
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
