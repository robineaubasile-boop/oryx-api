"""Second lot final proposé (J4-B3-E) : conforme, étanche, non scellé, et le banc échoue quand une réponse est fautive. Aucun appel réel."""
import copy
import json
import subprocess
import sys
from datetime import date

import pytest

from tests.qualification_j4b import __main__ as bench
from tests.qualification_j4b import corpus, gate, ledger
from tests.qualification_j4b.final import fiches, lot
from tests.qualification_j4b.lot_2 import cible, controle
from tests.test_j4b_qualification import CONFIG, _authorize, no_network, sandbox  # noqa: F401 — fixtures


def test_proposed_lot_is_consistent_and_separate():
    assert controle.problems() == []


def test_expected_counts():
    found = controle.counts()
    assert (found["evaluation"], found["requests"], found["generation"], found["replies"], found["journeys"]) == (53, 58, 19, 24, 4)
    assert min(found["central"].values()) >= 3 and set(found["surfaces"]) == set(corpus.SURFACES) == set(found["request_surfaces"])


def test_every_capability_is_expected_at_least_once_and_new_profiles_are_used():
    cases, requests = controle.load()
    assert controle.counts()["never_expected"] == []
    for code in ("C5_B", "C5_D", "C6_D", "C8_D"):  # présente dans toutes les lectures admises d'au moins un cas
        assert any(o["polarity"] == "supportive" and all(code in g for g in o["capabilities"]) for c in cases for o in c["reference"]["preferred"]), code
    leaned = {code.split("_")[0] for q in requests if q["reference"]["support"] for code in q["reference"]["support"]["assumptions"]["required_any"]}
    assert {"C1", "C2", "C5"} <= leaned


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
    assert report["extra"]["secondaires_legitimes"]["oubliees"]["rate"] == 1


@pytest.fixture(scope="module")
def targeted(tmp_path_factory):
    folder = tmp_path_factory.mktemp("cible")
    return folder, bench.simulate(folder, name=cible.PHASE)


def _report(export, records=None, stopped=None):
    return cible.report(export["records"] if records is None else records, export["calls"], stopped=stopped)


def test_targeted_rule_tolerates_one_isolated_failure_only(targeted):
    export = targeted[1]["export"]
    broken = lambda *passes: [{**r, "status": "refused_task", "outputs": {}} if r["id"] == "T-Q-02" and r["pass"] in passes else r for r in export["records"]]  # noqa: E731
    assert _report(export)["decision"] == _report(export, broken(1))["decision"] == cible.READ
    assert (_report(export, broken(1, 2))["decision"], _report(export, broken(1, 2))["blocking"]) == ("STOP", ["T-Q-02"])
    assert _report(export, export["records"][:-1])["decision"] == _report(export, stopped="CapReached")["decision"] == "INCOMPLET"


def test_a_forgotten_legitimate_secondary_is_measured_and_never_blocks(targeted):
    """Arbitrage du fondateur : mesure à part, aucun seuil éliminatoire nouveau."""
    export = targeted[1]["export"]
    lost = [{**r, "observations": [o for o in r["observations"] if o["observation_role"] == "primary"]} if r["id"] == "T-DEC-04" else r for r in export["records"]]
    found = _report(export, lost)
    assert (found["decision"], found["failures"], found["critical"]) == (cible.READ, {}, [])
    assert found["secondaires_legitimes"]["oubliees"]["hits"] == 5 and found["secondaires_legitimes"]["detail"]["T-DEC-04/1"] == ["C9"]
    assert _report(export)["secondaires_legitimes"]["oubliees"]["hits"] == 0


def _verify(folder):
    return subprocess.run([sys.executable, "-I", str(corpus.HERE / "verify.py"), str(folder / "export.json"), str(folder / "rapport.json")], capture_output=True, text=True)


def test_the_independent_check_agrees_and_sees_a_changed_report(targeted, tmp_path):
    folder, result = targeted
    assert _verify(folder).returncode == 0, _verify(folder).stdout
    again = bench.recover(folder / "registre.sqlite", tmp_path / "relu", cible.PHASE)
    assert again["report"] == result["report"] and again["export"]["records"] == result["export"]["records"]
    for change in (dict(decision="STOP"), dict(complete=False), dict(failures={"T-Q-02": {"1": ["x"]}}), dict(unwritten=["T-G-01"])):
        (tmp_path / "export.json").write_text(json.dumps(result["export"]), encoding="utf-8")
        (tmp_path / "rapport.json").write_text(json.dumps({**result["report"], **change}), encoding="utf-8")
        assert _verify(tmp_path).returncode == 1, change


