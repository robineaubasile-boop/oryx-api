"""Registre fermé des dix parcours du cycle de vie analytique, bornes hautes
de balayage, comparaison des curseurs, validation des rapports de page et
frontière de lecture auxiliaire (V0-T08 Lot 2C, PR 5) — DORMANT.

AUCUN appelant de production (seul core/_activity_orchestrator.py, lui-même
sans appelant) ; aucune variable d'activation ; aucune connexion à l'import.
Aucune décision métier : les dix parcours restent ceux des frontières PR 1
à PR 4, appelées telles quelles avec le contrat

    page_function(engine, *, limit=page_size, after=cursor)

(Engine PostgreSQL synchrone validé seulement ; jamais une Session, une
Connection, la connexion de coordination, une horloge ni une date métier).

1. Registre (ROUTES) : nom, frontière, fonction de page, cadence, taille de
   page, types exacts du curseur et du rapport, vocabulaires fermés des
   issues et motifs (constantes existantes), issues de mutation établie,
   issues techniques non établies, construction SQL de la sélection
   historique. Fermé : aucun enregistrement public, aucune injection.

2. Borne haute (read_upper_bound) : la construction SQL HISTORIQUE de la
   sélection du parcours (même fonction, mêmes jointures, filtres de statut,
   temporels et d'anomalie, politiques, colonnes d'ordre et collation), sans
   borne inférieure de curseur (after=None), dont l'ORDRE COMPLET est
   inversé (chaque clé en DESC) et la limite remplacée par 1 : la dernière
   position RÉELLE de la sélection (jamais un MAX par composante, qui
   pourrait ne désigner aucune ligne). Horloge PostgreSQL
   (proofs.server_clock), comme la sélection historique. Une lecture vide
   n'atteste jamais la conformité.

3. Comparaison des positions : en Python pour les positions sans chaîne
   (instants timestamptz comparés en absolu, microseconde comprise ; UUID
   comparés comme PostgreSQL, octet par octet = entier big-endian) ; en SQL
   AUTONOME pour ParticipationCursor (user_id : chaîne soumise à la
   collation EFFECTIVE de la colonne, lue au catalogue, jamais l'ordre
   Python), y compris quand les lignes n'existent plus (valeurs typées).

4. Validation des rapports (validate_report) : type exact, sélection,
   compteurs entiers non booléens et non négatifs, examined = somme des
   issues = somme des ventilations, examined <= taille de page, curseur du
   type exact du parcours, sélection échouée sans candidat ni progression,
   absent_unconfirmed sous-compteur cohérent, descendants et résolutions
   cohérents. Une ventilation absente ou incomplète n'est jamais lue comme
   l'absence de motif : rapport invalide.

5. Lecture auxiliaire (read_only) : transaction autonome READ COMMITTED,
   READ ONLY EFFECTIF (vérifié avant toute lecture), PQTRANS_INTRANS,
   lock_timeout 2 s, statement_timeout 5 s, aucun verrou de ligne, terminée
   par ROLLBACK ; échec et lecture partielle distingués d'une lecture vide.

Représentations : aucune position, aucun curseur, aucun identifiant.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import UnaryExpression

from core import _activity_campaign_lifecycle as campaign_boundary
from core import _activity_event_lifecycle as event_boundary
from core import _activity_participation_lifecycle as participation_boundary
from core import _activity_proof_lifecycle as proof_boundary
from core._activity_transactions import _require_effective_transaction, _require_engine
from core.product_analytics import campaign_lifecycle, event_lifecycle, participation_lifecycle, proof_lifecycle, proofs

# --------------------------------------------------------------------------
# Lecture auxiliaire en lecture seule
# --------------------------------------------------------------------------

READ_ONLY_GUARDS = ("SET TRANSACTION ISOLATION LEVEL READ COMMITTED", "SET TRANSACTION READ ONLY",
                    "SET LOCAL lock_timeout = '2s'", "SET LOCAL statement_timeout = '5s'")
ESTABLISHED = "established"
INCOMPLETE = "incomplete"
FAILED = "failed"
_READ_MODE = sa.text("SELECT current_setting('transaction_read_only'), current_setting('transaction_isolation')")


class _NotReadOnly(Exception):
    """La transaction auxiliaire n'est pas effectivement READ ONLY / READ COMMITTED."""


def _require_read_only(db) -> None:
    _require_effective_transaction(db)  # PQTRANS_INTRANS
    if tuple(db.execute(_READ_MODE).one()) != ("on", "read committed"):
        raise _NotReadOnly()


