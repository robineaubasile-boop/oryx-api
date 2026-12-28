"""J3-F — Portefeuille raccordé au profil commun : faits figés, preuve et attribution.

Mêmes moyens que tests/test_coach_capture.py : VRAI PostgreSQL, VRAIES routes,
VRAI pipeline d'évaluation ; cours, générateur, classificateurs et évaluateur
SIMULÉS. Ce qui est commun aux surfaces conversationnelles est couvert par
test_education_capture.py et test_coach_capture.py ; ici :

- routes absentes par défaut ; prompt historique inchangé à l'octet près ;
- faits lus par le serveur, jamais par le navigateur ; rien d'inventé ;
- contexte figé quand le portefeuille change pendant ou après la génération ;
- ni rapport, ni composition, ni transaction ne produit de preuve ;
- attribution entre les QUATRE surfaces, rejeu, isolation, chronologie.
"""
import hashlib
import inspect
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core import assistant_delivery as ad
from core import cross_surface_support as css
from core import education_cognitive_runtime as ecr
from core import evaluation_input as ei
from core import evaluation_runtime as rt
from core import local_evaluator as le
from core.adaptation_state import load_adaptation_state
from core.authz_f2 import commands as c
from core.authz_f2 import education_capture as ecap
from core.authz_f2 import portfolio_context as pc
from core.authz_f2 import portfolio_generation as pgen
from core.authz_f2_http.education import EducationHttpConfig
from core.authz_f2_http.isolated import PersonalHttpConfigError, build_isolated_personal_app
from core.f2_runtime import resources
from core.portfolio_analysis_engine import COMMON_RULES, build_system_prompt
from core.route_policy import registry
from tests.authz_f2_pr9b1_support import legacy_route  # noqa: F401 — fixture
from tests.authz_f2_pr9b2_support import MODEL, FakeClock
from tests.authz_f2_pr9c1b_support import REPLY_MOAT
from tests.authz_f2_pr9c1b_support import schema  # noqa: F401 — fixture
from tests.authz_f2_support import USER_A, USER_B, portfolio_headers, portfolio_request, position_body
from tests.demo_f2 import pedagogy_evaluator as judge
from tests.demo_f2.guidance_classifiers import OPERATING
from tests.demo_f2.pedagogy import evaluate
from tests.demo_f2.pedagogy_evaluator import SimulatedEvaluator
from tests.f2_http_support import ORIGIN, csrf_keyring
from tests.test_coach_capture import INDEPENDENCE_CREDITS, _credit, _facts
from tests.test_decryptage_guidance import MARK, Probe
from tests.test_education_capture import (
    DONE,
    EXPLANATION,
    NEW,
    OWN,
    PLAIN,
    TASK,
    Script,
    build,
    conversation,
    decrypter,
    discovered,
    events,
    metadata_of,
    patch_metadata,
    said,
    traces,
)
from tests.test_education_guidance import alice, bruno, engine, env, refused, Sessions  # noqa: F401 — fixtures
from tests.test_migration_0002_analysis_sessions import pg_url  # noqa: F401 — fixture
from tests.test_pedagogical_guidance import _costs, _dump, _learn, _revenue
from tests.test_pedagogical_orchestrator import _refresh, taxonomy  # noqa: F401 — fixture

TURNS, ACK = "/api/v2/me/portfolio-analysis/turns", "/api/v2/me/portfolio-analysis/ack"
ASK = "Analyse mon portefeuille."
NOW = datetime(2026, 12, 23, 18, 30, tzinfo=timezone.utc)
LABEL = "données de marché synthétiques"
QUOTES = {
    "AIR.PA": {"name": "Airelle", "kind": "share", "sector": "Industrie", "price": "100", "currency": "EUR"},
    "BIO.PA": {"name": "Biolande", "kind": "share", "sector": "Santé", "price": "50", "currency": "EUR"},
    "FND.PA": {"name": "Fonds Large", "kind": "fund", "price": "10", "currency": "EUR",
               "holdings": [{"name": "Airelle", "weight_percent": "9.5"}]},
}


class Market:
    label, synthetic = LABEL, True

    def __init__(self, quotes=QUOTES):
        self.table, self.asked, self.during = quotes, [], None

    def quotes(self, tickers, *, timeout_s):
        self.asked.append((tickers, timeout_s))
        if isinstance(self.table, Exception):
            raise self.table
        return self.table


class Reports(Script):
    """Générateur simulé, qui garde aussi le message reçu."""

    def __init__(self, clock):
        super().__init__(clock)
        self.users = []

    def create_message(self, **kwargs):
        self.users.append(kwargs["user"])
        return super().create_message(**kwargs)


def composed(env, script, *, probe=None, capture=True, market=None, only=None):  # noqa: F811
    common = {"claude": script, "model": MODEL, "monotonic": script.clock, "capture": capture,
              "guidance": probe.guidance() if probe else None}
    configs = {"education": EducationHttpConfig(**common), "coach": EducationHttpConfig(**common),
               "portfolio_analysis": EducationHttpConfig(**common, market=market)}
    return build_isolated_personal_app(
        engine=env.engine, keyring=env.keyring, allowed_origins=[ORIGIN], csrf_keyring=csrf_keyring(),
        fault_hook=env.hook, portfolio_keyring=env.portfolio_keys,
        **{name: config for name, config in configs.items() if only is None or name in only})


