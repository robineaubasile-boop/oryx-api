"""Garde temporelle privée des nouvelles acquisitions analytiques
(V0-T08/A2 : gardes temporelles et refus des effets tardifs) — DORMANTE.

Module PUR : valeurs immuables, prédicats et contrôle temporel commun, refus
fermé typé. AUCUNE instruction SQL, aucune DML, aucun verrou, aucune
transaction, aucun réseau, aucune horloge locale ou fournie par un client,
aucun accès global à G / M / W, aucune entrée autonome. Il ne décide jamais
seul d'un effet : ses appelants nominatifs (registre des preuves, visites,
pont B) lui soumettent des faits ORIGINAUX capturés sous verrous et des
instants PostgreSQL (clock_timestamp()) qu'ils ont lus eux-mêmes.

Contrat (spécification locale A2 V1.1, R02 / R04) :

- Instants : datetime avec fuseau, ramenées en UTC, précision microseconde,
  jamais arrondies, jamais corrigées, jamais max() pour masquer un recul.
  Une valeur absente, naïve ou d'un autre type n'est jamais une heure : refus
  fermé (_TemporalRefused).
- Bornes (_Bound), évaluées à t0 puis à t1 sur les MÊMES faits originaux :
  * UPPER : borne haute d'acquisition, STRICTEMENT exclusive (t < borne ;
    l'égalité refuse) ; motif fermé fourni par l'appelant ;
  * LOWER : borne basse inclusive (borne <= t) : J0, expiration due ;
  * ANCHOR : fait historique qui doit précéder l'instant de décision
    (borne <= t) ; sa violation n'est pas un refus métier mais une
    chronologie incohérente (recul observé, activation future) : refus
    fermé, jamais un rattrapage.
- t0 : une bonne lecture après toutes les acquisitions ; t1 : dernière
  lecture, après les écritures, flush, RELEASE des SAVEPOINT et contrôle de
  l'image. t1 >= t0 exigé ; une progression de t1 ne répare jamais un t0
  invalide ; une borne franchie à t1 annule TOUTE l'unité (jamais une
  conversion en autre branche, en rejet ou en règlement).
- Visite (A0) : la branche est choisie à t0 sur les dates ORIGINALES
  (idle_expires_at d'origine) ; la nouvelle échéance écrite par une
  prolongation n'est jamais une borne d'admissibilité à t1.
- Port final (R04) : le profil local est explicitement DORMANT et ne
  produit AUCUN permis d'acquisition. L'interface de composition future
  (G / W) est EXPLICITEMENT NON UTILISABLE tant que ses preuves qualifiées
  n'existent pas (audit PR #262, B04) : _final_port la refuse toujours. Une
  simulation PURE et séparée (_simulate_composition) vérifie la majoration
  conservatrice AF3 W_upper(m) = w + rho * (m - m0) + epsilon sur des
  paramètres EXPLICITEMENT fournis ; son résultat n'est jamais une autorité.
  Aucune valeur par défaut permissive, aucun booléen libre, aucun repli
  vers le profil dormant. Ce module n'implémente ni G, ni W, ni M, n'invente
  aucun seuil (rho, epsilon, budgets, époques : lots futurs et Q0) et ne
  présente jamais une horloge monotone locale comme une qualification
  indépendante.

Modèle de confiance : deux lectures PostgreSQL ne détectent ni un recul
caché ni un saut en avant arbitraire (AF3, D1 / B1 / E1 / Q3) ; la garde
porte sur le dernier point de décision observable, jamais sur la date
physique ni sur l'accusé de réception du COMMIT.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


class _TemporalRefused(Exception):
    """Refus d'admissibilité temporelle (ou de la garde finale qui le porte :
    chronologie, horloge, image produite). JAMAIS une perte de propriété
    transactionnelle (refus de propriété A1, _NotOwned) : le pont B le
    reconnaît nominativement, annule l'unité ENTIÈRE et n'autorise aucun
    règlement. `reason` : motif fermé fourni par l'appelant ou l'un des
    motifs internes ci-dessous ; `point` : où le refus est survenu. Aucun
    identifiant, aucune date dans le message."""

    def __init__(self, reason: str, point: str):
        super().__init__("garde temporelle refusée")
        self.reason, self.point = reason, point


# Motifs internes (fermés) ; les motifs métier sont ceux des appelants.
CLOCK_UNAVAILABLE = "clock_unavailable"  # lecture PostgreSQL impossible, NULL, naïve ou d'un autre type
CLOCK_REGRESSION = "clock_regression"  # t1 < t0 observé
CHRONOLOGY = "chronology"  # fait historique postérieur à l'instant de décision, dates d'origine incohérentes
IMAGE = "image"  # image produite différente de l'image attendue (contrôle avant t1)
COMPOSITION = "composition"  # port final de composition refusé (contexte absent, incohérent ou expiré)
MAINTENANCE_TIME = "maintenance_time"  # temps M non qualifié (interface seulement)
INTERNAL_REASONS = (CLOCK_UNAVAILABLE, CLOCK_REGRESSION, CHRONOLOGY, IMAGE, COMPOSITION, MAINTENANCE_TIME)

# Points de refus.
T0, T1, PREPARE, PORT = "t0", "t1", "prepare", "port"

# Nature d'une borne.
UPPER, LOWER, ANCHOR = "upper", "lower", "anchor"

# Branches de la touche A0 (W16, chemin privé).
VISIT_ABSENT, VISIT_CONTINUE, VISIT_EXPIRED = "absent", "continue", "expired"
VISIT_BRANCHES = (VISIT_ABSENT, VISIT_CONTINUE, VISIT_EXPIRED)


def _instant(value, point: str = T0) -> datetime:
    """Instant PostgreSQL établi : datetime consciente du fuseau, ramenée en
    UTC sans arrondi. Toute autre valeur : refus fermé."""
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise _TemporalRefused(CLOCK_UNAVAILABLE, point)
    return value.astimezone(timezone.utc)


def _fact(value, *, required: bool) -> datetime | None:
    """Date ORIGINALE capturée : None seulement si le modèle l'autorise
    (required=False) ; jamais une valeur naïve ou d'un autre type."""
    if value is None:
        if required:
            raise _TemporalRefused(CHRONOLOGY, PREPARE)
        return None
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise _TemporalRefused(CHRONOLOGY, PREPARE)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class _Bound:
    """Borne nominative sur un fait ORIGINAL (voir l'en-tête). `at` est une
    date UTC consciente ; `reason` : motif fermé du refus (UPPER / LOWER),
    CHRONOLOGY pour un ANCHOR."""
    name: str
    kind: str
    at: datetime
    reason: str

    def __post_init__(self):
        if self.kind not in (UPPER, LOWER, ANCHOR) or type(self.name) is not str or type(self.reason) is not str:
            raise _TemporalRefused(CHRONOLOGY, PREPARE)
        object.__setattr__(self, "at", _fact(self.at, required=True))

    def holds(self, instant: datetime) -> bool:
        if self.kind == UPPER:
            return instant < self.at  # l'égalité refuse
        return self.at <= instant  # LOWER, ANCHOR : inclusifs