def read_only(engine, work):
    """(statut, valeur) d'une lecture auxiliaire autonome ; jamais
    d'exception. `work(db, sink)` peut déposer dans `sink` (liste) les
    résultats partiels déjà établis : un échec après au moins un dépôt rend
    INCOMPLETE (avec le contenu de sink), sinon FAILED (None)."""
    engine = _require_engine(engine)  # garde-fou historique, jamais affaibli
    sink = []
    try:
        session = Session(bind=engine, autoflush=False, expire_on_commit=False)
    except Exception:  # noqa: BLE001
        return FAILED, None
    try:
        try:
            for guard in READ_ONLY_GUARDS:  # avant toute lecture : options encore modifiables
                session.execute(sa.text(guard))
            _require_read_only(session)
            value = work(session, sink)
        except Exception:  # noqa: BLE001 — jamais une lecture vide présumée
            return (INCOMPLETE, tuple(sink)) if sink else (FAILED, None)
        return ESTABLISHED, value  # lecture entièrement établie : la fin de transaction ne l'invalide pas
    finally:
        try:
            session.rollback()  # lecture seule : rien à valider
        except Exception:  # noqa: BLE001
            pass
        try:
            session.close()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------
# Registre fermé des parcours
# --------------------------------------------------------------------------

CERTIFIED = "certified"
PENDING = "pending"
TERMINATION = "termination"
SESSIONS = "sessions"
PROOF_PURGE = "proof_purge"
CAMPAIGN_PROOF_PURGE = "campaign_proof_purge"
EVENTS = "events"
PARTICIPATIONS = "participations"
CAMPAIGNS = "campaigns"
INTEGRITY = "integrity"
ROUTE_NAMES = (CERTIFIED, PENDING, TERMINATION, SESSIONS, PROOF_PURGE, CAMPAIGN_PROOF_PURGE, EVENTS,
               PARTICIPATIONS, CAMPAIGNS, INTEGRITY)

UNCONFIRMED_COMMIT = "unconfirmed_commit"
MINUTE, HOUR = 60.0, 3600.0

# Catégories de classification (supervision seulement ; le sens métier reste
# celui des frontières).
ESTABLISHED_MUTATION = "established_mutation"
UNCERTAIN = "uncertain"  # issue technique non établie
NOMINAL = "nominal"  # rien à faire, déjà fait, non échu, absent
LEGITIMATE_BLOCK = "legitimate_block"  # dépendance encore présente
DEADLINE_UNESTABLISHED = "deadline_unestablished"
CONCURRENT_CONFLICT = "concurrent_conflict"  # course perdue, écriture conditionnelle non confirmée
IDENTITY_CHANGED = "identity_changed"
DEPENDENCY_CHANGED = "dependency_changed"
RETENTION_ANOMALY = "retention_anomaly"  # document, politique ou échéance de conservation incohérents
CANONICAL_INCOHERENCE = "canonical_incoherence"  # état stocké hors contrat canonique
CLOCK_ANOMALY = "clock_anomaly"  # chronologie stockée ou horloge incohérente (L15)
CAPACITY_LIMIT = "capacity_limit"  # budget de sécurité du contrôle global dépassé (L17), jamais une anomalie
UNCLASSIFIED = "unclassified"
CATEGORIES = (ESTABLISHED_MUTATION, UNCERTAIN, NOMINAL, LEGITIMATE_BLOCK, DEADLINE_UNESTABLISHED, CONCURRENT_CONFLICT,
              IDENTITY_CHANGED, DEPENDENCY_CHANGED, RETENTION_ANOMALY, CANONICAL_INCOHERENCE, CLOCK_ANOMALY,
              CAPACITY_LIMIT, UNCLASSIFIED)
# Anomalies ÉTABLIES (rétention, canonique) et signal chronologique L15 (corruption ou divergence d'horloge
# indiscernables : jamais présenté comme une corruption certaine).
ANOMALY_CATEGORIES = (RETENTION_ANOMALY, CANONICAL_INCOHERENCE, CLOCK_ANOMALY)
ESTABLISHED_ANOMALIES = (RETENTION_ANOMALY, CANONICAL_INCOHERENCE)

_RETENTION_REASONS = frozenset({"retention_incoherent", "policy_incoherent"})
_CANONICAL_REASONS = frozenset({
    "record_incoherent", "schema_unsupported", "attachment_incoherent", "classification_incoherent",
    "attribution_incoherent", "proof_incoherent", "certified_incoherent", "origin_incoherent", "session_incoherent",
    "participation_incoherent", "cohort_incoherent", "seat_incoherent", "resolution_unestablished"})
_BLOCKING_REASONS = frozenset(participation_lifecycle.BLOCKING_REASONS) | frozenset(campaign_lifecycle.BLOCKING_REASONS)
_CONCURRENT_REASONS = frozenset({"operation_conflict", "write_unconfirmed", "delete_unconfirmed"})
_CAPACITY_REASONS = frozenset({"scan_budget_exceeded"})


