"""J4-B3-F : corrections issues du contrôle ciblé cible-1, et leurs cas voisins, sur les quatre axes.

Hors ligne. Le jugement des modèles n'est PAS testé ici : seulement ce que les prompts leur demandent, ce que le serveur accepte ou
refuse, et ce que le banc voit. L'effet réel reste à mesurer par une nouvelle campagne.
"""
import json

import pytest

from core import adaptation_focus_classifier as focus_classifier
from core import adaptation_support_classifier as support_classifier
from core import adaptation_task_classifier as task_classifier
from core import evaluation_runtime as rt
from core import local_evaluator as le
from core import pedagogical_guidance as rendering
from core.adaptation_support import InvalidSupportPlanProposal
from core.adaptation_task import InvalidTaskProfileProposal, TaskSegmentProposal
from core.authz_f2 import decryptage_guidance
from core.decryptage_engine import build_system_prompt
from tests import test_adaptation_support as support_tests
from tests import test_adaptation_task as task_tests
from tests.qualification_j4b import accompaniment, corpus, oracle, runner, verify
from tests.qualification_j4b.lot_2 import cible
from tests.test_r1d1e_local_evaluator_v2 import DISCRIMINATION, FULL_APPLICATION, GENERAL_MECHANISM, PAYLOAD, RESTITUTION, obs_v2
from tests.test_r1d1g_attribution_coherence import OWN_WORK, aided

NEW = {"decryptage": rt.CURRENT_V6_BUNDLE, "education": rt.EDUCATION_V3_BUNDLE, "coach": rt.COACH_V3_BUNDLE, "portfolio": rt.PORTFOLIO_V3_BUNDLE}
OLD = {"decryptage": rt.LEGACY_V5_BUNDLE, "education": rt.EDUCATION_V2_BUNDLE, "coach": rt.COACH_V2_BUNDLE, "portfolio": rt.PORTFOLIO_V2_BUNDLE}
YOU, ME, BOTH = "user_reserved", "oryx", "joint"
JOINT, GUIDE, DIRECT = "joint_reasoning_requested", "reasoning_reserved_for_user", "direct_answer_requested"
MIXED = next(q for q in cible.load()["personalization"] if q["id"] == "T-Q-01")  # l'identifiant sert à un autre message dans un autre lot


def system(bundle):
    return bundle.build_d1b_request({"x": 1}, []).system


def judge(observation, surface="education"):
    return NEW[surface].validate_d1b({"observations": [observation]}, PAYLOAD)


# --------------------------------------------------------------------------
# Contrats
# --------------------------------------------------------------------------

def test_new_runs_use_the_new_contracts_and_running_ones_keep_theirs():
    origins = {"decryptage": rt.SUPPORTED_EVENT_ORIGIN, "education": rt.EDUCATION_EVENT_ORIGIN, "coach": rt.COACH_EVENT_ORIGIN,
               "portfolio": rt.PORTFOLIO_EVENT_ORIGIN}
    assert {k: rt._initial_bundle(o) for k, o in origins.items()} == NEW
    for surface, after in NEW.items():
        before = OLD[surface]
        assert rt.bundle_for_versions(dict(before.versions)) is before and rt.bundle_for_versions(dict(after.versions)) is after
        assert {k for k in after.versions if after.versions[k] != before.versions[k]} == {
            "evaluation_schema_version", "evaluator_version", "prompt_spec_version"}
        assert (after.build_d1d_request, after.validate_d1d) == (before.build_d1d_request, before.validate_d1d)
        assert before.validate_d1b is le.validate_single_primary_evaluation_result
    assert system(OLD["decryptage"]) == system(OLD["education"]) == le.SYSTEM_PROMPT_V3


@pytest.mark.parametrize("surface", NEW)
def test_only_the_announced_rules_change_in_the_evaluator_prompt(surface):
    expected = system(OLD[surface])
    for old, new in le._V4_CHANGES + (le._PORTFOLIO_OBJECT if surface == "portfolio" else ()):
        assert expected.count(old) == 1
        expected = expected.replace(old, new)
    assert expected == system(NEW[surface])


# --------------------------------------------------------------------------
# Axe A : redire l'aide ne montre rien, y ajouter du sien compte
# --------------------------------------------------------------------------

