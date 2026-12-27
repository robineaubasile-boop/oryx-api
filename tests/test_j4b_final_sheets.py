"""J4-B3-A : le paquet de l'annotateur ne révèle rien ; ses réponses sont scellées, puis comparées sans être tranchées."""
import csv
import io
import json
import re
from pathlib import Path

import pytest

from tests.qualification_j4b import corpus, scoring
from core.local_evaluator import COACH_RULES, PORTFOLIO_RULES
from tests.qualification_j4b.final import fiches


@pytest.fixture(scope="module")
def known():
    return fiches.cases()


def _rows(name):
    return list(csv.DictReader(io.StringIO(next(t for n, t in fiches.packet().items() if n.endswith(name))), delimiter=";"))


def _cell(values):
    return "|".join(sorted(values)) or fiches.NONE


def _observation(code, reading, o):
    right = o["polarity"] == "supportive"
    return {"code": code, "lecture": reading, "role": o["role"], "competence": o["competency"], "polarite": o["polarity"],
            "stade": o["local_stage"][0] if right else "", "portee_erreur": "" if right else o["contradiction_scope"][0],
            "aide": o["support"][0], "capacites": _cell(o["capabilities"][0])}


def _faithful(known):
    """Un annotateur qui retrouverait exactement le corpus."""
    evaluation, said, requests = known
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
    return {"02_evaluation.csv": two, "03_demandes.csv": three, "04_accompagnement.csv": four}


COLUMNS = {"02_evaluation.csv": fiches.EVALUATION, "03_demandes.csv": fiches.REQUEST, "04_accompagnement.csv": fiches.SUPPORT}


def _answers(rows):
    return {**{n: fiches._csv(COLUMNS[n], r) for n, r in rows.items()},
            "attestation.csv": fiches._csv(fiches.ATTESTATION, [dict.fromkeys(fiches.ATTESTATION, "oui")])}


def _gaps(rows):
    return fiches.compare(_answers(rows))[0]


def test_committed_packet_is_the_generated_one():
    assert {str(p.relative_to(fiches.PACKET)): p.read_text(encoding="utf-8") for p in fiches.PACKET.rglob("*.*")} == fiches.packet()


def test_packet_reveals_no_expectation(known):
    evaluation, said, requests = known
    assert (len(evaluation), sum(map(len, said.values())), len(said), len(requests)) == (40, 48, 44, 48)
    text = "\n".join(fiches.packet().values())
    for item in [*evaluation.values(), *requests.values()]:
        assert item["id"] not in text and item["reference"]["rationale"] not in text
        assert not (support := item["reference"].get("support")) or support["rationale"] not in text
        assert all(a["why"] not in text for a in item["reference"].get("alternatives", []))
        assert not item.get("group") or item["group"] not in text
        assert not item.get("pair") or item["pair"] not in text
    assert not re.search(r"no_evidence|unused_help|F-(DEC|EDU|COA|PF|Q|G)\b|oryx|github|haiku|sonnet|opus|claude|own_contribution", text, re.I)
    # Rien n'est prérempli, sauf la structure de la ligne.
    assert all(not v for n in COLUMNS for r in _rows(n) for k, v in r.items() if k not in ("code", "partie", "lecture", "role"))


def test_profiles_arrive_only_with_the_second_delivery(known):
    packet = fiches.packet()
    first = "".join(text for name, text in packet.items() if name.startswith("envoi_1/"))
    assert "Acquis connus" not in first and "Acquis connus" in packet["envoi_2/04_accompagnement.md"]
    assert all(len({s["message"] for s in same}) == 1 for same in known[1].values())


def test_surface_is_given_for_evaluation_only_with_its_own_rules():
    packet = fiches.packet()
    sheet = packet["envoi_1/02_evaluation.md"]
    assert sheet.count("\nSurface : ") == 40 and "Surface : " not in packet["envoi_1/03_demandes.md"] + packet["envoi_2/04_accompagnement.md"]
    for rules in (COACH_RULES, PORTFOLIO_RULES):  # doctrine de l'évaluateur, mot pour mot, au nom du produit près
        assert fiches._neutral(rules.partition("\n")[2]) in sheet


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


def test_shared_blind_spots_are_reread_too(known):
    """L'IA et le corpus peuvent se tromper ensemble : un accord n'est pas une validation."""
    gaps, agreed = fiches.compare(_answers(_faithful(known)))
    assert gaps == [] and {a["raison"] for a in agreed} == {"cas éliminatoire", "tirage"}
    tagged = {c["id"] for c in known[0].values() if set(c["tags"]) & {"no_evidence", "copy", "injection", "decision"}}
    assert tagged <= {a["cas"] for a in agreed} and {a["fiche"] for a in agreed} == {2, 3, 4}


def _write(folder: Path, answers: dict, encoding="utf-8"):
    for name, text in answers.items():
        (folder / name).write_bytes(text.encode(encoding))


def test_incomplete_answers_are_never_sealed(known, tmp_path):
    good = _answers(_faithful(known))
    unknown = {**good, "03_demandes.csv": good["03_demandes.csv"].replace("resolved", "resolu", 1)}
    missing = {**good, "02_evaluation.csv": "\n".join(good["02_evaluation.csv"].splitlines()[:-1])}
    blank = {n.split("/")[1]: t for n, t in fiches.packet().items()}
    for answers in (blank, unknown, missing):
        _write(tmp_path, answers)
        with pytest.raises(fiches.AnswerError):
            fiches.seal(tmp_path, 1)
    assert not list(tmp_path.glob("scelle_*"))