class Bench:
    def __init__(self, env):  # noqa: F811
        self.env, self.market, self.script = env, Market(), Reports(FakeClock())
        self.app = composed(env, self.script, market=self.market)
        self.education = conversation(self.app, self.script)
        self.coach = conversation(self.app, self.script, "/api/v2/me/coach/turns", "/api/v2/me/coach/ack")
        self.portfolio = conversation(self.app, self.script, TURNS, ACK)

    def report(self, issued, answer=NEW, **kwargs):
        return self.portfolio.shown(issued, ASK, answer, **kwargs)

    def mutate(self, issued, method, position_id=None, body=None, revision=None):
        path = "/api/v2/me/portfolio" + ("" if position_id is None else f"/{position_id}")
        done = portfolio_request(self.app, method, path, content=body, headers=portfolio_headers(
            issued, operation_id=uuid.uuid4(), expected_revision=revision))
        assert done.status_code in (200, 201), done.text
        return done.json()


@pytest.fixture
def bench(env):  # noqa: F811
    env.insert_position(USER_A, "AIR.PA", 4.0)
    env.insert_position(USER_A, "BIO.PA", 12.0)
    thesis(env, USER_A, "AIR.PA", "J'achète Airelle pour ses contrats longs.")
    return Bench(env)


def thesis(env, user_id, ticker, text):  # noqa: F811
    with env.observer.begin() as conn:
        conn.execute(sa.text("INSERT INTO investment_theses (user_id, ticker, thesis_text) VALUES (:u, :t, :x)"),
                     {"u": user_id, "t": ticker, "x": text})


def built(Sessions):  # noqa: N803, F811
    return events(Sessions, ecr.PORTFOLIO.event_origin)


def facts_of(env, reply) -> dict:  # noqa: F811
    return metadata_of(env, uuid.UUID(reply["assistant_turn_id"]))[ecr.FACTS_KEY]


def position(ticker, quantity="1", *, position_id=1, target=None, issues=()) -> c.PositionView:
    return c.PositionView(position_id=position_id, position_revision=0, ticker=ticker, quantity=quantity,
                          purchase_price="1", target_percent=target, envelope="PEA",
                          data_status="legacy_invalid" if issues else "valid", validation_issues=issues)


def context(positions, theses=(), quotes=QUOTES, market=(LABEL, True)) -> dict:
    text = pc.build_context(tuple(positions), tuple(theses), market, quotes, NOW)
    return json.loads(text) | {"rendered": pc.render_facts(text)}


# --------------------------------------------------------------------------
# Sans base : inactif par défaut, périmètre fermé
# --------------------------------------------------------------------------

def test_portfolio_analysis_is_off_unless_explicitly_requested():
    assert inspect.signature(build_isolated_personal_app).parameters["portfolio_analysis"].default is None
    assert "portfolio_analysis" not in inspect.getsource(resources.build_f2_resources)
    assert "portfolio_market" not in inspect.getsource(resources.build_f2_resources)
    fields = dict.fromkeys(("engine", "supabase", "mailer", "eodhd", "fmp", "claude"))
    build_resources = lambda **k: resources.F2Resources(resources.ResourceOwner(), **fields, **k)  # noqa: E731
    assert [build_resources(**k).portfolio_analysis for k in (
        {}, {"portfolio_analysis": 1}, {"portfolio_analysis": True}, {"coach": True})] == [False, False, True, False]
    assert build_resources().portfolio_market is None


def test_the_portfolio_routes_are_exactly_two_registered_pairs():
    pairs = registry.pairs_of(registry.F2_PERSONAL_PORTFOLIO_ANALYSIS)
    assert pairs == {("POST", TURNS), ("POST", ACK)}
    assert not pairs & registry.pairs_of(registry.F2_PERSONAL, registry.F2_PERSONAL_OPTIONAL, registry.F2_PERSONAL_COACH)


def test_the_historical_prompt_is_unchanged_to_the_byte():
    assert hashlib.sha256(build_system_prompt().encode()).hexdigest() == \
        "cb2c28c803d580acb15cbd4364cd7791d3f8e9a157cc40f5ea1bd3e805798ce5"


def test_the_new_prompt_drops_the_historical_shortcuts():
    prompt = pgen.portfolio_surface().build_system({"content": "20 %, 30 %"}, "debutant")
    assert prompt.startswith(COMMON_RULES)
    for shortcut in ("20%", "30%", "20 %", "30 %", "Indices/Diversifié", "Diversification suffisante", "blocs sectoriels"):
        assert shortcut not in prompt, shortcut
    for rule in ("Aucun seuil", "Un fonds n'est pas diversifié par nature", "Même secteur n'implique pas même risque",
                 "secteurs différents n'implique pas risques indépendants", "thèses enregistrées par l'utilisateur",
                 "ni estimation, ni zéro", "Aucun historique n'est fourni"):
        assert rule in prompt, rule


def test_the_question_is_optional_single_and_gives_nothing_away():
    for rule in ("peut ne pas répondre", "UNE question légère", "ne contient ni la réponse, ni un indice",
                 "sans le nommer", "Jamais de questionnaire"):
        assert rule in ecap.PORTFOLIO_PROTOCOL, rule
    assert len({ecap.PORTFOLIO_PROTOCOL, ecap.COACH_PROTOCOL, ecap.PROTOCOL}) == 3


def test_the_doctrine_is_added_to_the_common_prompt_and_removes_nothing():
    assert le.PORTFOLIO_SYSTEM_PROMPT.replace(le.PORTFOLIO_RULES + "\n\n", "") == le.SYSTEM_PROMPT_V2
    for rule in ("jamais le portefeuille", "Un portefeuille concentré n'est pas une erreur",
                 "un fonds n'est pas une preuve de diversification", "ne sont pas une aide au raisonnement",
                 "Une donnée null est inconnue, jamais nulle", "la recopier ne démontre rien",
                 "N'en déduis pas d'autonomie", "C3 ou C12", "n'est pas créditée deux fois", "Une réponse courte peut suffire",
                 "réellement affirmée ET utilisée pour conclure", "signaux de comportement",
                 "au plus UNE compétence secondaire"):
        assert rule in le.PORTFOLIO_RULES, rule


