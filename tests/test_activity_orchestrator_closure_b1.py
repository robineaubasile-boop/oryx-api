"""V0-T08 Lot 2C — correctif de clôture B1 (audit transversal de clôture,
HEAD épinglé 877ae1cd1d7bffaec6aa8ed40b85a409fe5f9626) : chronologie du
diagnostic campaign_proof_purge.

Constat : la primitive transactionnelle PR 4 (purge_campaign_expired_proof)
refuse unknown / clock_incoherent lorsqu'un instant historique de la preuve
(created_at, certified_at, resolved_at) est postérieur à l'horloge de décision
PostgreSQL ; le diagnostic PR 5 ne vérifiait que created_at parmi ces trois
instants. Correctif (arbitrages A1 à A8) : le prédicat commun `unreliable` de
_campaign_proof_probes vérifie aussi certified_at et resolved_at, avec les
fonctions existantes _unreliable() et _future() (comparaison stricte, NULL
jamais futur) ; les échéances contractuelles (purge_after_at, close_by_at,
fenêtres) ne sont jamais des instants historiques.

Toutes les contre-épreuves s'exécutent sur PostgreSQL réel (16 et 18 en CI),
migrations et contraintes actives, aucune contrainte désactivée. Deux
familles de données, toujours distinguées :

- SYNTHÉTIQUES (tests.activity_orchestrator_support : insertions SQL hors
  service, ADMISES par les CHECK, FK et index de 0022 à 0024), construites
  pour que la primitive PR 4 atteigne son contrôle chronologique (le contrôle
  cohérent équivalent est purgé ou non échu) ;
- MÉTIER (vrais services : campagne, inscription, origine, inscription,
  certification, finalisation recorded du bloc C), dont la chronologie
  devient future par RÉGRESSION SIMULÉE de l'horloge de décision, sans
  réécriture de la chaîne canonique.

L'horloge de décision est la simulation déterministe historique de
proofs.server_clock (fixture `clock`), sauf dans la contre-épreuve à
horloge PostgreSQL réelle. Une simulation démontre le comportement du code
face à la chronologie fournie, jamais une divergence effective des horloges
en production (L15).

Les fonctions de construction `scenario_*` sont aussi utilisées par la
reproduction avant / après correction (documentation de la PR 5, § 33).
"""
from datetime import timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core import _activity_campaign_lifecycle as cb
from core import _activity_lifecycle_diagnostics as diagnostics
from core import _activity_lifecycle_sweeps as sweeps
from core import _activity_orchestrator as O
from core import _activity_orchestrator_observability as observability
from core.product_analytics import campaign_lifecycle as cl
from core.product_analytics import finalization as fz
from core.product_analytics import proofs
from tests.activity_orchestrator_support import (
    USERS,
    FakeClock,
    _campaign,
    _participants,
    _proof,
    _visit,
    cleanup,
    forge_users,
    sql,
)
from tests.activity_proof_support import certify, opened, register
from tests.test_activity_event_finalization import USER_A, clock, db, engine, finalize  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture

D, H, M, S = timedelta(days=1), timedelta(hours=1), timedelta(minutes=1), timedelta(seconds=1)
MICRO = timedelta(microseconds=1)
NAME = diagnostics.CAMPAIGN_PROOF_PURGE
SCOPE = f"diagnostic_{NAME}"
FIELDS = (diagnostics.OVERDUE, diagnostics.MAX_OVERDUE_SECONDS, diagnostics.INDIVIDUAL_NOT_DUE,
          diagnostics.UNESTABLISHED, diagnostics.INDETERMINATE, diagnostics.ANOMALIES)
REAL_SERVER_CLOCK = proofs.server_clock  # horloge PostgreSQL réelle (avant toute simulation)
CLOCK_INCOHERENT = cb.Outcome(cb.UNKNOWN, cl.CLOCK_INCOHERENT)
NOT_DUE = cb.Outcome(cb.NOT_DUE)
PURGED = cb.Outcome(cb.PURGED)
RETENTION_OVERDUE, SEVERE = observability.RETENTION_OVERDUE, observability.RETENTION_OVERDUE_SEVERE
INTEGRITY = observability.INTEGRITY_ANOMALY
DEPENDENTS = ("product_campaigns", "product_campaign_participants", "product_activity_sessions",
              "product_activity_session_interactions", "product_activity_proof_registry")


@pytest.fixture
def forged(db):  # noqa: F811
    forge_users(db, USERS)
    yield
    cleanup(db)


# --------------------------------------------------------------------------
# Lectures
# --------------------------------------------------------------------------

def _diag(db, name=NAME):  # noqa: F811
    report = diagnostics.run_diagnostic(db, name)
    # Lecture SQL réussie : jamais transformée en incomplete / partial / failed / unknown.
    assert (report.execution, report.coverage) == (diagnostics.SUCCEEDED, diagnostics.NOMINAL), report
    return report


def observed(report) -> dict:
    return {name: report.value(name) for name in FIELDS}


def expect(*, overdue=0, max_overdue=None, individual=0, unestablished=0, indeterminate=0, anomalies=0) -> dict:
    return dict(zip(FIELDS, (overdue, max_overdue, individual, unestablished, indeterminate, anomalies)))


