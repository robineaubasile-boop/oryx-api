"""Contrôles statiques et de dormance de R1 PR 9-A (V2.2-02 / V2.2-03 /
V2.2-04), sans base de données.

Ils complètent tests/test_authz_f2_boundary.py (exception nominative du
pont) et tests/test_authz_f2_dormancy.py (matrice d'imports) :

1. module privilégié UNIQUE : seul core/authz_f2/_decryptage_orm_bridge.py
   construit une Session ; aucun routeur ni commande ne le référence ;
2. configuration normative exacte de la Session, refus à l'exécution de
   commit / rollback / begin non imbriqué / close / reset / invalidate /
   connection ;
3. inventaire FERMÉ des opérations (types exacts -> points d'entrée privés),
   opérations sans user_id, Session, connexion ni fonction ;
4. graphe d'appels FERMÉ depuis les points d'entrée, calculé sur les
   services réels : liste exacte des fonctions atteintes ; aucune ne
   commite, n'annule, n'ouvre de transaction ni de connexion, n'écrit de
   SQL textuel ; begin_nested() seulement dans les trois SAVEPOINT
   historiques ; jamais _lock_delivery ni lock_delivery_for_ack (UUID non
   filtré) ;
5. imports transitifs inventoriés, aucun réseau, aucune connexion à
   l'import (même avec DATABASE_URL) ;
6. registre de production (dix-sept commandes depuis R1 PR 9-B2), runner public
   inchangé, api:app ne charge pas le pont, aucune migration.
"""
import ast
import dataclasses
import inspect
import json
import subprocess
import sys
import uuid

import pytest
import sqlalchemy as sa

from core import assistant_delivery as ad
from core.authz_f2 import _adapters
from core.authz_f2 import _decryptage_orm_bridge as bridge
from core.authz_f2 import commands as c
from core.authz_f2.runner import AuthorizedTransactionRunner, UnknownCommand
from tests.test_f2_http_dormancy import _clean_env
from tests.test_migration_0002_analysis_sessions import REPO_ROOT
from tests.test_migration_0004_drop_company_analyses import _code_tokens

BRIDGE = REPO_ROOT / "core" / "authz_f2" / "_decryptage_orm_bridge.py"
SERVICES = {
    "core.assistant_delivery": REPO_ROOT / "core" / "assistant_delivery.py",
    "core.decryptage_cognitive_runtime": REPO_ROOT / "core" / "decryptage_cognitive_runtime.py",
    "core.decryptage_progress": REPO_ROOT / "core" / "decryptage_progress.py",
    "core.cognitive_capture": REPO_ROOT / "core" / "cognitive_capture.py",
    "core.interaction_identity": REPO_ROOT / "core" / "interaction_identity.py",
}
BRIDGE_ALIASES = {"ad": "core.assistant_delivery", "dcr": "core.decryptage_cognitive_runtime",
                  "dp": "core.decryptage_progress"}

