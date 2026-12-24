"""Application personnelle ISOLÉE (R1 PR 5, R1 PR 6, R1 PR 7, R1 PR 8) — tests seulement.

build_isolated_personal_app construit une application FastAPI NEUVE qui ne
contient que GET /api/v2/me, PUT /api/v2/me/level, les cinq routes
/api/v2/me/portfolio de R1 PR 7 et les trois lectures de R1 PR 8 (GET
/api/v2/me/analysis-overview, GET /api/v2/me/theses, GET
/api/v2/me/theses/{thesis_id}). Elle n'est importée
par aucun module applicatif : api.py reste sans ces routes, quelles que
soient les variables d'environnement (tests/test_authz_f2_dormancy.py). La
composition qui la réunit aux routes /api/auth/f2/* de PR 3 / PR 4
n'existe que dans les tests (tests/authz_f2_support.py).

Tout est injecté et validé strictement ; rien n'est lu dans
l'environnement : engine (PostgreSQL), keyring (le trousseau F2 du moteur
qui a émis les sessions), allowed_origins (https exactes), csrf_keyring
(R1 PR 6 : trousseau CSRF de PR 3, dont aucune clé ne peut être une clé
F2), wall_clock (horloge murale du CSRF, distincte de l'horloge
PostgreSQL), clock / fault_hook (tests de frontières et de panne),
portfolio_keyring (R1 PR 7 : trousseau HMAC portefeuille DÉDIÉ, facultatif
; absent, les mutations portefeuille rendent 503 ; aucune de ses clés ne
peut être une clé F2 ou CSRF). Le moteur doit être PostgreSQL ; une
isolation explicitement configurée autre que READ COMMITTED est refusée
(le runner la vérifie en outre dans chaque transaction portefeuille). La
construction n'ouvre aucune connexion et n'écrit rien. Le bootstrap CSRF
(GET /api/auth/f2/csrf/bootstrap) reste dans l'application F2 isolée.

R1 PR 9-C3 : paramètre facultatif decryptage (DecryptageHttpConfig, type
exact). Absent : application et runner STRICTEMENT identiques au
comportement historique (aucun trousseau Décrypter, aucun transport, aucune
route C3). Présent : le runner UNIQUE reçoit le trousseau Décrypter dédié
(indépendance des clés F2 / portefeuille vérifiée par le runner, des clés
CSRF vérifiée ici), puis build_decryptage_router construit
l'orchestrateur B2 avec CE runner et ajoute exactement les trois routes
POST /api/v2/me/decryptage/{turns,replay,ack}. Toute configuration
partielle ou incompatible : PersonalHttpConfigError.

ACT-L1 / F04-C : paramètre facultatif submitter (soumetteur des travaux
synchrones, même interface que run_in_threadpool), injecté dans les routes
personnelles, portefeuille, consultations et C3. None (défaut) :
run_in_threadpool historique, chemin de compatibilité NON supervisé, jamais
accepté par la composition F04-C (qui vérifie app.state.oryx_f2_submitter).

J3-D2 : paramètre facultatif education (EducationHttpConfig, type exact).
Absent (défaut, production) : aucune route Éducation. Présent : exactement
POST /api/v2/me/education/turns et (J3-D3) /ack, autour du même runner.

J3-E : paramètre facultatif coach, mêmes règles : exactement POST
/api/v2/me/coach/turns et /ack. Si les deux sont présents, leur capture doit
être la même : une surface qui répond sans enregistrer ses réponses donnerait
des aides inconnues aux productions évaluées de l'autre.

J3-F : paramètre facultatif portfolio_analysis, mêmes règles : exactement POST
/api/v2/me/portfolio-analysis/turns et /ack. Capture identique pour toutes les
surfaces présentes. Une source de cours n'est acceptée que là.

J3-G : paramètre facultatif progression (booléen exact, False par défaut) :
exactement GET /api/v2/me/progression, lecture seule, autour du même runner.
"""
import time

from fastapi import FastAPI

from core.auth_f2.keys import PURPOSES
from core.auth_f2_http.csrf import CsrfKeyring
from core.auth_f2_http.isolated import _NoStore
from core.auth_f2_http.provenance import validate_allowed_origins
from core.authz_f2.coach_generation import COACH
from core.authz_f2.education_generation import EDUCATION
from core.authz_f2.portfolio_fingerprint import PortfolioKeyring
from core.authz_f2.portfolio_generation import portfolio_surface
from core.authz_f2.runner import AuthorizationConfigError, AuthorizedTransactionRunner
from core.authz_f2_http.consultation import build_consultation_router
from core.authz_f2_http.decryptage import DecryptageHttpConfig, build_decryptage_router
from core.authz_f2_http.education import EducationHttpConfig, build_education_router
from core.authz_f2_http.portfolio import build_portfolio_router
from core.authz_f2_http.progression import build_progression_router
from core.authz_f2_http.routes import PersonalDependencies, build_personal_router


class PersonalHttpConfigError(ValueError):
    """Composition personnelle invalide."""


