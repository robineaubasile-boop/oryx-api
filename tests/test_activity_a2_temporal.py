"""V0-T08/A2 — garde temporelle privée (core/_activity_temporal.py) : prédicats
purs, port final non permissif, interface du temps M, pureté du module ;
catalogue PostgreSQL réel (PG16 / PG18 en CI) des contraintes, index et
triggers des tables V / I / R / A / P / C / FS, et contrôle différable
synthétique (transaction annulée, aucun DDL durable).

Oracles locaux : A2-L01 (±1 µs, égalité, bornes hautes strictes / basses
inclusives, chaque branche), A2-L03 (ancienne échéance contre nouvelle,
contre-épreuve de mutation), A2-L06 (catalogue, contrôle différable),
A2-L08 (recul, chronologie, horloge indisponible, fuseau), port final
(R04 / D1-Q11 synthétique : aucune implémentation de G / W / M).
"""
import ast
import dataclasses
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from core import _activity_temporal as tg
from tests.test_migration_0002_analysis_sessions import REPO_ROOT
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

MODULE = REPO_ROOT / "core" / "_activity_temporal.py"
US = timedelta(microseconds=1)
T = datetime(2026, 12, 6, 10, 0, 0, 123456, tzinfo=timezone.utc)
INACTIVITY = timedelta(minutes=30)
PARIS = timezone(timedelta(hours=1))
TOKYO = timezone(timedelta(hours=9))


def _refused(call, reason, point=None):
    with pytest.raises(tg._TemporalRefused) as caught:
        call()
    assert caught.value.reason == reason, caught.value.reason
    if point is not None:
        assert caught.value.point == point
    assert str(caught.value) == "garde temporelle refusée"  # aucun identifiant, aucune date
    return caught.value


# --------------------------------------------------------------------------
# Pureté et fermeture du module (A2-L12 partiel, D-A2-05)
# --------------------------------------------------------------------------

def test_the_module_is_pure_and_owns_no_authority():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {"dataclasses", "datetime"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    # Aucune horloge locale, aucun accès SQL / transaction / réseau.
    assert not ({"now", "utcnow", "time", "monotonic", "perf_counter", "today"} & attributes)
    assert not ({"execute", "commit", "rollback", "begin", "begin_nested", "flush", "connect", "text"} & attributes)
    assert not ({"open", "eval", "exec", "__import__", "globals", "compile", "input"} & names)
    # Aucun profil permissif par défaut : un seul objet DORMANT, aucun contexte de composition construit.
    assert [n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id == "_CompositionContext"] == []
    assert [f.name for f in dataclasses.fields(tg._CompositionContext) if f.default is not dataclasses.MISSING
            or f.default_factory is not dataclasses.MISSING] == []
    with pytest.raises(TypeError):
        tg._CompositionContext()  # aucun champ par défaut


def test_the_refusal_is_typed_distinct_and_never_an_ownership_loss():
    from core._activity_transactions import _NotOwned
    assert not issubclass(tg._TemporalRefused, _NotOwned) and not issubclass(_NotOwned, tg._TemporalRefused)
    error = tg._TemporalRefused(tg.CHRONOLOGY, tg.T1)
    assert (error.reason, error.point) == (tg.CHRONOLOGY, tg.T1)
    assert set(tg.INTERNAL_REASONS) == {"clock_unavailable", "clock_regression", "chronology", "image", "composition",
                                        "maintenance_time"}


# --------------------------------------------------------------------------
# Instants PostgreSQL et faits originaux (A2-L08)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, T.replace(tzinfo=None), T.isoformat(), T.date(), 1733480000.0, True])
def test_an_unestablished_instant_is_never_a_time(value):
    _refused(lambda: tg._instant(value, tg.T0), tg.CLOCK_UNAVAILABLE, tg.T0)
    _refused(lambda: tg._instant(value, tg.T1), tg.CLOCK_UNAVAILABLE, tg.T1)


def test_instants_are_normalised_to_utc_without_rounding_whatever_the_zone():
    for zone in (PARIS, TOKYO, timezone(-timedelta(hours=7, minutes=30))):
        local = T.astimezone(zone)
        assert tg._instant(local) == T and tg._instant(local).tzinfo is timezone.utc
        assert tg._instant(local).microsecond == 123456
        assert tg._fact(local, required=True) == T


def test_a_fact_may_be_absent_only_where_the_model_allows_it():
    assert tg._fact(None, required=False) is None
    _refused(lambda: tg._fact(None, required=True), tg.CHRONOLOGY, tg.PREPARE)
    _refused(lambda: tg._fact(T.replace(tzinfo=None), required=False), tg.CHRONOLOGY, tg.PREPARE)
    _refused(lambda: tg._fact("2026-12-06", required=False), tg.CHRONOLOGY, tg.PREPARE)


# --------------------------------------------------------------------------
# Bornes : −1 µs / égalité / +1 µs (A2-L01)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("kind, before, equal, after", [
    (tg.UPPER, True, False, False),   # borne haute : STRICTEMENT exclusive (l'égalité refuse)
    (tg.LOWER, False, True, True),    # borne basse : inclusive (J0, expiration due)
    (tg.ANCHOR, False, True, True),   # fait historique : inclusif (égalité de chronologie licite)
])
def test_each_bound_kind_at_minus_one_equal_and_plus_one_microsecond(kind, before, equal, after):
    bound = tg._Bound("b", kind, T, "reason")
    assert (bound.holds(T - US), bound.holds(T), bound.holds(T + US)) == (before, equal, after)