@dataclass(frozen=True, slots=True)
class Route:
    """Parcours FERMÉ (voir l'en-tête). `boundary` / `function` : frontière
    historique, résolue à l'appel ; `query` : (module, nom) de la
    construction SQL historique de sa sélection ; `cursor_key` : position
    comparable du curseur ; `sql_compare` : comparaison SQL autonome
    obligatoire (chaîne sous collation)."""
    name: str
    boundary: object
    function: str
    cadence: float
    page_size: int
    cursor_type: type
    report_type: type
    selection: str
    outcomes: tuple
    reasons: tuple
    established: tuple
    uncertain: tuple
    query: tuple
    row_to_cursor: object
    cursor_key: object
    sql_compare: bool
    selection_stall: float
    sweep_stall: float
    descendants: tuple = ()
    resolutions: bool = False
    # Issues et motifs RÉELLEMENT possibles du parcours lorsque sa frontière partage un vocabulaire commun entre
    # plusieurs parcours (PR 1) ; vide : tout le vocabulaire du parcours (correctif R1, R1).
    possible: tuple = ()
    possible_reasons: tuple = ()

    def page(self):
        return getattr(self.boundary, self.function)

    def __repr__(self) -> str:
        return f"Route({self.name})"


def _proof_key(cursor):
    return (cursor.position, cursor.proof_id)


pb, eb, sb, cb = proof_boundary, event_boundary, participation_boundary, campaign_boundary
pl, el, sl, cl = proof_lifecycle, event_lifecycle, participation_lifecycle, campaign_lifecycle
_PR1_UNCERTAIN = (pb.UNKNOWN, pb.STILL_PRESENT, (pb.ABSENT, UNCONFIRMED_COMMIT))
_PR2_UNCERTAIN = (eb.UNKNOWN, eb.UNCONFIRMED, eb.STILL_PRESENT, (eb.ABSENT, UNCONFIRMED_COMMIT))
_PR3_FINAL_UNCERTAIN = (sb.UNKNOWN, sb.UNCONFIRMED, sb.STILL_PRESENT, (sb.ABSENT, UNCONFIRMED_COMMIT))
_PR3_PURGE_UNCERTAIN = (sb.UNKNOWN, (sb.ABSENT, UNCONFIRMED_COMMIT))
_PR4_TERM_UNCERTAIN = (cb.UNKNOWN, cb.UNCONFIRMED, cb.STILL_PRESENT, (cb.ABSENT, UNCONFIRMED_COMMIT))
_PR4_PURGE_UNCERTAIN = (cb.UNKNOWN, (cb.ABSENT, UNCONFIRMED_COMMIT))
_COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL = 5 * MINUTE, 15 * MINUTE
# PR 1 : une frontière, un vocabulaire commun, trois parcours aux issues distinctes (_classify, _from_purge).
_PR1_BLOCK_C = (pb.FINALIZED, pb.RESOLVED, pb.ABSENT, pb.NOT_ADMISSIBLE, pb.CONFLICT, pb.UNKNOWN)
_PR1_PENDING = (pb.RESOLVED, pb.ABSENT, pb.NOT_ADMISSIBLE, pb.CONFLICT, pb.UNKNOWN)
_PR1_PURGE = (pb.PURGED, pb.ABSENT, pb.STILL_PRESENT, pb.NOT_ADMISSIBLE, pb.CONFLICT, pb.UNKNOWN)
_PR1_BLOCK_C_REASONS = pb.finalization.FINALIZATION_REASONS  # motifs du bloc C (finalisation, résolution)
_PR1_PURGE_REASONS = pl.PURGE_REASONS + (pb.TECHNICAL_UNCERTAINTY, pb.UNCONFIRMED_COMMIT)