def _bounds(*bounds) -> tuple:
    if not all(type(bound) is _Bound for bound in bounds):
        raise _TemporalRefused(CHRONOLOGY, PREPARE)
    return tuple(bounds)


def _decide(bounds: tuple, t0) -> str | None:
    """Décision à t0 : None si toutes les bornes tiennent ; sinon le motif
    de la PREMIÈRE borne métier violée (ordre fourni). Un ANCHOR violé
    (recul, activation future) lève un refus fermé, jamais un motif."""
    t0 = _instant(t0, T0)
    for bound in _bounds(*bounds):
        if not bound.holds(t0):
            if bound.kind == ANCHOR:
                raise _TemporalRefused(CHRONOLOGY, T0)
            return bound.reason
    return None


def _confirm(bounds: tuple, t0, t1) -> None:
    """Contrôle final à t1 sur les MÊMES faits originaux que t0. t1 >= t0 ;
    toute borne violée (y compris une borne haute atteinte entre t0 et t1)
    lève _TemporalRefused : l'unité entière est annulée."""
    t0, t1 = _instant(t0, T0), _instant(t1, T1)
    if t1 < t0:
        raise _TemporalRefused(CLOCK_REGRESSION, T1)
    for bound in _bounds(*bounds):
        if not bound.holds(t0):
            raise _TemporalRefused(CHRONOLOGY, T0)  # jamais réparé par t1
        if not bound.holds(t1):
            raise _TemporalRefused(CHRONOLOGY if bound.kind == ANCHOR else bound.reason, T1)