def test_a_bound_on_an_unestablished_fact_or_of_unknown_kind_is_refused():
    _refused(lambda: tg._Bound("b", "between", T, "r"), tg.CHRONOLOGY)
    _refused(lambda: tg._Bound("b", tg.UPPER, None, "r"), tg.CHRONOLOGY)
    _refused(lambda: tg._Bound("b", tg.UPPER, T.replace(tzinfo=None), "r"), tg.CHRONOLOGY)
    with pytest.raises(dataclasses.FrozenInstanceError):
        tg._Bound("b", tg.UPPER, T, "r").at = T + US


def test_decide_returns_the_first_violated_business_reason_in_the_given_order():
    bounds = (tg._Bound("close", tg.UPPER, T, "window_expired"), tg._Bound("j0", tg.LOWER, T + US, "not_authorized"))
    assert tg._decide(bounds, T - US) == "not_authorized"
    assert tg._decide(bounds, T) == "window_expired"  # égalité à la borne haute : refus, première borne
    assert tg._decide((bounds[1],), T + US) is None
    assert tg._decide((), T) is None
    _refused(lambda: tg._decide((tg._Bound("act", tg.ANCHOR, T, "x"),), T - US), tg.CHRONOLOGY, tg.T0)
    _refused(lambda: tg._decide(("not a bound",), T), tg.CHRONOLOGY)


def test_confirm_reuses_the_same_original_facts_at_t1():
    upper = tg._Bound("close", tg.UPPER, T, "window_expired")
    tg._confirm((upper,), T - 2 * US, T - US)  # t0 < t1 < borne
    tg._confirm((upper,), T - US, T - US)  # t1 == t0 admissible
    _refused(lambda: tg._confirm((upper,), T - US, T), "window_expired", tg.T1)  # borne atteinte entre t0 et t1
    _refused(lambda: tg._confirm((upper,), T - US, T + US), "window_expired", tg.T1)


def test_a_clock_regression_between_t0_and_t1_is_refused():
    _refused(lambda: tg._confirm((), T, T - US), tg.CLOCK_REGRESSION, tg.T1)
    _refused(lambda: tg._confirm((), T, None), tg.CLOCK_UNAVAILABLE, tg.T1)
    _refused(lambda: tg._confirm((), None, T), tg.CLOCK_UNAVAILABLE, tg.T0)


def test_a_valid_t1_never_repairs_an_invalid_t0():
    lower = tg._Bound("j0", tg.LOWER, T, "not_authorized")
    anchor = tg._Bound("activated", tg.ANCHOR, T, tg.CHRONOLOGY)
    _refused(lambda: tg._confirm((lower,), T - US, T + US), tg.CHRONOLOGY, tg.T0)
    _refused(lambda: tg._confirm((anchor,), T - US, T + US), tg.CHRONOLOGY, tg.T0)
    tg._confirm((lower, anchor), T, T)  # égalités de chronologie licites


