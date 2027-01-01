"""Coût prévisionnel de cible-2, d'après les tokens RÉELS de cible-1. Hors ligne, aucun appel.

    python3 docs/j4_b3_g/cout.py EXPORT_CIBLE_1

Chaque entrée réelle est allongée du rapport entre la taille du nouveau prompt et celle de l'ancien, appel par appel. La taille se
déduit de la réservation : (octets + 2000) x entrée + sortie maximale, supplément régional compris.
"""
import json
import statistics
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.qualification_j4b import __main__ as bench  # noqa: E402
from tests.qualification_j4b.meter import FRAMING_TOKENS, cost  # noqa: E402

CONFIG = bench.CONFIG
KINDS = {"d1b": "evaluator", "d1d": "evaluator", "generation": "generation"}


def octets(call):
    """Taille de l'entrée. Haiku change de tarif au-delà de 100 000 octets : on garde la seule solution cohérente."""
    sortie = CONFIG["calls"][KINDS.get(call["label"].split("/")[1], "classifier")]["max_tokens"]
    bas = 0
    for tarif in CONFIG["pricing"]["models"][call["model"]]["tiers"]:
        taille, haut = (call["reserved"] * 100 / 110 - sortie * tarif["output"]) / tarif["input"], tarif["up_to_input_tokens"] or float("inf")
        if bas < taille <= haut + 1:
            return taille - FRAMING_TOKENS
        bas = haut
    raise ValueError(call["label"])


def main(chemin):
    reel = json.loads(Path(chemin).read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as dossier:
        nouveau = {c["label"]: c for c in bench.simulate(Path(dossier), name="cible")["export"]["calls"]}
    lignes, etapes = defaultdict(lambda: [0, 0.0, 0.0, 0.0, []]), defaultdict(list)
    for c in reel["calls"]:
        if c["label"] in nouveau:
            etapes[c["label"].split("/")[1]].append(octets(nouveau[c["label"]]) / octets(c))
    for c in reel["calls"]:
        etape, usage = c["label"].split("/")[1], json.loads(c["response"])["usage"]
        ratio = octets(nouveau[c["label"]]) / octets(c) if c["label"] in nouveau else statistics.mean(etapes[etape])
        prix = lambda plus, sortie, regional: cost(CONFIG["pricing"], c["model"], round(usage["input_tokens"] * ratio * plus),  # noqa: E731
                                                   round(usage["output_tokens"] * sortie), regional=regional) / 10**9
        ligne = lignes[etape]
        ligne[0] += 1
        ligne[1] += c["actual"] / 10**9
        ligne[2] += prix(1, 1.1, False)
        ligne[3] += prix(1.3, 1.43, True)
        ligne[4].append(ratio)
    print(f"{'étape':<12}{'appels':>7}{'cible-1':>10}{'attendu':>10}{'prudent':>10}{'entrée':>9}")
    for etape, (n, avant, attendu, prudent, ratios) in sorted(lignes.items()):
        print(f"{etape:<12}{n:>7}{avant:>10.3f}{attendu:>10.3f}{prudent:>10.3f}{100 * (statistics.mean(ratios) - 1):>+8.1f}%")
    total = [sum(v[i] for v in lignes.values()) for i in range(4)]
    print(f"{'TOTAL':<12}{total[0]:>7}{total[1]:>10.2f}{total[2]:>10.2f}{total[3]:>10.2f}")
    print(f"Plus forte réservation d'un appel : {max(c['reserved'] for c in nouveau.values()) / 10**9:.3f} $ ; plafond : {CONFIG['phases']['cible']['ceiling_usd']} $")


if __name__ == "__main__":
    main(sys.argv[1])