def _world(db, campaign):  # noqa: F811
    """Toutes les lignes (xmin compris) de la campagne et de ses dépendances,
    événements et attributions : aucune mutation ne doit les toucher."""
    world = {}
    for table in DEPENDENTS:
        key = "id" if table == "product_campaigns" else "campaign_id"
        world[table] = [tuple(row) for row in sql(
            db, f"SELECT t.*, t.xmin::text FROM {table} t WHERE {key} = :c ORDER BY t::text", c=campaign).all()]
    for table in ("product_activity_events", "product_activity_event_attributions"):
        world[table] = [tuple(row) for row in sql(db, f"SELECT t.*, t.xmin::text FROM {table} t ORDER BY t::text")]
    return world


def _purge(db, proof_id):  # noqa: F811
    """Frontière UNITAIRE de la purge exceptionnelle (PR 4), appelée
    explicitement : une campagne non échue n'est jamais sélectionnée."""
    return cb.purge_campaign_proof(db, proof_id=proof_id)


def _selected(db):  # noqa: F811
    with db.connect() as conn, Session(bind=conn) as session:
        return set(cl.select_campaign_expired_proof_candidates(session, limit=100).proof_ids)


# --------------------------------------------------------------------------
# Constructions SYNTHÉTIQUES (contraintes SQL en place), relatives à l'instant T
# --------------------------------------------------------------------------

def _terminal(db, now, user, *, deadline, status="closed"):  # noqa: F811
    """Campagne terminale COHÉRENTE d'échéance commune now + deadline :
    clôture = close_by_at = échéance - 90 j ; création et activation 50 j
    plus tôt ; fenêtre [création, création + 12 j) ; visite, interaction et
    preuve à création + 5 j (deadline = -60 j : T-200 / T-195 / T-150 / T-60)."""
    closed = deadline - 90 * D
    created = closed - 50 * D
    campaign = _campaign(db, now, status=status, created=created, activated=created, closed=closed, close_by=closed)
    _participants(db, campaign, [user], now + created, now + created + 12 * D)
    at = now + created + 5 * D
    return campaign, _visit(db, campaign, user, at, finalized=True), at


def _active(db, now, user, *, status="active"):  # noqa: F811
    """Campagne active NON échue (planned : jamais activée) : création T-20 j,
    fenêtre [T-5 j, T+7 j), close_by_at T+30 j ; visite, interaction et
    preuve à T-1 j."""
    activated = -20 * D if status == "active" else None
    campaign = _campaign(db, now, status=status, created=-20 * D, activated=activated, close_by=30 * D)
    _participants(db, campaign, [user], now - 5 * D, now + 7 * D)
    return campaign, _visit(db, campaign, user, now - D, finalized=True), now - D


def scenario_b1a(db, now, user=USERS[0]):  # noqa: F811
    """B1-A : campagne terminale échue depuis 60 j, preuve indeterminate /
    finalization_expired sans certification, RÉSOLUE à T+1 h (échéance
    individuelle T+7 j+1 h). Tous les autres instants historiques <= T."""
    campaign, visit, at = _terminal(db, now, user, deadline=-60 * D)
    return campaign, _proof(db, campaign, user, visit, status="indeterminate", created=at, resolved=now + H)


def scenario_b1a_control(db, now, user=USERS[1]):  # noqa: F811
    """Contrôle B1-A : même chronologie, résolution à T-187 j (cohérente)."""
    campaign, visit, at = _terminal(db, now, user, deadline=-60 * D)
    return campaign, _proof(db, campaign, user, visit, status="indeterminate", created=at, resolved=now - 187 * D)


def scenario_b1b(db, now, user=USERS[0], *, certified=H):  # noqa: F811
    """B1-B : campagne active non échue, preuve certified CERTIFIÉE à
    T+1 h, sans résolution ; certification strictement avant window_end_at
    (T+7 j) et close_by_at (T+30 j)."""
    campaign, visit, at = _active(db, now, user)
    return campaign, _proof(db, campaign, user, visit, status="certified", created=at, certified=now + certified)


def scenario_reliable(db, now, user, *, deadline, status="indeterminate", resolved=None):  # noqa: F811
    """Preuve FIABLE d'une campagne terminale d'échéance now + deadline ;
    résolution par défaut 10 j après la preuve, au-delà de la fin de fenêtre
    (échéance individuelle atteinte dès que l'échéance commune l'est)."""
    campaign, visit, at = _terminal(db, now, user, deadline=deadline)
    resolved = (at + 10 * D) if resolved is None else resolved  # >= fin de fenêtre + 30 min
    certified = at if status == "certified" else None
    if status in ("certified", "pending"):
        resolved = None
    return campaign, _proof(db, campaign, user, visit, status=status, created=at, certified=certified,
                            resolved=resolved)


def scenario_mixed(db, now, *, with_individual=False):  # noqa: F811
    """§ 11 : A (fiable, 10 j), B (fiable, 25 j), C (indéterminable, 60 j,
    resolved_at futur) ; variante : D fiable (5 j) dont l'échéance
    individuelle n'est pas atteinte (certified, purge_after_at NULL)."""
    scenario_reliable(db, now, USERS[0], deadline=-10 * D)
    scenario_reliable(db, now, USERS[1], deadline=-25 * D)
    scenario_b1a(db, now, USERS[2])
    if with_individual:
        scenario_reliable(db, now, USERS[3], deadline=-5 * D, status="certified")


def _orchestrator(db):  # noqa: F811
    return O.ActivityOrchestrator(db, _monotonic=FakeClock(), _wait=lambda t: False)  # supervision seule