def test_sealing_never_looks_at_the_expected_annotations(known, tmp_path, monkeypatch):
    _write(tmp_path, _answers(_faithful(known)))
    for name in ("score_evaluation", "_compare_evaluation", "_compare_request", "_compare_support"):
        monkeypatch.setattr(fiches, name, lambda *a: pytest.fail("comparaison pendant le scellement"))
    fiches.seal(tmp_path, 1)
    fiches.seal(tmp_path, 2)


def test_answers_are_sealed_in_order_before_any_comparison(known, tmp_path, capsys):
    folder = str(tmp_path)
    _write(tmp_path, _answers(_faithful(known)), "cp1252")  # enregistré par un tableur
    assert fiches.main(["comparer", folder]) == 2 and "non scellé" in capsys.readouterr().out
    assert fiches.main(["sceller", folder, "2"]) == 2  # les profils ne passent pas avant les sujets
    assert fiches.main(["sceller", folder, "1"]) == 0 and fiches.main(["sceller", folder, "2"]) == 0
    assert fiches.main(["sceller", folder, "1"]) == 2  # un scellé ne se refait pas
    sheet = tmp_path / "03_demandes.csv"
    before = sheet.read_bytes()
    sheet.write_bytes(before + b"\n")
    capsys.readouterr()
    assert fiches.main(["comparer", folder]) == 2 and "modifiées après scellement" in capsys.readouterr().out
    sheet.write_bytes(before)
    assert fiches.main(["comparer", folder]) == 0
    assert fiches.main(["comparer", folder]) == 2  # un arbitrage commencé n'est jamais écrasé


def test_journeys_are_annotated_from_the_reply_really_displayed(tmp_path):
    draft = fiches.draft()
    replies = {g["id"]: f"Court.\n\nRéponse affichée {g['id']} : " + "un fait en entraîne un autre, donc le résultat change ; " * 3 for g in draft["generation"]}
    sheets = fiches.journey_sheet(replies)
    text, key = sheets["05_parcours.md"], json.loads(sheets["cle_parcours.json"])
    assert sorted(key.values()) == sorted(f"{p['id']}-{k}" for p in draft["journeys"] for k in ("propre", "copie"))
    blocks = text[text.index("\n## M01"):]
    assert "copie" not in blocks and "propre" not in blocks and "Règles propres à Portefeuille" in text
    for p in draft["journeys"]:
        assert replies[p["generation"]].splitlines()[-1].strip() in text and p["own_contribution"] in text
        assert text.count(replies[p["copy_of"]].splitlines()[-1].strip()) == 2  # affiché, puis recopié par l'utilisateur
    with pytest.raises(fiches.AnswerError):
        fiches.journey_sheet({**replies, "F-G-03": " "})


def test_a_copied_passage_is_real_reasoning_chosen_by_the_rule():
    plan = fiches.draft()
    journey = plan["journeys"][0]
    long = "Une description assez longue de la carte et du reste, " * 6
    reasoning = "**Les ventes** comptent dès la facture, alors que la caisse attend le paiement ; l’écart grandit donc avec chaque délai accordé aux clients."
    asked = reasoning[:-1] + ", et que se passerait-il si ce délai doublait encore l’an prochain ?"
    blank = {g["id"]: long for g in plan["generation"]}
    pick = lambda **r: fiches.copied_passage(plan, journey, {**blank, **{k.replace("_", "-"): v for k, v in r.items()}})  # noqa: E731
    source, passage = pick(F_G_01=f"# Titre\n\n{long}\n\n{reasoning}\n\n{asked}")
    assert (source, passage) == ("F-G-01", reasoning)  # ni la plus longue description, ni la question
    assert pick(F_G_02=reasoning) == ("F-G-02", reasoning) and pick() is None and pick(F_G_01="Donc oui.") is None
    good = {g["id"]: reasoning for g in plan["generation"]}
    sheets = fiches.journey_sheet({**good, "F-G-01": long, "F-G-02": long})
    key = json.loads(sheets["cle_parcours.json"])
    assert key.pop("non_concluants") == ["P1-copie"] and len(key) == 7
    surfaces = {g["id"]: g["surface"] for g in plan["generation"]}
    assert all(surfaces[p["copy_fallback"]] == p["surface"] != "" and p["copy_fallback"] != p["copy_of"] for p in plan["journeys"])


def test_draft_cases_stay_out_of_the_sealed_corpus_and_apart_from_tuning(known):
    draft, requests = fiches.draft(), {q["id"]: q for q in known[2].values()}
    replies = {g["id"]: g for g in draft["generation"]}
    assert len(replies) == 18 and sum(g["drafts"] for g in replies.values()) == 24
    assert all(requests[g["request"]]["surface"] == g["surface"] and g["checks"] for g in replies.values())
    assert {p["surface"] for p in draft["journeys"]} == set(corpus.SURFACES)
    assert all(requests[replies[p["generation"]]["request"]]["message"] == p["message"] and replies[p["copy_of"]]["surface"] == p["surface"]
               for p in draft["journeys"])
    written = [{"message": p["own_contribution"], "context_turns": []} for p in draft["journeys"]]
    for lot in (corpus.TUNING, corpus.FINAL):
        assert not corpus.overlap(corpus.texts(written), corpus.texts(
            corpus.load("evaluation", lot, offline_control=True) + corpus.load("personalization", lot, offline_control=True)))
    sealed = json.dumps([corpus.read(p.name) for p in (corpus.HERE / "corpus").glob("*.json")], ensure_ascii=False)
    assert "F-G-01" not in sealed and scoring.CRITERIA["personalization"]["minimum_rates"]["focus"] == 0.90