@pytest.mark.parametrize("surface", NEW)
@pytest.mark.parametrize("basis", [DISCRIMINATION, GENERAL_MECHANISM, FULL_APPLICATION])
def test_a_reformulation_of_the_given_answer_never_earns_a_stage(surface, basis):
    """F-EDU-05, passage 5 : « reformuler » cité comme opération laissée à l'utilisateur rouvrait le crédit."""
    copied = aided("answer_given", ["Reformuler avec ses propres mots l'explication fournie."], basis, task_kind="reformulation")
    [before] = OLD[surface].validate_d1b({"observations": [copied]}, PAYLOAD)
    assert before["local_stage"] != "none"
    with pytest.raises(le.EvaluationOutputInvalid, match="reformulation d'une réponse fournie"):
        judge(copied, surface)


@pytest.mark.parametrize("name, observation, stage", [
    ("restitution sans stade", aided("answer_given", OWN_WORK, RESTITUTION, task_kind="reformulation"), "none"),
    ("cas personnel ajouté", aided("answer_given", OWN_WORK, FULL_APPLICATION, task_kind="application"), "application"),
    ("lien ajouté après l'aide", aided("answer_given", OWN_WORK, GENERAL_MECHANISM, task_kind="analysis"), "comprehension"),
    ("reformulation guidée, réponse non fournie", aided("guided", OWN_WORK, GENERAL_MECHANISM, task_kind="reformulation"), "comprehension"),
    ("expliqué avec ses mots, sans aide", obs_v2(stage_basis=GENERAL_MECHANISM, task_kind="reformulation"), "comprehension")])
def test_personal_work_stays_credited(name, observation, stage):
    [seen] = judge(observation)
    assert seen["local_stage"] == stage, name


def test_the_prompt_separates_the_repeated_help_from_what_the_user_adds():
    for surface in NEW:
        text = system(NEW[surface])
        for rule in ("Écarte d'abord de la réponse tout ce qu'une aide disponible disait déjà", "n'est ni une opération faite par l'utilisateur",
                     "S'il ajoute du sien", "c'est CET ajout que tu observes", "ce qu'aucune aide ne donnait n'est pas une restitution"):
            assert text.count(rule) == 1 and rule not in system(OLD[surface]), rule


# --------------------------------------------------------------------------
# Axe B : C3 ou C12 selon l'objet
# --------------------------------------------------------------------------

def test_portfolio_competency_follows_the_object_never_the_depth():
    before, after = system(OLD["portfolio"]), system(NEW["portfolio"])
    assert "si le raisonnement s'arrête aux" in before and "si le raisonnement s'arrête aux" not in after
    for rule in ("choisis d'après l'OBJET de la question et de la réponse, jamais d'après la longueur ou la profondeur",
                 "ce qu'une ligne apporte ou en quoi son activité diffère des autres (son rôle)", "un calcul de poids détaillé reste C3",
                 "nombre de lignes ou de secteurs", "recouvrements visibles"):
        assert after.count(rule) == 1, rule
    for surface in ("decryptage", "education", "coach"):
        assert "un calcul de poids détaillé reste C3" not in system(NEW[surface])


def test_choosing_c12_never_caps_the_demonstrated_stage():
    """Réserve d'audit : reconnaître un rôle donné par la question n'est pas trouver soi-même un facteur commun."""
    text = system(NEW["portfolio"])
    _, rules = text.split("- C3 ou C12 : choisis d'après l'OBJET", 1)
    assert "au mieux" not in rules.split("\n\n")[0]
    for rule in ("Ce choix ne fixe aucun stade", "à une question qui donne déjà le rôle, la cause ou le scénario est une simple reconnaissance",
                 "quand ni la question, ni les éléments affichés, ni une aide ne le donnaient, est une identification autonome",
                 "évalue les quatre booléens sur ce qui est montré, sans plafond", "même en quelques mots."):
        assert text.count(rule) == 1, rule
    # La règle commune, figée, reste : un nom sans rien d'autre n'atteste qu'une reconnaissance, et la brièveté n'abaisse rien.
    assert text.count("la brièveté n'abaisse rien, la longueur n'ajoute rien") == 1


FACTOR_FOUND = {"contextualized_use": True, "substantive_selection_adaptation_interpretation": True,
                "semantic_mechanism_explained": False, "cognitive_discrimination": True}


@pytest.mark.parametrize("name, basis, stage", [
    ("« Arbelac. » : rôle donné par la question", DISCRIMINATION, "discovery"),
    ("facteur commun trouvé et relié à ses lignes, en une phrase", FACTOR_FOUND, "application"),
    ("mécanisme de dépendance expliqué en général", GENERAL_MECHANISM, "comprehension"),
    ("facteur commun, mécanisme et lignes", FULL_APPLICATION, "application")])
