"""J3-B : raccordement T3 -> T5 -> T6 (core/pedagogical_orchestrator.py).

- Sans base : module non branché, sans relation inventée, sans niveau déclaré.
- Avec la base jetable (ORYX_TEST_DATABASE_URL) : taxonomie oryx-v1 réelle,
  observations T3 écrites par leur service, moteur et services T5 / T6 réels,
  lecture par load_adaptation_state. Le parcours complet depuis Décrypter
  (routes F2, worker) est joué par tests/test_demo_f2.py.
"""
import threading

import pytest
import sqlalchemy as sa

from core import pedagogical_orchestrator as orchestrator
from core.adaptation_state import StaleAdaptationState, load_adaptation_state
from core.longitudinal_service import UserNotFound
from core.pedagogy.taxonomy_bootstrap import activate_taxonomy_v1, bootstrap_taxonomy_v1
from tests.test_inference_service import T6A_TABLES, Sessions  # noqa: F401 — fixture (base et nettoyage T6-B)
from tests.test_longitudinal_service import (  # noqa: F401 — fixture engine
    T5A_TABLES,
    _code_tokens,
    _invalidate,
    _t3,
    app,
    contra,
    engine,
    sup,
)
from tests.test_migration_0002_analysis_sessions import REPO_ROOT, pg_url  # noqa: F401 — fixture

MODULE = "core/pedagogical_orchestrator.py"
OWN_WORK_AFTER_AN_ANSWER = {"operations_left_to_user": ["Appliquer lui-même l'explication à un autre cas."],
                            "materially_used_support_refs": [], "summary": "Raisonnement supplémentaire."}
STATE_TABLES = sorted(T5A_TABLES | T6A_TABLES)


def test_the_orchestrator_is_not_wired_to_the_application():
    """Aucune route, aucun worker de production, aucun script, aucun déploiement. Seul
    appelant : l'automatisation J4-A, elle-même non branchée (tests/test_pedagogical_automation.py)."""
    scanned = 0
    for path in REPO_ROOT.rglob("*"):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if (not path.is_file() or rel in (MODULE, "core/pedagogical_automation.py")
                or rel.startswith(("tests/", ".git/", "docs/"))
                or "node_modules" in path.parts
                or not (path.suffix in (".py", ".js", ".html", ".sh", ".toml", ".json", ".yml", ".yaml")
                        or path.name in ("Procfile", "Dockerfile"))):
            continue
        scanned += 1
        assert "pedagogical_orchestrator" not in path.read_text(encoding="utf-8", errors="replace"), rel
    assert scanned > 50


def test_the_orchestrator_adds_no_relation_no_level_and_no_model_call():
    tokens = _code_tokens((REPO_ROOT / MODULE).read_text(encoding="utf-8")).split()
    for forbidden in ("add_dependency", "add_transfer", "add_revalidation", "level", "models", "anthropic", "httpx",
                      "requests", "score", "points"):
        assert forbidden not in tokens, forbidden
    assert all("not-assessed" in v for k, v in orchestrator.RELATION_VERSIONS.items() if k != "relation_schema_version")


# --------------------------------------------------------------------------
# Contre un vrai PostgreSQL
# --------------------------------------------------------------------------

@pytest.fixture
def taxonomy(Sessions, engine):  # noqa: F811
    """oryx-v1 réelle et active : (release_id, {code: membership_id})."""
    with Sessions() as session:
        release_id = bootstrap_taxonomy_v1(session).release_id
        activate_taxonomy_v1(session)
        session.commit()
    return release_id, _memberships(engine, release_id)


def _memberships(engine, release_id):  # noqa: F811
    with engine.connect() as conn:
        return dict(conn.execute(sa.text(
            "SELECT d.capability_code, m.id FROM capability_taxonomy_memberships m "
            "JOIN core_capability_definitions d ON d.id = m.capability_definition_id "
            "WHERE m.taxonomy_release_id = :r"), {"r": release_id}).all())


def _dump(engine):  # noqa: F811
    with engine.connect() as conn:
        return {t: sorted(conn.execute(sa.text(f"SELECT row_to_json(x)::text FROM {t} x")).scalars())
                for t in STATE_TABLES}


def _refresh(Sessions, user_id="u"):  # noqa: N803, F811
    """{compétence: issue} hors absence de preuve ; toujours les douze, C1 -> C12."""
    results = orchestrator.refresh_user_competencies(Sessions, user_id=user_id)
    assert [r.competency_code for r in results] == [f"C{i}" for i in range(1, 13)]
    return {r.competency_code: r.outcome for r in results if r.outcome != "no_evidence"}


def _stages(Sessions, user_id="u"):  # noqa: N803, F811
    with Sessions() as session:
        return {c.competency_code: c.current_stage
                for c in load_adaptation_state(session, user_id=user_id).competencies}


def _strong(m, *codes, **overrides):
    return app(*(m[c] for c in codes), evidence_strength="strong", **overrides)