def test_versions_and_keys_are_the_same_on_both_sides_and_unique_per_surface():
    assert (ei.PORTFOLIO_EVENT_ORIGIN, ei.PORTFOLIO_EVENT_BUILDER_VERSION, ei.PORTFOLIO_ADMISSION_VERSION,
            ei.PORTFOLIO_CAPTURE_VERSION, ei.FACTS_KEY) == (
        ecr.PORTFOLIO.event_origin, ecr.PORTFOLIO.event_builder_version, ecr.PORTFOLIO.admission_version,
        ecr.PORTFOLIO.capture_version, ecr.FACTS_KEY)
    assert ei.PORTFOLIO_CONTEXT_VERSION == c.PORTFOLIO_CONTEXT_VERSION
    assert c.CONVERSATION_SURFACES == ad.CONVERSATION_SURFACES == tuple(ecr.CAPTURES)
    assert set(css.ALL_SURFACES) == {"decryptage", "education", "coach", "portfolio"}
    fields = ("surface", "event_origin", "capture_version", "event_builder_version", "admission_version", "version_key",
              "task_state_key", "task_offset_key")
    for name in fields:
        assert len({getattr(capture, name) for capture in ecr.CAPTURES.values()}) == 3, name


def test_portfolio_uses_the_same_engine_under_its_own_contract():
    current, own = rt.CURRENT_V5_BUNDLE, rt.PORTFOLIO_V2_BUNDLE
    assert rt._initial_bundle("portfolio") is own
    assert (own.build_d1d_request, own.validate_d1d) == (current.build_d1d_request, current.validate_d1d)
    assert own.validate_d1b is le.validate_single_primary_evaluation_result
    changed = {k for k in current.versions if current.versions[k] != own.versions[k]}
    assert changed == {"normalization_version", "evaluation_schema_version", "evaluator_version", "prompt_spec_version"}


def test_facts_belong_to_portfolio_turns_only():
    fields = {"conversation_key": "conv", "client_turn_id": uuid.uuid4(), "received_at": NOW, "question": "a",
              "context": "", "response": "b", "task_state": "none"}
    facts = pc.build_context((), (), None, {}, NOW)
    assert c.RecordEducationTurn(**fields, surface="portfolio", facts=facts).facts == facts
    for surface, given in (("portfolio", None), ("coach", facts), ("education", facts), ("portfolio", json.loads(facts)),
                           ("portfolio", "{}"), ("portfolio", "x"), ("portfolio", facts.replace("context-v1", "context-v0"))):
        with pytest.raises(ValueError):
            c.RecordEducationTurn(**fields, surface=surface, facts=given)


# --------------------------------------------------------------------------
# Sans base : contexte factuel
# --------------------------------------------------------------------------

def test_the_facts_are_computed_once_and_without_any_judgement():
    found = context([position("AIR.PA", "4", target="30"), position("FND.PA", "160", position_id=2)])
    assert found["total"] == {"value": "2000.00", "currency": "EUR", "unavailable_reason": None}
    assert [(p["ticker"], p["value"], p["weight_percent"]) for p in found["positions"]] == [
        ("FND.PA", "1600.00", "80.0"), ("AIR.PA", "400.00", "20.0")]
    assert found["history"] is None
    text = found["rendered"]
    for shown in ("Valeur totale : 2 000,00 €", LABEL, "23/12/2026 à 18:30", "80,0 % du total", "cible 30 %",
                  "contient notamment Airelle 9,5 %", "Aucun historique", "Aucune thèse enregistrée."):
        assert shown in text, shown
    for judgement in ("diversifi", "concentr", "corrél", "risque", "alerte", "élevé"):
        assert judgement not in text.lower(), judgement


@pytest.mark.parametrize("quotes, reason", [
    ({**QUOTES, "BIO.PA": {}}, "missing_price"), ({"AIR.PA": QUOTES["AIR.PA"]}, "missing_price"),
    ({**QUOTES, "BIO.PA": {**QUOTES["BIO.PA"], "price": "0"}}, "missing_price"),
    ({**QUOTES, "BIO.PA": {**QUOTES["BIO.PA"], "price": 50.0}}, "missing_price"),
    ({**QUOTES, "BIO.PA": {**QUOTES["BIO.PA"], "currency": None}}, "missing_price"),
    ({**QUOTES, "BIO.PA": {**QUOTES["BIO.PA"], "currency": "USD"}}, "several_currencies")])
def test_a_missing_value_is_never_zero_and_hides_every_weight(quotes, reason):
    found = context([position("AIR.PA", "4"), position("BIO.PA", "12", position_id=2)], quotes=quotes)
    assert found["total"] == {"value": None, "currency": None, "unavailable_reason": reason}
    assert {p["weight_percent"] for p in found["positions"]} == {None}
    assert "indisponibles" in found["rendered"] and " 0,00" not in found["rendered"] and "du total" not in found["rendered"]
    known = {p["ticker"]: p["value"] for p in found["positions"]}
    assert known["AIR.PA"] == "400.00" and (known["BIO.PA"] is None) == (reason == "missing_price")


@pytest.mark.parametrize("quantity", ["NaN", "Infinity", "-3", "0", "9000000000000000000"])
def test_an_unusable_quantity_gives_no_value(quantity):
    found = context([position("AIR.PA", quantity, issues=("quantity_invalid",))])
    assert (found["positions"][0]["value"], found["total"]["unavailable_reason"]) == (None, "missing_price")