def _transitions(orc, scope=SCOPE):
    return [(alert.code, alert.transition) for alert in orc.supervisor.emitted if alert.scope == scope]


def _recovered(orc, code, scope=SCOPE):
    return [t for t in _transitions(orc, scope) if t == (code, observability.RECOVERED)]


# ==========================================================================
# T01 — B1-A : résolution future sur une campagne terminale échue
# ==========================================================================

def test_t01_a_future_resolution_on_an_expired_terminal_campaign_is_indeterminate(db, clock, forged):  # noqa: F811
    campaign, proof = scenario_b1a(db, clock.now)
    report = _diag(db)
    # HEAD épinglé (reproduit) : overdue=1, max=5 184 000, individual_not_due=1, indeterminate=0, conclusif.
    assert observed(report) == expect(indeterminate=1)
    assert not report.conclusive() and not report.absence_established(diagnostics.OVERDUE)
    # Frontière unitaire PR 4 : refus chronologique, avant comme après le correctif ; aucune mutation.
    assert proof in _selected(db)  # campagne échue : candidate de la sélection paginée
    before = _world(db, campaign)
    assert _purge(db, proof) == CLOCK_INCOHERENT
    assert _world(db, campaign) == before
    # Contrôle cohérent distinct : la même chronologie, résolue dans le passé, est purgée.
    control_campaign, control = scenario_b1a_control(db, clock.now)
    report = _diag(db)
    assert observed(report) == expect(overdue=1, max_overdue=5_184_000, indeterminate=1)
    assert _purge(db, control) == PURGED
    assert not sql(db, "SELECT 1 FROM product_activity_proof_registry WHERE id = :i", i=control).all()
    assert _world(db, campaign) == before
    del control_campaign


def test_t01_the_reproduction_holds_with_the_real_postgresql_clock(db, clock, forged, monkeypatch):  # noqa: F811
    monkeypatch.setattr(proofs, "server_clock", REAL_SERVER_CLOCK)  # aucune simulation
    with db.connect() as conn:
        now = REAL_SERVER_CLOCK(conn)
    _, b1a = scenario_b1a(db, now, USERS[0])
    _, b1b = scenario_b1b(db, now, USERS[1])
    assert observed(_diag(db)) == expect(indeterminate=2)
    assert _purge(db, b1a) == CLOCK_INCOHERENT and _purge(db, b1b) == CLOCK_INCOHERENT


# ==========================================================================
# T02 — B1-B : certification future isolée sur une campagne active non échue
# ==========================================================================

def test_t02_a_future_certification_on_an_active_campaign_is_indeterminate(db, clock, forged):  # noqa: F811
    campaign, proof = scenario_b1b(db, clock.now)
    report = _diag(db)
    # HEAD épinglé (reproduit) : tout à 0 / None, indeterminate=0, conclusif, absence de retard établie.
    assert observed(report) == expect(indeterminate=1)
    assert not report.conclusive() and not report.absence_established(diagnostics.OVERDUE)
    assert report.established(diagnostics.OVERDUE) and report.value(diagnostics.OVERDUE) == 0
    # La sélection paginée ne retient jamais une campagne non échue : frontière unitaire explicite.
    assert proof not in _selected(db)
    before = _world(db, campaign)
    assert _purge(db, proof) == CLOCK_INCOHERENT
    assert _world(db, campaign) == before
    # Contrôle cohérent équivalent (certifié à T-1 h) : non échu.
    _, control = scenario_b1b(db, clock.now, USERS[1], certified=-H)
    assert _purge(db, control) == NOT_DUE
    assert observed(_diag(db)) == expect(indeterminate=1)


# ==========================================================================
# T03 / T04 — exclusion des agrégats, indépendance de l'échéance parente
# ==========================================================================

KINDS = {
    "expired_terminal": lambda db, now, user: _terminal(db, now, user, deadline=-60 * D),
    "terminal_not_due": lambda db, now, user: _terminal(db, now, user, deadline=30 * D),
    "cancelled_expired": lambda db, now, user: _terminal(db, now, user, deadline=-60 * D, status="cancelled"),
    "active": lambda db, now, user: _active(db, now, user),
    "planned": lambda db, now, user: _active(db, now, user, status="planned"),
}
# Observations HISTORIQUES de la même preuve à chronologie cohérente (aucun instant futur).
COHERENT = {"expired_terminal": expect(overdue=1, max_overdue=5_184_000),
            "terminal_not_due": expect(),
            "cancelled_expired": expect(overdue=1, max_overdue=5_184_000),
            "active": expect(),
            "planned": expect(unestablished=1)}


def _future_proof(db, now, kind, field, user=USERS[0]):  # noqa: F811
    campaign, visit, at = KINDS[kind](db, now, user)
    if field == "certified_at":
        return _proof(db, campaign, user, visit, status="certified", created=at, certified=now + H)
    if field == "resolved_at":
        return _proof(db, campaign, user, visit, status="rejected", created=at, resolved=now + H)
    if field == "both":
        return _proof(db, campaign, user, visit, status="rejected", created=at, certified=now + H,
                      resolved=now + 2 * H)
    return _proof(db, campaign, user, visit, status="rejected", created=at, resolved=now - H)  # cohérente