def test_pg_no_inference_without_an_active_and_conforming_referential(Sessions, engine):  # noqa: F811
    empty = _dump(engine)
    with pytest.raises(orchestrator.ReferentialNotActive):
        _refresh(Sessions)  # absente
    with Sessions() as session:
        release_id = bootstrap_taxonomy_v1(session).release_id
        session.commit()
    with pytest.raises(orchestrator.ReferentialNotActive, match="candidate"):
        _refresh(Sessions)  # candidate
    with Sessions() as session:
        activate_taxonomy_v1(session)
        session.commit()
    _t3(Sessions, release_id, _strong(_memberships(engine, release_id), "C7_A", "C7_B"))
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE core_capability_definitions SET label = 'altéré' WHERE capability_code = 'C1_A'"))
    with pytest.raises(orchestrator.ReferentialNotActive):
        _refresh(Sessions)  # active mais non conforme à la SPEC
    assert _dump(engine) == empty


def test_pg_first_refresh_then_replay_writes_nothing(Sessions, engine, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    assert _refresh(Sessions) == {} and not any(_dump(engine).values())  # aucune preuve : absent, jamais non_etabli
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    assert _refresh(Sessions) == {"C7": "inferred"}
    assert _stages(Sessions) == {"C7": "application"}
    before = _dump(engine)
    for _ in range(3):
        assert _refresh(Sessions) == {"C7": "up_to_date"}
    assert _dump(engine) == before


def test_pg_users_are_isolated_and_the_declared_level_changes_nothing(Sessions, engine, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    _t3(Sessions, release_id, contra(m["C7_A"]), user_id="u2")
    assert _refresh(Sessions) == {"C7": "inferred"}
    with pytest.raises(sa.exc.NoResultFound):  # u2 n'a encore aucun état
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1 FROM user_competency_states WHERE user_id = 'u2'")).one()
    assert _refresh(Sessions, "u2") == {"C7": "inferred"}
    assert (_stages(Sessions), _stages(Sessions, "u2")) == ({"C7": "application"}, {"C7": "non_etabli"})
    before = _dump(engine)
    with engine.connect() as conn:
        original = conn.execute(sa.text("SELECT level FROM users WHERE id = 'u2'")).scalar()
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("UPDATE users SET level = 'avance' WHERE id = 'u2'"))
        assert _refresh(Sessions, "u2") == {"C7": "up_to_date"} and _dump(engine) == before
    finally:
        with engine.begin() as conn:
            conn.execute(sa.text("UPDATE users SET level = :l WHERE id = 'u2'"), {"l": original})
    with pytest.raises(UserNotFound):
        _refresh(Sessions, "nobody")


def test_pg_inadmissible_observations_are_never_used(Sessions, engine, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), end="fail")
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"), end="running")
    _invalidate(Sessions, _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B")).id)
    assert _refresh(Sessions) == {}
    assert not any(_dump(engine).values())


def test_pg_repetition_and_unassessed_relations_never_raise_a_stage(Sessions, taxonomy):  # noqa: F811
    """Deux capacités complémentaires dans deux épisodes : sans indépendance
    établie, la compréhension reste refusée ; répéter n'y change rien."""
    release_id, m = taxonomy
    for _ in range(2):
        for code in ("C4_A", "C4_B"):
            _t3(Sessions, release_id, sup(m[code], competency_code="C4", evidence_strength="strong"))
            _refresh(Sessions)
    assert _stages(Sessions) == {"C4": "discovery"}


@pytest.mark.parametrize("strength, final", [("medium", "discovery"), ("strong", "application")])
def test_pg_repetition_after_errors_restores_at_most_the_former_stage(Sessions, taxonomy, strength, final):  # noqa: F811
    """Règle T6 existante, constatée ici (J3-E) : après des contradictions fortes,
    refaire la même démonstration ne rétablit le stade que si elle est jugée
    « strong » (diagnostique), et jamais au-delà du stade antérieur."""
    release_id, m = taxonomy
    same = app(m["C11_A"], m["C11_B"], m["C11_C"], competency_code="C11", evidence_strength=strength)
    seen = []
    for spec in (same, *(contra(m["C11_A"], m["C11_B"], competency_code="C11", evidence_strength="strong",
                                contradiction_scope=scope) for scope in ("application", "comprehension")), same):
        _t3(Sessions, release_id, spec)
        _refresh(Sessions)
        seen.append(_stages(Sessions)["C11"])
    assert seen == ["application", "comprehension", "discovery", final]


def test_pg_support_level_alone_never_caps_a_stage(Sessions, taxonomy):  # noqa: F811
    """T5 / T6 n'utilisent pas support_level comme plafond. La contradiction
    « réponse fournie, aucun travail propre, stade démontré » est refusée en
    amont, par D1B (tests/test_r1d1g_attribution_coherence.py)."""
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C4_A", "C4_B", competency_code="C4", support_level="answer_given",
                                 residual_cognitive_work=OWN_WORK_AFTER_AN_ANSWER))
    _refresh(Sessions)
    assert _stages(Sessions) == {"C4": "application"}


