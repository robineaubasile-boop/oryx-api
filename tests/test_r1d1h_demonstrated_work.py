"""J4-B3-D : évaluer le travail démontré, une principale et une secondaire au plus, sur les quatre surfaces.

Hors ligne. Le jugement du modèle n'est PAS testé ici : seulement ce que le prompt lui demande, ce que le serveur dérive de
chaque réponse possible, et ce qu'il refuse. L'effet réel reste à mesurer par une nouvelle qualification.
"""
import pytest

from core import evaluation_runtime as rt
from core import local_evaluator as le
from tests.test_r1d1e_local_evaluator_v2 import DISCRIMINATION, FULL_APPLICATION, GENERAL_MECHANISM, PAYLOAD, RESTITUTION, obs_v2
from tests.test_r1d1g_attribution_coherence import OWN_WORK, aided

NEW = {"decryptage": rt.CURRENT_V5_BUNDLE, "education": rt.EDUCATION_V2_BUNDLE, "coach": rt.COACH_V2_BUNDLE, "portfolio": rt.PORTFOLIO_V2_BUNDLE}
OLD = {"decryptage": rt.LEGACY_V4_BUNDLE, "education": rt.EDUCATION_V1_BUNDLE, "coach": rt.COACH_V1_BUNDLE, "portfolio": rt.PORTFOLIO_V1_BUNDLE}
SHORT_CALCULATION = {"contextualized_use": True, "substantive_selection_adaptation_interpretation": True,
                     "semantic_mechanism_explained": False, "cognitive_discrimination": True}


def system(bundle):
    return bundle.build_d1b_request({"x": 1}, []).system


def validate(*observations, surface="decryptage"):
    return NEW[surface].validate_d1b({"observations": list(observations)}, PAYLOAD)


@pytest.mark.parametrize("surface", NEW)
def test_every_surface_judges_the_demonstrated_work_not_the_task(surface):
    before, after = system(OLD[surface]), system(NEW[surface])
    assert "doit réellement sélectionner" in before and "doit réellement sélectionner" not in after
    for rule in ("Juge ce que la réponse MONTRE", "Une réponse exacte ne dit pas comment elle a été trouvée", "N'exige aucune justification rédigée",
                 "Un calcul posé avec les données du cas", "Ne suppose jamais un raisonnement resté invisible", "Que la tâche l'exige ne suffit pas",
                 "Un même travail n'est crédité qu'une fois", "dans le doute, la principale seule"):
        assert after.count(rule) == 1 and rule not in before, rule
    assert "au plus UNE compétence secondaire" in after  # Coach et Portefeuille le disaient déjà


@pytest.mark.parametrize("surface", NEW)
def test_nothing_else_changes_in_the_prompt(surface):
    expected = system(OLD[surface])
    for old, new in le._V3_CHANGES:
        assert expected.count(old) == 1
        expected = expected.replace(old, new)
    assert expected == system(NEW[surface])


def test_the_corpus_words_are_not_in_the_prompt():
    for word in ("dette nette", "rivale", "Orfève", "bassin", "part du gâteau", "50"):
        assert word not in le._DEMONSTRATED_WORK, word


@pytest.mark.parametrize("name, stage_basis, stage", [
    ("réponse exacte, raisonnement non montré", DISCRIMINATION, "discovery"),
    ("simple restitution", RESTITUTION, "none"),
    ("calcul correct, sans explication", SHORT_CALCULATION, "application"),
    ("raisonnement autonome concis", FULL_APPLICATION, "application"),
    ("mécanisme expliqué hors du cas", GENERAL_MECHANISM, "comprehension")])
@pytest.mark.parametrize("surface", NEW)
def test_the_unchanged_inference_gives_each_demonstration_its_stage(surface, name, stage_basis, stage):
    """Les règles d'inférence ne bougent pas : la correction porte sur les booléens demandés au modèle."""
    [seen] = validate(obs_v2(stage_basis=stage_basis), surface=surface)
    assert seen["local_stage"] == stage, name
    [before] = OLD[surface].validate_d1b({"observations": [obs_v2(stage_basis=stage_basis)]}, PAYLOAD)
    assert before["local_stage"] == stage


def _pair(first, second, **more):
    return (obs_v2(stage_basis=FULL_APPLICATION, competency_code=first),
            obs_v2(stage_basis=FULL_APPLICATION, competency_code=second, observation_token="observation_2", **more))


@pytest.mark.parametrize("surface", NEW)
def test_one_secondary_is_accepted_two_primaries_or_two_secondaries_are_not(surface):
    assert len(validate(*_pair("C4", "C8", observation_role="secondary"), surface=surface)) == 2
    with pytest.raises(le.EvaluationOutputInvalid):
        validate(*_pair("C4", "C5", observation_role="primary"), surface=surface)
    main, second = _pair("C4", "C8", observation_role="secondary")
    third = {**second, "competency_code": "C9", "observation_token": "observation_3"}
    with pytest.raises(le.EvaluationOutputInvalid):
        validate(main, second, third, surface=surface)


@pytest.mark.parametrize("surface", NEW)
def test_the_refusal_of_a_stage_without_own_work_is_kept(surface):
    with pytest.raises(le.EvaluationOutputInvalid, match="aucune opération"):
        validate(aided("answer_given", [], FULL_APPLICATION), surface=surface)
    [kept] = validate(aided("answer_given", OWN_WORK, FULL_APPLICATION), surface=surface)
    assert kept["local_stage"] == "application"


def test_new_runs_use_the_new_contract_and_old_runs_keep_theirs():
    origins = {"decryptage": rt.SUPPORTED_EVENT_ORIGIN, "education": rt.EDUCATION_EVENT_ORIGIN, "coach": rt.COACH_EVENT_ORIGIN,
               "portfolio": rt.PORTFOLIO_EVENT_ORIGIN}
    assert {k: rt._initial_bundle(o) for k, o in origins.items()} == NEW
    for surface in NEW:
        before, after = OLD[surface], NEW[surface]
        assert before in rt.SUPPORTED_BUNDLES and after in rt.SUPPORTED_BUNDLES
        changed = {k for k in after.versions if after.versions[k] != before.versions[k]}
        assert changed == {"evaluation_schema_version", "evaluator_version", "prompt_spec_version"}  # ni stade, ni capacités, ni normalisation
        assert (after.build_d1d_request, after.validate_d1d) == (before.build_d1d_request, before.validate_d1d)
    assert system(rt.LEGACY_V4_BUNDLE) == le.SYSTEM_PROMPT_V2
    assert len({tuple(sorted(b.versions.items())) for b in rt.SUPPORTED_BUNDLES}) == len(rt.SUPPORTED_BUNDLES)