@pytest.mark.parametrize("field", ["certified_at", "resolved_at", "both"])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_t03_t04_a_future_historical_instant_is_indeterminate_whatever_the_parent_deadline(
        db, clock, forged, kind, field):  # noqa: F811
    _future_proof(db, clock.now, kind, field)
    report = _diag(db)
    # Exclue de overdue, max_overdue_seconds, individual_not_due ET unestablished ; comptée UNE fois.
    assert observed(report) == expect(indeterminate=1)
    assert not report.conclusive()


# Frontière de responsabilité : issue de la primitive PR 4 (inchangée) pour les mêmes preuves synthétiques. Seule
# une campagne ACTIVE fait atteindre le contrôle d'horloge à une certification future ; ailleurs, la certification
# après la fenêtre est refusée plus tôt (origine), planned n'a aucune échéance. Jamais une suppression.
PRIMITIVE = {
    ("active", "certified_at"): CLOCK_INCOHERENT, ("active", "resolved_at"): CLOCK_INCOHERENT,
    ("active", "both"): CLOCK_INCOHERENT, ("active", "coherent"): NOT_DUE,
    ("terminal_not_due", "resolved_at"): CLOCK_INCOHERENT, ("terminal_not_due", "coherent"): NOT_DUE,
    ("expired_terminal", "resolved_at"): CLOCK_INCOHERENT, ("expired_terminal", "coherent"): PURGED,
    ("cancelled_expired", "resolved_at"): CLOCK_INCOHERENT, ("cancelled_expired", "coherent"): PURGED,
}
ORIGIN_REFUSED = cb.Outcome(cb.CONFLICT, cl.PROOF_INCOHERENT)
UNESTABLISHED_DEADLINE = cb.Outcome(cb.NOT_ADMISSIBLE, cl.DEADLINE_UNESTABLISHED)


@pytest.mark.parametrize("field", ["certified_at", "resolved_at", "both", "coherent"])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_t04_the_pr4_primitive_alone_decides_and_never_deletes_an_indeterminable_proof(
        db, clock, forged, kind, field):  # noqa: F811
    proof = _future_proof(db, clock.now, kind, field)
    expected = UNESTABLISHED_DEADLINE if kind == "planned" else PRIMITIVE.get((kind, field), ORIGIN_REFUSED)
    assert _purge(db, proof) == expected
    present = bool(sql(db, "SELECT 1 FROM product_activity_proof_registry WHERE id = :i", i=proof).all())
    assert present is (expected != PURGED)


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_t03_t04_the_same_proof_with_a_coherent_chronology_keeps_its_historical_observations(
        db, clock, forged, kind):  # noqa: F811
    _future_proof(db, clock.now, kind, "coherent")
    report = _diag(db)
    expected = dict(COHERENT[kind])
    if kind in ("expired_terminal", "cancelled_expired"):
        expected[diagnostics.INDIVIDUAL_NOT_DUE] = 1  # résolue il y a 1 h : purge_after_at légitimement future
    assert observed(report) == expected and report.conclusive()


def test_t03_planned_unestablished_is_preserved_and_excludes_indeterminable_proofs(db, clock, forged):  # noqa: F811
    _future_proof(db, clock.now, "planned", "coherent", USERS[0])
    _future_proof(db, clock.now, "planned", "certified_at", USERS[1])
    _future_proof(db, clock.now, "planned", "resolved_at", USERS[2])
    _future_proof(db, clock.now, "expired_terminal", "resolved_at", USERS[3])
    report = _diag(db)
    # HEAD : unestablished=3, overdue=1, max=5 184 000, individual_not_due=1, indeterminate=0.
    assert observed(report) == expect(unestablished=1, indeterminate=3)


# ==========================================================================
# T05 / T06 — supervision : rapports SQL réels transmis au superviseur
# ==========================================================================

def test_t05_10_1_a_normal_retention_alert_is_not_recovered_by_an_indeterminable_proof(db, clock, forged):  # noqa: F811
    _, reliable = scenario_reliable(db, clock.now, USERS[0], deadline=-300 * S)  # 300 s : non sévère
    orc = _orchestrator(db)
    report = _diag(db)
    assert observed(report) == expect(overdue=1, max_overdue=300)
    orc._supervise_diagnostic(report)
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE) and not orc.supervisor.is_active(SCOPE, SEVERE)
    assert _purge(db, reliable) == PURGED  # disparition LÉGITIME de la preuve fiable échue (PR 4)
    scenario_b1b(db, clock.now, USERS[1])  # indéterminable, campagne non échue
    report = _diag(db)
    assert observed(report) == expect(indeterminate=1)  # HEAD : indeterminate=0, conclusif
    orc._supervise_diagnostic(report)
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE)  # HEAD : récupérée
    assert orc.supervisor.is_active(SCOPE, INTEGRITY)
    assert not _recovered(orc, RETENTION_OVERDUE)
    # Observation ultérieure réellement conclusive (certification désormais passée) : récupération légitime.
    clock.advance(hours=2)
    report = _diag(db)
    assert observed(report) == expect() and report.absence_established(diagnostics.OVERDUE)
    orc._supervise_diagnostic(report)
    assert not orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE)
    assert not orc.supervisor.is_active(SCOPE, INTEGRITY)
    assert _transitions(orc) == [(RETENTION_OVERDUE, observability.OPENED), (INTEGRITY, observability.OPENED),
                                 (RETENTION_OVERDUE, observability.RECOVERED), (INTEGRITY, observability.RECOVERED)]