# Graphe d'appels FERMÉ attendu (fonctions des services atteintes depuis
# les deux points d'entrée du pont). Toute nouvelle dépendance doit être
# ajoutée ici, explicitement.
REACHABLE = {
    "_finalize_turn": {
        "core.assistant_delivery": {
            "claim_delivery", "visible_content_fingerprint", "bind_locked_analysis_session", "_validate_identity",
            "_require_identifier", "_require_surface", "_require_uuid", "_require_ordinal", "_require_fingerprint",
            "_require_response_payload", "_json_dict", "_json_copy", "_require_schema_version",
            "_require_existing_user", "_resolve_conversation", "_delivery_by_identity", "_same_request_or_collision",
            "_is_turn_unique_violation", "_utcnow", "_require_text", "_require_owned", "_bind_locked"},
        "core.interaction_identity": {"register_or_resolve_conversation", "_require_identifier", "_resolve",
                                      "_is_identity_collision", "_utcnow"},
        # R1 PR 9-C1-A : capture_user_turn = _classify_user_turn (sélection
        # historique) + _write_user_turn ; _lock_active_analysis_session
        # devient _lock_active_analysis_sessions (même instruction, la
        # politique de sélection revient à l'appelant). Progression :
        # validation et règles extraites (_require_progress_request,
        # _apply_progress_rules), mêmes instructions SQL.
        "core.decryptage_cognitive_runtime": {
            "runtime_private_metadata", "capture_user_turn", "answered_step", "record_turn_progress",
            "_classify_user_turn", "_write_user_turn",
            "_runtime_version", "_lock_link", "_lock_active_analysis_sessions", "_conversation_anchor_event_id",
            "_anchor_event_id", "_lock_turn_events", "_session_ticker", "_append_contribution",
            "_conversation_support_refs", "_external_support_refs", "_utcnow", "_event_step"},
        "core.cognitive_capture": {"append_user_contribution", "_require_uuid", "_require_exact_uuid",
                                   "_require_identifier", "_require_text", "_lock_event", "_utcnow",
                                   # J3-D3 : aides d'Éducation affichées avant le tour (F2 seulement, sinon vides)
                                   "get_event", "get_support_traces", "add_support_trace", "_lock_open_event",
                                   "_json_dict", "_json_copy"},
        "core.decryptage_progress": {"apply_construction_these_progress", "find_active_analysis_session",
                                     "_progress_action", "_require_progress_request", "_apply_progress_rules"},
    },
    "_acknowledge": {
        "core.assistant_delivery": {"lock_owned_delivery", "acknowledge_locked_delivery", "_require_uuid",
                                    "_require_identifier", "_require_schema_version", "_require_owned",
                                    "_mark_delivered", "_utcnow"},
        "core.decryptage_cognitive_runtime": {
            "capture_delivered_response", "_runtime_version", "_lock_link", "_capture_response_v1",
            "_capture_response_v2", "_step_marker", "_event_session_id", "_lock_analysis_session",
            "_lock_open_events", "_record_response", "_event_step", "_open_event", "_close_event",
            "_support_trace", "_visible_stimulus", "_utcnow"},
        "core.cognitive_capture": {
            "open_event_idempotent", "finalize_event", "abandon_event", "add_support_trace", "_close",
            "_lock_open_event", "_lock_event", "_require_identifier", "_require_text", "_require_uuid",
            "_require_exact_uuid", "_require_source_turn_refs", "_require_ordinal", "_json_dict", "_json_copy",
            "_event_dedup_key", "_check_analysis_session_owner", "_event_by_dedup_key",
            "_same_event_or_collision", "_json_equal", "_json_number", "_is_dedup_violation", "_utcnow"},
        "core.interaction_identity": {"register_or_resolve_conversation", "_require_identifier", "_resolve",
                                      "_is_identity_collision", "_utcnow"},
    },
}
SAVEPOINT_OWNERS = {("core.assistant_delivery", "claim_delivery"),
                    ("core.interaction_identity", "register_or_resolve_conversation"),
                    ("core.cognitive_capture", "open_event_idempotent")}
FORBIDDEN_ATTRIBUTE_CALLS = {"commit", "rollback", "close", "begin", "connection", "get_bind", "invalidate",
                             "reset", "exec_driver_sql", "raw_connection", "execution_options_engine", "connect",
                             "detach", "get_transaction", "expunge_all", "text"}
FORBIDDEN_NAMES = {"SessionLocal", "get_db", "sessionmaker", "create_engine", "Session", "engine",
                   "anthropic", "requests", "httpx", "fetch_financial_data", "normalize_ticker"}


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8"))


def _functions(path) -> dict:
    return {n.name: n for n in _tree(path).body if isinstance(n, ast.FunctionDef)}


def _imported_names(path) -> dict:
    """Nom local -> (module, fonction) pour `from core.x import f` et
    alias de module pour `from core import x [as y]`."""
    names = {}
    for node in _tree(path).body:
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                local = alias.asname or alias.name
                if node.module == "core":
                    names[local] = (f"core.{alias.name}", None)
                elif node.module in SERVICES:
                    names[local] = (node.module, alias.name)
    return names


def _callees(module, fn, imported):
    out = set()
    for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
        func = call.func
        if isinstance(func, ast.Name):
            if func.id in imported and imported[func.id][1] is not None:
                out.add(imported[func.id])
            else:
                out.add((module, func.id))
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            target = imported.get(func.value.id)
            if target is not None and target[1] is None:
                out.add((target[0], func.attr))
    return out


def _reachable(entry: str) -> dict:
    functions = {m: _functions(p) for m, p in SERVICES.items()}
    imported = {m: _imported_names(p) for m, p in SERVICES.items()}
    bridge_fn = _functions(BRIDGE)[entry]
    pending = {(BRIDGE_ALIASES[f.value.id], f.attr) for f in (n.func for n in ast.walk(bridge_fn)
                                                              if isinstance(n, ast.Call))
               if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in BRIDGE_ALIASES}
    seen = set()
    while pending:
        module, name = pending.pop()
        if (module, name) in seen or name not in functions.get(module, {}):
            continue
        seen.add((module, name))
        pending |= _callees(module, functions[module][name], imported[module])
    out = {}
    for module, name in seen:
        out.setdefault(module, set()).add(name)
    return out