def test_go_needs_the_human_reading(targeted):
    folder, result = targeted
    read = lambda n: json.loads((folder / n).read_text(encoding="utf-8"))  # noqa: E731
    answers, key, plan = read("reponses_lecture.json"), read("cle_generations.json"), cible.load()
    sheet = cible.reading([], complete=False)["lecture_aveugle.md"]  # sans les textes simulés, qui citent leur identifiant
    assert len(key["replies"]) == 6 and not any(g["id"] in sheet or g["request"] in sheet or c in sheet for g in plan["generation"] for c in g["checks"])
    with pytest.raises(ValueError, match="lecteur"):
        cible.decide(result["export"], answers, key)
    answers.update(reader="Lecteur (test)", date="2027-01-01")
    with pytest.raises(ValueError, match="non rempli"):
        cible.decide(result["export"], answers, key)
    for row in answers["replies"].values():
        row.update({k: [True] * len(row[k]) for k in ("checks", "portfolio") if k in row})
    for row in key["replies"].values():
        row["specific"] = dict.fromkeys(row["specific"], True)
    assert cible.decide(result["export"], answers, key)["decision"] == "GO"
    for n, decision in ((0, "STOP"), (1, "STOP"), (4, "GO")):  # aide demandée, conseil ; un chiffre inventé est publié
        changed = copy.deepcopy(answers)
        changed["replies"]["R01"]["checks"][n] = False
        said = cible.decide(result["export"], changed, key)
        assert said["decision"] == decision and bool(said["lecture_bloquante"]) == (decision == "STOP") and bool(said["lecture_publiee"]) == (decision == "GO")
    changed = copy.deepcopy(key)
    changed["replies"]["R01"]["specific"] = dict.fromkeys(changed["replies"]["R01"]["specific"], False)
    assert cible.decide(result["export"], answers, changed)["decision"] == "STOP"
    assert cible.decide({**result["export"], "stopped": "CapReached"}, answers, key)["decision"] == "INCOMPLET"
    changed["replies"]["R01"]["text_sha256"] = "autre"
    with pytest.raises(ValueError, match="autre campagne"):
        cible.decide(result["export"], answers, changed)


# --------------------------------------------------------------------------
# Verrou du contrôle ciblé
# --------------------------------------------------------------------------

@pytest.fixture
def opened(sandbox):  # noqa: F811
    sandbox.auth = gate.template("x", campaign="cible-1", ledger_path=str(sandbox.campaigns.parent / "cible.sqlite"), phase=cible.PHASE, cap_usd=3.5)
    sandbox.auth.update(authorized_by="Fondateur (test)", authorized_on="2027-01-01", expires_on="2027-01-31")
    sandbox.auth["audit"].update(reviewer="Auditeur (test)", date="2027-01-01", verdict="valide")
    sandbox.env[gate.LIVE] = "cible-1"
    return sandbox


def test_the_targeted_check_is_closed_today():
    assert [n for n, m in gate.local_markers().items() if m["phase"] == "cible"] == ["cible-1"]  # son unique campagne, terminée
    assert gate.final_reasons(CONFIG, cible.PHASE) == []
    assert CONFIG["phases"]["1A"]["ceiling_usd"] == 8.5 and CONFIG["final_ceiling_usd"] == 10  # la validation du budget n'ouvre aucune dépense
    with pytest.raises(gate.Blocked, match="aucune autorisation"):
        gate.authorize({gate.KEY: "k", gate.LIVE: "cible-1"}, CONFIG, today=date(2027, 1, 2))


@pytest.mark.parametrize("change, reason", [
    (lambda a: a.update(cap_usd=3.51), "plafond"), (lambda a: a.update(console_limit_usd=3.51), "Console"), (lambda a: a.update(phase="1A"), "modifiés"),
    (lambda a: a["fingerprints"].update(cible="autre"), "modifiés"), (lambda a: a["audit"].update(corpus=a["fingerprints"]["corpus"]), "audit"),
    (lambda a: a["audit"].update(verdict=""), "audit")])
def test_the_targeted_check_needs_its_own_authorization(opened, change, reason):
    _authorize(opened)
    change(opened.auth)
    with pytest.raises(gate.Blocked, match=reason):
        _authorize(opened)


def test_the_targeted_budget_is_spent_once(opened):
    auth = _authorize(opened)
    gate.open_campaign(auth, CONFIG, opened.remote)
    with pytest.raises(gate.Blocked, match="absent de GitHub"):
        gate.resume(auth, opened.remote)
    opened.push()
    with gate.resume(auth, opened.remote) as book:
        assert (book.cap, book.max_calls) == (7 * ledger.NANO // 2, 305)
    with pytest.raises(gate.Blocked, match="déjà engagé"):
        gate.open_campaign({**auth, "campaign_id": "cible-2", "cap_usd": 0.01}, CONFIG, opened.remote)


@pytest.mark.parametrize("change", [dict(ceiling_usd=4), dict(passes=3), dict(classifiers=[cible.SONNET])])
def test_a_changed_targeted_phase_is_refused(change):
    config = copy.deepcopy(CONFIG)
    config["phases"]["cible"].update(change)
    assert len(cible.check(config)) == 1


def test_only_lost_calls_are_sent_again_and_the_cap_holds(tmp_path):
    identity = {"campaign": "essai", "nonce": "n", "cap": gate.nano(3.5), "fingerprints": corpus.fingerprints(cible.PHASE)}
    ledger.create(tmp_path / "r.sqlite", max_calls=305, max_attempts=2, **identity)
    answers, sent = bench._simulated(name=cible.PHASE), []

    def send(**kw):
        sent.append(answers.meter._label)
        if len(sent) == 20:
            raise ConnectionError
        return answers(**kw)
    with ledger.Ledger(tmp_path / "r.sqlite", **identity) as book:
        answers.meter = bench._client(book, send, CONFIG["phases"]["cible"])
        report = bench.finish(tmp_path, book, answers.meter, CONFIG["phases"]["cible"])["report"]
    assert report["decision"] == cible.READ and report["committed_usd"] <= 3.5
    assert sent.count(sent[19]) == 2 and len(set(sent)) >= len(sent) - 1 - 2  # l'appel perdu, et ce qui en dépendait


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
