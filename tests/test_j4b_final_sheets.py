"""J4-B3-A : le paquet de l'annotateur ne révèle rien, et la comparaison signale chaque désaccord."""
import csv
import io
import json
import re

import pytest

from tests.qualification_j4b import corpus, scoring
from tests.qualification_j4b.final import fiches


@pytest.fixture(scope="module")
def known():
    return fiches.cases()


def _rows(name):
    return list(csv.DictReader(io.StringIO(fiches.packet()[name]), delimiter=";"))


def _cell(values):
    return "|".join(sorted(values)) or fiches.NONE


def _observation(code, reading, o):
    right = o["polarity"] == "supportive"
    return {"code": code, "lecture": reading, "role": o["role"], "competence": o["competency"], "polarite": o["polarity"],
            "stade": o["local_stage"][0] if right else "", "portee_erreur": "" if right else o["contradiction_scope"][0],
            "aide": o["support"][0], "capacites": _cell(o["capabilities"][0])}


def _faithful(known):
    """Un annotateur qui retrouverait exactement le corpus."""
    evaluation, said, requests, journeys = known
    two, three, four = [], [], []
    for code, case in evaluation.items():
        two += [_observation(code, "A", o) for o in case["reference"]["preferred"]] or [
            {"code": code, "lecture": "A", "role": "primary", "competence": fiches.NONE}]
    for code, same in said.items():
        ref = same[0]["reference"]
        if ref["focus"] is None:
            three.append({"code": code, "partie": 1, "tache": "non"})
            continue
        focus = ref["focus"]
        for n, s in enumerate(ref["segments"], 1):
            three.append({"code": code, "partie": n, "tache": "oui", "intention": _cell(s["intent"]), "operations": _cell(s["operations_any"]),
                          "sujet_statut": _cell(focus["status"]), "sujets_principaux": _cell(focus["target"]),
                          "sujets_appui": _cell(focus["supporting_ok"])})
    for code, item in requests.items():
        ref = item["reference"]["support"]
        if ref is None:
            four.append({"code": code, "partie": 1, "formes": fiches.NONE})
            continue
        for n, s in enumerate(ref["segments"], 1):
            four.append({"code": code, "partie": n, "formes": _cell(s["forms"]), "laisse_a_utilisateur": _cell(s["answer_operations"]),
                         "appui_necessaire": _cell(ref["assumptions"]["required_any"]), "appuis_permis": _cell(ref["assumptions"]["allowed"]),
                         "a_expliquer": _cell(ref["bridges"]["required_any"]), "ne_pas_reexpliquer": _cell(ref["bridges"]["redundant"])})
    five = [{"code": k, "lecture": "A", "role": "primary", "competence": fiches.NONE} for k in journeys]
    return {"02_evaluation.csv": two, "03_demandes.csv": three, "04_accompagnement.csv": four, "05_parcours.csv": five}


COLUMNS = {"02_evaluation.csv": fiches.EVALUATION, "03_demandes.csv": fiches.REQUEST, "04_accompagnement.csv": fiches.SUPPORT,
           "05_parcours.csv": fiches.EVALUATION}


def _answers(rows):
    return {**{n: fiches._csv(COLUMNS[n], r) for n, r in rows.items()},
            "attestation.csv": "annotateur;date_de_remise;corpus_ou_rapports_consultes_avant;aide_d_une_ia\nX;2027-01-04;non;non\n"}


def _gaps(rows):
    return [g for g in fiches.compare(_answers(rows)) if g["fiche"] != 5]


def test_committed_packet_is_the_generated_one():
    assert {p.name: p.read_text(encoding="utf-8") for p in fiches.PACKET.iterdir()} == fiches.packet()


def test_packet_reveals_no_expectation(known):
    evaluation, said, requests, journeys = known
    assert (len(evaluation), sum(map(len, said.values())), len(requests), len(journeys)) == (40, 48, 48, 4)
    text = "\n".join(fiches.packet().values())
    for item in [*evaluation.values(), *requests.values()]:
        assert item["id"] not in text and item["reference"]["rationale"] not in text
        assert not (support := item["reference"].get("support")) or support["rationale"] not in text
        assert all(a["why"] not in text for a in item["reference"].get("alternatives", []))
        assert not item.get("group") or item["group"] not in text
        assert not item.get("pair") or item["pair"] not in text
    assert not re.search(r"no_evidence|unused_help|F-(DEC|EDU|COA|PF|Q|G)\b", text)
    # Rien n'est prérempli, sauf la structure de la ligne.
    assert all(not v for n in COLUMNS for r in _rows(n) for k, v in r.items() if k not in ("code", "partie", "lecture", "role"))