# --------------------------------------------------------------------------
# Visite (A0) : branche décidée à t0 sur les dates ORIGINALES (A2-L01 / L03 / L08)
# --------------------------------------------------------------------------

def _visit(last=T, *, opened=None, idle=None, finalized=None, reason=None, ident=1, exists=True):
    return tg._VisitFacts(exists, ident, opened or last - timedelta(minutes=5), last,
                          idle if idle is not None else last + INACTIVITY, finalized, reason)


def test_an_absent_visit_has_no_bound():
    assert tg._visit_branch(tg._VisitFacts(False), T, INACTIVITY) == (tg.VISIT_ABSENT, ())


@pytest.mark.parametrize("offset, branch", [(-US, tg.VISIT_CONTINUE), (timedelta(0), tg.VISIT_EXPIRED),
                                            (US, tg.VISIT_EXPIRED)])
def test_the_original_idle_threshold_at_minus_one_equal_and_plus_one_microsecond(offset, branch):
    visit = _visit(T - INACTIVITY)
    t0 = visit.idle_expires_at + offset
    chosen, bounds = tg._visit_branch(visit, t0, INACTIVITY)
    assert chosen == branch
    assert [b.kind for b in bounds] == [tg.ANCHOR, tg.UPPER if branch == tg.VISIT_CONTINUE else tg.LOWER]
    assert all(b.at in (visit.last_activity_at, visit.idle_expires_at) for b in bounds)
    tg._confirm(bounds, t0, t0)


def test_a_continuable_visit_is_refused_at_t1_once_its_original_idle_is_reached():
    """A2-L03 : la nouvelle échéance (t0 + 30 min) écrite par la prolongation
    n'est JAMAIS une borne ; l'ancienne reste la seule borne haute à t1."""
    visit = _visit(T - INACTIVITY + 10 * US)
    t0 = visit.idle_expires_at - US
    branch, bounds = tg._visit_branch(visit, t0, INACTIVITY)
    assert branch == tg.VISIT_CONTINUE
    new_idle = t0 + INACTIVITY  # échéance prolongée en mémoire / en base
    assert new_idle > visit.idle_expires_at
    tg._confirm(bounds, t0, visit.idle_expires_at - US)
    _refused(lambda: tg._confirm(bounds, t0, visit.idle_expires_at), tg.CHRONOLOGY, tg.T1)
    # Contre-épreuve (mutation « nouvelle échéance ») : la borne mutée laisserait passer le même t1.
    mutated = (bounds[0], tg._Bound("visit_idle_expires_at", tg.UPPER, new_idle, tg.CHRONOLOGY))
    tg._confirm(mutated, t0, visit.idle_expires_at)


def test_an_expired_branch_is_never_converted_into_a_continuation():
    visit = _visit(T - INACTIVITY)
    branch, bounds = tg._visit_branch(visit, visit.idle_expires_at, INACTIVITY)
    assert branch == tg.VISIT_EXPIRED
    tg._confirm(bounds, visit.idle_expires_at, visit.idle_expires_at + timedelta(hours=1))  # reste expirée


@pytest.mark.parametrize("offset", [timedelta(0), -US])
def test_last_activity_equal_to_t0_is_licit_and_one_microsecond_later_is_a_regression(offset):
    visit = _visit(T)
    if offset:
        _refused(lambda: tg._visit_branch(visit, T + offset, INACTIVITY), tg.CHRONOLOGY, tg.T0)
    else:
        assert tg._visit_branch(visit, T, INACTIVITY)[0] == tg.VISIT_CONTINUE


def test_a_regression_below_last_activity_is_refused_even_if_opened_at_still_holds():
    """A2-L08 : le CHECK last >= opened resterait vrai ; le recul est refusé."""
    visit = _visit(T, opened=T - timedelta(minutes=20))
    _refused(lambda: tg._visit_branch(visit, T - timedelta(minutes=10), INACTIVITY), tg.CHRONOLOGY, tg.T0)


@pytest.mark.parametrize("case", ["opened_after_last", "idle_not_last_plus_inactivity", "finalized", "end_reason",
                                  "no_identifier"])
