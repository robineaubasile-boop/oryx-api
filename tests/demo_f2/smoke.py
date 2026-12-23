"""Vérifications fonctionnelles et de sécurité ciblées de la démonstration
isolée F2 (J2-A), par les VRAIES routes HTTPS du serveur en marche.

    python -m tests.demo_f2.smoke            # serveur démarré, base fraîchement initialisée

Chaque contrôle est rapporté (nom, résultat, détail SANS secret) ; le
rapport complet est écrit dans smoke_report.json (répertoire d'état) puis
vérifié : il ne doit contenir aucune clé, aucun jeton d'invitation, aucun
code OTP, aucune valeur de cookie ni aucun jeton CSRF. Code de sortie 0
seulement si tous les contrôles passent.

Ce n'est PAS une qualification opérationnelle de F04-D (IP derrière proxy)
ni de F04-E (drainage sous signaux de plateforme).
"""
from tests.demo_f2 import network_guard

network_guard.install()

import json  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402

import sqlalchemy as sa  # noqa: E402

from core.auth_f2.policy import ISSUE_MIN_INTERVAL  # noqa: E402
from core.route_policy import registry  # noqa: E402
from tests.demo_f2 import config  # noqa: E402
from tests.demo_f2.client import AUTH, V2, Browser, new_operation_id  # noqa: E402
from tests.demo_f2.seed import verify_destination  # noqa: E402
from tests.demo_f2.simulators import read_outbox_code  # noqa: E402

RESULTS = []
STEP_ANSWERS = (
    ("business", "Elle vend des logiciels de supervision industrielle à des usines, par abonnement."),
    ("moat", "Ses clients ont des coûts de changement élevés : les données et les automatismes sont intégrés."),
    ("chiffres", "Le chiffre d'affaires croît d'environ 12 % par an avec une marge opérationnelle de 21 %."),
    ("valorisation", "Le prix me paraît raisonnable si la croissance se maintient au-dessus de 10 %."),
    ("risques", "Un ralentissement industriel ou un concurrent cloud moins cher pourrait casser la thèse."),
)


def check(name, ok, **detail):
    RESULTS.append({"check": name, "ok": bool(ok), **detail})
    print(f"[{'OK' if ok else 'ÉCHEC'}] {name} {json.dumps(detail, ensure_ascii=False)}")
    return ok


def db_engine():
    url = config.database_url()
    verify_destination(url)
    return sa.create_engine(url, poolclass=sa.pool.NullPool)


def scalar(engine, sql, **params):
    with engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


# --------------------------------------------------------------------------
# Authentification réelle : invitation -> liaison e-mail OTP -> connexion OTP
# --------------------------------------------------------------------------

def activate(browser, invitation):
    status, data = browser.request("POST", AUTH + "/invitation/begin", body={"token": invitation["token"]})
    if status != 202 or data.get("status") != "activation_started":
        return status, data
    status, data = browser.request("POST", AUTH + "/invitation/complete",
                                   body={"operation_id": data["operation_id"], "candidate_id": data["candidate_id"]})
    if status == 200:
        browser.generation_id = data["generation_id"]
    return status, data


def link_email(browser, email):
    status, data = browser.request("POST", AUTH + "/email-link/start",
                                   body={"generation_id": browser.generation_id, "email": email})
    if status not in (200, 202):
        return status, data
    operation_id = data["operation_id"]
    return browser.request("POST", AUTH + "/email-link/verify",
                           body={"generation_id": browser.generation_id, "operation_id": operation_id,
                                 "code": read_outbox_code(email)})


def resolve(browser):
    """Confirmation de livraison de la session reçue (POST /session/resolve),
    comme le fera le frontend : les routes personnelles l'exigent."""
    return browser.request("POST", AUTH + "/session/resolve", body={"generation_id": browser.generation_id})


# --------------------------------------------------------------------------
# Décrypter
# --------------------------------------------------------------------------

