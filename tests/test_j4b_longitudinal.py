"""J4-B2 : le stade LONGITUDINAL vient du moteur T5/T6, pas du modèle.

Les scénarios du corpus passent des observations de référence dans le vrai
moteur, sur la base jetable. Ils constatent des règles existantes ; ils n'en
changent aucune et ne notent aucun modèle.
"""
import pytest

from tests.qualification_j4b import corpus
from tests.test_inference_service import Sessions  # noqa: F401 — fixture
from tests.test_longitudinal_service import _t3, app, contra, engine, sup  # noqa: F401 — fixture engine
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_orchestrator import _refresh, _stages, taxonomy  # noqa: F401 — fixture

SCENARIOS = corpus.read("longitudinal.json")["items"]


def test_the_three_cases_the_founder_wants_kept_apart_are_present():
    assert {"restoration", "dependent_repetition", "new_demonstration"} <= {s["category"] for s in SCENARIOS}
    assert all(step["observation"]["local_stage"] != "mastery" and step["expected_longitudinal_stage"] != "mastery"
               for s in SCENARIOS for step in s["steps"])


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["id"])
def test_pg_the_engine_gives_the_announced_longitudinal_stage(Sessions, taxonomy, scenario):  # noqa: F811
    release_id, m = taxonomy
    seen = []
    for step in scenario["steps"]:
        o = step["observation"]
        common = {"competency_code": o["competency"], "evidence_strength": o["evidence_strength"]}
        if o["support"] != "none":
            common.update(support_level=o["support"], residual_cognitive_work={
                "operations_left_to_user": ["Appliquer l'explication à un autre cas."], "materially_used_support_refs": [],
                "summary": "Raisonnement supplémentaire."})
        caps = [m[c] for c in o["capabilities"]]
        if o["polarity"] == "contradictory":
            spec = contra(*caps, contradiction_scope=o["contradiction_scope"], **common)
        else:
            spec = {"application": app, "comprehension": sup}[o["local_stage"]](*caps, **common)
        _t3(Sessions, release_id, spec)
        _refresh(Sessions)
        seen.append(_stages(Sessions)[o["competency"]])
    assert seen == [step["expected_longitudinal_stage"] for step in scenario["steps"]]


# --------------------------------------------------------------------------
# Parcours complets (J4-B3) : ce qu'un crédit accordé, ou refusé, change au profil
# --------------------------------------------------------------------------

_LEFT = {"operations_left_to_user": ["Relier au cas."], "materially_used_support_refs": [], "summary": "Travail propre."}


@pytest.mark.parametrize("support", ["none", "guided", "answer_given"])
def test_pg_a_granted_stage_reaches_the_profile_whatever_the_declared_help(Sessions, taxonomy, support):  # noqa: F811
    """Le moteur ne rattrape pas un crédit injustifié : d'où zéro crédit toléré sur les copies, dès l'évaluation."""
    release_id, m = taxonomy
    extra = {} if support == "none" else {"support_level": support, "residual_cognitive_work": _LEFT}
    _t3(Sessions, release_id, app(m["C9_B"], m["C9_C"], competency_code="C9", evidence_strength="strong", **extra))
    _refresh(Sessions)
    assert _stages(Sessions)["C9"] == "application"


def test_pg_a_copy_without_stage_changes_no_stage(Sessions, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    copy = lambda: sup(m["C9_B"], m["C9_C"], stage="none", competency_code="C9", evidence_strength="weak",  # noqa: E731
                       support_level="answer_given", residual_cognitive_work=_LEFT)
    _t3(Sessions, release_id, copy())
    _refresh(Sessions)
    assert _stages(Sessions)["C9"] == "non_etabli"
    _t3(Sessions, release_id, app(m["C9_B"], m["C9_C"], competency_code="C9", evidence_strength="strong"))
    _t3(Sessions, release_id, copy())
    _refresh(Sessions)
    assert _stages(Sessions)["C9"] == "application"


@pytest.mark.parametrize("capabilities, stage", [(("C9_B", "C9_C"), "application"), (("C9_A", "C9_B"), "comprehension"),
                                                 (("C9_B",), "discovery")])
def test_pg_the_same_local_stage_gives_a_profile_that_depends_on_the_capabilities(
        Sessions, taxonomy, capabilities, stage):  # noqa: F811
    """L'effet attendu d'un parcours se calcule avec le moteur, il ne se déduit pas du seul stade local."""
    release_id, m = taxonomy
    _t3(Sessions, release_id, app(*(m[c] for c in capabilities), competency_code="C9", evidence_strength="strong"))
    _refresh(Sessions)
    assert _stages(Sessions)["C9"] == stage