def test_incoherent_original_dates_are_refused(case):
    kwargs = {"opened_after_last": {"opened": T + US}, "idle_not_last_plus_inactivity": {"idle": T + INACTIVITY + US},
              "finalized": {"finalized": T}, "end_reason": {"reason": "logout"}, "no_identifier": {"ident": None}}[case]
    _refused(lambda: tg._visit_branch(_visit(T, **kwargs), T + US, INACTIVITY), tg.CHRONOLOGY, tg.T0)


def test_visit_facts_require_the_original_dates_of_an_open_visit():
    _refused(lambda: tg._VisitFacts(True, 1, None, T, T + INACTIVITY), tg.CHRONOLOGY, tg.PREPARE)
    _refused(lambda: tg._VisitFacts(True, 1, T, T.replace(tzinfo=None), T + INACTIVITY), tg.CHRONOLOGY)
    _refused(lambda: tg._VisitFacts(1), tg.CHRONOLOGY)
    _refused(lambda: tg._visit_branch(_visit(), T, 30), tg.CHRONOLOGY)
    _refused(lambda: tg._visit_branch(_visit(), T, timedelta(0)), tg.CHRONOLOGY)


def test_the_visit_branch_does_not_depend_on_the_local_zone():
    visit = tg._VisitFacts(True, 1, (T - timedelta(minutes=5)).astimezone(TOKYO), T.astimezone(PARIS),
                           (T + INACTIVITY).astimezone(TOKYO))
    assert tg._visit_branch(visit, (T + INACTIVITY - US).astimezone(PARIS), INACTIVITY)[0] == tg.VISIT_CONTINUE
    assert tg._visit_branch(visit, (T + INACTIVITY).astimezone(TOKYO), INACTIVITY)[0] == tg.VISIT_EXPIRED


# --------------------------------------------------------------------------
# Port final (R04) : DORMANT sans permis ; composition future non permissive
# --------------------------------------------------------------------------

def _context(**changes):
    values = dict(identity="g-1", epoch=3, generation=7, scope="analytics", confirmed_ref="ref", healthy=True,
                  cutoff=T + timedelta(seconds=10), w_anchor=T, m0=100.0, budget=5.0, rho=1.5,
                  epsilon=timedelta(milliseconds=200), corridor_low=T - timedelta(seconds=1),
                  corridor_high=T + timedelta(seconds=10), evidence=tg.SYNTHETIC_EVIDENCE)
    values.update(changes)
    return tg._CompositionContext(**values)


OBSERVED = ("g-1", 3, 7)


def _simulate(ctx, *, t0=T, t1=T, m1=101.0, observed=OBSERVED):
    return tg._simulate_composition(ctx, t0=t0, t1=t1, m1=m1, observed=observed)


def test_the_dormant_profile_produces_no_permit():
    assert tg._final_port(tg.DORMANT, t0=T, t1=T) is None
    assert repr(tg.DORMANT) == "_Dormant()" and not hasattr(tg.DORMANT, "__dict__")
    _refused(lambda: tg._final_port(tg.DORMANT, t0=T, t1=None), tg.CLOCK_UNAVAILABLE, tg.T1)


def test_the_dormant_profile_can_never_authorize_an_active_composition():
    """B04 : le profil dormant ne rend aucun permis et n'est jamais une
    composition (ni au port, ni en simulation)."""
    assert tg._final_port(tg.DORMANT, t0=T, t1=T + US) is None
    _refused(lambda: _simulate(tg.DORMANT), tg.COMPOSITION, tg.PORT)


@pytest.mark.parametrize("profile", [None, True, False, object(), "dormant", type(tg.DORMANT), {"healthy": True},
                                     tg.SIMULATED, tg.SYNTHETIC_EVIDENCE])
def test_any_other_profile_is_refused_never_a_fallback_to_dormant(profile):
    _refused(lambda: tg._final_port(profile, t0=T, t1=T), tg.COMPOSITION, tg.PORT)