def test_without_market_or_position_nothing_is_invented():
    found = context([position("AIR.PA")], market=None, quotes={})
    assert found["market"] == {"label": pc.NO_MARKET_DATA, "synthetic": False}
    assert found["positions"][0]["name"] is None and "secteur non fourni" in found["rendered"]
    empty = context([])
    assert empty["total"]["unavailable_reason"] == "no_position" and "Aucune position" in empty["rendered"]
    assert "0" not in empty["rendered"]


def test_only_the_latest_thesis_of_a_held_ticker_is_kept_and_a_cut_is_said():
    views = [c.ThesisView(i, ticker, text, NOW) for i, ticker, text in (
        (3, "AIR.PA", "Récente. " + "x" * 700), (1, "AIR.PA", "Ancienne."), (2, "ZZZ.PA", "Titre non détenu."))]
    (kept,) = context([position("AIR.PA"), position("BIO.PA", position_id=2)], views)["theses"]
    assert (kept["thesis_id"], kept["truncated"], len(kept["text"])) == (3, True, pc.THESIS_MAX_CHARS)
    shown = context([position("AIR.PA"), position("BIO.PA", position_id=2)], views)["rendered"]
    assert "enregistrées : AIR.PA ; aucune pour BIO.PA." in shown


def test_a_large_portfolio_is_bounded_and_says_so():
    many = [position(f"T{i}.PA", str(i + 1), position_id=i + 1) for i in range(pc.MAX_POSITIONS + 7)]
    heavy = {"kind": "fund", "price": "1", "currency": "EUR", "name": "é" * 200,
             "holdings": [{"name": "é" * 200, "weight_percent": "1.5"}] * 40}
    views = [c.ThesisView(i + 1, f"T{i}.PA", "\x01é" * 600, NOW) for i in range(len(many))]
    text = pc.build_context(tuple(many), tuple(views), (LABEL, True), {p.ticker: heavy for p in many}, NOW)
    found = json.loads(text)
    assert (len(found["positions"]), len(found["theses"]), found["omitted_positions"]) == (50, 50, 7)
    assert found["total"]["value"] == f"{sum(range(1, 58))}.00"  # total de TOUTES les lignes
    assert "et 7 autre(s) ligne(s)" in pc.render_facts(text)
    assert len(text.encode()) < c.PORTFOLIO_CONTEXT_MAX_BYTES


# --------------------------------------------------------------------------
# Composition, lecture autorisée, isolation
# --------------------------------------------------------------------------

def test_pg_each_surface_exists_only_when_provided_and_captures_agree(env, alice):  # noqa: F811
    script = Reports(FakeClock())
    absent = conversation(composed(env, script, only=("education", "coach")), script, TURNS, ACK)
    assert absent.turn(alice, ASK).status_code == 404
    alone = conversation(composed(env, script, only=("portfolio_analysis",)), script, TURNS, ACK)
    assert alone.turn(alice, ASK).status_code == 200
    on, off = (EducationHttpConfig(claude=script, model=MODEL, monotonic=script.clock, capture=v) for v in (True, False))
    priced = EducationHttpConfig(claude=script, model=MODEL, monotonic=script.clock, market=Market())
    for wrong in ({"education": on, "portfolio_analysis": off}, {"coach": off, "portfolio_analysis": on},
                  {"portfolio_analysis": object()}, {"coach": priced}, {"education": priced}):
        with pytest.raises(PersonalHttpConfigError):
            build_isolated_personal_app(engine=env.engine, keyring=env.keyring, allowed_origins=[ORIGIN],
                                        csrf_keyring=csrf_keyring(), **wrong)
    with pytest.raises(TypeError):
        EducationHttpConfig(claude=script, model=MODEL, market=object())


def test_pg_the_report_reads_the_owner_only_and_ignores_any_browser_summary(bench, env, alice, bruno):  # noqa: F811
    env.insert_position(USER_B, "FND.PA", 7.0)
    thesis(env, USER_B, "FND.PA", "Thèse privée de Bruno.")
    body = {"conversation_key": "conv", "client_turn_id": str(uuid.uuid4()), "question": ASK, "context": ""}
    for extra in ({"portfolio_summary": "AIR.PA 100 %"}, {"positions": []}, {"facts": "{}"}, {"user_id": USER_B}):
        refused(bench.portfolio.post(alice, TURNS, json.dumps({**body, **extra}).encode()), 400, "invalid_request")
    mine, his = bench.report(alice), bench.report(bruno, conv="conv-bruno")
    assert [p["ticker"] for p in facts_of(env, mine)["positions"]] == ["BIO.PA", "AIR.PA"]
    assert [p["ticker"] for p in facts_of(env, his)["positions"]] == ["FND.PA"]
    assert "J'achète Airelle" in bench.script.users[0] and "Bruno" not in bench.script.users[0]
    assert "Thèse privée de Bruno." in bench.script.users[1] and "Airelle pour" not in bench.script.users[1]
    assert bench.market.asked == [(("AIR.PA", "BIO.PA"), 10.0), (("FND.PA",), 10.0)]
    assert all("J'achète Airelle" not in system for system in bench.script.systems)  # jamais une consigne


def test_pg_the_facts_open_the_report_only_and_are_those_recorded(bench, env, alice, Sessions):  # noqa: F811
    report = bench.report(alice)
    facts = facts_of(env, report)
    opening = pc.render_facts(json.dumps(facts))
    assert report["response"] == f"{opening}\n-----\n{EXPLANATION}\n\n{TASK}"
    follow = bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …")
    assert "SITUATION" not in follow["response"]
    (event,) = built(Sessions)
    assert event.stimulus_snapshot == {"visible_content": TASK, "assistant_turn_id": report["assistant_turn_id"],
                                       "portfolio_context": facts}