ROUTES = (
    Route(CERTIFIED, pb, "recover_certified_page", 30.0, 5, pl.ProofCursor, pb.PageReport, pl.CERTIFIED_RECOVERY,
          pb.OUTCOMES, pb.OUTCOME_REASONS, (pb.FINALIZED, pb.RESOLVED), _PR1_UNCERTAIN, (pl, "_certified_query"),
          lambda row: pl.ProofCursor(pl.CERTIFIED_RECOVERY, row[1], row[0]), _proof_key, False,
          _COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL, possible=_PR1_BLOCK_C, possible_reasons=_PR1_BLOCK_C_REASONS),
    Route(PENDING, pb, "expire_pending_page", 60.0, 10, pl.ProofCursor, pb.PageReport, pl.PENDING_EXPIRY,
          pb.OUTCOMES, pb.OUTCOME_REASONS, (pb.RESOLVED,), _PR1_UNCERTAIN, (pl, "_pending_query"),
          lambda row: pl.ProofCursor(pl.PENDING_EXPIRY, row[1], row[0]), _proof_key, False,
          _COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL, possible=_PR1_PENDING, possible_reasons=_PR1_BLOCK_C_REASONS),
    Route(TERMINATION, cb, "terminate_campaigns_page", 60.0, 5, cl.TerminationCursor, cb.PageReport,
          cl.CAMPAIGN_TERMINATION, cb.TERMINATION_OUTCOMES, cb.OUTCOME_REASONS, (cb.CLOSED, cb.CANCELLED),
          _PR4_TERM_UNCERTAIN, (cl, "_termination_query"), lambda row: cl.TerminationCursor(row[0], row[1]),
          lambda c: (c.position, c.campaign_id), False, _COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL),
    Route(SESSIONS, sb, "finalize_sessions_page", 60.0, 10, sl.SessionCursor, sb.FinalizationPageReport,
          sl.SESSION_FINALIZATION, sb.FINALIZATION_OUTCOMES, sb.OUTCOME_REASONS, (sb.FINALIZED,),
          _PR3_FINAL_UNCERTAIN, (sl, "_idle_query"), lambda row: sl.SessionCursor(row[0], row[1], row[2]),
          lambda c: (c.campaign_id, c.position, c.session_id), False, _COURANT_SELECTION_STALL,
          _COURANT_SWEEP_STALL),
    Route(PROOF_PURGE, pb, "purge_resolved_page", 60.0, 10, pl.ProofCursor, pb.PageReport, pl.RESOLVED_PURGE,
          pb.OUTCOMES, pb.OUTCOME_REASONS, (pb.PURGED,), _PR1_UNCERTAIN, (pl, "_purge_query"),
          lambda row: pl.ProofCursor(pl.RESOLVED_PURGE, row[1], row[0]), _proof_key, False,
          _COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL, possible=_PR1_PURGE, possible_reasons=_PR1_PURGE_REASONS),
    Route(CAMPAIGN_PROOF_PURGE, cb, "purge_campaign_proofs_page", 60.0, 5, cl.CampaignProofCursor, cb.PageReport,
          cl.CAMPAIGN_PROOF_PURGE, cb.PROOF_PURGE_OUTCOMES, cb.OUTCOME_REASONS, (cb.PURGED, cb.RESOLVED_AND_PURGED),
          _PR4_PURGE_UNCERTAIN, (cl, "_proof_query"), lambda row: cl.CampaignProofCursor(row[0], row[1]),
          lambda c: (c.campaign_id, c.proof_id), False, _COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL,
          resolutions=True),
    Route(EVENTS, eb, "expire_events_page", 60.0, 10, el.ExpiryCursor, eb.ExpiryPageReport, el.EVENT_EXPIRY,
          eb.OUTCOMES, eb.OUTCOME_REASONS, (eb.PRUNED, eb.PURGED), _PR2_UNCERTAIN, (el, "_expiry_query"),
          lambda row: el.ExpiryCursor(row[1], row[0]), lambda c: (c.position, c.event_id), False,
          _COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL),
    Route(PARTICIPATIONS, sb, "purge_participations_page", 60.0, 5, sl.ParticipationCursor, sb.PurgePageReport,
          sl.PARTICIPATION_PURGE, sb.PURGE_OUTCOMES, sb.OUTCOME_REASONS, (sb.PURGED,), _PR3_PURGE_UNCERTAIN,
          (sl, "_purge_query"), lambda row: sl.ParticipationCursor(row[0], row[1]),
          lambda c: (c.campaign_id, c.user_id), True, _COURANT_SELECTION_STALL, _COURANT_SWEEP_STALL,
          descendants=("interactions", "sessions")),
    Route(CAMPAIGNS, cb, "purge_campaigns_page", 300.0, 1, cl.CampaignPurgeCursor, cb.PageReport,
          cl.CAMPAIGN_PURGE, cb.CAMPAIGN_PURGE_OUTCOMES, cb.OUTCOME_REASONS, (cb.PURGED,), _PR4_PURGE_UNCERTAIN,
          (cl, "_purge_query"), lambda row: cl.CampaignPurgeCursor(row[0]), lambda c: (c.campaign_id,), False,
          10 * MINUTE, _COURANT_SWEEP_STALL, descendants=("seats", "cohorts")),
    Route(INTEGRITY, eb, "inspect_events_page", 24 * HOUR, 10, el.IntegrityCursor, eb.IntegrityPageReport,
          el.EVENT_INTEGRITY, eb.INTEGRITY_OUTCOMES, eb.OUTCOME_REASONS, (), (eb.UNKNOWN,),
          (el, "_integrity_query"), lambda row: el.IntegrityCursor(row[0]), lambda c: (c.event_id,), False,
          _COURANT_SELECTION_STALL, 24 * HOUR),
)
ROUTES_BY_NAME = {route.name: route for route in ROUTES}
assert tuple(ROUTES_BY_NAME) == ROUTE_NAMES