# --------------------------------------------------------------------------
# 1-2. Module privilégié unique, configuration et garde de la Session
# --------------------------------------------------------------------------

def test_the_bridge_is_the_only_privileged_module():
    # Aucun module applicatif n'importe le pont (les docstrings de la
    # frontière peuvent le nommer ; aucune instruction ne le charge).
    for root in (REPO_ROOT / "core", REPO_ROOT / "scripts", REPO_ROOT / "ci"):
        for path in root.rglob("*.py"):
            for node in ast.walk(_tree(path)):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [f"{node.module}.{a.name}" for a in node.names]
                elif isinstance(node, ast.Call) and ast.unparse(node.func) in ("importlib.import_module",
                                                                                "__import__"):
                    names = [ast.unparse(a) for a in node.args]
                    assert not any("_decryptage_orm_bridge" in n for n in names), path  # jamais dynamique
                # R1 PR 9-C1-B (freeze) : UNIQUE importateur, les adaptateurs SQL
                # (import de module statique ; le pont n'importe plus _adapters).
                if path == REPO_ROOT / "core" / "authz_f2" / "_adapters.py" and isinstance(node, ast.ImportFrom):
                    continue
                assert not any("_decryptage_orm_bridge" in n for n in names), path
    adapters_imports = [ast.unparse(n) for n in ast.walk(_tree(REPO_ROOT / "core" / "authz_f2" / "_adapters.py"))
                        if isinstance(n, (ast.Import, ast.ImportFrom)) and "_decryptage_orm_bridge" in ast.unparse(n)]
    assert adapters_imports == ["from core.authz_f2 import _decryptage_orm_bridge as bridge"]
    for path in (REPO_ROOT / "api.py", REPO_ROOT / "web-v2" / "index.html"):
        assert "_decryptage_orm_bridge" not in path.read_text(encoding="utf-8")
    # Les seuls constructeurs de Session de la frontière : le pont.
    for path in sorted((REPO_ROOT / "core" / "authz_f2").glob("*.py")) + sorted(
            (REPO_ROOT / "core" / "authz_f2_http").glob("*.py")):
        names = {n.id for n in ast.walk(_tree(path)) if isinstance(n, ast.Name)}
        assert ("Session" in names) == (path == BRIDGE), path.name


def test_session_configuration_is_exactly_the_normative_one():
    (cls,) = [n for n in _tree(BRIDGE).body if isinstance(n, ast.ClassDef) and n.name == "_BridgeSession"]
    assert [ast.unparse(b) for b in cls.bases] == ["Session"]
    init = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    assert [ast.unparse(s) for s in init.body] == [
        "super().__init__(bind=conn, autoflush=False, join_transaction_mode='rollback_only')"]
    sessions = [n for n in ast.walk(_tree(BRIDGE)) if isinstance(n, ast.Call) and ast.unparse(n.func) == "_BridgeSession"]
    assert [ast.unparse(n) for n in sessions] == ["_BridgeSession(conn)"]  # une Session par opération


@pytest.mark.parametrize("method", ["commit", "rollback", "close", "reset", "invalidate", "connection", "begin"])
def test_bridge_session_refuses_to_drive_the_transaction(method):
    engine = sa.create_engine("postgresql+psycopg2://nobody@127.0.0.1:1/oryx_never_test")
    db = bridge._BridgeSession(engine)
    with pytest.raises(bridge.TransactionOwnershipViolation) as refused:
        getattr(db, method)()
    assert refused.value.alert == "decryptage_bridge_transaction_violation"
    assert engine.pool.checkedout() == 0  # rien n'a été ouvert
    db._release()


def test_errors_of_the_bridge_are_closed_runner_alerts():
    for exc, alert in ((bridge.TransactionOwnershipViolation, "decryptage_bridge_transaction_violation"),
                       (bridge.TransactionLost, "decryptage_bridge_transaction_lost"),
                       (bridge.ProvenanceIncoherent, "decryptage_bridge_provenance_incoherent")):
        assert issubclass(exc, _adapters.AdapterInvariantBroken) and exc.alert == alert


# --------------------------------------------------------------------------
# 3. Inventaire fermé
# --------------------------------------------------------------------------