def turn(browser, conversation_key, ticker, question, attempts=20):
    body = {"conversation_key": conversation_key, "client_turn_id": str(uuid.uuid4()), "ticker_input": ticker,
            "question": question, "context": "", "last_method_id": None}
    for _ in range(attempts):  # 202 : reprise par la MÊME intention
        status, data = browser.request("POST", V2 + "/me/decryptage/turns", body=body)
        if status != 202:
            return status, data
    return status, data


def ack(browser, conversation_key, data):
    return browser.request("POST", V2 + "/me/decryptage/ack",
                           body={"reservation_id": data["reservation_id"], "conversation_key": conversation_key,
                                 "assistant_turn_id": data["assistant_turn_id"]})


def step_of(payload_text):
    """Étape annoncée par la réponse simulée (le marqueur est retiré du texte
    visible : on la reconnaît à la question posée)."""
    for step, keyword in (("business", "**business**"), ("moat", "**avantage concurrentiel**"),
                          ("chiffres", "**chiffres clés**"), ("valorisation", "**valorisation**"),
                          ("risques", "**risques**"), ("swot_final", "**synthèse**")):
        if keyword in payload_text:
            return step
    return None


def main() -> int:
    engine = db_engine()
    invitations = json.loads(config.read_private(config.state_dir() / "invitations.json"))
    alice, bruno = Browser("alice"), Browser("bruno")
    secrets_seen = [i["token"] for i in invitations.values()]

    # 1. Démarrage F2 --------------------------------------------------------
    status, data = alice.request("GET", "/health")
    check("demarrage_f2_health", status == 200 and data == {"status": "ok"}, status=status)

    # 2. Authentification OTP (deux utilisateurs) -----------------------------
    # Phase A : activation de l'invitation, confirmation de livraison de la
    # session (/session/resolve), liaison e-mail par OTP, déconnexion.
    users, linked_profiles, link_sent_at = {}, {}, {}
    for browser, label in ((alice, "alice"), (bruno, "bruno")):
        invitation = invitations[label]
        status, data = activate(browser, invitation)
        check(f"{label}_invitation_activee", status == 200 and data.get("status") == "invitation_activated",
              status=status, code=(data or {}).get("status") or (data or {}).get("error"))
        status, data = resolve(browser)
        check(f"{label}_session_livree_confirmee", status == 200 and data.get("status") == "active", status=status)
        status, data = browser.request("GET", V2 + "/me")
        check(f"{label}_profil_refuse_sans_identite_liee",
              status == 403 and data == {"error": "identity_link_required"}, status=status,
              error=(data or {}).get("error"))
        status, data = link_email(browser, invitation["email"])
        link_sent_at[label] = time.monotonic()
        secrets_seen.append(read_outbox_code(invitation["email"]))
        check(f"{label}_liaison_email_otp", status == 200 and data.get("status") == "email_linked",
              status=status, code=(data or {}).get("status") or (data or {}).get("error"))
        status, me = browser.request("GET", V2 + "/me")
        linked_profiles[label] = me if status == 200 else {}
        check(f"{label}_profil_apres_liaison", status == 200 and set(me) == {"level", "level_revision", "user_id"},
              status=status)
        generation = browser.generation_id
        status, data = browser.request("POST", AUTH + "/logout", body={"generation_id": generation})
        check(f"{label}_logout", status == 200, status=status)
        status, data = browser.request("GET", V2 + "/me", extra={"x-oryx-generation-id": generation})
        check(f"{label}_session_revoquee_apres_logout", status == 401, status=status, error=(data or {}).get("error"))
        browser.generation_id = None

    # Intervalle minimal entre deux envois d'OTP à une même adresse
    # (ISSUE_MIN_INTERVAL, 60 s) : respecté, jamais contourné.
    wait = ISSUE_MIN_INTERVAL.total_seconds() + 1 - (time.monotonic() - min(link_sent_at.values()))
    if wait > 0:
        print(f"[attente] intervalle minimal entre deux OTP : {wait:.0f} s")
        time.sleep(wait)

    # Phase B : connexion OTP ; pour Alice, un code erroné d'abord (refus,
    # aucune session), puis le bon code sur la MÊME opération.
    for browser, label in ((alice, "alice"), (bruno, "bruno")):
        invitation = invitations[label]
        sessions_before = scalar(engine, "SELECT count(*) FROM oryx_sessions")
        status, started = browser.request("POST", AUTH + "/sign-in/start", body={"email": invitation["email"]})
        check(f"{label}_otp_envoye", status == 202 and started.get("status") == "code_sent", status=status,
              code=(started or {}).get("status") or (started or {}).get("error"))
        if status != 202:
            continue
        code = read_outbox_code(invitation["email"])
        secrets_seen.append(code)
        selectors = {"operation_id": started["operation_id"], "candidate_id": started["candidate_id"]}
        if label == "alice":
            wrong = "00000000" if code != "00000000" else "11111111"
            status, data = browser.request("POST", AUTH + "/sign-in/verify", body={**selectors, "code": wrong})
            check("otp_incorrect_refuse", status != 200 and "generation_id" not in (data or {}), status=status,
                  error=(data or {}).get("error"))
            check("otp_incorrect_sans_session", scalar(engine, "SELECT count(*) FROM oryx_sessions") == sessions_before)
        status, data = browser.request("POST", AUTH + "/sign-in/verify", body={**selectors, "code": code})
        check(f"{label}_connexion_otp", status == 200 and data.get("status") == "authenticated",
              status=status, code=(data or {}).get("status") or (data or {}).get("error"))
        browser.generation_id = (data or {}).get("generation_id")
        status, _ = resolve(browser)
        check(f"{label}_session_connexion_confirmee", status == 200, status=status)
        status, me = browser.request("GET", V2 + "/me")
        users[label] = me.get("user_id") if status == 200 else None
        check(f"{label}_consultation_profil", status == 200 and me.get("user_id") == linked_profiles[label].get("user_id")
              and me.get("level") == "debutant", status=status,
              meme_utilisateur_que_l_activation=me.get("user_id") == linked_profiles[label].get("user_id"))
    with engine.connect() as conn:
        db_identities = dict(conn.execute(sa.text(
            "SELECT u.id, i.verified_email_normalized FROM users u JOIN auth_identities i ON i.user_id = u.id")).all())
    check("identites_correctes_en_base", db_identities.get(users["alice"]) == invitations["alice"]["email"]
          and db_identities.get(users["bruno"]) == invitations["bruno"]["email"] and users["alice"] != users["bruno"],
          users=len(db_identities))

    # 3. Décrypter (premier échange puis parcours complet jusqu'à la thèse) ----
    conv = "conv-demo-alice-orxa"
    status, data = turn(alice, conv, "ORXA.PA", "Je voudrais comprendre Orexia Systemes.")
    payload = (data or {}).get("payload") or {}
    check("decrypter_premier_echange", status == 200 and payload.get("ticker") == "ORXA.PA"
          and payload.get("success") is True and step_of(payload.get("analysis", "")) == "business",
          status=status, delivery_status=(data or {}).get("delivery_status"), ticker=payload.get("ticker"),
          entreprise=payload.get("name"), step=step_of(payload.get("analysis", "")),
          simulated=payload.get("analysis", "").startswith("[Réponse IA simulée"))
    first_turn = data
    status, ack_data = ack(alice, conv, data)
    check("decrypter_ack", status == 200 and ack_data.get("delivery_status") == "delivered", status=status)
    status, replay = alice.request("POST", V2 + "/me/decryptage/replay",
                                   body={"reservation_id": first_turn["reservation_id"], "conversation_key": conv,
                                         "assistant_turn_id": first_turn["assistant_turn_id"]})
    check("decrypter_replay_identique", status == 200 and replay.get("payload") == first_turn.get("payload"),
          status=status)
    steps = ["business"]
    for answered, answer in STEP_ANSWERS:
        status, data = turn(alice, conv, "ORXA.PA", answer)
        if status != 200:
            check(f"decrypter_reponse_{answered}", False, status=status, error=(data or {}).get("error"))
            break
        steps.append(step_of(data["payload"]["analysis"]))
        ack(alice, conv, data)
    check("decrypter_sequence_construction_these", steps == ["business", "moat", "chiffres", "valorisation",
                                                              "risques", "swot_final"], steps=steps)
    status, theses = alice.request("GET", V2 + "/me/theses")
    items = (theses or {}).get("theses") or (theses or {}).get("items") or []
    check("these_construite_et_lisible", status == 200 and len(items) == 1, status=status, count=len(items),
          keys=sorted(theses) if isinstance(theses, dict) else None)
    status, overview = alice.request("GET", V2 + "/me/analysis-overview")
    check("apercu_analyses", status == 200, status=status)
    thesis_id = scalar(engine, "SELECT id FROM investment_theses WHERE user_id = :u", u=users["alice"])
    check("these_en_base_proprietaire_alice", thesis_id is not None and
          scalar(engine, "SELECT count(*) FROM investment_theses") == 1)

    # Portefeuille d'Alice (cible des contrôles d'isolation)
    position = {"ticker": "ORXA.PA", "quantity": "10", "purchase_price": "80.5", "target_percent": "15",
                "envelope": "PEA"}
    status, created = alice.request("POST", V2 + "/me/portfolio", body=position,
                                    extra={"x-oryx-operation-id": new_operation_id()})
    position_id = (created or {}).get("position", {}).get("position_id") if isinstance(created, dict) else None
    position_id = position_id or scalar(engine, "SELECT id FROM portfolio_positions WHERE user_id = :u",
                                        u=users["alice"])
    check("portefeuille_creation", status == 201 and position_id is not None, status=status)

    # 4. Isolation des comptes -------------------------------------------------
    snapshot = lambda: (scalar(engine, "SELECT count(*) FROM portfolio_positions"),  # noqa: E731
                        scalar(engine, "SELECT position_revision FROM portfolio_positions WHERE id = :p", p=position_id),
                        scalar(engine, "SELECT count(*) FROM investment_theses"),
                        scalar(engine, "SELECT string_agg(status, ',' ORDER BY id) FROM assistant_deliveries"))
    before = snapshot()
    status, data = bruno.request("GET", V2 + "/me/portfolio")
    check("isolation_liste_portefeuille_bruno_vide", status == 200 and data.get("positions") == [], status=status)
    status, data = bruno.request("GET", f"{V2}/me/portfolio/{position_id}")
    check("isolation_lecture_position_alice_refusee", status == 404, status=status, error=(data or {}).get("error"))
    status, data = bruno.request("PUT", f"{V2}/me/portfolio/{position_id}", body=dict(position, quantity="999"),
                                 extra={"x-oryx-operation-id": new_operation_id(), "x-oryx-expected-revision": "0"})
    check("isolation_modification_position_alice_refusee", status == 404, status=status,
          error=(data or {}).get("error"))
    status, data = bruno.request("DELETE", f"{V2}/me/portfolio/{position_id}",
                                 extra={"x-oryx-operation-id": new_operation_id(), "x-oryx-expected-revision": "0"})
    check("isolation_suppression_position_alice_refusee", status == 404, status=status,
          error=(data or {}).get("error"))
    status, data = bruno.request("GET", V2 + "/me/theses")
    bruno_items = (data or {}).get("theses") or (data or {}).get("items") or []
    check("isolation_theses_bruno_vides", status == 200 and bruno_items == [], status=status)
    status, data = bruno.request("GET", f"{V2}/me/theses/{thesis_id}")
    check("isolation_these_alice_refusee", status == 404, status=status, error=(data or {}).get("error"))
    status, data = bruno.request("POST", V2 + "/me/decryptage/replay",
                                 body={"reservation_id": first_turn["reservation_id"], "conversation_key": conv,
                                       "assistant_turn_id": first_turn["assistant_turn_id"]})
    check("isolation_replay_tour_alice_refuse", status == 404, status=status, error=(data or {}).get("error"))
    status, data = bruno.request("POST", V2 + "/me/decryptage/ack",
                                 body={"reservation_id": first_turn["reservation_id"], "conversation_key": conv,
                                       "assistant_turn_id": first_turn["assistant_turn_id"]})
    check("isolation_ack_tour_alice_refuse", status == 404, status=status, error=(data or {}).get("error"))
    status, data = bruno.request("GET", V2 + "/me")
    check("isolation_profil_bruno_propre", status == 200 and data.get("user_id") == users["bruno"], status=status)
    check("isolation_aucune_mutation", snapshot() == before)

    # 5. Requêtes non autorisées : refus, aucune mutation -----------------------
    before = snapshot()
    level_before = scalar(engine, "SELECT level FROM users WHERE id = :u", u=users["alice"])
    status, data = alice.request("GET", V2 + "/me", cookies=False)
    check("refus_sans_cookie", status == 401, status=status, error=(data or {}).get("error"))
    status, data = alice.request("PUT", V2 + "/me/level", body={"level": "avance", "expected_revision": "0"},
                                 extra={"origin": "https://attaquant.example"})
    check("refus_origine_etrangere", status == 403 and data == {"error": "origin_refused"}, status=status)
    status, data = alice.request("PUT", V2 + "/me/level", body={"level": "avance", "expected_revision": "0"},
                                 csrf=False)
    check("refus_sans_csrf", status == 403 and data == {"error": "csrf_invalid"}, status=status)
    status, data = alice.request("PUT", V2 + "/me/level", body={"level": "avance", "expected_revision": "0"},
                                 extra={"x-oryx-csrf": "jeton-forge"})
    check("refus_csrf_forge", status == 403 and data == {"error": "csrf_invalid"}, status=status)
    status, data = bruno.request("GET", V2 + "/me", extra={"x-oryx-generation-id": alice.generation_id})
    check("refus_session_autre_utilisateur", status == 401, status=status, error=(data or {}).get("error"))
    status, data = alice.request("POST", V2 + "/me/portfolio", body={**position, "user_id": users["bruno"]},
                                 extra={"x-oryx-operation-id": new_operation_id()})
    check("refus_user_id_client", status == 400, status=status, error=(data or {}).get("error"))
    check("refus_sans_mutation", snapshot() == before and
          scalar(engine, "SELECT level FROM users WHERE id = :u", u=users["alice"]) == level_before)

    # 6. Reprise de session (navigateur rouvert : mêmes cookies, nouveau client)
    reopened = Browser("alice-reouvert")
    reopened.import_cookies(alice.export_cookies())
    reopened.generation_id = alice.generation_id
    status, data = reopened.request("POST", AUTH + "/session/resolve", body={"generation_id": alice.generation_id})
    check("reprise_session_resolve", status == 200 and data.get("status") == "active", status=status)
    status, data = reopened.request("GET", V2 + "/me")
    check("reprise_session_profil", status == 200 and data.get("user_id") == users["alice"], status=status)
    status, data = reopened.request("GET", V2 + "/me/theses")
    check("reprise_session_these", status == 200, status=status)

    # 7. Routes historiques et documentation ----------------------------------
    legacy = []
    for rule in registry.RULES:
        if rule.source not in (registry.SOURCE_API, registry.SOURCE_FRAMEWORK):
            continue
        path = rule.template.replace("{user_id}", "demo-user").replace("{position_id}", "1") \
            .replace("{ticker}", "ORXA.PA").replace("{assistant_turn_id}", str(uuid.uuid4()))
        status, _ = alice.request(rule.method, path, origin=False, csrf=False, cookies=False)
        expected = {registry.LEGACY_RETIRED: 410, registry.DISABLED: 404, registry.PUBLIC_PENDING_F05: 404,
                    registry.PUBLIC_PENDING_AUDIT: 404, registry.FRAMEWORK_DOCS: 404,
                    registry.PUBLIC_MAINTAINED: 200}[rule.category]
        legacy.append((rule.method, rule.template, status, expected))
    wrong = [entry for entry in legacy if entry[2] != entry[3]]
    check("routes_historiques_refus_maintenus", not wrong, checked=len(legacy), mismatches=wrong)
    status, _ = alice.request("GET", "/web-v2", origin=False, csrf=False, cookies=False)
    check("web_v2_reste_404", status == 404, status=status)

    # 7 bis. Frontend de démonstration (J2-B) : périmètre /demo-f2/ seulement
    page = alice.raw("GET", "/demo-f2/")
    csp = page.headers.get("content-security-policy", "")
    check("frontend_demo_servi", page.status_code == 200 and "/demo-f2/f2-adapter.js" in page.text
          and "default-src 'none'" in csp and "connect-src 'self'" in csp and "https://" not in page.text.split("<body")[0]
          and page.headers.get("cache-control") == "no-store", status=page.status_code)
    probes = {"/demo-f2/inconnu": 404, "/demo-f2/?x=1": 400, "/demo-f2": 308}
    seen = {p: alice.raw("GET", p).status_code for p in probes}
    seen["POST /demo-f2/"] = alice.raw("POST", "/demo-f2/").status_code
    check("frontend_demo_liste_fermee", seen == {**probes, "POST /demo-f2/": 405}, seen=seen)

    # 8. Product Analytics -----------------------------------------------------
    with engine.connect() as conn:
        tables = [r[0] for r in conn.execute(sa.text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND (tablename LIKE 'product_%' "
            "OR tablename LIKE 'analytics_%') ORDER BY 1"))]
        counts = {t: conn.execute(sa.text(f'SELECT count(*) FROM "{t}"')).scalar() for t in tables}
    check("analytics_aucune_collecte", tables and all(v == 0 for v in counts.values()),
          tables=len(tables), rows=sum(counts.values()))

    # Données métier constatées
    with engine.connect() as conn:
        rows = {t: conn.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar() for t in (
            "users", "auth_identities", "oryx_sessions", "assistant_deliveries", "cognitive_events",
            "analysis_sessions", "user_statements", "investment_theses", "portfolio_positions")}
    check("etat_base_coherent", rows["users"] == 2 and rows["auth_identities"] == 2 and rows["investment_theses"] == 1
          and rows["portfolio_positions"] == 1, rows=rows)

    for browser in (alice, bruno, reopened):
        secrets_seen += browser.secret_values()
        browser.close()
    engine.dispose()

    # Rapport, puis contrôle d'absence de secret dans le rapport lui-même
    report = {"results": RESULTS, "network_guard_blocked": network_guard.blocked()}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    secrets_seen += config.secret_strings(config.load_keys())
    secrets_seen.append(config.database_url().split("@")[0])
    leaked = [i for i, s in enumerate(secrets_seen) if s and s in text]
    check("rapport_sans_secret", not leaked, secrets_checked=len(secrets_seen))
    report = {"results": RESULTS, "network_guard_blocked": network_guard.blocked()}
    config.write_private(config.state_dir() / "smoke_report.json",
                         json.dumps(report, ensure_ascii=False, indent=2))
    failed = [r["check"] for r in RESULTS if not r["ok"]]
    print(json.dumps({"checks": len(RESULTS), "failed": failed}, ensure_ascii=False))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
