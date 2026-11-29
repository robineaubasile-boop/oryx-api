"""V0-T08 Lot 2C PR 5 — contre-épreuves du correctif ciblé post-audit R3
(HEAD audité 2c70d216).

B1-R3 — les champs textuels de la validation structurelle (issue et motif des
ventilations reason_counts, état et motif des ventilations de résolution,
sélection) sont vérifiés par TYPE EXACT avant toute recherche dans un
dictionnaire, tout hachage ou toute comparaison de vocabulaire : une structure
hors contrat est une violation de contrat (InvalidReport), jamais une
exception générique du cycle.

Mutation d'avancement de l'anneau — une violation constituant la DERNIÈRE unité
du cycle avance l'anneau d'exactement une position, et la rotation reprend à
la position suivante une fois le backoff expiré (l'équivalence invoquée en R2
n'est pas générale lorsque le backoff expire avant l'opportunité suivante).
"""
import pytest

from core import _activity_lifecycle_sweeps as sweeps
from core import _activity_orchestrator as O
from core import _activity_orchestrator_observability as observability
from tests.activity_orchestrator_support import _Endless, Harness, cursor_for, report_for

R = sweeps.ROUTES_BY_NAME


def _forged(report, **changes):
    for field, value in changes.items():
        object.__setattr__(report, field, value)  # structure hors contrat, type exact conservé
    return report


class _Text(str):
    """Chaîne de forme valide mais de type inexact (égalité et hachage de str)."""


BAD_OUTCOMES = {"list": [], "dict": {}, "int": 1, "bool": True, "none": None, "subclass": None}
BAD_REASONS = {"list": [], "dict": {}, "int": 7, "bool": False, "bytes": b"not_due", "subclass": None}


def _valid_pair(route):
    """(issue, motif, nombre) historiquement valide d'une page d'un candidat."""
    report = report_for(route, {route.outcomes[0]: 1}, next_cursor=cursor_for(route, 1) if route.page_size == 1
                        else None)
    return report, report.reason_counts


# ==========================================================================
# B1-R3 — types exacts des ventilations
# ==========================================================================

@pytest.mark.parametrize("name", list(R))
@pytest.mark.parametrize("kind", list(BAD_OUTCOMES))
def test_a_breakdown_outcome_of_a_wrong_type_is_an_invalid_report(name, kind):
    route = R[name]
    report, breakdown = _valid_pair(route)
    (outcome, reason, value), = breakdown
    bad = _Text(outcome) if kind == "subclass" else BAD_OUTCOMES[kind]
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, _forged(report, reason_counts=((bad, reason, value),)), page_size=route.page_size)


@pytest.mark.parametrize("name", list(R))
@pytest.mark.parametrize("kind", list(BAD_REASONS))
def test_a_breakdown_reason_of_a_wrong_type_is_an_invalid_report(name, kind):
    route = R[name]
    report, breakdown = _valid_pair(route)
    (outcome, _, value), = breakdown
    bad = _Text(route.reasons[0]) if kind == "subclass" else BAD_REASONS[kind]
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, _forged(report, reason_counts=((outcome, bad, value),)), page_size=route.page_size)


RESOLUTIONS = R["campaign_proof_purge"]


@pytest.mark.parametrize("entry", [
    (["rejected"], "not_authorized", 1), ("rejected", ["not_authorized"], 1), ({}, "not_authorized", 1),
    ("rejected", {}, 1), (1, "not_authorized", 1), ("rejected", None, 1), (None, None, 1), (True, False, 1),
    (_Text("rejected"), "not_authorized", 1), ("rejected", _Text("not_authorized"), 1), ["rejected", "not_authorized", 1],
    ("rejected", "not_authorized"), ("rejected", "not_authorized", True)], ids=repr)
def test_an_illegal_resolution_breakdown_is_an_invalid_report(entry):
    report = report_for(RESOLUTIONS, {"resolved_and_purged": 1}, resolutions=(("rejected", "not_authorized", 1),))
    sweeps.validate_report(RESOLUTIONS, report, page_size=RESOLUTIONS.page_size)  # forme historique acceptée
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(RESOLUTIONS, _forged(report, resolution_counts=(entry,)),
                               page_size=RESOLUTIONS.page_size)


@pytest.mark.parametrize("selection", [["x"], None, 3])
def test_a_selection_of_a_wrong_type_is_an_invalid_report(selection):
    route = R["termination"]
    report, _ = _valid_pair(route)
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, _forged(report, selection=selection), page_size=route.page_size)


def test_a_selection_subclass_is_an_invalid_report():
    route = R["termination"]
    report, _ = _valid_pair(route)
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, _forged(report, selection=_Text(route.selection)), page_size=route.page_size)


def test_historically_valid_reports_of_every_route_are_still_accepted():
    for route in sweeps.ROUTES:
        outcomes = route.possible or route.outcomes
        for outcome in outcomes:
            reasons = [None] + [r for r in route.reasons if not route.possible_reasons or r in route.possible_reasons]
            for reason in reasons[:3]:
                key = (outcome, reason) if reason else outcome
                cursor = cursor_for(route, 1) if route.page_size == 1 else None
                resolutions = (("rejected", "not_authorized", 1),) if outcome == "resolved_and_purged" else ()
                report = report_for(route, {key: 1}, next_cursor=cursor, resolutions=resolutions)
                facts = sweeps.validate_report(route, report, page_size=route.page_size)
                assert facts.examined == 1