@pytest.mark.parametrize("table", [RuntimeError("panne"), None, [], {"AIR.PA": "100"}])
def test_pg_a_silent_market_never_fails_the_report(bench, env, alice, table):  # noqa: F811
    bench.market.table = table
    report = bench.report(alice)
    assert facts_of(env, report)["total"] == {"value": None, "currency": None, "unavailable_reason": "missing_price"}
    assert "valeur inconnue pour AIR.PA, BIO.PA" in report["response"] and " 0,00" not in report["response"]


def test_pg_without_capture_the_report_leaves_no_trace(env, alice, Sessions, engine):  # noqa: F811
    env.insert_position(USER_A, "AIR.PA", 4.0)
    script = Reports(FakeClock())
    client = conversation(composed(env, script, capture=False, market=Market()), script, TURNS, ACK)
    before = _dump(engine)
    reply = client.post(alice, TURNS, json.dumps({"question": ASK, "context": ""}).encode())
    assert reply.status_code == 200 and reply.json()["response"].startswith("SITUATION")
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"}


def test_pg_the_shared_profile_shapes_the_report_not_the_facts(env, alice, bruno, taxonomy, Sessions):  # noqa: F811
    release_id, m = taxonomy
    _learn(Sessions, release_id, _revenue(m), user_id=USER_A)
    _learn(Sessions, release_id, _costs(m), user_id=USER_B)
    for user in (USER_A, USER_B):
        env.insert_position(user, "AIR.PA", 4.0)
    script = Reports(FakeClock())
    client = conversation(composed(env, script, probe=Probe(), market=Market()), script, TURNS, ACK)
    first = client.shown(alice, OPERATING, conv="conv-a")
    second = client.shown(bruno, OPERATING, conv="conv-b")
    assert script.systems[0] != script.systems[1]
    assert script.systems[0].split(MARK)[0] == script.systems[1].split(MARK)[0]
    assert pgen.ARTICULATION in script.systems[0] and ecap.PORTFOLIO_PROTOCOL in script.systems[0]
    strip = lambda f: [{k: v for k, v in p.items() if k != "position_id"} for p in f["positions"]]  # noqa: E731
    assert strip(facts_of(env, first)) == strip(facts_of(env, second))
    assert USER_A not in script.systems[0] + script.users[0]


# --------------------------------------------------------------------------
# Contexte figé
# --------------------------------------------------------------------------

@pytest.mark.parametrize("when", ["during_the_report", "before_the_answer", "during_the_answer", "after"])
def test_pg_a_portfolio_change_never_rewrites_the_context_of_the_evidence(bench, env, alice, Sessions, when):  # noqa: F811
    held = {p["ticker"]: p for p in portfolio_request(bench.app, headers=portfolio_headers(alice)).json()["positions"]}

    def change():
        bench.mutate(alice, "DELETE", held["BIO.PA"]["position_id"], revision=held["BIO.PA"]["position_revision"])
        bench.mutate(alice, "POST", body=position_body("FND.PA", "500"))
        thesis(env, USER_A, "AIR.PA", "Thèse réécrite.")
        bench.market.table = {t: {**q, "price": "999"} for t, q in QUOTES.items()}

    report = bench.report(alice, during=change if when == "during_the_report" else None)
    facts = facts_of(env, report)
    assert [(p["ticker"], p["price"]) for p in facts["positions"]] == [("BIO.PA", "50"), ("AIR.PA", "100")]
    if when == "before_the_answer":
        change()
    answer = bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …",
                                   during=change if when == "during_the_answer" else None)
    (event,) = built(Sessions)
    first = build(Sessions, event.id)
    if when == "after":
        change()
    again = build(Sessions, event.id)
    assert again.source_fingerprint == first.source_fingerprint
    seen = again.evaluator_payload["stimulus"]["portfolio_context"]
    assert [p["ticker"] for p in seen["positions"]] == ["BIO.PA", "AIR.PA"]
    assert [t["text"] for t in seen["theses"]] == ["J'achète Airelle pour ses contrats longs."]
    assert facts_of(env, report) == facts
    # La réponse d'Oryx, elle, porte les faits de SON moment.
    changed = when in ("during_the_report", "before_the_answer")
    assert ("FND.PA" in [p["ticker"] for p in facts_of(env, answer)["positions"]]) is changed


CHANGES = ("position", "price", "both")


def changed_portfolio(bench, issued, what):
    """Modification réelle entre deux tours : quantité (route F2), cours (source), ou les deux."""
    if what in ("position", "both"):
        held = {p["ticker"]: p for p in portfolio_request(bench.app, headers=portfolio_headers(issued)).json()["positions"]}
        bench.mutate(issued, "PUT", held["AIR.PA"]["position_id"], body=position_body("AIR.PA", "40"),
                     revision=held["AIR.PA"]["position_revision"])
    if what in ("price", "both"):
        bench.market.table = {t: {**q, "price": "77"} for t, q in QUOTES.items()}


def evaluated_facts(Sessions, event) -> dict:  # noqa: N803, F811
    return build(Sessions, event.id).evaluator_payload["stimulus"]["portfolio_context"]


@pytest.mark.parametrize("what", CHANGES)
def test_pg_a_task_opened_later_shows_the_facts_it_will_be_judged_on(bench, env, alice, Sessions, what):  # noqa: F811
    """Rapport affiché, portefeuille modifié, puis NOUVELLE tâche dans la même
    conversation : affiché = conservé dans la preuve = transmis à l'évaluateur."""
    first = bench.report(alice)
    changed_portfolio(bench, alice, what)
    second = bench.portfolio.shown(alice, "Pose-moi une autre question.", NEW, context="[ASSISTANT] …")
    bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …")
    facts = facts_of(env, second)
    assert facts["positions"] != facts_of(env, first)["positions"]
    assert second["response"] == f"{pc.render_facts(json.dumps(facts))}\n-----\n{EXPLANATION}\n\n{TASK}"
    event = built(Sessions)[-1]
    assert said(event) == [OWN]
    assert event.stimulus_snapshot["portfolio_context"] == facts and event.stimulus_snapshot["visible_content"] == TASK
    shown = {(p["ticker"], p["quantity"], p["price"]) for p in facts["positions"]}
    assert {(p["ticker"], p["quantity"], p["price"]) for p in evaluated_facts(Sessions, event)["positions"]} == shown