def test_t05_10_2_the_first_severe_recovery_path_is_closed_while_indeterminate(db, clock, forged):  # noqa: F811
    _, severe = scenario_reliable(db, clock.now, USERS[0], deadline=-H)  # 3 600 s > 900 s
    orc = _orchestrator(db)
    orc._supervise_diagnostic(_diag(db))
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE) and orc.supervisor.is_active(SCOPE, SEVERE)
    assert _purge(db, severe) == PURGED
    scenario_b1b(db, clock.now, USERS[1])
    report = _diag(db)
    assert (report.value(diagnostics.OVERDUE), report.value(diagnostics.INDETERMINATE)) == (0, 1)
    orc._supervise_diagnostic(report)
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE) and orc.supervisor.is_active(SCOPE, SEVERE)
    assert not _recovered(orc, RETENTION_OVERDUE) and not _recovered(orc, SEVERE)  # HEAD : deux récupérations


def test_t05_10_3_the_second_severe_recovery_path_is_closed_while_indeterminate(db, clock, forged):  # noqa: F811
    _, severe = scenario_reliable(db, clock.now, USERS[0], deadline=-H)
    scenario_reliable(db, clock.now, USERS[1], deadline=-300 * S)
    orc = _orchestrator(db)
    report = _diag(db)
    assert observed(report) == expect(overdue=2, max_overdue=3600)
    orc._supervise_diagnostic(report)
    assert orc.supervisor.is_active(SCOPE, SEVERE)
    assert _purge(db, severe) == PURGED  # traitement de la preuve responsable du retard sévère
    # Indéterminable SANS retard apparent (campagne active non échue) : jamais un maintien artificiel au HEAD.
    scenario_b1b(db, clock.now, USERS[2])
    report = _diag(db)
    assert observed(report) == expect(overdue=1, max_overdue=300, indeterminate=1)  # HEAD : indeterminate=0
    orc._supervise_diagnostic(report)
    assert orc.supervisor.is_active(SCOPE, SEVERE)  # HEAD : récupérée par le second chemin (retard <= 900 s)
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE)
    assert not _recovered(orc, SEVERE) and not _recovered(orc, RETENTION_OVERDUE)
    # Retrait de l'indétermination (procédure L6 hors orchestrateur) : observation conclusive, retard fiable de
    # 300 s : l'alerte normale reste ouverte, la sévère est légitimement récupérée par le second chemin.
    sql(db, "DELETE FROM product_activity_proof_registry WHERE status = 'certified'")
    report = _diag(db)
    assert observed(report) == expect(overdue=1, max_overdue=300) and report.conclusive()
    orc._supervise_diagnostic(report)
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE) and not orc.supervisor.is_active(SCOPE, SEVERE)


def test_t06_a_temporal_indeterminacy_opens_the_integrity_signal(db, clock, forged):  # noqa: F811
    scenario_b1a(db, clock.now)
    orc = _orchestrator(db)
    orc._supervise_diagnostic(_diag(db))
    # HEAD : retention_overdue ET retention_overdue_severe ouvertes (retard apparent de 60 j), aucun signal.
    assert orc.supervisor.active() == ((SCOPE, INTEGRITY, observability.WARNING),)
    [alert] = [a for a in orc.supervisor.emitted if a.scope == SCOPE]
    assert dict(alert.details) == {"anomalies": 0, "indeterminate": 1}  # aucun identifiant


# 10.4 — matrice : (retard fiable en secondes ou None, indéterminable, alertes normale / sévère / intégrité
# après une observation ouverte au préalable : normale + sévère + intégrité actives).
MATRIX = [
    # Aucun retard, aucune indétermination : récupérations normale, sévère et d'intégrité autorisées.
    pytest.param(None, False, (False, False, False), id="none-conclusive"),
    pytest.param(None, True, (True, True, True), id="none-indeterminate"),  # aucune récupération
    pytest.param(300, False, (True, False, False), id="300s-conclusive"),  # sévère récupérable
    pytest.param(300, True, (True, True, True), id="300s-indeterminate"),
    pytest.param(901, True, (True, True, True), id="901s-indeterminate"),  # > 900 s : ouvertes ou maintenues
    pytest.param(900, False, (True, False, False), id="900s-conclusive"),  # 900 s exactement : non sévère
    pytest.param(0, False, (True, False, False), id="0s-conclusive"),  # échéance atteinte : overdue=1, retard 0
]