def test_closed_inventory_of_exact_operation_types():
    # R1 PR 9-C1-B : troisième opération (finalisation d'un candidat), seule à
    # recevoir la relecture B2 ; les deux historiques n'ont que la sonde.
    assert dict(bridge.OPERATIONS) == {bridge.TurnFinalization: bridge._finalize_turn,
                                       bridge.DeliveryAcknowledgement: bridge._acknowledge,
                                       bridge.CandidateFinalization: bridge._finalize_candidate,
                                       # J3-D1 (nominatif) : lecture pédagogique, sonde seule.
                                       bridge.PedagogicalContextReading: bridge._read_pedagogical_context,
                                       # J3-D3 (nominatif) : tour et ACK Éducation, sonde seule.
                                       bridge.EducationTurnRecording: bridge._record_education_turn,
                                       bridge.EducationAcknowledgement: bridge._acknowledge_education}
    from core.authz_f2 import _bridge_contracts as contracts
    # R1 PR 9-C2 (nominatif) : tuple FERMÉ de contrats exacts par opération ;
    # l'ACK admet EXACTEMENT la sonde historique (PR 9-A) ou l'attestation C2,
    # les deux autres opérations restent à un seul contrat, inchangé.
    assert dict(bridge.CAPABILITIES) == {
        bridge.TurnFinalization: (contracts.TransactionProbe,),
        bridge.DeliveryAcknowledgement: (contracts.TransactionProbe, contracts.AckAdmissionPort),
        bridge.CandidateFinalization: (contracts.FinalizationReadPort,),
        bridge.PedagogicalContextReading: (contracts.TransactionProbe,),
        bridge.EducationTurnRecording: (contracts.TransactionProbe,),
        bridge.EducationAcknowledgement: (contracts.TransactionProbe,)}
    assert {op: bridge._admitted_capabilities(op.__new__(op)) for op in bridge.OPERATIONS} == {
        bridge.TurnFinalization: {_adapters._TransactionProbe},
        bridge.DeliveryAcknowledgement: {_adapters._TransactionProbe, _adapters._AckAdmissionPort},
        bridge.CandidateFinalization: {_adapters._FinalizationReadPort},
        bridge.PedagogicalContextReading: {_adapters._TransactionProbe},
        bridge.EducationTurnRecording: {_adapters._TransactionProbe},
        bridge.EducationAcknowledgement: {_adapters._TransactionProbe}}
    for operation, entry in bridge.OPERATIONS.items():
        assert entry.__module__ == bridge.__name__ and entry.__name__.startswith("_")
        assert dataclasses.is_dataclass(operation) and operation.__dataclass_params__.frozen
        assert not issubclass(operation, c.Command)  # jamais une commande du registre
        fields = {f.name for f in dataclasses.fields(operation)}
        assert not fields & {"user_id", "owner", "session", "db", "conn", "connection", "engine", "callback", "sql"}
    # R1 PR 9-C1-B : + capacité de transaction, construite par les adaptateurs SQL.
    assert list(inspect.signature(bridge._execute).parameters) == ["conn", "ctx", "operation", "probe"]
    public = {n.name for n in _tree(BRIDGE).body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")}
    assert public == set()


@pytest.mark.parametrize("value", [print, lambda: None, object(), b"x", ["x"]])
def test_operations_carry_only_validated_data(value):
    base = dict(conversation_key="conv", client_turn_id=uuid.uuid4(), request_fingerprint="a" * 64, ticker="MC.PA",
                user_text="", method_id="construction_these", step_marker="business",
                response_payload=json.dumps({"analysis": "x"}), financial_snapshot=None)
    bridge.TurnFinalization(**base)
    for field in base:
        with pytest.raises((ValueError, TypeError)):
            bridge.TurnFinalization(**{**base, field: value})
    with pytest.raises(ValueError):
        bridge.DeliveryAcknowledgement(str(uuid.uuid4()), "conv")
    with pytest.raises(ValueError):
        bridge.TurnFinalization(**{**base, "step_marker": "inconnu"})
    with pytest.raises(ValueError):
        bridge.TurnFinalization(**{**base, "response_payload": json.dumps({"other": "x"})})


# --------------------------------------------------------------------------
# 4. Graphe d'appels fermé
# --------------------------------------------------------------------------

def test_entry_points_call_the_services_in_the_historical_order():
    finalize = ast.unparse(_functions(BRIDGE)["_finalize_turn"])
    order = ["ad.claim_delivery(", "dcr.capture_user_turn(", "dcr.answered_step(",
             "dp.apply_construction_these_progress(", "ad.bind_locked_analysis_session(",
             "dcr.record_turn_progress(", "db.flush()", "return TurnFinalized("]
    assert [finalize.index(m) for m in order] == sorted(finalize.index(m) for m in order)
    acknowledge = ast.unparse(_functions(BRIDGE)["_acknowledge"])
    order = ["ad.lock_owned_delivery(", "_require_owned_provenance(", "dcr.capture_delivered_response(",
             "ad.acknowledge_locked_delivery(", "db.flush()", "return DeliveryAcknowledged("]
    assert [acknowledge.index(m) for m in order] == sorted(acknowledge.index(m) for m in order)
    # R1 PR 9-C2 (nominatif) : contrôles AJOUTÉS au chemin attesté, jamais
    # retirés du chemin historique ; l'attestation et la V2 sont vérifiées sur
    # la livraison verrouillée AVANT la provenance transitive et la capture.
    order = ["attested = type(probe) is contracts.implementation(contracts.AckAdmissionPort)",
             "ad.lock_owned_delivery(", "_require_attested_canonical(db, delivery, probe)",
             "_require_owned_provenance(", "dcr.capture_delivered_response(", "ad.acknowledge_locked_delivery(",
             "db.flush()", "if attested and (link is None", "return DeliveryAcknowledged("]
    assert [acknowledge.index(m) for m in order] == sorted(acknowledge.index(m) for m in order)
    execute = ast.unparse(_functions(BRIDGE)["_execute"])
    # R1 PR 9-C1-B : capacité EXACTE de l'opération, liée à la connexion et au
    # principal, AVANT toute Session ; sondes par la capacité (SQL des adaptateurs).
    # R1 PR 9-C2 (nominatif) : la capacité EXACTE est choisie parmi le tuple
    # fermé des contrats de l'opération (_admitted_capabilities).
    order = ["OPERATIONS.get(type(operation))", "type(probe) not in _admitted_capabilities(operation)",
             "_require_probe(probe, conn, ctx.principal.user_id)", "_require_live(probe)", "_BridgeSession(conn)",
             "entry(session, ctx.principal.user_id, operation, probe)", "_require_live(probe)", "session._release()",
             "return result"]
    positions, start = [], 0
    for marker in order:
        start = execute.index(marker, start)
        positions.append(start)
    assert positions == sorted(positions)


@pytest.mark.parametrize("entry", sorted(REACHABLE))
def test_closed_call_graph_of_each_entry_point(entry):
    reachable = _reachable(entry)
    assert reachable == REACHABLE[entry]
    # Jamais la primitive historique non filtrée ni les routes legacy.
    assert not reachable.get("core.assistant_delivery", set()) & {
        "_lock_delivery", "lock_delivery_for_ack", "acknowledge_delivery", "bind_analysis_session",
        "preflight_delivery"}


@pytest.mark.parametrize("entry", sorted(REACHABLE))
def test_reachable_services_never_own_the_transaction(entry):
    for module, names in _reachable(entry).items():
        functions = _functions(SERVICES[module])
        for name in names:
            fn = functions[name]
            attrs = {n.func.attr for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
            assert not attrs & FORBIDDEN_ATTRIBUTE_CALLS, (module, name, attrs & FORBIDDEN_ATTRIBUTE_CALLS)
            if "begin_nested" in attrs:
                assert (module, name) in SAVEPOINT_OWNERS, (module, name)
            called = {n.func.id for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            assert "text" not in called, (module, name)  # aucun SQL textuel
            ids = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
            assert not ids & FORBIDDEN_NAMES, (module, name, ids & FORBIDDEN_NAMES)
    for module, path in SERVICES.items():
        imports = {n.module for n in ast.walk(_tree(path)) if isinstance(n, ast.ImportFrom)} | {
            a.name for n in ast.walk(_tree(path)) if isinstance(n, ast.Import) for a in n.names}
        assert "core.db" not in imports and not any(i and i.startswith(("api", "fastapi", "anthropic"))
                                                     for i in imports), module


def test_savepoints_translate_only_their_own_unique_violation():
    """Chaque SAVEPOINT atteint ne traduit QUE sa contrainte (nom rapporté
    par PostgreSQL) ; toute autre IntegrityError est propagée."""
    for module, name in SAVEPOINT_OWNERS:
        source = ast.unparse(_functions(SERVICES[module])[name])
        handler = source[source.index("except IntegrityError as exc:"):]
        assert handler.split("\n")[1].strip().startswith("if not _is_") and "raise" in handler.split("\n")[2]


def test_owner_centric_primitive_filters_inside_the_locking_statement():
    statement = ast.unparse(_functions(SERVICES["core.assistant_delivery"])["lock_owned_delivery"])
    query = statement[statement.index("select(AssistantDelivery)"):statement.index(".scalar_one_or_none()")]
    assert ".where(AssistantDelivery.id == assistant_turn_id, AssistantDelivery.user_id == user_id, " \
           "AssistantDelivery.conversation_key == conversation_key).with_for_update()" in query
    assert ".execution_options(populate_existing=True)" in query
    # Primitive historique inchangée (UUID seul) et toujours celle des routes legacy.
    legacy = ast.unparse(_functions(SERVICES["core.assistant_delivery"])["_lock_delivery"])
    assert ".where(AssistantDelivery.id == delivery_id).with_for_update()" in legacy
    assert "_lock_delivery(db, assistant_turn_id)" in ast.unparse(
        _functions(SERVICES["core.assistant_delivery"])["lock_delivery_for_ack"])
    assert "_lock_delivery(db, delivery_id)" in ast.unparse(
        _functions(SERVICES["core.assistant_delivery"])["bind_analysis_session"])


def test_the_provenance_check_reads_without_locking():
    source = ast.unparse(_functions(BRIDGE)["_require_owned_provenance"])
    assert "with_for_update" not in source and "populate_existing" not in source
    assert source.count("db.execute(") == 4


def test_the_provenance_check_covers_every_cognitive_reference_of_a_link():
    """Toute FK de decryptage_cognitive_links vers cognitive_events ou
    support_traces (modèle réel) est relue par la vérification de propriété
    transitive ; le parent de la SupportTrace et les AnalysisSessions des
    events aussi. Une nouvelle colonne de référence ferait échouer ce test."""
    from core.models import DecryptageCognitiveLink

    targets = {}
    for fk in DecryptageCognitiveLink.__table__.foreign_keys:
        targets.setdefault(fk.column.table.name, set()).add(fk.parent.name)
    assert targets == {
        "assistant_deliveries": {"assistant_delivery_id"},
        "cognitive_events": {"input_event_id", "input_context_event_id", "response_context_event_id",
                             "context_exit_event_id", "response_event_id"},
        "support_traces": {"support_trace_id"},
    }
    assert {col.key for col in bridge._LINK_EVENT_COLUMNS} == targets["cognitive_events"]
    assert bridge._LINK_TRACE_COLUMN.key == "support_trace_id"
    source = ast.unparse(_functions(BRIDGE)["_require_owned_provenance"])
    assert "select(*_LINK_EVENT_COLUMNS, _LINK_TRACE_COLUMN)" in source
    assert "select(SupportTrace.cognitive_event_id).where(SupportTrace.id == trace_id)" in source
    assert "events.add(parent)" in source
    # Ordre : trace (et son parent) avant les events, events avant les sessions.
    order = ["SupportTrace.cognitive_event_id", "CognitiveEvent.user_id", "AnalysisSession.user_id"]
    assert [source.index(m) for m in order] == sorted(source.index(m) for m in order)


# --------------------------------------------------------------------------
# 5. Imports transitifs, réseau, connexions
# --------------------------------------------------------------------------

IMPORT_PROBE = r'''
import json, socket, sys
attempts = []
def guard(self, address):
    attempts.append(repr(address))
    raise OSError("réseau interdit")
socket.socket.connect = guard
socket.create_connection = lambda *a, **k: guard(None, a[0] if a else None)
before = set(sys.modules)
import core.authz_f2._decryptage_orm_bridge  # noqa
import psycopg2
loaded = sorted(m for m in set(sys.modules) - before if m == "core" or m.startswith("core."))
import core.db
print(json.dumps({"loaded": loaded, "attempts": attempts, "engine": core.db.engine is not None,
                  "network": sorted(m for m in ("anthropic", "requests", "httpx", "yfinance", "api", "fastapi",
                                                "core.data_fetcher", "core.market_lookup") if m in sys.modules)}))
'''
# R1 PR 9-C1-B : le pont n'importe plus _adapters (cycle supprimé, F-01) mais
# les contrats communs purs ; il charge le candidat, le sélecteur de méthode
# et les vues de finalisation (modules PURS) et leurs dépendances pures
# (instrument, données de marché, bibliothèque pédagogique). Aucun réseau.
TRANSITIVE_CORE_IMPORTS = [
    "core", "core.adaptation_focus", "core.adaptation_state",  # J3-D1 : lecteurs stricts de l'étape 6
    "core.assistant_delivery", "core.authz_f2", "core.authz_f2._bridge_contracts",
    # V0-T08 2B-2 PR 0 : contrat d'attestation interne (pur, aucun import du projet).
    "core.authz_f2._decryptage_orm_bridge", "core.authz_f2.attestations", "core.authz_f2.commands", "core.authz_f2.decryptage_candidate",
    "core.authz_f2.decryptage_context", "core.authz_f2.decryptage_finalization",
    "core.authz_f2.decryptage_fingerprint", "core.authz_f2.decryptage_instrument",
    "core.authz_f2.decryptage_market_data", "core.authz_f2.decryptage_method_selection",
    "core.authz_f2.decryptage_reservation", "core.authz_f2.pedagogical_context",
    "core.authz_f2.portfolio_values", "core.authz_f2.principal",
    "core.cognitive_capture", "core.cross_surface_support",  # J3-D3 : aides affichées, lecture seule
    "core.db", "core.decryptage_cognitive_runtime", "core.decryptage_progress",
    "core.education_cognitive_runtime", "core.education_task",  # J3-D3 : capture Éducation
    # J3-D1 : validation de l'état pédagogique (services T3 à T6 et taxonomie, lus seulement).
    "core.inference_confidence", "core.inference_final_policies", "core.inference_policies",
    "core.inference_positive_basis", "core.inference_service", "core.inference_state", "core.inference_state_policies",
    "core.interaction_identity", "core.longitudinal_service", "core.longitudinal_view", "core.models",
    "core.observation_service", "core.pedagogie_library", "core.pedagogy", "core.pedagogy.taxonomy_v1",
    "core.taxonomy_service"]


@pytest.mark.parametrize("database_url", [None, "postgresql://u:p@127.0.0.1:1/oryx_never_test"])
def test_importing_the_bridge_is_inventoried_and_opens_nothing(database_url):
    extra = {} if database_url is None else {"DATABASE_URL": database_url}
    out = subprocess.run([sys.executable, "-c", IMPORT_PROBE], cwd=REPO_ROOT, capture_output=True, text=True,
                         env={**_clean_env({}), **extra}, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["loaded"] == TRANSITIVE_CORE_IMPORTS
    assert result["attempts"] == [] and result["network"] == []
    # core.db crée un Engine paresseux si DATABASE_URL existe (jamais
    # connecté) ; le pont ne l'utilise jamais (test PostgreSQL dédié).
    assert result["engine"] is (database_url is not None)


# --------------------------------------------------------------------------
# 6. Registre de production, runner, api:app, migrations
# --------------------------------------------------------------------------

def test_production_registry_stays_closed_at_twenty_three_commands():
    # R1 PR 9-B1 : les commandes de réservation, exécutées par _adapters.
    # R1 PR 9-B2 : dix-sept commandes (lecture de préparation sous READ).
    # R1 PR 9-C1-B : dix-huit ; la finalisation est exécutée par _adapters,
    # qui seul appelle le pont (troisième opération privée).
    # R1 PR 9-C2 : vingt ; le replay (READ) et l'ACK (DECRYPTAGE_MUTATION,
    # qui atteint l'opération privée DeliveryAcknowledgement INCHANGÉE par
    # _adapters avec l'attestation C2) ; aucune opération nouvelle.
    # J3-D1 : vingt et une ; une lecture (READ) et son opération de lecture.
    # J3-D3 : vingt-trois ; tour et ACK Éducation, plan DECRYPTAGE_MUTATION.
    assert len(_adapters.REGISTRY) == 23
    assert {cmd for cmd, spec in _adapters.REGISTRY.items() if spec.plan is c.DECRYPTAGE_MUTATION} == {
        c.ReserveDecryptageTurn, c.RecordDecryptageAttemptFailure, c.FinalizeDecryptageCandidate,
        c.AcknowledgeDecryptageDelivery, c.RecordEducationTurn, c.AcknowledgeEducationDelivery}
    assert all(spec.execute.__module__ == _adapters.__name__ for spec in _adapters.REGISTRY.values())
    assert not set(bridge.OPERATIONS) & set(_adapters.REGISTRY)
    assert list(inspect.signature(AuthorizedTransactionRunner.run).parameters) == ["self", "credential", "command"]
    assert list(inspect.signature(AuthorizedTransactionRunner.__init__).parameters) == [
        "self", "engine", "keyring", "portfolio_keyring", "decryptage_keyring", "clock", "fault_hook"]
    for path in (REPO_ROOT / "core" / "authz_f2_http").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "DECRYPTAGE_MUTATION" not in text and "TurnFinalization" not in text
        # R1 PR 9-C3 (nominatif) : seuls le routeur C3 et sa composition parlent
        # de Décrypter ; ils ne nomment ni plan, ni opération du pont, ni pont.
        # J3-D2 : + la route Éducation facultative, qui en réutilise l'admission.
        if path.name in ("decryptage.py", "isolated.py", "education.py"):
            assert "_decryptage_orm_bridge" not in _code_tokens(text).split("\n"), path.name
        else:
            assert "decryptage" not in text.lower(), path.name


def test_bench_commands_are_unknown_outside_the_isolated_fixture():
    """Processus neuf, sans fixture : le registre de production refuse les
    commandes de banc et les opérations brutes du pont, avant toute
    transaction (aucune base n'est nécessaire)."""
    code = ("import uuid\n"
            "from core.authz_f2 import _adapters\n"
            "from core.authz_f2.runner import AuthorizedTransactionRunner, UnknownCommand\n"
            "from tests.authz_f2_pr9a_support import BenchAck, BenchTurn, turn, ack\n"
            "runner = AuthorizedTransactionRunner.__new__(AuthorizedTransactionRunner)\n"
            "refused = []\n"
            "for command in (turn('c', 'business'), ack('c', uuid.uuid4()), turn('c', 'business').operation):\n"
            "    try:\n"
            "        runner.run(None, command)\n"
            "    except UnknownCommand:\n"
            "        refused.append(type(command).__name__)\n"
            "print(len(_adapters.REGISTRY), refused)\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True,
                         env=_clean_env({}), timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    # J3-D3 : vingt-trois commandes ; banc et opérations brutes toujours refusés.
    assert out.stdout.strip().splitlines()[-1] == "23 ['BenchTurn', 'BenchAck', 'TurnFinalization']"


def test_real_entrypoint_never_loads_the_bridge():
    code = ("import sys, json\nimport api\n"
            "print(json.dumps(sorted(m for m in sys.modules if 'authz' in m or 'orm_bridge' in m)))\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True,
                         env=_clean_env({"ORYX_DECRYPTAGE_F2": "1", "ORYX_PR9A_ENABLED": "1", "ORYX_F2_ENABLED": "1"}),
                         timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []
    source = (REPO_ROOT / "api.py").read_text(encoding="utf-8")
    for forbidden in ("orm_bridge", "DECRYPTAGE_MUTATION", "TurnFinalization", "DeliveryAcknowledgement",
                      "lock_owned_delivery", "/api/v2/me/decryptage", "/api/v2/me/assistant-deliveries"):
        assert forbidden not in source, forbidden


def test_no_migration_and_no_new_table():
    # PR 9-A n'avait ajouté aucune migration ; R1 PR 9-B1 ajoute 0021 (tête),
    # que le pont et le service de livraison ne référencent toujours pas.
    versions = sorted(p.name for p in (REPO_ROOT / "alembic" / "versions").glob("*.py"))
    assert len(versions) == 24 and versions[-5:] == ["0020_position_revision.py",
                                                     "0021_decryptage_turn_reservations.py",
                                                     "0022_product_analytics_v1.py",  # V0-T08 Lot 1
                                                     "0023_analytics_cohort_sessions.py",  # V0-T08 Lot 2B-1
                                                     "0024_product_activity_proofs.py"]  # V0-T08 Lot 2B-2 bloc A
    source = BRIDGE.read_text(encoding="utf-8") + (REPO_ROOT / "core" / "assistant_delivery.py").read_text("utf-8")
    assert "decryptage_turn_reservations" not in source and "__tablename__" not in source


def test_runner_registry_lookup_refuses_unknown_types_first():
    runner = AuthorizedTransactionRunner.__new__(AuthorizedTransactionRunner)
    with pytest.raises(UnknownCommand):
        runner.run(None, bridge.DeliveryAcknowledgement(uuid.uuid4(), "conv"))
    assert ad.lock_owned_delivery.__module__ == "core.assistant_delivery"