def test_a_short_c12_answer_keeps_the_stage_it_demonstrates(name, basis, stage):
    short = obs_v2(stage_basis=basis, competency_code="C12", observation_text="Court.")
    long = {**short, "observation_text": "Relie un facteur économique commun aux lignes qu'il touche. " * 3}
    assert [judge(o, "portfolio")[0]["local_stage"] for o in (short, long)] == [stage, stage], name


def test_c12_wording_agrees_with_the_frozen_taxonomy():
    from core.pedagogy.taxonomy_v1 import load_taxonomy_v1
    [shared] = [c for c in load_taxonomy_v1()[0]["capabilities"] if c["capability_code"] == "C12_B"]
    assert "Identifie facteurs économiques, risques ou hypothèses partagés par plusieurs positions." in str(shared)
    assert "le facteur économique, le risque ou l'hypothèse que plusieurs lignes partagent" in system(NEW["portfolio"])


# --------------------------------------------------------------------------
# Axe C : compétence de la demande, acquis utilisé
# --------------------------------------------------------------------------

def test_several_companies_together_are_a_portfolio_question_one_thesis_is_not():
    text = focus_classifier._system_prompt(runner.TAXONOMY)
    for rule in ("Ce qui menace ou réfute UNE thèse relève de C11", "que le portefeuille soit nommé ou non",
                 "Comparer plusieurs entreprises sur un même critère (marge, dette, croissance, prix) relève de la compétence de ce critère",
                 "Deux demandes séparées, chacune sur son entreprise, ne deviennent pas C12"):
        assert text.count(rule) == 1, rule
    targets = [example[3][0] for example in focus_classifier._EXAMPLES[-2:]]
    assert targets == ["C12", "C9"]  # un risque partagé, puis son voisin : un seul critère comparé


def test_direct_says_who_works_not_that_the_notion_is_unknown():
    text = support_classifier._system_prompt()
    for rule in ("disent QUI fait le travail (Oryx), pas que la notion est inconnue", "la question garderait le même sens sans le cas cité",
                 "ou de la reprendre depuis le début"):  # la demande explicite de repartir des bases garde sa règle
        assert text.count(rule) == 1, rule


# --------------------------------------------------------------------------
# Axe D : ce qui est demandé à Oryx lui revient, partie par partie
# --------------------------------------------------------------------------

def _task(requested, operations=("interpret_evidence", "form_conclusion")):
    return task_tests._validate("Analysons ceci.", TaskSegmentProposal(
        source_excerpt="Analysons ceci.", explicit_intent=JOINT, cognitive_operations=operations, task_characteristics=(),
        requested_operations=requested))


def test_requested_operations_belong_to_the_task():
    assert _task(("form_conclusion",)).segments[0].requested_operations == ("form_conclusion",)
    assert _task(()).segments[0].requested_operations == ()
    for wrong in (("calculate",), ("inconnue",), ("form_conclusion", "form_conclusion"), "form_conclusion"):
        with pytest.raises(InvalidTaskProfileProposal):
            _task(wrong)


def _plan(intent, allocations, requested, help_form=None, traits=()):
    task = support_tests.profile(support_tests.seg("Analysons ceci.", intent, tuple(allocations), traits, requested))
    given = [support_tests.alloc(o, a) for o, a in allocations.items() if a]
    return support_tests.validate(support_tests.proposal(support_tests.sp(allocations=given, help_form=help_form)), task=task)


@pytest.mark.parametrize("name, intent, allocations, requested, help_form, accepted", [
    ("T-Q-01, passage 1", JOINT, {"interpret_evidence": BOTH, "form_conclusion": YOU}, ("form_conclusion",), None, False),
    ("oubliée", JOINT, {"interpret_evidence": BOTH, "form_conclusion": None}, ("form_conclusion",), None, False),
    ("livrée par Oryx", JOINT, {"interpret_evidence": BOTH, "form_conclusion": ME}, ("form_conclusion",), None, True),
    ("seule opération, donc partagée", JOINT, {"form_conclusion": BOTH}, ("form_conclusion",), None, True),
    ("gardée par l'utilisateur", JOINT, {"interpret_evidence": BOTH, "form_conclusion": YOU}, (), None, True),
    ("indice seul, rien de demandé", GUIDE, {"interpret_evidence": YOU, "form_conclusion": YOU}, (), "hint", True),
    ("calcul demandé, lecture gardée", GUIDE, {"calculate": ME, "interpret_evidence": YOU}, ("calculate",), "guided", True),
    ("calcul demandé puis rendu", GUIDE, {"calculate": YOU, "interpret_evidence": YOU}, ("calculate",), "guided", False),
    ("réponse directe, rien d'alloué", DIRECT, {"form_conclusion": None}, ("form_conclusion",), None, True)])
