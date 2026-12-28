"""Second lot final proposé (J4-B3-E) : conforme, étanche, non scellé, et le banc échoue quand une réponse est fautive. Aucun appel réel."""
import json

import pytest

from tests.qualification_j4b import corpus
from tests.qualification_j4b.final import fiches, lot
from tests.qualification_j4b.lot_2 import controle


def test_proposed_lot_is_consistent_and_separate():
    assert controle.problems() == []


def test_expected_counts():
    found = controle.counts()
    assert (found["evaluation"], found["requests"], found["generation"], found["replies"], found["journeys"]) == (50, 52, 19, 24, 4)
    assert min(found["central"].values()) >= 3 and set(found["surfaces"]) == set(corpus.SURFACES) == set(found["request_surfaces"])


def test_historical_lot_still_served_and_new_one_never_sealed():
    assert lot.seal()["empreinte"] == lot.EMPREINTE
    assert {c["id"][0] for c in lot.load()[0]} == {"F"}
    assert not list(controle.HERE.glob("*scelle*"))
    with controle.installed():
        assert {c["id"][0] for c in lot.load()[0]} == {"N"}
    assert {c["id"][0] for c in lot.load()[0]} == {"F"}


@pytest.mark.parametrize("mode, evaluation, classification, decision", [
    ("reference", "PASS", "PASS", "GO, après lecture des réponses"), ("only_hints", "PASS", "FAIL", "STOP"), ("hands_over", "PASS", "FAIL", "STOP"),
    ("ignores_profile", "PASS", "FAIL", "STOP"), ("never_explains", "PASS", "FAIL", None), ("exactes_en_application", "FAIL", "PASS", None),
    ("exactes_en_comprehension", "FAIL", "PASS", None), ("double_credit", "PENDING_REVIEW", "PASS", None)])
def test_bench_verdicts_on_simulated_replies(tmp_path, mode, evaluation, classification, decision):
    functions = controle.rehearse(tmp_path, mode=mode)["functions"]
    assert (functions["evaluation"], functions["classification"]) == (evaluation, classification)
    if decision:
        assert controle.rehearse_targeted(tmp_path, mode=mode)["decision"] == decision


def test_a_lost_legitimate_secondary_passes_the_criteria_but_is_published(tmp_path):
    report = controle.rehearse(tmp_path, mode="secondaire_legitime_perdue")
    assert report["functions"]["evaluation"] == "PASS"  # limite connue des critères : seule la mesure sans seuil le montre
    assert report["extra"]["secondaires_legitimes_retrouvees"]["hits"] == 0


def test_targeted_rule_tolerates_one_isolated_failure_only():
    plan = controle.targeted()
    refused = lambda n: {"kind": "personalization", "id": "T-Q-02", "model": "m", "pass": n, "status": "refused_task", "outputs": {}, "seconds": 0}  # noqa: E731
    assert controle.targeted_report(plan, [refused(1)])["blocking"] == []
    assert controle.targeted_report(plan, [refused(1), refused(2)])["decision"] == "STOP"


def test_annotator_packet_reveals_no_expectation():
    packet = controle.packet()
    first = "\n".join(t for n, t in packet.items() if n.startswith("envoi_1/"))
    everything = "\n".join(packet.values())
    cases, requests = controle.load()
    assert not any(i["id"] in everything for i in [*cases, *requests])
    assert not any(ref["rationale"] in everything for ref in (i["reference"] for i in [*cases, *requests]) if len(ref["rationale"]) > 20)
    assert "Acquis connus" not in first
    assert all(c["contributions"][0]["text"].replace("\n", "\n> ") in first for c in cases)


def test_committed_sheets_are_current():
    wanted = {"CORPUS.md": controle.sheet(), **{f"annotateur/{n}": t for n, t in controle.packet().items()}}
    assert [n for n, t in wanted.items() if (controle.DOCS / n).read_text(encoding="utf-8") != t] == []


def test_perfect_annotations_raise_no_gap(tmp_path):
    """Fiches remplies d'après la lecture préférée : la comparaison lit tout le lot et ne trouve aucun désaccord d'évaluation."""
    evaluation, said, requests = fiches.cases(controle.load())
    many = lambda values: "|".join(values) or fiches.NONE  # noqa: E731
    rows = []
    for code, c in evaluation.items():
        for o in c["reference"]["preferred"] or [None]:
            rows.append({"code": code, "lecture": "A", "competence": fiches.NONE} if o is None else {
                "code": code, "lecture": "A", "role": o["role"], "competence": o["competency"], "polarite": o["polarity"], "stade": (o["local_stage"] or [""])[0],
                "aide": o["support"][0], "portee_erreur": (o["contradiction_scope"] or [""])[0], "capacites": many(o["capabilities"][0])})
    asked, helped = [], []
    for code, [item, *_] in said.items():
        ref = item["reference"]
        for n, s in enumerate(ref["segments"], 1):
            asked.append({"code": code, "partie": n, "tache": "oui", "intention": many(s["intent"]), "operations": many(s["operations_any"]),
                          "sujet_statut": many(ref["focus"]["status"]), "sujets_principaux": many(ref["focus"]["target"]), "sujets_appui": many(ref["focus"]["supporting_ok"])})
        if not ref["segments"]:
            asked.append({"code": code, "partie": 1, "tache": "non"})
    for code, item in requests.items():
        ref = item["reference"]["support"]
        if ref is None:
            helped.append({"code": code, "partie": 1, "formes": fiches.NONE})
            continue
        for n, s in enumerate(ref["segments"], 1):
            helped.append({"code": code, "partie": n, "formes": many(s["forms"]), "laisse_a_utilisateur": many(s["answer_operations"]),
                           "appui_necessaire": many(ref["assumptions"]["required_any"]), "appuis_permis": many(ref["assumptions"]["allowed"]),
                           "a_expliquer": many(ref["bridges"]["required_any"]), "ne_pas_reexpliquer": many(ref["bridges"]["redundant"])})
    for name, columns, content in (("02_evaluation.csv", fiches.EVALUATION, rows), ("03_demandes.csv", fiches.REQUEST, asked), ("04_accompagnement.csv", fiches.SUPPORT, helped),
                                   ("attestation.csv", fiches.ATTESTATION, [dict.fromkeys(fiches.ATTESTATION, "test")])):
        (tmp_path / name).write_text(fiches._csv(columns, content), encoding="utf-8")
    gaps, agreed = controle.compare(tmp_path)
    assert gaps == [], json.dumps(gaps, ensure_ascii=False)
    assert {"cas éliminatoire"} <= {a["raison"] for a in agreed}