def test_the_composition_interface_is_explicitly_unusable_without_qualified_evidence():
    """B04 : même un contexte que la simulation conservatrice accepte est
    refusé par le port final : aucune preuve qualifiée n'existe dans ce lot
    (rho, epsilon, budgets, continuité d'époque : lots futurs et Q0)."""
    ctx = _context()
    assert _simulate(ctx, t1=T + US) is tg.SIMULATED and repr(tg.SIMULATED) == "_Simulation(<synthetic>)"
    _refused(lambda: tg._final_port(ctx, t0=T, t1=T + US), tg.COMPOSITION, tg.PORT)
    _refused(lambda: tg._final_port(tg.SIMULATED, t0=T, t1=T + US), tg.COMPOSITION, tg.PORT)
    assert "m1" not in tg._final_port.__code__.co_varnames  # aucune entrée de budget monotone au port actif


def test_a_case_accepted_by_the_unit_rate_formula_is_refused_by_the_conservative_bound():
    """B04 : W = w + (m1 - m0) = T + 4 s < cutoff (T + 5 s) ; majoration
    conservatrice W = w + rho * (m1 - m0) + epsilon = T + 6.2 s >= cutoff."""
    ctx = _context(cutoff=T + timedelta(seconds=5))
    unit_rate = ctx.w_anchor + timedelta(seconds=104.0 - ctx.m0)
    assert unit_rate < ctx.cutoff  # l'ancienne formule l'aurait accepté
    _refused(lambda: _simulate(ctx, m1=104.0), tg.COMPOSITION, tg.PORT)
    # Contrôle positif : même contexte, budget consommé plus petit, borne conservatrice sous le cutoff.
    assert _simulate(ctx, m1=101.0) is tg.SIMULATED  # T + 1.5 s + 0.2 s < T + 5 s


@pytest.mark.parametrize("offset, accepted", [(-US, True), (timedelta(0), False), (US, False)])
def test_the_conservative_bound_is_strict_at_the_cutoff(offset, accepted):
    # W_upper = T + 1.5 * 1 s + 0.2 s = T + 1.7 s ; cutoff à ±1 µs.
    ctx = _context(cutoff=T + timedelta(seconds=1.7) - offset)
    if accepted:
        assert _simulate(ctx) is tg.SIMULATED
    else:
        _refused(lambda: _simulate(ctx), tg.COMPOSITION, tg.PORT)


@pytest.mark.parametrize("changes", [
    {"rho": None}, {"rho": 1}, {"rho": 0.0}, {"rho": 0.5}, {"rho": -1.0}, {"rho": float("nan")},
    {"rho": float("inf")}, {"epsilon": None}, {"epsilon": 0.2}, {"epsilon": -US},
])
def test_missing_or_incoherent_majoration_parameters_are_refused(changes):
    _refused(lambda: _simulate(_context(**changes)), tg.COMPOSITION, tg.PORT)


@pytest.mark.parametrize("observed", [("g-2", 3, 7), ("g-1", 4, 7), ("g-1", 3, 8), ("g-1", 3), None,
                                      ["g-1", 3, 7], ("g-1", True, 7)])
def test_an_incompatible_identity_epoch_or_generation_is_refused(observed):
    _refused(lambda: _simulate(_context(), observed=observed), tg.COMPOSITION, tg.PORT)


@pytest.mark.parametrize("evidence", [None, object(), "qualified", True, tg.DORMANT, tg.SIMULATED])
def test_an_unavailable_composition_evidence_is_refused(evidence):
    _refused(lambda: _simulate(_context(evidence=evidence)), tg.COMPOSITION, tg.PORT)


@pytest.mark.parametrize("changes, m1, t1", [
    ({"identity": None}, 101.0, T), ({"scope": None}, 101.0, T), ({"confirmed_ref": None}, 101.0, T),
    ({"epoch": "3"}, 101.0, T), ({"generation": 7.0}, 101.0, T), ({"healthy": 1}, 101.0, T),
    ({"healthy": False}, 101.0, T), ({"m0": 100}, 101.0, T), ({"budget": 0.0}, 101.0, T),
    ({"budget": 5}, 101.0, T), ({}, None, T), ({}, 101, T), ({}, float("nan"), T),
    ({}, 99.0, T),                                   # monotone qui recule
    ({}, 105.0, T),                                  # budget monotone atteint (égalité refuse)
    ({"cutoff": T}, 100.0, T),                       # t1 == cutoff : cutoff atteint
    ({"cutoff": T - US}, 100.0, T - US),             # cutoff dépassé
    ({"corridor_high": T}, 101.0, T),                # borne haute du corridor stricte
    ({"corridor_low": T + US}, 101.0, T + US),       # t0 hors corridor
    ({"w_anchor": T.replace(tzinfo=None)}, 101.0, T),
    ({"cutoff": None}, 101.0, T),
    ({"rho": 1e300}, 101.0, T),                      # débordement : refus, jamais une exception brute
])
def test_the_simulation_refuses_any_missing_equal_expired_or_incoherent_value(changes, m1, t1):
    epoch = changes.get("epoch", 3)
    generation = changes.get("generation", 7)
    observed = (changes.get("identity", "g-1"), epoch, generation)
    _refused(lambda: tg._simulate_composition(_context(**changes), t0=T if t1 >= T else t1, t1=t1, m1=m1,
                                              observed=observed), tg.COMPOSITION, tg.PORT)