@pytest.mark.parametrize("late, indeterminable, expected", MATRIX)
def test_t05_10_4_the_supervision_matrix_with_real_reports(
        db, clock, forged, late, indeterminable, expected):  # noqa: F811
    _, opener = scenario_reliable(db, clock.now, USERS[0], deadline=-H)
    # Signal d'intégrité ouvert par une anomalie HISTORIQUE (politique inconnue, admise par les CHECK),
    # indépendante du correctif : la matrice compare HEAD et correctif à état initial identique.
    anomalous, _ = scenario_reliable(db, clock.now, USERS[1], deadline=-H)
    sql(db, "UPDATE product_campaigns SET retention_policy_version = 'v0-retention-unknown' WHERE id = :c",
        c=anomalous)
    orc = _orchestrator(db)
    orc._supervise_diagnostic(_diag(db))
    opened_before = (orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE), orc.supervisor.is_active(SCOPE, SEVERE),
                     orc.supervisor.is_active(SCOPE, INTEGRITY))
    assert opened_before == (True, True, True)
    assert _purge(db, opener) == PURGED
    sql(db, "DELETE FROM product_activity_proof_registry WHERE campaign_id = :c", c=anomalous)  # procédure L6
    if late is not None:
        scenario_reliable(db, clock.now, USERS[2], deadline=-late * S)
    if indeterminable:
        scenario_b1b(db, clock.now, USERS[3])
    report = _diag(db)
    assert report.value(diagnostics.OVERDUE) == (0 if late is None else 1)
    assert report.value(diagnostics.MAX_OVERDUE_SECONDS) == late
    assert report.value(diagnostics.INDETERMINATE) == int(indeterminable)
    assert report.conclusive() is not indeterminable
    orc._supervise_diagnostic(report)
    assert (orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE), orc.supervisor.is_active(SCOPE, SEVERE),
            orc.supervisor.is_active(SCOPE, INTEGRITY)) == expected


# ==========================================================================
# T07 — ensemble mixte discriminant
# ==========================================================================

def test_t07_the_mixed_set_excludes_the_indeterminable_maximum_and_individual_deadline(db, clock, forged):  # noqa: F811
    scenario_mixed(db, clock.now)
    report = _diag(db)
    # HEAD : overdue=3, max=5 184 000 (C), individual_not_due=1 (C), indeterminate=0, conclusif.
    assert observed(report) == expect(overdue=2, max_overdue=2_160_000, indeterminate=1)
    assert not report.conclusive()
    orc = _orchestrator(db)
    orc._supervise_diagnostic(report)  # observations positives fiables : alertes ouvertes malgré l'indétermination
    assert orc.supervisor.active() == tuple(sorted(((SCOPE, INTEGRITY, observability.WARNING),
                                                    (SCOPE, RETENTION_OVERDUE, observability.WARNING),
                                                    (SCOPE, SEVERE, observability.CRITICAL))))


def test_t07_a_reliable_individual_not_due_contribution_is_preserved(db, clock, forged):  # noqa: F811
    scenario_mixed(db, clock.now, with_individual=True)
    report = _diag(db)
    # HEAD : overdue=4, max=5 184 000, individual_not_due=2, indeterminate=0.
    assert observed(report) == expect(overdue=3, max_overdue=2_160_000, individual=1, indeterminate=1)


# ==========================================================================
# T08 — récupération conclusive légitime et isolation des portées
# ==========================================================================

def test_t08_a_nominal_diagnostic_recovery_never_recovers_the_exceptional_diagnostic(db, clock, forged):  # noqa: F811
    # Preuve résolue, 168 h écoulées, campagne échue : en retard pour les DEUX diagnostics de conservation.
    _, old = scenario_reliable(db, clock.now, USERS[0], deadline=-D, status="rejected")
    orc = _orchestrator(db)
    for name in (diagnostics.PROOF_PURGE, NAME):
        report = _diag(db, name)
        assert report.value(diagnostics.OVERDUE) == 1
        orc._supervise_diagnostic(report)
    assert orc.supervisor.is_active("diagnostic_proof_purge", RETENTION_OVERDUE)
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE)
    assert _purge(db, old) == PURGED
    scenario_b1b(db, clock.now, USERS[1])  # certified : hors du périmètre du diagnostic nominal
    nominal = _diag(db, diagnostics.PROOF_PURGE)
    assert nominal.absence_established(diagnostics.OVERDUE)
    orc._supervise_diagnostic(nominal)
    assert not orc.supervisor.is_active("diagnostic_proof_purge", RETENTION_OVERDUE)  # récupération légitime
    orc._supervise_diagnostic(_diag(db))
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE) and orc.supervisor.is_active(SCOPE, INTEGRITY)
    assert not _recovered(orc, RETENTION_OVERDUE)


def test_t08_an_exceptional_diagnostic_recovery_never_recovers_the_mutation_route_alert(
        db, clock, forged):  # noqa: F811
    _, proof = scenario_b1a(db, clock.now)
    orc = _orchestrator(db)
    route = orc._routes[sweeps.CAMPAIGN_PROOF_PURGE]
    totals = {"units": 0, "kinds": {}, "examined": 0, "established": 0, "uncertain": 0}
    assert orc._page_unit(route, totals) == O.UNIT_PAGE  # vraie page PR 4 : unknown / clock_incoherent
    assert orc.supervisor.is_active(sweeps.CAMPAIGN_PROOF_PURGE, INTEGRITY)
    [alert] = [a for a in orc.supervisor.emitted if a.scope == sweeps.CAMPAIGN_PROOF_PURGE]
    assert dict(alert.details) == {"clock_anomaly": 1, "qualification": "l15_indistinguishable"}
    orc._supervise_diagnostic(_diag(db))
    assert orc.supervisor.is_active(SCOPE, INTEGRITY)
    # Résolution désormais passée : diagnostic conclusif, retard fiable observé, intégrité récupérée dans SA
    # portée seulement.
    clock.advance(hours=2)
    report = _diag(db)
    assert observed(report) == expect(overdue=1, max_overdue=5_184_000 + 7200, individual=1)
    orc._supervise_diagnostic(report)
    assert not orc.supervisor.is_active(SCOPE, INTEGRITY)
    assert orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE)
    assert orc.supervisor.is_active(sweeps.CAMPAIGN_PROOF_PURGE, INTEGRITY)  # parcours de mutation : intact
    # Purge par le parcours, absence établie : récupération de la conservation, jamais de l'intégrité du parcours.
    assert orc._page_unit(route, totals) == O.UNIT_PAGE
    assert not sql(db, "SELECT 1 FROM product_activity_proof_registry WHERE id = :i", i=proof).all()
    report = _diag(db)
    assert report.absence_established(diagnostics.OVERDUE)
    orc._supervise_diagnostic(report)
    assert not orc.supervisor.is_active(SCOPE, RETENTION_OVERDUE) and not orc.supervisor.is_active(SCOPE, SEVERE)
    assert orc.supervisor.is_active(sweeps.CAMPAIGN_PROOF_PURGE, INTEGRITY)
    assert not orc.supervisor.is_active("diagnostic_proof_purge", INTEGRITY)