@pytest.mark.parametrize("what", CHANGES)
def test_pg_an_older_task_keeps_its_facts_beside_a_newer_one(bench, env, alice, Sessions, what):  # noqa: F811
    """Tâche ancienne, portefeuille modifié, réponse à l'ancienne tâche (indice
    compris), puis nouvelle tâche : chaque preuve garde les faits de SA question."""
    first = bench.report(alice)
    changed_portfolio(bench, alice, what)
    hint = bench.portfolio.shown(alice, "Un indice ?", PLAIN, context="[ASSISTANT] …")
    assert hint["response"] == PLAIN  # ni tâche ni faits : une simple précision
    second = bench.portfolio.shown(alice, OWN, NEW, context="[ASSISTANT] …")
    bench.portfolio.shown(alice, "Second raisonnement.", DONE, context="[ASSISTANT] …")
    older, newer = built(Sessions)
    assert said(older) == ["Un indice ?", OWN] and said(newer) == ["Second raisonnement."]
    for event, reply in ((older, first), (newer, second)):
        facts = facts_of(env, reply)
        assert event.stimulus_snapshot["portfolio_context"] == facts
        assert pc.render_facts(json.dumps(facts)) in reply["response"]
        assert evaluated_facts(Sessions, event)["total"] == facts["total"]
    assert evaluated_facts(Sessions, older)["total"] != evaluated_facts(Sessions, newer)["total"]


def test_pg_a_context_declared_by_the_client_never_hides_the_facts(bench, env, alice, Sessions):  # noqa: F811
    """Aucun rapport n'a été affiché, mais le navigateur annonce un historique."""
    reply = bench.report(alice, context="[ASSISTANT] SITUATION inventée")
    assert reply["response"].startswith(pc.render_facts(json.dumps(facts_of(env, reply))))


def test_every_financial_fact_given_to_the_evaluator_is_displayed():
    """Y compris quand la valeur d'une ligne n'est pas calculable."""
    quotes = {**QUOTES, "FND.PA": {**QUOTES["FND.PA"], "sector": "Santé mondiale"}}
    for lines in ([position("AIR.PA", "3", target="12"), position("FND.PA", "8", position_id=2)],
                  [position("AIR.PA", "0", issues=("quantity_invalid",)), position("FND.PA", "8", position_id=2), position("ZZZ.PA", position_id=3)]):
        facts = context(lines, quotes=quotes)
        for p in facts["positions"]:
            (line,) = [row for row in facts["rendered"].splitlines() if row.startswith("- ") and f"{p['ticker']}" in row]
            amounts = [p[k] and pc._money(p[k], p["currency"]) for k in ("price", "value")]
            texts = [p["name"], p["sector"], p["envelope"], p["quantity"], p["target_percent"], *amounts,
                     p["weight_percent"] and pc._number(p["weight_percent"]), *(h["name"] for h in p["known_holdings"])]
            assert [t for t in texts if t and t not in line] == [], p["ticker"]


def test_pg_a_replayed_report_keeps_its_first_facts(bench, env, alice, Sessions, engine):  # noqa: F811
    turn_id = uuid.uuid4()
    first = bench.portfolio.turn(alice, ASK, NEW, turn_id=turn_id)
    bench.mutate(alice, "POST", body=position_body("FND.PA", "500"))
    before = _dump(engine)
    again = bench.portfolio.turn(alice, ASK, "Autre rapport.", turn_id=turn_id)
    assert again.json() == first.json() and "Fonds Large" not in again.json()["response"]
    refused(bench.portfolio.turn(alice, ASK + " Encore.", turn_id=turn_id), 409, "idempotency_conflict")
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"} and built(Sessions) == []


def test_pg_the_evaluator_sees_the_facts_without_any_identifier(bench, alice, Sessions):  # noqa: F811
    bench.report(alice)
    bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …")
    (event,) = built(Sessions)
    bundle = build(Sessions, event.id)
    facts = bundle.evaluator_payload["stimulus"]["portfolio_context"]
    assert set(facts) == {"market", "total", "positions", "omitted_positions", "theses", "history"}
    sent = json.dumps(bundle.evaluator_payload, ensure_ascii=False)
    for hidden in ("position_id", "position_revision", "thesis_id", "read_at", "assistant_turn_id", USER_A, "ORYX_TASK"):
        assert hidden not in sent, hidden
    assert bundle.source_snapshot["stimulus_snapshot"]["portfolio_context"]["positions"][0]["position_id"]


# --------------------------------------------------------------------------
# Ce qui n'est jamais une preuve
# --------------------------------------------------------------------------

def test_pg_reports_and_transactions_are_never_evidence(bench, env, alice, taxonomy, Sessions):  # noqa: F811
    cutoff, provider = datetime.now(timezone.utc) - timedelta(days=1), SimulatedEvaluator()
    for index in range(3):
        bench.report(alice, conv=f"conv-{index}")
    added = bench.mutate(alice, "POST", body=position_body("FND.PA", "500"))  # très concentré, un fonds
    bench.report(alice, conv="conv-fonds")
    bench.mutate(alice, "DELETE", added["position"]["position_id"], revision=added["position"]["position_revision"])
    for message in ("Merci.", "J'ai compris."):
        bench.portfolio.shown(alice, message, PLAIN, conv="conv-libre", context="[ASSISTANT] …")
    assert all(said(event) == [] for event in built(Sessions)) and discovered(Sessions) == []
    assert evaluate(Sessions, cutoff, provider) == provider.calls == 0
    for table in ("pedagogical_observations", "observation_evaluation_runs"):
        assert env.rows(f"SELECT count(*) AS n FROM {table}")[0]["n"] == 0