# --------------------------------------------------------------------------
# Visite (A0) : faits originaux et choix de branche à t0
# --------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _VisitFacts:
    """Visite OUVERTE de l'environnement, capturée sous K(env) et V FOR UPDATE
    (exists=False : absence établie sous K). Valeurs seulement, aucune
    référence ORM."""
    exists: bool
    id: object = None
    opened_at: datetime | None = None
    last_activity_at: datetime | None = None
    idle_expires_at: datetime | None = None
    finalized_at: datetime | None = None
    end_reason: str | None = None

    def __post_init__(self):
        if type(self.exists) is not bool:
            raise _TemporalRefused(CHRONOLOGY, PREPARE)
        for name in ("opened_at", "last_activity_at", "idle_expires_at"):
            object.__setattr__(self, name, _fact(getattr(self, name), required=self.exists))
        object.__setattr__(self, "finalized_at", _fact(self.finalized_at, required=False))


def _visit_branch(visit: _VisitFacts, t0, inactivity: timedelta) -> tuple:
    """(branche, bornes propres) décidées à t0 sur les dates ORIGINALES.

    - absente : aucune borne propre ;
    - continuable : opened <= last <= t0 < idle_origine ; bornes ANCHOR(last)
      et UPPER(idle_origine) — la nouvelle échéance n'est JAMAIS une borne ;
    - expirée : t0 >= idle_origine ; bornes ANCHOR(last) et LOWER(idle_origine)
      (borne basse, jamais haute).

    Dates d'origine incohérentes (ouverte mais finalisée, opened > last,
    idle != last + inactivité) ou last > t0 (recul observé, même si le CHECK
    last >= opened reste vrai) : refus fermé."""
    t0 = _instant(t0, T0)
    if type(visit) is not _VisitFacts or type(inactivity) is not timedelta or inactivity <= timedelta(0):
        raise _TemporalRefused(CHRONOLOGY, T0)
    if not visit.exists:
        return VISIT_ABSENT, ()
    if (visit.id is None or visit.finalized_at is not None or visit.end_reason is not None
            or visit.opened_at > visit.last_activity_at
            or visit.idle_expires_at != visit.last_activity_at + inactivity):
        raise _TemporalRefused(CHRONOLOGY, T0)
    anchor = _Bound("visit_last_activity_at", ANCHOR, visit.last_activity_at, CHRONOLOGY)
    if anchor.at > t0:
        raise _TemporalRefused(CHRONOLOGY, T0)
    if t0 < visit.idle_expires_at:
        return VISIT_CONTINUE, (anchor, _Bound("visit_idle_expires_at", UPPER, visit.idle_expires_at, CHRONOLOGY))
    return VISIT_EXPIRED, (anchor, _Bound("visit_idle_expires_at", LOWER, visit.idle_expires_at, CHRONOLOGY))


# --------------------------------------------------------------------------
# Port final (R04) : profil local DORMANT, interface de composition future
# --------------------------------------------------------------------------

class _Dormant:
    """Profil local explicite : prédicats PostgreSQL locaux sur le pont
    dormant. Ne produit AUCUN permis d'acquisition ; jamais un repli de la
    composition."""
    __slots__ = ()

    def __repr__(self) -> str:
        return "_Dormant()"