# ==========================================================================
# T09 — échéances contractuelles futures légitimes
# ==========================================================================

def test_t09_legitimately_future_contractual_deadlines_are_never_historical_instants(db, clock, forged):  # noqa: F811
    now = clock.now
    # Campagne active : close_by_at (T+30 j) et fenêtre (T+7 j) futures ; preuves cohérentes des cinq états
    # synthétiques, dont une résolue il y a 1 h (purge_after_at = T+167 h, future).
    campaign, visit, at = _active(db, now, USERS[0])
    for status, certified, resolved in (("pending", None, None), ("certified", at, None),
                                        ("rejected", None, now - H), ("rejected", at, now - H),
                                        ("indeterminate", None, now - H)):
        _proof(db, campaign, USERS[0], visit, status=status, created=at, certified=certified, resolved=resolved)
    report = _diag(db)
    assert observed(report) == expect() and report.conclusive()
    # Campagne échue, preuve résolue il y a 1 h : échéance individuelle future, observation positive fiable.
    scenario_reliable(db, now, USERS[1], deadline=-60 * D, status="rejected", resolved=now - H)
    report = _diag(db)
    assert observed(report) == expect(overdue=1, max_overdue=5_184_000, individual=1)
    assert report.conclusive()


# ==========================================================================
# T10 — égalité exacte et frontière à une microseconde
# ==========================================================================

def test_t10_certified_at_equal_to_the_clock_is_not_future_one_microsecond_later_it_is(db, clock, forged):  # noqa: F811
    instant = clock.now - H
    scenario_b1b(db, clock.now, certified=-H)
    for offset, indeterminate in ((-MICRO, 1), (timedelta(0), 0), (MICRO, 0)):
        clock.set(instant + offset)
        report = _diag(db)
        assert observed(report) == expect(indeterminate=indeterminate), offset
        assert report.conclusive() is (indeterminate == 0)


def test_t10_resolved_at_equal_to_the_clock_is_not_future_one_microsecond_later_it_is(db, clock, forged):  # noqa: F811
    instant = clock.now - H
    scenario_reliable(db, clock.now, USERS[0], deadline=-60 * D, status="indeterminate", resolved=instant)
    deadline_age = 60 * 86_400 - 3600  # retard de l'échéance commune lorsque l'horloge vaut resolved_at
    for offset, expected, worst in ((-MICRO, expect(indeterminate=1), None),
                                    (timedelta(0), expect(overdue=1, individual=1), deadline_age),
                                    (MICRO, expect(overdue=1, individual=1), deadline_age + 1e-6)):
        clock.set(instant + offset)
        found = observed(_diag(db))
        maximum = found.pop(diagnostics.MAX_OVERDUE_SECONDS)
        expected.pop(diagnostics.MAX_OVERDUE_SECONDS)
        assert found == expected, offset
        assert maximum == worst if worst is None else abs(maximum - worst) < 1e-7, offset


# ==========================================================================
# T11 — cinq états de preuve, NULL, absence de double comptage, recorded valide
# ==========================================================================

STATES = {
    # (statut, certified_at, resolved_at) relatifs à la création (T-195 j) ou à T ; observations attendues.
    "pending": ("pending", None, None, expect(overdue=1, max_overdue=5_184_000, individual=1)),
    "certified_past": ("certified", "created", None, expect(overdue=1, max_overdue=5_184_000, individual=1)),
    "rejected_uncertified": ("rejected", None, "past", expect(overdue=1, max_overdue=5_184_000)),
    "rejected_certified": ("rejected", "created", "past", expect(overdue=1, max_overdue=5_184_000)),
    "indeterminate_coherent": ("indeterminate", None, "past", expect(overdue=1, max_overdue=5_184_000)),
    "indeterminate_future_resolution": ("indeterminate", None, "future", expect(indeterminate=1)),
    "certified_future": ("certified", "future", None, expect(indeterminate=1)),
    "both_future": ("rejected", "future", "future2", expect(indeterminate=1)),
}


def _instant(now, created, code):
    return {None: None, "created": created, "past": created + 10 * D, "future": now + H, "future2": now + 2 * H}[code]


@pytest.mark.parametrize("state", sorted(STATES))
def test_t11_every_registry_state_on_an_expired_campaign(db, clock, forged, state):  # noqa: F811
    status, certified, resolved, expected = STATES[state]
    campaign, visit, at = _terminal(db, clock.now, USERS[0], deadline=-60 * D)
    _proof(db, campaign, USERS[0], visit, status=status, created=at, certified=_instant(clock.now, at, certified),
           resolved=_instant(clock.now, at, resolved))
    assert observed(_diag(db)) == expected