def test_pg_the_worker_gives_no_credit_to_a_copied_report(bench, env, alice, taxonomy, Sessions):  # noqa: F811
    bench.report(alice)
    bench.portfolio.shown(alice, EXPLANATION, DONE, context="[ASSISTANT] …")
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    provider = SimulatedEvaluator()
    assert evaluate(Sessions, cutoff, provider) == 1 and evaluate(Sessions, cutoff, provider) == 0
    ((run, normalization),) = [tuple(dict(r).values()) for r in env.rows(
        "SELECT evaluation_schema_version, normalization_version FROM observation_evaluation_runs")]
    assert (run, normalization) == ("portfolio-evaluation-schema-v2", "portfolio-normalization-v1")
    (seen,) = env.rows("SELECT support_level, local_stage FROM pedagogical_observations")
    assert (seen["support_level"], seen["local_stage"]) == ("answer_given", "none")


@pytest.mark.parametrize("first", ["portfolio", "education", "coach"])
def test_pg_the_same_reasoning_repeated_elsewhere_earns_nothing_more(bench, alice, taxonomy, Sessions, env, first):  # noqa: F811
    """Même raisonnement sur le portefeuille, donné dans Portefeuille et dans une
    conversation : deux épisodes, aucun stade ni aucune indépendance de plus."""
    second = "coach" if first == "portfolio" else "portfolio"
    cutoff, provider, seen = datetime.now(timezone.utc) - timedelta(days=1), SimulatedEvaluator(), []
    for name in (first, second):
        getattr(bench, name).shown(alice, ASK, NEW, conv=f"conv-{name}")
        getattr(bench, name).shown(alice, judge.ALICE_LINKS, DONE, conv=f"conv-{name}", context="[ASSISTANT] …")
        assert evaluate(Sessions, cutoff, provider) == 1
        assert _refresh(Sessions, USER_A) == {"C12": "inferred"}
        with Sessions() as db:
            seen += load_adaptation_state(db, user_id=USER_A).competencies
    once, twice = seen
    assert once.current_stage == twice.current_stage and _credit(once) == _credit(twice)
    assert not any(_facts(claim) & INDEPENDENCE_CREDITS for claim in twice.claims)
    assert any("independence_not_established" in _facts(claim) for claim in twice.claims)
    assert env.rows("SELECT count(*) AS n FROM pedagogical_observations")[0]["n"] == 2
    for table in ("observation_dependencies", "observation_transfers", "observation_revalidations"):
        assert env.rows(f"SELECT count(*) AS n FROM {table}")[0]["n"] == 0


def test_pg_a_real_mistake_is_a_contradiction_but_not_a_demotion(bench, alice, taxonomy, Sessions, env):  # noqa: F811
    cutoff, provider, stages = datetime.now(timezone.utc) - timedelta(days=1), SimulatedEvaluator(), []
    for index, text in enumerate((judge.ALICE_LINKS, judge.ALICE_SECTORS)):
        bench.report(alice, conv=f"conv-{index}")
        bench.portfolio.shown(alice, text, DONE, conv=f"conv-{index}", context="[ASSISTANT] …")
        assert evaluate(Sessions, cutoff, provider) == 1
        _refresh(Sessions, USER_A)
        with Sessions() as db:
            (state,) = load_adaptation_state(db, user_id=USER_A).competencies
        stages.append(state.current_stage)
    assert stages[0] == stages[1] and state.tension_state == "open"
    assert sorted(dict(r)["polarity"] for r in env.rows("SELECT polarity FROM pedagogical_observations")) == [
        "contradictory", "supportive"]


# --------------------------------------------------------------------------
# Attribution entre les quatre surfaces
# --------------------------------------------------------------------------

def test_pg_a_task_and_an_ack_belong_to_portfolio_alone(bench, alice, bruno, Sessions, engine):  # noqa: F811
    pending = bench.portfolio.turn(alice, ASK, NEW)
    before = _dump(engine)
    for surface in (bench.education, bench.coach):
        refused(surface.ack(alice, pending), 404, "not_found")
    refused(bench.portfolio.ack(bruno, pending), 404, "not_found")
    refused(bench.portfolio.turn(bruno, OWN), 404, "not_found")
    after = _dump(engine)
    assert {t for t in after if before[t] != after[t]} <= {"oryx_sessions"} and built(Sessions) == []
    assert bench.portfolio.ack(alice, pending).status_code == 200
    bench.coach.shown(alice, OWN, DONE, conv="conv-coach")
    (event,) = built(Sessions)
    assert (event.status, said(event)) == ("open", [])


@pytest.mark.parametrize("target", ["education", "coach"])
@pytest.mark.parametrize("confirmed", [True, False])
def test_pg_portfolio_and_conversations_know_each_others_help(bench, alice, Sessions, target, confirmed):  # noqa: F811
    other = getattr(bench, target)
    help_there = other.turn(alice, "Explique.", "Ces deux lignes dépendent des taux.", conv="conv-aide")
    if confirmed:
        other.ack(alice, help_there, conv="conv-aide")
    bench.report(alice)
    bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …")
    (event,) = built(Sessions)
    assert (discovered(Sessions) == [event.id]) is confirmed  # aide non confirmée : attribution incertaine, exclusion
    if not confirmed:
        with pytest.raises(ei.ExcludedFromEvaluation):
            build(Sessions, event.id)
        return
    payload = build(Sessions, event.id).evaluator_payload
    (token,) = [s["support_token"] for s in payload["support_catalog"] if "dépendent des taux" in s["visible_content"]]
    assert token in payload["contributions"][0]["support_before"]
    # Dans l'autre sens : le rapport affiché est connu de la production suivante ailleurs.
    other.shown(alice, "Pose-moi une question.", NEW, conv="conv-cible")
    other.shown(alice, OWN, DONE, conv="conv-cible")
    (later,) = events(Sessions, target)
    assert {"portfolio", target} <= {t["surface"] for t in traces(Sessions, later.id)}
    build(Sessions, later.id)


