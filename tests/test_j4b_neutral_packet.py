"""J4-B3-A : seconde annotation des cas neutres, et cas de réponses et de parcours à relire. Aucun appel réseau."""
import json

import pytest

from core.decryptage_engine import build_system_prompt
from tests.qualification_j4b import corpus
from tests.qualification_j4b.final import consolidation, fiches, neutres, relecture
from tests.test_j4b_final_sheets import _faithful

CANDIDATES = {i["id"] for i in consolidation.neutral()}


def _write(folder, *, support=None):
    asked, helped = neutres.cases()
    same = {k: [q] for k, q in asked.items()}
    rows = _faithful(({}, same, helped))
    if support:
        next(r for r in rows["04_accompagnement.csv"] if helped[r["code"]]["id"] == "F-Q-50").update(support)
    for name, columns in (("03_demandes.csv", fiches.REQUEST), ("04_accompagnement.csv", fiches.SUPPORT)):
        (folder / name).write_text(fiches._csv(columns, rows[name]), encoding="utf-8")
    (folder / "attestation.csv").write_text(fiches._csv(fiches.ATTESTATION, [dict.fromkeys(fiches.ATTESTATION, "oui")]), encoding="utf-8")


def test_packet_is_generated_and_reveals_nothing():
    packet = neutres.packet()
    assert {str(p.relative_to(neutres.PACKET)): p.read_text(encoding="utf-8") for p in neutres.PACKET.glob("envoi_*/*")} == packet
    text = "\n".join(packet.values())
    for item in neutres.cases()[0].values():
        assert item["id"] not in text and item["reference"]["rationale"] not in text and item["reference"]["support"]["rationale"] not in text
    assert "Oryx" not in text and "neutralité" not in text.lower() and "témoin" not in text.lower()
    assert "Acquis connus" not in "".join(t for n, t in packet.items() if n.startswith("envoi_1/"))
    codes = [k for k, q in neutres.cases()[1].items() if q["id"] in CANDIDATES]
    assert codes != ["S01", "S02"]  # pas groupés en tête


def test_answers_are_sealed_in_order_then_compared(tmp_path):
    _write(tmp_path, support={"appuis_permis": "C4_A"})
    for step in (lambda: neutres.seal(tmp_path, 2), lambda: neutres.compare(tmp_path)):
        with pytest.raises(fiches.AnswerError):
            step()
    neutres.seal(tmp_path, 1)
    neutres.seal(tmp_path, 2)
    [gap] = neutres.compare(tmp_path)
    assert (gap["nature"], gap["cas"], gap["desaccord"]) == ("candidat", "F-Q-50", "appuis_permis, retenu par l'annotateur seul : C4_A")
    (tmp_path / "03_demandes.csv").write_text("x", encoding="utf-8")
    with pytest.raises(fiches.AnswerError):
        neutres.compare(tmp_path)


def test_blank_answers_are_never_sealed(tmp_path):
    for name, text in neutres.packet().items():
        (tmp_path / name.split("/")[1]).write_text(text, encoding="utf-8")
    with pytest.raises(fiches.AnswerError):
        neutres.seal(tmp_path, 1)


def test_review_file_is_generated_and_every_case_has_its_data():
    assert relecture.TARGET.read_text(encoding="utf-8") == relecture.text()
    plan, requests = fiches.draft(), {q["id"]: q for q in consolidation.load()[1]}
    companies = plan["contexts"]["decryptage"]
    for g in plan["generation"]:
        assert ("company" in g) == (g["surface"] == "decryptage")
        if "company" in g:
            assert g["company"] in requests[g["request"]]["message"]
            prompt = build_system_prompt(companies[g["company"]], None)
            assert g["company"] in prompt and "Marvane" not in prompt
    corvenne = companies["Corvenne"]
    assert round(corvenne["current_price"] / corvenne["eps"], 6) == 60
    assert plan["journey_draft"] == 1


def test_portfolio_figures_quoted_in_the_plan_are_right():
    weights = {p["name"]: float(p["weight_percent"]) for p in relecture.portfolio()["positions"]}
    assert weights["Albrac"] + weights["Nivrel"] == 55 and sum(weights.values()) == 100
    others = {n: round(w * 50 / (100 - weights["Albrac"]), 1) for n, w in weights.items() if n != "Albrac"}
    assert others == {"Nivrel": 17.9, "Colmette": 17.9, "Orfève": 14.3}
    assert "17,9 %" in json.dumps(fiches.draft(), ensure_ascii=False) and corpus.fingerprints()["corpus"]
