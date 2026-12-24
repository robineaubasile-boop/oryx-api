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
