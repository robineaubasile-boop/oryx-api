# Démonstration isolée F2 (J2-A)

Véritable backend F2 (`core.f2_runtime.entrypoint.F2Envelope`, inchangé), base PostgreSQL jetable, deux
utilisateurs fictifs, données financières synthétiques et simulateurs des cinq fournisseurs externes
(Supabase, Resend, Claude, EODHD, FMP). Aucune ressource de production, aucun fournisseur réel, aucun
Railway. Ce n'est **pas** une qualification de F04-D (IP derrière proxy) ni de F04-E (drainage sous signaux
de plateforme).

## Prérequis

- PostgreSQL 16 installé localement (`/usr/lib/postgresql/16/bin`).
- Python 3.11 avec le verrou existant de la CI :
  `python3.11 -m venv .venv-demo && .venv-demo/bin/pip install --require-hashes -r ci/requirements-ci.txt`.
- `openssl` (certificat local).

## Commandes

```bash
export PYTHON=.venv-demo/bin/python      # interpréteur du verrou
tests/demo_f2/demo.sh up                 # cluster jetable, migrations, invitations, serveur https://localhost:8443
tests/demo_f2/demo.sh check              # 59 contrôles fonctionnels et de sécurité (≈ 70 s : intervalle OTP de 60 s)
tests/demo_f2/demo.sh down               # arrêt normal + contrôle du compte rendu
tests/demo_f2/demo.sh destroy            # suppression du cluster et de l'état
```

`check` consomme les invitations : relancer `up` après `down` réinitialise la base (destination vérifiée
avant tout `DROP`). Tests du dispositif : `pytest tests/test_demo_f2.py` (le cycle complet tourne avec
`ORYX_TEST_DATABASE_URL`, comme les autres tests PostgreSQL).

## Données

| Élément | Valeur |
|---|---|
| Origine | `https://localhost:8443` (certificat auto-signé local, `tls-cert.pem` dans l'état) |
| Utilisateurs | `alice.demo@oryx-demo.invalid`, `bruno.demo@oryx-demo.invalid` (invitations `invitations.json`) |
| Entreprises fictives | `ORXA.PA` Orexia Systemes SA, `VELU.PA` Velunor Energies SA, `KAMB.AS` Kambrel Foods NV (ISIN `ZZDEMO…`) |
| Réponses IA | simulées, étiquetées, séquence business → moat → chiffres → valorisation → risques → swot_final |
| Code OTP « reçu » | `tests/demo_f2/demo.sh otp <email>` (boîte d'envoi locale `outbox.jsonl`) |

État : `$ORYX_DEMO_STATE` (défaut `~/.oryx-demo-f2`), mode 0700, fichiers sensibles 0600, hors du dépôt.

## Protocole client attendu (J2-B)

1. `GET /api/auth/f2/csrf/bootstrap` (Sec-Fetch-Site: same-origin) → `csrf_token` + cookie de liaison.
2. Mutations : `Origin` exact, `X-Oryx-CSRF`, `Content-Type: application/json`.
3. Activation : `POST /invitation/begin` (202 `activation_started`) → `POST /invitation/complete` (200).
4. Toute nouvelle session : `POST /session/resolve {"generation_id"}` (confirmation de livraison) avant les
   routes `/api/v2/*`, qui exigent `X-Oryx-Generation-Id`.
5. Profil sans identité liée : 403 `identity_link_required` → `POST /email-link/start` (202) puis `/verify`.
6. Connexion : `POST /sign-in/start` (202 `code_sent`) → `POST /sign-in/verify` (200 `authenticated`).
   Deux OTP à une même adresse sont espacés d'au moins 60 s (429 `rate_limited` sinon).
7. Décrypter : `POST /api/v2/me/decryptage/turns` (200, ou 202 : renvoyer la MÊME intention), puis
   `POST /ack` une fois la réponse affichée ; la réponse suivante sur la même `conversation_key` est
   rattachée à l'étape ouverte.

## Fichiers

`postgres.sh` cluster jetable · `config.py` état et clés de test · `simulators.py` fournisseurs simulés ·
`network_guard.py` refus de toute connexion hors boucle locale · `seed.py` destination vérifiée, migrations,
invitations · `tls.py` certificat local · `server.py` enveloppe F2 réelle · `client.py` navigateur de contrôle ·
`smoke.py` contrôles · `stop.py` arrêt normal · `demo.sh` orchestration.