def test_t11_all_states_together_are_counted_once_each(db, clock, forged):  # noqa: F811
    campaign, visit, at = _terminal(db, clock.now, USERS[0], deadline=-60 * D)
    for status, certified, resolved, _ in STATES.values():
        _proof(db, campaign, USERS[0], visit, status=status, created=at, certified=_instant(clock.now, at, certified),
               resolved=_instant(clock.now, at, resolved))
    # 5 fiables (dont 2 sans échéance individuelle : pending, certified) ; 3 indéterminables, chacune UNE fois.
    assert observed(_diag(db)) == expect(overdue=5, max_overdue=5_184_000, individual=2, indeterminate=3)


def test_t11_t12_a_valid_recorded_proof_under_a_regressed_decision_clock(db, clock, forged):  # noqa: F811
    """Chaîne MÉTIER réelle (campagne, inscription, origine, preuve, certification,
    finalisation recorded avec événement et attribution concordants), puis
    régression SIMULÉE de l'horloge de décision : aucune réécriture."""
    t0 = clock.now
    origin, op = opened(db, USER_A)
    pending = register(db, origin, op)  # created_at = t0
    clock.advance(minutes=10)
    assert certify(db, origin, op, pending.proof_id).state == proofs.CERTIFIED  # certified_at = t0 + 10 min
    clock.advance(minutes=10)
    decision = finalize(db, pending.proof_id)  # resolved_at = t0 + 20 min
    assert decision.state == fz.RECORDED
    [row] = sql(db, "SELECT status, created_at, certified_at, resolved_at, recorded_event_id FROM "
                    "product_activity_proof_registry WHERE id = :i", i=pending.proof_id).all()
    assert row[0] == "recorded" and row[4] == decision.event_id
    assert (row[1], row[2], row[3]) == (t0, t0 + 10 * M, t0 + 20 * M)
    assert sql(db, "SELECT count(*) FROM product_activity_event_attributions WHERE event_id = :e",
               e=decision.event_id).scalar() == 1
    assert observed(_diag(db)) == expect() and _diag(db).conclusive()
    before = _world(db, origin.campaign_id)
    for regressed, field in ((t0 + 15 * M, "resolved_at"), (t0 + 5 * M, "certified_at et resolved_at")):
        clock.set(regressed)
        report = _diag(db)
        # HEAD : indeterminate=0 (created_at seul vérifié), conclusif.
        assert observed(report) == expect(indeterminate=1), field
        assert _purge(db, pending.proof_id) == CLOCK_INCOHERENT, field
    clock.set(t0 + 20 * M)  # horloge rétablie : égalité exacte avec resolved_at
    assert observed(_diag(db)) == expect()
    assert _purge(db, pending.proof_id) == NOT_DUE
    assert _world(db, origin.campaign_id) == before


def test_t12_a_regressed_decision_clock_on_synthetic_data(db, clock, forged, monkeypatch):  # noqa: F811
    scenario_b1b(db, clock.now, certified=-H)  # cohérente : certifiée il y a 1 h
    assert observed(_diag(db)) == expect()
    real = proofs.server_clock
    monkeypatch.setattr(proofs, "server_clock", lambda session: real(session) - 2 * H)  # régression de 2 h
    assert observed(_diag(db)) == expect(indeterminate=1)  # created_at (T-1 j) reste antérieur
    monkeypatch.setattr(proofs, "server_clock", real)
    assert observed(_diag(db)) == expect()


def test_t11_an_empty_registry_is_a_conclusive_absence(db, clock, forged):  # noqa: F811
    report = _diag(db)
    assert observed(report) == expect() and report.conclusive() and report.absence_established(diagnostics.OVERDUE)


# ==========================================================================
# T13 — contrat de lecture : une seule horloge, aucune requête ni jointure ajoutée
# ==========================================================================

def test_t13_the_diagnostic_reads_the_clock_once_and_issues_one_aggregate_statement(
        db, clock, forged, monkeypatch):  # noqa: F811
    scenario_b1a(db, clock.now)
    reads, real = [], proofs.server_clock

    def counting(session):
        reads.append(1)
        return real(session)

    def statements(name):
        seen = []

        def listener(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)
        sa.event.listen(db, "before_cursor_execute", listener)
        try:
            _diag(db, name)
        finally:
            sa.event.remove(db, "before_cursor_execute", listener)
        return seen
    monkeypatch.setattr(proofs, "server_clock", counting)
    seen = statements(NAME)
    assert len(reads) == 1  # une seule lecture d'horloge : celle de run_diagnostic
    registry = [s for s in seen if "product_activity_proof_registry" in s]
    assert len(registry) == 1 and registry[0].count("JOIN") == 1
    assert "FOR UPDATE" not in registry[0] and "FOR SHARE" not in registry[0]
    assert "product_activity_proof_registry.certified_at" in registry[0]
    assert "product_activity_proof_registry.resolved_at" in registry[0]
    # Même nombre total d'instructions qu'un diagnostic historique à une sonde (proof_purge, inchangé).
    assert len(seen) == len(statements(diagnostics.PROOF_PURGE))
    probes = diagnostics._campaign_proof_probes(clock.now)
    assert len(probes) == 1 and len(probes[0][1]) == 6