def test_pg_decrypter_and_portfolio_know_each_others_help(bench, env, alice, Sessions, engine):  # noqa: F811
    shown = decrypter(env, alice, "conv-dec")
    report = bench.report(alice)
    bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …")
    (event,) = built(Sessions)
    assert str(shown) in [t["assistant_turn_id"] for t in traces(Sessions, event.id) if t["surface"] == "decryptage"]
    build(Sessions, event.id)
    turn = decrypter(env, alice, "conv-dec", OWN, text=REPLY_MOAT)
    support = metadata_of(env, turn)["external_support"]
    assert support["version"] == "cross-surface-support-v4" and report["assistant_turn_id"] in support["assistant_turn_ids"]
    first = events(Sessions, "decryptage")[0]
    assert report["response"] in [s["visible_content"] for s in build(Sessions, first.id).evaluator_payload["support_catalog"]]
    # Une attribution enregistrée avant Portefeuille ne peut pas nommer un rapport.
    for version in ("cross-surface-support-v2", "cross-surface-support-v3"):
        patch_metadata(engine, turn, external_support={**support, "version": version})
        with pytest.raises(ei.EvaluationInputError):
            build(Sessions, first.id)


def test_pg_help_never_crosses_users(bench, alice, bruno, Sessions):  # noqa: F811
    bench.report(bruno, "Aide montrée à Bruno.", conv="conv-bruno")
    bench.portfolio.turn(bruno, ASK, "Aide jamais confirmée.", conv="conv-bruno-2")
    bench.report(alice)
    bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …")
    (event,) = [e for e in built(Sessions) if e.user_id == USER_A]
    assert len(traces(Sessions, event.id)) == 1 and discovered(Sessions) == [event.id]


@pytest.mark.parametrize("late", ["question", "message"])
def test_pg_only_what_was_displayed_at_reception_counts(bench, alice, Sessions, late):  # noqa: F811
    opening = bench.portfolio.turn(alice, ASK, NEW)
    if late == "question":
        bench.portfolio.turn(alice, OWN, during=lambda: bench.portfolio.ack(alice, opening))
        (event,) = built(Sessions)
        assert (event.status, said(event)) == ("open", [])
        return
    bench.portfolio.ack(alice, opening)
    bench.portfolio.turn(alice, OWN, during=lambda: bench.portfolio.shown(alice, "Et les taux ?", "Ils comptent."))
    bench.portfolio.shown(alice, "Merci.", DONE)
    (event,) = built(Sessions)
    assert event.status == "finalized" and discovered(Sessions) == []


def test_pg_a_replayed_answer_is_credited_once(bench, alice, Sessions):  # noqa: F811
    bench.report(alice)
    turn_id = uuid.uuid4()
    first = bench.portfolio.turn(alice, OWN, turn_id=turn_id)
    assert bench.portfolio.turn(alice, OWN, "Autre.", turn_id=turn_id).json() == first.json()
    (event,) = built(Sessions)
    assert said(event) == [OWN]


def test_pg_any_provenance_gap_is_refused(bench, alice, Sessions, engine):  # noqa: F811
    opening = bench.report(alice)
    closing = bench.portfolio.shown(alice, OWN, DONE, context="[ASSISTANT] …")
    (event,) = built(Sessions)
    build(Sessions, event.id)

    def broken(statement, **params):
        with engine.connect() as conn:
            transaction = conn.begin()
            conn.execute(sa.text(statement), params)
            with Session(bind=conn) as db, pytest.raises(ei.EvaluationInputError):
                ei.build_evaluation_input(db, event_id=event.id)
            transaction.rollback()

    for origin in ("education", "coach", "decryptage"):
        broken("UPDATE cognitive_events SET event_origin = :o WHERE id = :i", o=origin, i=event.id)
    # Faits réécrits après coup, d'un côté ou de l'autre : la preuve tombe.
    facts = event.stimulus_snapshot["portfolio_context"]
    rewritten = json.dumps({"portfolio_context": {**facts, "omitted_positions": 1}})
    broken("UPDATE cognitive_events SET stimulus_snapshot = stimulus_snapshot || CAST(:p AS jsonb) WHERE id = :i",
           p=rewritten, i=event.id)
    set_metadata = "UPDATE assistant_deliveries SET private_metadata = private_metadata || CAST(:p AS jsonb) WHERE id = :i"
    broken(set_metadata, p=rewritten, i=opening["assistant_turn_id"])
    broken("UPDATE cognitive_events SET stimulus_snapshot = stimulus_snapshot - 'portfolio_context' WHERE id = :i", i=event.id)
    broken("UPDATE cognitive_events SET stimulus_snapshot = jsonb_set(stimulus_snapshot, '{portfolio_context,version}', "
           "'\"portfolio-context-v0\"') WHERE id = :i", i=event.id)
    for key, value in (("portfolio_capture_version", "coach-cognitive-runtime-v1"), ("received_at", None)):
        broken(set_metadata, p=json.dumps({key: value}), i=closing["assistant_turn_id"])