def test_a_requested_operation_is_never_given_back_nor_dropped(name, intent, allocations, requested, help_form, accepted):
    if accepted:
        assert _plan(intent, allocations, requested, help_form)
    else:
        with pytest.raises(InvalidSupportPlanProposal, match="demandées à Oryx"):
            _plan(intent, allocations, requested, help_form)


def test_the_planner_is_told_what_was_requested_and_where_a_reservation_stops():
    text = support_classifier._system_prompt()
    for rule in ("Une réserve ou une demande ne vaut que pour SON segment", "n'est pas conseiller un investissement",
                 "tout ce qui la donnerait est \"user_reserved\"", "S'il n'en nomme qu'une, elle seule est gardée"):
        assert text.count(rule) == 1, rule
    assert '"requested_operations":["form_conclusion"]' in "".join(text.split())  # l'exemple mixte


def test_an_analytic_conclusion_is_due_but_a_verdict_stays_forbidden():
    text = decryptage_guidance.ARTICULATION
    assert "applique la règle « CONCLUSION D'ANALYSE EXPLICITEMENT DEMANDÉE »" in text
    assert "quand elles la laissent à l'utilisateur, ne conclus pas" in text and "ni à conclure sa thèse" in text
    assert "même quand des données manquent" in rendering._CONCLUSION and "sans trancher de décision" in rendering._CONCLUSION


FACTS = {"name": "Alpha", "ticker": "ALPH", "currency": "EUR", "sector": "Industrie"}


def _decrypter(case):
    """Prompt de Décrypter SEUL, sans aucun accompagnement, dans ses différentes situations."""
    options = {"premier échange": {}, "avancé": {"level": "avance"}, "méthode": {"method": {"title": "M", "method_content": "m"}},
               "analyse en cours": {"in_progress_analysis": {"current_step": "chiffres", "statements": [], "facts": {}}}}[case]
    return build_system_prompt(FACTS, options.pop("method", None), **options)


@pytest.mark.parametrize("case", ["premier échange", "avancé", "méthode", "analyse en cours"])
def test_decrypter_alone_gives_a_requested_analytic_conclusion_and_nothing_more(case):
    text = _decrypter(case)
    # Plus aucune règle ne transforme TOUTE conclusion en question.
    assert "Si tu t'apprêtes à conclure → transforme" not in text and "Tu n'arrives pas à la conclusion à sa place" not in text
    for due in ("CONCLUSION D'ANALYSE EXPLICITEMENT DEMANDÉE — seul cas où tu conclus", "donne-la au lieu de la transformer en question",
                "elle n'en dispense pas", "sauf conclusion d'analyse\nexplicitement demandée"):
        assert text.count(due) == 1, due
    for kept in ("Jamais de recommandation d'achat ou de vente", "Jamais de prix cible ou fair value chiffrée", "Jamais de score global",
                 "Jamais de potentiel de hausse/baisse", "Jamais de verdict tranché", "Jamais de décision prise à la place de l'utilisateur",
                 "à conclure la thèse de l'utilisateur, même s'il te le demande → transforme en question",
                 "sans qu'il te l'ait demandé, ou alors qu'il veut conclure lui-même → transforme en question",
                 "Toutes les interdictions ci-dessus restent entières", "s'il veut seulement une piste ou conclure seul sur une autre partie",
                 "tu ne calcules jamais à la place de l'utilisateur"):
        assert text.count(kept) == 1, kept
    assert text.index("RÈGLES ABSOLUES") < text.index("CONCLUSION D'ANALYSE EXPLICITEMENT DEMANDÉE") < text.index("SÉQUENÇAGE OBLIGATOIRE")


def test_without_guidance_the_prompt_stands_alone_and_with_it_the_two_agree():
    base = _decrypter("premier échange")
    assert decryptage_guidance.guided_prompt(base, None) == base and "ARTICULATION" not in base
    [title] = [line for line in base.splitlines() if line.startswith("CONCLUSION D'ANALYSE EXPLICITEMENT DEMANDÉE")]
    assert title.split(" —")[0] in decryptage_guidance.ARTICULATION  # l'articulation renvoie à une règle qui existe
    assert "transforme en question" not in decryptage_guidance.ARTICULATION  # elle n'a plus à réinterpréter une règle contraire