def is_uncertain(route: Route, outcome: str, reason) -> bool:
    """Issue technique NON ÉTABLIE (R3) : jamais une mutation, jamais un
    succès ; absent / unconfirmed_commit compté une seule fois."""
    return outcome in route.uncertain or (outcome, reason) in route.uncertain


def _category(route: Route, outcome: str, reason) -> str:
    """NATURE observable du résultat (correctif R1, B3.1), indépendante de
    sa certitude (is_uncertain) : une issue unknown / clock_incoherent reste
    un signal chronologique L15 ; une issue non établie sans motif propre est
    une incertitude technique ; une mutation établie le reste même avec un
    motif technique. Chaque candidat a UNE catégorie (aucun double compte)."""
    if outcome in route.established:
        return ESTABLISHED_MUTATION  # même portant un motif technique (resolved / technical_uncertainty)
    if route.name == INTEGRITY and outcome == eb.INCONSISTENT:
        return CANONICAL_INCOHERENCE
    if reason in _RETENTION_REASONS:
        return RETENTION_ANOMALY
    if reason in _CANONICAL_REASONS:
        return CANONICAL_INCOHERENCE
    if reason == "clock_incoherent":
        return CLOCK_ANOMALY  # corruption ou divergence d'horloge indiscernables (L15)
    if reason in _BLOCKING_REASONS:
        return LEGITIMATE_BLOCK
    if reason == "deadline_unestablished":
        return DEADLINE_UNESTABLISHED  # campagne planned : échéance légitimement non applicable (PR 3, PR 4)
    if reason == "identity_changed":
        return IDENTITY_CHANGED
    if reason == "dependency_changed":
        return DEPENDENCY_CHANGED
    if reason in _CONCURRENT_REASONS:
        return CONCURRENT_CONFLICT
    if reason in _CAPACITY_REASONS:
        return CAPACITY_LIMIT  # lecture globale interrompue sans conclusion (L17)
    if is_uncertain(route, outcome, reason):
        return UNCERTAIN
    if outcome == "conflict":
        return CONCURRENT_CONFLICT
    return NOMINAL


def _table(route: Route) -> dict:
    """Table EXPLICITE (issue, motif) -> catégorie, construite à partir des
    constantes fermées du parcours (produit complet issues x motifs)."""
    return {(outcome, reason): _category(route, outcome, reason)
            for outcome in route.outcomes for reason in (None,) + tuple(route.reasons)}


CLASSIFICATION = {route.name: _table(route) for route in ROUTES}


def classify(route: Route, outcome: str, reason) -> str:
    return CLASSIFICATION[route.name].get((outcome, reason), UNCLASSIFIED)


# --------------------------------------------------------------------------
# Bornes hautes
# --------------------------------------------------------------------------

BOUND_ESTABLISHED = "bound_established"
BOUND_EMPTY = "bound_empty"
BOUND_FAILED = "bound_failed"
BOUND_INCOHERENT = "bound_incoherent"


@dataclass(frozen=True, slots=True, repr=False)
class BoundRead:
    """Issue d'une lecture de borne haute : outcome (vocabulaire fermé) ;
    bound : curseur du type exact du parcours (privé). repr sans position."""
    outcome: str
    bound: object = None

    def __repr__(self) -> str:
        return f"BoundRead({self.outcome})"


class _OrderUnsupported(Exception):
    """L'ordre de la sélection historique n'est pas une suite de colonnes ASC."""


def reversed_selection(route: Route, now: datetime):
    """Sélection historique du parcours, sans borne de curseur, ordre COMPLET
    inversé, limitée à une ligne."""
    module, name = route.query
    statement = getattr(module, name)(now, 1, None)
    clauses = tuple(statement._order_by_clauses)
    if not clauses or any(isinstance(clause, UnaryExpression) for clause in clauses):
        raise _OrderUnsupported()  # jamais une inversion partielle ou présumée
    if statement._offset_clause is not None:
        raise _OrderUnsupported()
    return statement.order_by(None).limit(None).order_by(*(clause.desc() for clause in clauses)).limit(1)