def build_isolated_personal_app(*, engine, keyring, allowed_origins, csrf_keyring, clock=None, fault_hook=None,
                                wall_clock=time.time, portfolio_keyring=None, submitter=None,
                                decryptage=None, education=None, coach=None, portfolio_analysis=None,
                                progression=False) -> FastAPI:
    try:
        origins = validate_allowed_origins(allowed_origins)
    except ValueError as exc:
        raise PersonalHttpConfigError(str(exc)) from None
    if not isinstance(csrf_keyring, CsrfKeyring):
        raise PersonalHttpConfigError("trousseau CSRF attendu")
    if not callable(wall_clock):
        raise PersonalHttpConfigError("horloge murale attendue")
    if portfolio_keyring is not None and type(portfolio_keyring) is not PortfolioKeyring:
        raise PersonalHttpConfigError("trousseau portefeuille attendu")
    if decryptage is not None and type(decryptage) is not DecryptageHttpConfig:
        raise PersonalHttpConfigError("configuration C3 attendue")
    if education is not None and type(education) is not EducationHttpConfig:
        raise PersonalHttpConfigError("configuration Éducation attendue")
    if coach is not None and type(coach) is not EducationHttpConfig:
        raise PersonalHttpConfigError("configuration Coach attendue")
    if portfolio_analysis is not None and type(portfolio_analysis) is not EducationHttpConfig:
        raise PersonalHttpConfigError("configuration Portefeuille attendue")
    if len({config.capture for config in (education, coach, portfolio_analysis) if config is not None}) > 1:
        raise PersonalHttpConfigError("capture identique attendue pour toutes les surfaces conversationnelles")
    if any(config is not None and config.market is not None for config in (education, coach)):
        raise PersonalHttpConfigError("source de cours réservée à Portefeuille")
    if type(progression) is not bool:
        raise PersonalHttpConfigError("progression booléenne attendue")
    if submitter is not None and not callable(submitter):
        raise PersonalHttpConfigError("soumetteur appelable attendu")
    kwargs = {"fault_hook": fault_hook, "portfolio_keyring": portfolio_keyring}
    if decryptage is not None:
        kwargs["decryptage_keyring"] = decryptage.decryptage_keyring
    if clock is not None:
        kwargs["clock"] = clock
    try:
        runner = AuthorizedTransactionRunner(engine, keyring, **kwargs)
    except AuthorizationConfigError as exc:
        raise PersonalHttpConfigError(str(exc)) from None
    # Isolation explicitement configurée sur le moteur (options d'exécution
    # ou paramètre de create_engine) : READ COMMITTED seulement.
    configured = (engine.get_execution_options().get("isolation_level")
                  or getattr(engine.dialect, "_on_connect_isolation_level", None))
    if configured not in (None, "READ COMMITTED"):
        raise PersonalHttpConfigError("isolation READ COMMITTED attendue")
    # Même règle de composition que PR 3 : clés CSRF indépendantes des clés F2.
    for purpose in PURPOSES:
        for version in keyring.versions(purpose):
            key = keyring.key(purpose, version)
            if csrf_keyring.has_key_value(key):
                raise PersonalHttpConfigError("clé CSRF identique à une clé F2")
            if portfolio_keyring is not None and portfolio_keyring.has_key_value(key):
                raise PersonalHttpConfigError("clé portefeuille identique à une clé F2")
    if portfolio_keyring is not None:
        for version in portfolio_keyring.versions():
            if csrf_keyring.has_key_value(portfolio_keyring.key(version)):
                raise PersonalHttpConfigError("clé portefeuille identique à une clé CSRF")
    deps = PersonalDependencies(runner, origins, csrf_keyring, wall_clock, submitter)
    try:  # J3-D2, J3-E, J3-F : même runner
        surfaces = [(education, EDUCATION), (coach, COACH)]
        if portfolio_analysis is not None:
            surfaces.append((portfolio_analysis, portfolio_surface(portfolio_analysis.market)))
        optional = tuple(build_education_router(deps, config, surface)
                         for config, surface in surfaces if config is not None)
    except (TypeError, ValueError) as exc:
        raise PersonalHttpConfigError(str(exc)) from None
    if progression:  # J3-G : même runner
        optional += (build_progression_router(deps),)
    if decryptage is None:
        return _personal_app(deps, None, optional)
    # R1 PR 9-C3 : clés Décrypter indépendantes des clés CSRF (F2 et
    # portefeuille : vérifiées par le runner, sans repli).
    keys = decryptage.decryptage_keyring
    if any(csrf_keyring.has_key_value(keys.key(version)) for version in keys.versions()):
        raise PersonalHttpConfigError("clé Décrypter identique à une clé CSRF")
    try:
        router = build_decryptage_router(deps, decryptage)  # orchestrateur B2 lié à CE runner
    except (TypeError, ValueError) as exc:
        raise PersonalHttpConfigError(str(exc)) from None
    return _personal_app(deps, router, optional)


def make_personal_app(deps: PersonalDependencies) -> FastAPI:
    """Application neuve ne contenant que GET /api/v2/me, PUT
    /api/v2/me/level, les routes /api/v2/me/portfolio et les lectures
    /api/v2/me/analysis-overview et /api/v2/me/theses (aucune documentation
    OpenAPI, aucun CORS, en-têtes no-store sur toute réponse y compris
    404 / 405). Jamais de route C3 : elles n'existent que par
    build_isolated_personal_app(decryptage=...)."""
    return _personal_app(deps, None)


def _personal_app(deps: PersonalDependencies, decryptage_router, optional_routers=()) -> FastAPI:
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(build_personal_router(deps))
    app.include_router(build_portfolio_router(deps))
    app.include_router(build_consultation_router(deps))
    if decryptage_router is not None:
        app.include_router(decryptage_router)
    for router in optional_routers:
        app.include_router(router)
    app.add_middleware(_NoStore)
    app.state.oryx_f2_submitter = deps.submit  # F04-C : soumetteur effectivement injecté
    return app