def test_pg_stale_state_is_refused_until_it_is_recomputed(Sessions, taxonomy):  # noqa: F811
    release_id, m = taxonomy
    observation = _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B")).id
    _refresh(Sessions)
    _invalidate(Sessions, observation)
    with pytest.raises(StaleAdaptationState):
        _stages(Sessions)
    assert _refresh(Sessions) == {"C7": "inferred"}
    assert _stages(Sessions) == {"C7": "non_etabli"}


@pytest.mark.parametrize("module, name", [("t5", "start_longitudinal_assessment"),
                                          ("t5", "complete_longitudinal_assessment"),
                                          ("t6", "start_competency_inference"),
                                          ("t6", "complete_competency_inference")])
@pytest.mark.parametrize("error", [RuntimeError("panne"), sa.exc.OperationalError("x", {}, Exception("panne"))])
def test_pg_a_failure_after_the_writes_rolls_back_and_the_next_call_resumes(Sessions, engine, taxonomy,  # noqa: F811
                                                                            monkeypatch, module, name, error):
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    _refresh(Sessions)
    _t3(Sessions, release_id, contra(m["C7_A"], contradiction_scope="application"))
    before = _dump(engine)
    service = getattr(orchestrator, module)
    real = getattr(service, name)

    def failing(db, **kwargs):
        result = real(db, **kwargs)
        db.flush()
        if module == "t6" or kwargs.get("competency_code", "C7") == "C7":
            raise error
        return result

    with monkeypatch.context() as patch:
        patch.setattr(service, name, failing)
        if isinstance(error, RuntimeError):
            assert _refresh(Sessions) == {"C7": "blocked"}
        else:
            with pytest.raises(sa.exc.OperationalError):
                _refresh(Sessions)
    after = _dump(engine)
    if module == "t5":
        assert after == before  # rien d'écrit
    else:
        # Dossier commité, inférence annulée : aucun candidat T6, ancien état conservé mais refusé.
        assert {t: after[t] for t in T6A_TABLES} == {t: before[t] for t in T6A_TABLES}
        with pytest.raises(StaleAdaptationState):
            _stages(Sessions)
    assert _refresh(Sessions) == {"C7": "inferred"}
    with Sessions() as session:
        (c7,) = load_adaptation_state(session, user_id="u").competencies
    assert (c7.current_stage, c7.tension_state, c7.state_generation) == ("application", "open", 2)


def test_pg_a_blocked_competency_does_not_prevent_the_others(Sessions, taxonomy, monkeypatch):  # noqa: F811
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"),
        sup(m["C4_A"], competency_code="C4", evidence_strength="strong"))
    real = orchestrator.infer_competency

    def refusing(context):
        if context.competency_code == "C4":
            raise ValueError("refus")
        return real(context)

    monkeypatch.setattr(orchestrator, "infer_competency", refusing)
    results = {r.competency_code: r for r in orchestrator.refresh_user_competencies(Sessions, user_id="u")}
    assert (results["C4"].outcome, results["C4"].error, results["C4"].inference_run_id) == (
        "blocked", "ValueError", None)
    assert results["C7"].outcome == "inferred" and _stages(Sessions) == {"C7": "application"}


@pytest.mark.parametrize("already_active", [False, True])
def test_pg_concurrent_refreshes_give_a_single_successor(Sessions, engine, taxonomy, monkeypatch,  # noqa: F811
                                                         already_active):
    release_id, m = taxonomy
    _t3(Sessions, release_id, _strong(m, "C7_A", "C7_B"))
    if already_active:
        _refresh(Sessions)
        _t3(Sessions, release_id, _strong(m, "C7_A", "C7_C"))
    barrier, seen = threading.Barrier(2), threading.local()
    real = orchestrator.t5.get_active_longitudinal_assessment

    def together(db, **kwargs):
        active = real(db, **kwargs)
        if kwargs["competency_code"] == "C7" and not getattr(seen, "done", False):
            seen.done = True
            barrier.wait(timeout=30)  # les deux ont lu le même dossier actif
        return active

    monkeypatch.setattr(orchestrator.t5, "get_active_longitudinal_assessment", together)
    outcomes, errors = [], []

    def work():
        try:
            outcomes.append(_refresh(Sessions))
        except BaseException as exc:  # noqa: BLE001 — rapporté par l'assertion
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors and not any(t.is_alive() for t in threads)
    assert len(outcomes) == 2 and {"C7": "inferred"} in outcomes
    assert all(o["C7"] in ("inferred", "up_to_date") for o in outcomes)
    generations = 2 if already_active else 1
    with engine.connect() as conn:
        for table in ("longitudinal_assessment_runs", "competency_inference_runs"):
            states = conn.execute(sa.text(f"SELECT interpretation_status FROM {table}")).scalars().all()
            assert sorted(states) == ["active"] + ["superseded"] * (generations - 1), table
        assert conn.execute(sa.text("SELECT state_generation FROM user_competency_states")).scalar_one() == generations
    assert _stages(Sessions) == {"C7": "application"}