def _validated(route: Route, cursor):
    """Curseur validé par le validateur HISTORIQUE du parcours (types exacts,
    fuseau, identifiants)."""
    if route.cursor_type is pl.ProofCursor:
        return pl._require_cursor(cursor, route.selection)
    if route.cursor_type in (el.ExpiryCursor, el.IntegrityCursor):
        return el._require_cursor(cursor, route.cursor_type)
    if route.cursor_type in (sl.SessionCursor, sl.ParticipationCursor):
        return sl._require_cursor(cursor, route.cursor_type)
    return cl._require_cursor(cursor, route.cursor_type)


def read_upper_bound(engine, route: Route) -> BoundRead:
    """UNE unité autonome de lecture seule (voir l'en-tête, § 2)."""
    def work(db, sink):
        now = proofs.server_clock(db)  # horloge PostgreSQL ; jamais fournie par l'appelant
        return db.execute(reversed_selection(route, now)).all()
    status, rows = read_only(engine, work)
    if status != ESTABLISHED:
        return BoundRead(BOUND_FAILED)
    if not rows:
        return BoundRead(BOUND_EMPTY)
    try:
        bound = _validated(route, route.row_to_cursor(tuple(rows[0])))
    except Exception:  # noqa: BLE001 — position incohérente : refus prudent
        return BoundRead(BOUND_INCOHERENT)
    if bound is None:
        return BoundRead(BOUND_INCOHERENT)
    return BoundRead(BOUND_ESTABLISHED, bound)


# --------------------------------------------------------------------------
# Comparaison des positions
# --------------------------------------------------------------------------

def _normalized(value):
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("instant sans fuseau")
        return value.astimezone(timezone.utc)
    if type(value) is uuid.UUID:
        return value  # ordre PostgreSQL (memcmp des 16 octets) = ordre de l'entier big-endian
    raise TypeError("composante non comparable en Python")


def python_key(route: Route, cursor) -> tuple:
    """Position comparable en Python (parcours sans chaîne seulement)."""
    if route.sql_compare:
        raise TypeError("comparaison SQL obligatoire pour ce parcours")
    return tuple(_normalized(value) for value in route.cursor_key(cursor))


COMPARED = "compared"
COMPARISON_FAILED = "comparison_failed"


@dataclass(frozen=True, slots=True)
class Comparison:
    """Issue d'une comparaison : progressed (proposé > précédent, ou aucun
    précédent), reached (proposé >= borne haute). Aucune position."""
    outcome: str
    progressed: bool | None = None
    reached: bool | None = None


def compare_in_python(route: Route, proposed, previous, bound) -> Comparison:
    key = python_key(route, proposed)
    progressed = previous is None or key > python_key(route, previous)
    return Comparison(COMPARED, progressed, key >= python_key(route, bound))


# Colonnes SQL des positions comparées en SQL : (table, colonnes dans l'ordre
# de la position). Seul ParticipationCursor (clé primaire des participations).
PARTICIPATION_POSITION = ("product_campaign_participants", ("campaign_id", "user_id"))

_COLUMN_TYPES = sa.text("""
SELECT a.attname, format_type(a.atttypid, a.atttypmod), cn.nspname, c.collname
  FROM pg_attribute a LEFT JOIN pg_collation c ON c.oid = a.attcollation
  LEFT JOIN pg_namespace cn ON cn.oid = c.collnamespace
 WHERE a.attrelid = to_regclass(:table) AND a.attname = ANY(:columns) AND a.attnum > 0 AND NOT a.attisdropped
""")


def _typed_row(db, prefix: str, columns: tuple, catalog: dict) -> str:
    """ROW(...) de valeurs liées, typées et soumises à la collation EFFECTIVE
    de chaque colonne (catalogue), jamais l'ordre Python."""
    quote = db.get_bind().dialect.identifier_preparer.quote
    parts = []
    for index, column in enumerate(columns):
        type_name, namespace, collation = catalog[column]
        expression = f"CAST(:{prefix}{index} AS {type_name})"
        if collation is not None:
            expression += f" COLLATE {quote(namespace)}.{quote(collation)}"
        parts.append(expression)
    return "ROW(" + ", ".join(parts) + ")"


def sql_compare_positions(db, position: tuple, proposed: tuple, previous: tuple | None, bound: tuple) -> tuple:
    """(progressed, reached) calculés par PostgreSQL ; les positions sont des
    valeurs, jamais des lignes (une position disparue reste comparable)."""
    table, columns = position
    catalog = {name: (type_name, namespace, collation) for name, type_name, namespace, collation in
               db.execute(_COLUMN_TYPES, {"table": table, "columns": list(columns)}).all()}
    if set(catalog) != set(columns):
        raise LookupError("colonnes de position introuvables")
    values = {}
    for prefix, row in (("p", proposed), ("q", previous), ("b", bound)):
        if row is not None:
            values.update({f"{prefix}{index}": value for index, value in enumerate(row)})
    proposed_sql = _typed_row(db, "p", columns, catalog)
    progressed_sql = "true" if previous is None else f"{proposed_sql} > {_typed_row(db, 'q', columns, catalog)}"
    statement = sa.text(f"SELECT {progressed_sql}, {proposed_sql} >= {_typed_row(db, 'b', columns, catalog)}")
    progressed, reached = db.execute(statement, values).one()
    if type(progressed) is not bool or type(reached) is not bool:
        raise ValueError("comparaison non établie")
    return progressed, reached