DORMANT = _Dormant()


class _SyntheticEvidence:
    """Marqueur EXPLICITEMENT synthétique de « preuve de composition »,
    réservé à la simulation (_simulate_composition). Ce n'est jamais une
    preuve qualifiée (B1 / D1 / B2 / B3 / B4, Q0) : aucun port ne
    l'accepte comme autorité."""
    __slots__ = ()

    def __repr__(self) -> str:
        return "_SyntheticEvidence()"


SYNTHETIC_EVIDENCE = _SyntheticEvidence()


@dataclass(frozen=True, slots=True)
class _CompositionContext:
    """Contexte d'autorité de la FUTURE composition G / W (B1 / D1 / B2 /
    B3 / B4, Q0), capturé AVANT toute attente et jamais rafraîchi pendant le
    travail en vol. Tous les champs sont requis (aucun défaut) ; ce lot n'en
    construit aucun en production et n'en dérive aucune valeur.

    identity / epoch / generation / scope / confirmed_ref : identité du
    permis capturé ; healthy : santé / capacité constatée (booléen exact) ;
    cutoff : cutoff W ORIGINAL (borne haute stricte) ; w_anchor : borne
    haute w du temps réel établie par le challenge W, ancrée sur m0 (instant
    monotone AVANT l'envoi du challenge, jamais m1 à réception) ; m0 et
    budget : budget monotone (secondes) ; rho / epsilon : paramètres de la
    majoration CONSERVATRICE AF3 W_upper(m) = w + rho * (m - m0) + epsilon,
    FOURNIS explicitement (leurs valeurs qualifiées relèvent des lots futurs
    et de Q0 : jamais présumées ici, ni rho = 1 ni epsilon = 0 par défaut) ;
    corridor_low / corridor_high : corridor admissible des instants
    PostgreSQL (borne haute stricte) ; evidence : preuve de composition
    (aucune preuve qualifiée n'existe dans ce lot)."""
    identity: object
    epoch: int
    generation: int
    scope: object
    confirmed_ref: object
    healthy: bool
    cutoff: datetime
    w_anchor: datetime
    m0: float
    budget: float
    rho: float
    epsilon: timedelta
    corridor_low: datetime
    corridor_high: datetime
    evidence: object


def _final_port(profile, *, t0, t1) -> None:
    """Port final, APRÈS la dernière lecture PostgreSQL (t1), sans I/O ni SQL
    supplémentaires ; retourne immédiatement vers les scellés A1.

    - DORMANT (seul profil local) : aucun permis produit (retour None) ;
      seules les bornes locales déjà contrôlées s'appliquent ; le profil
      dormant n'autorise JAMAIS une composition active ;
    - _CompositionContext : interface EXPLICITEMENT NON UTILISABLE dans ce
      lot (audit PR #262, B04) : aucune preuve qualifiée de composition
      n'existe (rho, epsilon, budgets, continuité d'époque : lots futurs et
      Q0) ; refus, même si la simulation synthétique l'accepterait ;
    - toute autre valeur (None, booléen, résultat de simulation, objet
      libre) : refus, jamais un repli vers DORMANT."""
    _instant(t0, T0)
    _instant(t1, T1)
    if profile is DORMANT:
        return None
    raise _TemporalRefused(COMPOSITION, PORT)


def _finite(value) -> bool:
    return type(value) is float and value == value and value not in (float("inf"), float("-inf"))


class _Simulation:
    """Résultat d'une simulation synthétique acceptée : JAMAIS un permis, une
    autorité ni un profil (refusé par _final_port)."""
    __slots__ = ()

    def __repr__(self) -> str:
        return "_Simulation(<synthetic>)"


SIMULATED = _Simulation()