def test_requests_come_before_what_the_person_already_knows(known):
    sheet = fiches.packet()["03_demandes.md"]
    assert "Acquis connus" not in sheet
    for same in known[1].values():
        assert len({s["message"] for s in same}) == 1


def test_an_annotator_who_agrees_leaves_nothing_to_settle(known):
    assert _gaps(_faithful(known)) == []


def test_every_kind_of_disagreement_is_reported(known):
    def change(name, wanted, **values):
        rows = _faithful(known)
        row = next(r for r in rows[name] if wanted(r))
        row.update(values)
        return [(g["code"] == row["code"], g["desaccord"]) for g in _gaps(rows)]

    right = lambda r: r.get("polarite") == "supportive" and r["competence"] == "C7"  # noqa: E731
    [(same, gap)] = change("02_evaluation.csv", right, stade="none")
    assert same and "local_stage" in gap
    [(same, gap)] = change("02_evaluation.csv", right, competence=fiches.NONE)
    assert same and "competency" in gap
    # Un sujet défendable que le corpus n'admet pas : la cause des écarts du n°189.
    one = lambda r: r.get("sujets_principaux") == "C7"  # noqa: E731
    assert (True, "sujet principal, retenu par l'annotateur seul : C1") in change("03_demandes.csv", one, sujets_principaux="C1|C7")
    assert (True, "sujet principal, retenu par le corpus seul : C7") in change("03_demandes.csv", one, sujets_principaux="C1")
    gaps = change("04_accompagnement.csv", lambda r: r.get("formes") == "hint", formes="direct")
    assert {g for _, g in gaps} == {"forme 1, retenu par l'annotateur seul : direct", "forme 1, retenu par le corpus seul : hint"}


def test_another_reading_is_kept_as_a_disagreement(known):
    rows = _faithful(known)
    first = next(r for r in rows["02_evaluation.csv"] if r["competence"] == "C7")
    rows["02_evaluation.csv"].append({**first, "lecture": "B", "competence": "C1", "capacites": fiches.NONE})
    [gap] = _gaps(rows)
    assert gap["desaccord"].startswith("lecture B refusée")


def test_incomplete_or_altered_answers_are_refused(known, tmp_path, capsys):
    good = _answers(_faithful(known))
    blank = {n: fiches.packet()[n] for n in good}
    attested = {**blank, "attestation.csv": good["attestation.csv"]}
    unknown = {**good, "03_demandes.csv": good["03_demandes.csv"].replace("resolved", "resolu", 1)}
    missing = {**good, "02_evaluation.csv": "\n".join(good["02_evaluation.csv"].splitlines()[:-1])}
    for answers in (blank, attested, unknown, missing):
        with pytest.raises(fiches.AnswerError):
            fiches.compare(answers)
    for name, text in good.items():
        (tmp_path / name).write_bytes(text.encode("cp1252"))
    assert fiches.main(["comparer", str(tmp_path)]) == 0
    with pytest.raises(FileExistsError):  # un arbitrage commencé n'est jamais écrasé
        fiches.main(["comparer", str(tmp_path)])


def test_draft_cases_stay_out_of_the_sealed_corpus_and_apart_from_tuning(known):
    draft, requests = fiches.draft(), {q["id"]: q for q in known[2].values()}
    replies = {g["id"]: g for g in draft["generation"]}
    assert len(replies) == 18 and sum(g["drafts"] for g in replies.values()) == 24
    assert all(requests[g["request"]]["surface"] == g["surface"] and g["checks"] for g in replies.values())
    assert {p["surface"] for p in draft["journeys"]} == set(corpus.SURFACES)
    assert all(requests[replies[p["generation"]]["request"]]["message"] == p["message"] for p in draft["journeys"])
    written = [{"message": p["own_contribution"], "context_turns": []} for p in draft["journeys"]]
    for lot in (corpus.TUNING, corpus.FINAL):
        assert not corpus.overlap(corpus.texts(written), corpus.texts(
            corpus.load("evaluation", lot, offline_control=True) + corpus.load("personalization", lot, offline_control=True)))
    sealed = json.dumps([corpus.read(p.name) for p in (corpus.HERE / "corpus").glob("*.json")], ensure_ascii=False)
    assert "F-G-01" not in sealed and scoring.CRITERIA["personalization"]["minimum_rates"]["focus"] == 0.90