def compare_in_sql(engine, route: Route, proposed, previous, bound) -> Comparison:
    """UNE unité autonome de lecture seule (budget) ; aucune ligne lue."""
    if not route.sql_compare:
        raise TypeError("comparaison Python établie pour ce parcours")

    def work(db, sink):
        return sql_compare_positions(db, PARTICIPATION_POSITION, route.cursor_key(proposed),
                                     None if previous is None else route.cursor_key(previous),
                                     route.cursor_key(bound))
    status, value = read_only(engine, work)
    if status != ESTABLISHED:
        return Comparison(COMPARISON_FAILED)
    return Comparison(COMPARED, *value)


# --------------------------------------------------------------------------
# Validation des rapports de page
# --------------------------------------------------------------------------

class InvalidReport(Exception):
    """Rapport hors contrat (motif fermé dans args[0], aucun contenu)."""


def _count(value, field: str) -> int:
    if type(value) is not int or value < 0:  # bool exclu (type exact)
        raise InvalidReport(f"compteur {field}")
    return value


def _cursor_ok(route: Route, cursor) -> bool:
    if cursor is None:
        return True
    try:
        return _validated(route, cursor) is cursor
    except Exception:  # noqa: BLE001
        return False


@dataclass(frozen=True, slots=True, repr=False)
class PageFacts:
    """Faits validés d'une page (agrégés, sans identifiant) : compteurs par
    issue, ventilation, mutations établies, issues non établies, catégories,
    descendants, résolutions ; next_cursor (privé)."""
    selected: bool
    examined: int
    counts: tuple
    reason_counts: tuple
    established: int
    uncertain: int
    categories: tuple
    descendants: tuple
    resolutions: tuple
    next_cursor: object

    def __repr__(self) -> str:
        return (f"PageFacts(selected={self.selected} examined={self.examined} established={self.established} "
                f"uncertain={self.uncertain})")


# Sous-compteurs OBLIGATOIRES par type de rapport (jamais None : correctif R1, R1).
_REQUIRED_SUBCOUNTERS = {
    pb.PageReport: ("absent_unconfirmed",),
    eb.ExpiryPageReport: ("absent_unconfirmed",),
    eb.IntegrityPageReport: (),
    sb.FinalizationPageReport: ("absent_unconfirmed",),
    sb.PurgePageReport: ("absent_unconfirmed", "interactions", "sessions"),
    cb.PageReport: ("absent_unconfirmed", "seats", "cohorts"),
}


def _raw_counts(report) -> tuple:
    """Compteurs BRUTS dans l'ordre du rapport, avant toute conversion en
    dictionnaire (qui masquerait un doublon). cb.PageReport : champ counts lu
    DIRECTEMENT et validé, y compris None (correctif R2, B2-R2 : jamais le
    repli counters(), dont dict(None) lèverait TypeError hors InvalidReport) ;
    autres types : champs entiers fixes de la dataclass (counters() sans
    conversion)."""
    if type(report) is not cb.PageReport:
        return tuple(report.counters().items())
    raw = object.__getattribute__(report, "counts")  # champ réel, jamais le __getattr__ des issues
    if type(raw) is not tuple or any(type(entry) is not tuple or len(entry) != 2 for entry in raw):
        raise InvalidReport("compteurs_bruts")
    return raw