def test_the_maintenance_time_interface_is_independent_and_closed():
    evidence = tg._MaintenanceTime(T.astimezone(PARIS), 1, "m-qualification")
    assert tg._maintenance_instant(evidence) == T
    for bad in (None, tg.DORMANT, _context(), tg._MaintenanceTime(T, "1", "q"), tg._MaintenanceTime(T, 1, None)):
        _refused(lambda: tg._maintenance_instant(bad), tg.MAINTENANCE_TIME, tg.PORT)
    _refused(lambda: tg._maintenance_instant(tg._MaintenanceTime(None, 1, "q")), tg.CLOCK_UNAVAILABLE, tg.PORT)


# --------------------------------------------------------------------------
# Catalogue PostgreSQL réel (A2-L06, R01) — lecture seule
# --------------------------------------------------------------------------

TABLES = {"V": "product_activity_sessions", "I": "product_activity_session_interactions",
          "R": "product_activity_proof_registry", "A": "product_activity_event_attributions",
          "E": "product_activity_events", "P": "product_campaign_participants", "C": "product_campaigns",
          "FS": "oryx_sessions"}
CATALOG_PREFIX = "A2-CATALOG| "


@pytest.fixture(scope="module")
def catalog_engine(pg_url):  # noqa: F811
    from tests.f2_support import prepare_schema
    engine = sa.create_engine(pg_url, poolclass=sa.pool.NullPool)
    prepare_schema(pg_url, engine)
    yield engine
    engine.dispose()


def _catalog(engine):
    with engine.connect() as conn:
        version = conn.execute(sa.text("SHOW server_version")).scalar_one()
        constraints = conn.execute(sa.text(
            "SELECT conrelid::regclass::text AS tbl, conname, contype, condeferrable, condeferred, confmatchtype, "
            "confrelid::regclass::text AS ref, pg_get_constraintdef(oid) AS def FROM pg_constraint "
            "WHERE conrelid = ANY(CAST(:t AS regclass[])) ORDER BY 1, 2"), {"t": list(TABLES.values())}
        ).mappings().all()
        indexes = conn.execute(sa.text(
            "SELECT indrelid::regclass::text AS tbl, indexrelid::regclass::text AS idx, indisunique, indimmediate, "
            "pg_get_indexdef(indexrelid) AS def FROM pg_index WHERE indrelid = ANY(CAST(:t AS regclass[])) "
            "ORDER BY 1, 2"), {"t": list(TABLES.values())}).mappings().all()
        triggers = conn.execute(sa.text(
            "SELECT tgrelid::regclass::text AS tbl, tgname, tgisinternal, tgdeferrable, tginitdeferred, "
            "tgconstraint <> 0 AS constraint_trigger, pg_get_triggerdef(oid) AS def FROM pg_trigger "
            "WHERE tgrelid = ANY(CAST(:t AS regclass[])) ORDER BY 1, 2"), {"t": list(TABLES.values())}
        ).mappings().all()
    return version, constraints, indexes, triggers