# ==========================================================================
# Comportement : ventilation invalide dans l'ordonnancement
# ==========================================================================

def _invalid_breakdown(route):
    report = report_for(route, {"closed": 1})
    return _forged(report, reason_counts=(([], None, 1),))


def test_an_invalid_breakdown_is_a_contract_violation_never_a_generic_cycle_failure(monkeypatch):
    h = Harness(monkeypatch)
    route = R["termination"]
    h.bounds.at("termination", 100)
    first = cursor_for(route, 1)
    h.pages.scripts["termination"] = [report_for(route, {"not_due": route.page_size}, next_cursor=first),
                                      _invalid_breakdown(route)]
    log = h.tasks(monkeypatch)
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    state = orc._routes["termination"]
    reports = []
    for _ in range(6):
        reports.append(orc.run_cycle())
        if state.violation:
            break
    assert all(r.outcome != O.TECHNICAL_FAILURE for r in reports)
    assert state.violation and state.cursor == first  # dernier curseur valide conservé
    assert state.backoff_until > h.clock()  # backoff spécifique
    assert ("termination", observability.TECHNICAL_FAILURES, observability.CRITICAL) in orc.supervisor.active()
    alert = [a for a in orc.supervisor.emitted if a.scope == "termination"][-1]
    assert dict(alert.details) == {"contract_violation": True, "kind": "invalid_report"}
    assert dict(reports[-1].unit_kinds).get(O.UNIT_PAGE, 0) >= 1  # unité comptabilisée
    assert orc._ring_position != O.RING.index("termination")
    # Aucun compteur de mutation établie attribué au rapport invalide.
    assert ("outcome", "closed", None) not in state.session_counters
    assert sum(r.established for r in reports) == 0
    for _ in range(3):
        assert orc.run_cycle().outcome != O.TECHNICAL_FAILURE
    index = [i for i, task in enumerate(log) if task == "termination"][1]
    assert log[index + 1:] and log[index + 1] != "termination"
    assert [after for name, _, after in h.pages.calls if name == "termination"] == [None, first]


def test_a_repeated_invalid_breakdown_never_deprives_the_other_routes(monkeypatch):
    h = Harness(monkeypatch, default_empty=False)
    route = R["termination"]
    h.pages.scripts["termination"] = _Endless(lambda after: _invalid_breakdown(route))
    log = h.tasks(monkeypatch)
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    assert all(orc.run_cycle().outcome != O.TECHNICAL_FAILURE for _ in range(40))
    for name in ("certified", "pending", "proof_purge", "campaign_proof_purge", "events", "sessions",
                 "participations", "campaigns", "integrity"):
        assert name in log, name
    assert ("outcome", "closed", None) not in orc._routes["termination"].session_counters


# ==========================================================================
# Avancement exact de l'anneau : violation en DERNIÈRE unité du cycle
# ==========================================================================

def test_a_violation_ending_the_cycle_advances_the_ring_by_exactly_one_and_rotation_resumes(monkeypatch):
    h = Harness(monkeypatch)  # bornes vides : les autres parcours achèvent leur balayage puis attendent leur cadence
    termination, pending = R["termination"], R["pending"]
    h.bounds.at("termination", 100)
    h.bounds.at("pending", 10 ** 6)
    h.pages.endless("pending")  # parcours suivant de l'anneau, toujours admissible
    first = cursor_for(termination, 1)

    def violation_ending_the_cycle(after):
        h.clock.advance(O.CYCLE_TIME_BUDGET + 1)  # la violation est la dernière unité du cycle (budget de temps)
        return _invalid_breakdown(termination)
    h.pages.scripts["termination"] = [report_for(termination, {"not_due": termination.page_size}, next_cursor=first),
                                      violation_ending_the_cycle]
    log = h.tasks(monkeypatch)
    orc = h.orchestrator
    assert orc.start() == O.RUNNING
    state = orc._routes["termination"]
    for _ in range(20):
        report = orc.run_cycle()
        if state.violation:
            break
    assert state.violation and log[-1] == "termination"  # dernière unité exécutée du cycle
    assert report.outcome == O.TIME_BUDGET_REACHED
    position = O.RING.index("termination")
    assert orc._ring_position == (position + 1) % len(O.RING)  # exactement une position
    # Backoff EXPIRÉ avant l'opportunité suivante : la rotation reprend à la position suivante.
    h.clock.advance(state.backoff_until - h.clock() + 0.5)
    assert not state.backoff_until > h.clock()
    before = len(log)
    orc.run_cycle()
    resumed = log[before:]
    assert resumed[0] == O.RING[position + 1] == "pending"  # jamais la position de la violation en premier
    assert "termination" in resumed[1:]  # parcours repris à son propre tour de l'anneau
    assert resumed.index("termination") > resumed.index("pending")


@pytest.mark.parametrize("name", [name for name, route in R.items() if route.report_type is sweeps.cb.PageReport])
@pytest.mark.parametrize("kind", ["subclass", "list", "none"])
def test_a_raw_counter_outcome_of_a_wrong_type_is_an_invalid_report(name, kind):
    route = R[name]
    report, _ = _valid_pair(route)
    (outcome, value), *rest = report.counts
    bad = {"subclass": _Text(outcome), "list": [outcome], "none": None}[kind]
    with pytest.raises(sweeps.InvalidReport):
        sweeps.validate_report(route, _forged(report, counts=((bad, value), *rest)), page_size=route.page_size)