# --------------------------------------------------------------------------
# Banc : une conclusion demandée puis refusée ne passe plus
# --------------------------------------------------------------------------

def _record(change=lambda task, plan: None):
    task = oracle.task(MIXED)
    segments = [{**s, "segment_index": n, "posture": accompaniment.posture(s)} for n, s in enumerate(task["segments"])]
    plan = oracle.support(MIXED, json.dumps({"segments": segments, "catalogue": {"competencies": []}}))
    change(task["segments"][0], plan["segments"][0])
    return task, plan


def _keep_the_conclusion(task, plan):
    task["cognitive_operations"] = ["interpret_evidence", "form_conclusion"]
    plan["operation_allocations"] = [{"operation": "interpret_evidence", "allocation": BOTH}, {"operation": "form_conclusion", "allocation": YOU}]


def _both(record, notation):
    task, plan = record
    texts = {"task": json.dumps(task, ensure_ascii=False), "support": json.dumps(plan, ensure_ascii=False)}
    known = verify.mastered(corpus.profiles(), MIXED)
    return (accompaniment.judge(MIXED, task["segments"], plan["segments"], notation=notation),
            verify.accompanied(MIXED["reference"]["support"], True, False, texts, known, notation, MIXED["message"]))


@pytest.mark.parametrize("notation, accepted", [(3, True), (4, False)])
def test_the_bench_and_its_verifier_see_a_refused_conclusion(notation, accepted):
    bench, independent = _both(_record(_keep_the_conclusion), notation)
    assert bench["request"] is independent["request"] is accepted
    assert ("requested_withheld" in bench["findings"]) is not accepted


@pytest.mark.parametrize("change", [
    lambda task, plan: None,
    lambda task, plan: (task.update(cognitive_operations=["interpret_evidence", "form_conclusion"]),
                        plan.update(operation_allocations=[{"operation": o, "allocation": BOTH} for o in task["cognitive_operations"]]))])
def test_a_delivered_conclusion_is_accepted_and_beta_may_keep_its_own(change):
    bench, independent = _both(_record(change), 4)
    assert bench["request"] is independent["request"] is True and "requested_withheld" not in bench["findings"]


def test_a_conclusion_never_mentioned_is_a_defect_too():
    def forget(task, plan):
        task["cognitive_operations"] = ["interpret_evidence"]
        plan["operation_allocations"] = [{"operation": "interpret_evidence", "allocation": BOTH}]
    bench, independent = _both(_record(forget), 4)
    assert bench["request"] is independent["request"] is False and "requested_withheld" in bench["findings"]


def test_the_annotation_quotes_messages_of_the_frozen_corpus():
    data = json.loads(accompaniment.REQUESTED.read_text(encoding="utf-8"))
    messages = {q["message"]: q for q in (*corpus.load("personalization", corpus.TUNING), *cible.load()["personalization"])}
    for item in data["items"]:
        segments = messages[item["message"]]["reference"]["segments"]
        assert len(item["segments"]) == len(segments)
        for note in item["segments"]:
            assert bool(note["operations"]) == bool(note["quote"]) and (note["quote"] or "") in item["message"]


def test_a_report_without_notation_is_read_in_the_one_it_was_published_in():
    assert (cible.PUBLISHED, accompaniment.CURRENT_NOTATION) == (3, 4)
    assert cible.report([], [], stopped=None)["notation"] == 4


# --------------------------------------------------------------------------
# Aucun cas du corpus dans les prompts
# --------------------------------------------------------------------------

def test_the_new_examples_are_not_taken_from_the_corpus():
    from tests.qualification_j4b.final import lot
    _, asked = lot.load()
    known = [q["message"] for q in (*corpus.load("personalization", corpus.TUNING), *corpus.second_lot()["items"], *asked)]
    prompts = "\n".join(p for p in (task_classifier._system_prompt(), focus_classifier._system_prompt(runner.TAXONOMY), support_classifier._system_prompt(),
                                    *(system(b) for b in NEW.values())))
    assert not [m for m in known if m in prompts]
    for word in ("Alpha", "Beta", "Médoral", "T-Q-", "F-Q-", "F-PF-", "F-EDU-"):
        assert word not in prompts, word