def validate_report(route: Route, report, *, page_size: int) -> PageFacts:
    """Faits d'un rapport VALIDE du parcours, ou InvalidReport (voir l'en-tête,
    § 4 ; invariants complétés par le correctif R1). Aucune requête SQL."""
    if type(report) is not route.report_type:
        raise InvalidReport("type")
    if type(report.selection) is not str or report.selection != route.selection:
        raise InvalidReport("selection")  # type EXACT avant toute comparaison (correctif R3, B1-R3)
    if type(report.selected) is not bool:
        raise InvalidReport("selected")
    raw = _raw_counts(report)
    if any(type(outcome) is not str for outcome, _ in raw):
        raise InvalidReport("vocabulaire")  # type EXACT avant toute comparaison ou clé de dictionnaire
    if tuple(outcome for outcome, _ in raw) != tuple(route.outcomes):
        raise InvalidReport("vocabulaire")  # ordre exact, aucun doublon, aucune issue manquante
    counts = {outcome: _count(value, outcome) for outcome, value in raw}
    if route.possible and any(value for outcome, value in counts.items() if outcome not in route.possible):
        raise InvalidReport("issue_impossible")  # vocabulaire commun de la frontière, issue étrangère au parcours
    examined = _count(report.examined, "examined")
    if examined != sum(counts.values()) or examined > page_size:
        raise InvalidReport("examined")
    if not report.selected and (examined != 0 or report.next_cursor is not None):
        raise InvalidReport("selection_echouee")
    if report.selected and (report.next_cursor is not None) != (examined == page_size):
        # Frontière historique : curseur si et seulement si la sélection a atteint exactement la limite.
        raise InvalidReport("curseur_page")
    if not _cursor_ok(route, report.next_cursor):
        raise InvalidReport("curseur")
    for field in _REQUIRED_SUBCOUNTERS[route.report_type]:
        _count(getattr(report, field, None), field)  # None ou absent : rapport invalide
    breakdown = report.reason_counts
    if type(breakdown) is not tuple:
        raise InvalidReport("ventilation")
    per_outcome, seen = dict.fromkeys(route.outcomes, 0), set()
    for entry in breakdown:
        if type(entry) is not tuple or len(entry) != 3:
            raise InvalidReport("ventilation")
        outcome, reason, value = entry
        if type(outcome) is not str or (reason is not None and type(reason) is not str):
            raise InvalidReport("ventilation_type")  # type EXACT avant tout hachage ou vocabulaire (B1-R3)
        if outcome not in per_outcome or (reason is not None and reason not in route.reasons):
            raise InvalidReport("ventilation_vocabulaire")
        if reason is not None and route.possible_reasons and reason not in route.possible_reasons:
            raise InvalidReport("motif_impossible")
        if (outcome, reason) in seen or _count(value, "ventilation") == 0:
            raise InvalidReport("ventilation_doublon")
        seen.add((outcome, reason))
        per_outcome[outcome] += value
    if per_outcome != counts:
        raise InvalidReport("ventilation_incomplete")  # jamais lue comme l'absence de motif
    pairs = {(outcome, reason): value for outcome, reason, value in breakdown}
    if "absent_unconfirmed" in _REQUIRED_SUBCOUNTERS[route.report_type]:
        absent_unconfirmed = report.absent_unconfirmed
        if absent_unconfirmed > counts.get("absent", 0) or \
                absent_unconfirmed != pairs.get(("absent", UNCONFIRMED_COMMIT), 0):
            raise InvalidReport("absent_unconfirmed")
    descendants = []
    for field in ("interactions", "sessions", "seats", "cohorts"):
        if field not in _REQUIRED_SUBCOUNTERS[route.report_type]:
            continue
        value = getattr(report, field)
        if field not in route.descendants and value != 0:
            raise InvalidReport("descendants")
        if field in route.descendants:
            if counts.get("purged", 0) == 0 and value != 0:
                raise InvalidReport("descendants")
            descendants.append((field, value))
    resolutions = getattr(report, "resolution_counts", ())
    if type(resolutions) is not tuple:
        raise InvalidReport("resolutions")
    if resolutions and not route.resolutions:
        raise InvalidReport("resolutions")
    if route.resolutions:
        total, seen_resolutions = 0, set()
        for entry in resolutions:
            if type(entry) is not tuple or len(entry) != 3 or type(entry[0]) is not str or \
                    type(entry[1]) is not str or entry[:2] not in cl.ADMITTED_RESOLUTIONS:
                raise InvalidReport("resolutions")  # types EXACTS avant le vocabulaire fermé (B1-R3)
            if entry[:2] in seen_resolutions or _count(entry[2], "resolution") == 0:
                raise InvalidReport("resolutions_doublon")  # sans doublon, compteurs strictement positifs
            seen_resolutions.add(entry[:2])
            total += entry[2]
        if total != counts.get(cb.RESOLVED_AND_PURGED, 0):
            raise InvalidReport("resolutions")
    established = sum(counts[o] for o in route.established)
    uncertain = sum(value for (outcome, reason), value in pairs.items() if is_uncertain(route, outcome, reason))
    categories = {}
    for (outcome, reason), value in pairs.items():
        category = classify(route, outcome, reason)
        categories[category] = categories.get(category, 0) + value
    return PageFacts(report.selected, examined, tuple(counts.items()), tuple(breakdown), established, uncertain,
                     tuple(sorted(categories.items())), tuple(descendants), resolutions, report.next_cursor)