def test_the_real_catalog_has_no_deferrable_check_and_no_user_trigger(catalog_engine, capsys):
    version, constraints, indexes, triggers = _catalog(catalog_engine)
    with capsys.disabled():
        print(f"\n{CATALOG_PREFIX}server_version {version}")
        for row in constraints:
            print(f"{CATALOG_PREFIX}constraint {row['tbl']} {row['conname']} type={row['contype']} "
                  f"deferrable={row['condeferrable']} deferred={row['condeferred']} match={row['confmatchtype']} "
                  f"{row['def']}")
        for row in indexes:
            print(f"{CATALOG_PREFIX}index {row['tbl']} {row['idx']} unique={row['indisunique']} "
                  f"immediate={row['indimmediate']} {row['def']}")
        for row in triggers:
            print(f"{CATALOG_PREFIX}trigger {row['tbl']} {row['tgname']} internal={row['tgisinternal']} "
                  f"deferrable={row['tgdeferrable']} deferred={row['tginitdeferred']} "
                  f"constraint={row['constraint_trigger']} {row['def']}")
    assert {row["tbl"] for row in constraints} == set(TABLES.values())
    # Aucun contrôle différable : toute contrainte est vérifiée à l'instruction, donc avant t1.
    assert [row["conname"] for row in constraints if row["condeferrable"] or row["condeferred"]] == []
    assert [row["idx"] for row in indexes if not row["indimmediate"]] == []
    # Triggers : uniquement les triggers internes des FK (RI_ConstraintTrigger_*), immédiats ; aucun trigger utilisateur.
    assert [row["tgname"] for row in triggers if not row["tgisinternal"]] == []
    assert all(row["tgname"].startswith("RI_ConstraintTrigger_") and row["constraint_trigger"]
               and not row["tgdeferrable"] and not row["tginitdeferred"] for row in triggers)
    # FK R -> A : MATCH SIMPLE (recorded_event_id NULL => aucune vérification, donc aucun verrou sur A).
    [fk] = [row for row in constraints if row["conname"] == "product_activity_proof_registry_attribution_fkey"]
    assert (fk["tbl"], fk["ref"], fk["contype"], fk["confmatchtype"]) == (TABLES["R"], TABLES["A"], "f", "s")
    # FK de R : P, V, I (déjà tenus en FOR SHARE avant R X) et A seulement.
    assert sorted(row["ref"] for row in constraints if row["tbl"] == TABLES["R"] and row["contype"] == "f") == sorted(
        [TABLES["A"], TABLES["I"], TABLES["P"], TABLES["V"]])
    # FK de I -> V / P et de V -> P : clés couvertes par les verrous pris avant toute écriture de A0 (P S, V X).
    assert {row["ref"] for row in constraints if row["tbl"] == TABLES["I"] and row["contype"] == "f"} == {
        TABLES["V"], TABLES["P"]}
    assert {row["ref"] for row in constraints if row["tbl"] == TABLES["V"] and row["contype"] == "f"} <= {TABLES["P"]}
    # Index partiel d'unicité de la visite ouverte (A2-L04 / L05).
    [open_index] = [row for row in indexes if row["idx"] == "uq_product_activity_sessions_open_environment"]
    assert open_index["indisunique"] and "WHERE (finalized_at IS NULL)" in open_index["def"]


def test_a_synthetic_deferrable_check_would_surface_only_at_commit(catalog_engine):
    """Contrôle différable SYNTHÉTIQUE (table temporaire, transaction annulée,
    aucun DDL durable ni sur le schéma réel) : il passerait l'instruction et
    t1 et ne se déclencherait qu'au COMMIT — d'où l'exigence catalogue
    ci-dessus (aucune contrainte différable sur V / I / R / A)."""
    with catalog_engine.connect() as conn:
        conn.execute(sa.text("BEGIN"))
        try:
            conn.execute(sa.text("CREATE TEMPORARY TABLE a2_parent (id int PRIMARY KEY) ON COMMIT DROP"))
            conn.execute(sa.text("CREATE TEMPORARY TABLE a2_child (parent int REFERENCES a2_parent "
                                 "DEFERRABLE INITIALLY DEFERRED) ON COMMIT DROP"))
            conn.execute(sa.text("INSERT INTO a2_child VALUES (1)"))  # violation non détectée à l'instruction
            assert conn.execute(sa.text("SELECT clock_timestamp() IS NOT NULL")).scalar_one()  # « t1 » passe
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))  # le contrôle ne survient qu'à la fin
        finally:
            conn.execute(sa.text("ROLLBACK"))
        assert conn.execute(sa.text("SELECT to_regclass('pg_temp.a2_child') IS NULL")).scalar_one()