def _simulate_composition(ctx, *, t0, t1, m1, observed) -> _Simulation:
    """Contrôle synthétique PUR de la composition future, sur des bornes
    CONSERVATRICES explicitement fournies (AF3) :

        W_upper(m1) = w_anchor + rho * (m1 - m0) + epsilon  <  cutoff

    avec 0 <= m1 - m0 < budget, rho fini >= 1 (une majoration de rapport
    inférieur à 1 n'est pas établie localement), epsilon >= 0, t1 < cutoff,
    corridor_low <= t0 <= t1 < corridor_high, identité / époque /
    génération observées au port égales à celles capturées, preuve de
    composition présente (seul le marqueur synthétique est reconnu ici).
    Toute absence, égalité au cutoff, expiration ou incohérence refuse.
    Rend SIMULATED, jamais une autorité utilisable."""
    t0, t1 = _instant(t0, T0), _instant(t1, T1)
    if type(ctx) is not _CompositionContext:
        raise _TemporalRefused(COMPOSITION, PORT)  # dont DORMANT : jamais une composition active
    try:
        if type(ctx.evidence) is not _SyntheticEvidence:
            raise _TemporalRefused(COMPOSITION, PORT)  # preuve de composition indisponible
        valid = (type(ctx.epoch) is int and type(ctx.generation) is int and ctx.identity is not None
                 and ctx.scope is not None and ctx.confirmed_ref is not None and ctx.healthy is True
                 and _finite(ctx.m0) and _finite(ctx.budget) and _finite(m1) and ctx.budget > 0.0
                 and _finite(ctx.rho) and ctx.rho >= 1.0
                 and type(ctx.epsilon) is timedelta and ctx.epsilon >= timedelta(0))
        if not valid:
            raise _TemporalRefused(COMPOSITION, PORT)
        if (type(observed) is not tuple or len(observed) != 3
                or observed != (ctx.identity, ctx.epoch, ctx.generation)
                or type(observed[1]) is not int or type(observed[2]) is not int):
            raise _TemporalRefused(COMPOSITION, PORT)  # identité / époque / génération incompatibles
        instants = (ctx.cutoff, ctx.w_anchor, ctx.corridor_low, ctx.corridor_high)
        if not all(type(v) is datetime and v.tzinfo is not None and v.utcoffset() is not None for v in instants):
            raise _TemporalRefused(COMPOSITION, PORT)  # contexte incohérent : jamais une heure présumée
        cutoff, anchor, low, high = (_instant(v, PORT) for v in instants)
        elapsed = m1 - ctx.m0
        if not (0.0 <= elapsed < ctx.budget):
            raise _TemporalRefused(COMPOSITION, PORT)
        w_upper = anchor + timedelta(seconds=ctx.rho * elapsed) + ctx.epsilon
        if not (w_upper < cutoff and low <= t0 <= t1 < high and t1 < cutoff):
            raise _TemporalRefused(COMPOSITION, PORT)
    except _TemporalRefused:
        raise
    except Exception:  # noqa: BLE001 — contrôle impossible (débordement, valeur illisible) : refus
        raise _TemporalRefused(COMPOSITION, PORT) from None
    return SIMULATED


@dataclass(frozen=True, slots=True)
class _MaintenanceTime:
    """Interface du temps M, INDÉPENDANT du bail G (AF3-Q18 à Q20, B5 / D1 /
    E1 / Q3) : instant et preuve de qualification fournis par le futur
    mandat M. Aucune construction en production dans ce lot ; la
    maintenance historique (2C) n'en dépend pas et reste inchangée."""
    instant: datetime
    epoch: int
    qualified_by: object


def _maintenance_instant(evidence) -> datetime:
    """Instant M établi, ou refus fermé (temps M indémontrable : aucune
    mutation dépendante du temps). Jamais dérivé du profil local."""
    if type(evidence) is not _MaintenanceTime or type(evidence.epoch) is not int or evidence.qualified_by is None:
        raise _TemporalRefused(MAINTENANCE_TIME, PORT)
    return _instant(evidence.instant, PORT)
