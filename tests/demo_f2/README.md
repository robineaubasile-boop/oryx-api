# Démonstration isolée F2 (J2-A, J2-B)

Véritable backend F2 (`core.f2_runtime.entrypoint.F2Envelope`, inchangé), base PostgreSQL jetable, deux
utilisateurs fictifs, données financières synthétiques et simulateurs des cinq fournisseurs externes
(Supabase, Resend, Claude, EODHD, FMP). Aucune ressource de production, aucun fournisseur réel, aucun
Railway. Ce n'est **pas** une qualification de F04-D (IP derrière proxy) ni de F04-E (drainage sous signaux
de plateforme).

J2-B : l'interface **web-v2 existante** (`web-v2/index.html`, non modifiée) est servie sur
`https://localhost:8443/demo-f2/` et raccordée à ce backend F2 par un adaptateur navigateur (voir
« Interface web »).

## Prérequis

- PostgreSQL 16 installé localement (`/usr/lib/postgresql/16/bin`).
- Python 3.11 avec le verrou existant de la CI :
  `python3.11 -m venv .venv-demo && .venv-demo/bin/pip install --require-hashes -r ci/requirements-ci.txt`.
- `openssl` (certificat local).

## Commandes

```bash
export PYTHON=.venv-demo/bin/python      # interpréteur du verrou
tests/demo_f2/demo.sh up                 # cluster jetable, migrations, invitations, serveur https://localhost:8443
tests/demo_f2/demo.sh check              # 61 contrôles fonctionnels et de sécurité (≈ 70 s : intervalle OTP de 60 s)
tests/demo_f2/demo.sh browser            # parcours web-v2 complet dans Chromium : 34 contrôles (≈ 100 s)
tests/demo_f2/demo.sh pedagogy           # J3-B : deux profils pédagogiques inférés, 20 contrôles (base fraîche)
tests/demo_f2/demo.sh profiles           # J3-B : relit ces profils depuis la base
tests/demo_f2/demo.sh guidance           # J3-C : consignes adaptées à ces profils, 15 contrôles (après pedagogy)
tests/demo_f2/demo.sh decrypter-browser  # J3-D1 : même demande Décrypter, Alice puis Bruno, dans Chromium : 9 contrôles
tests/demo_f2/demo.sh decrypter          # J3-D1 : même démonstration par HTTPS, 17 contrôles (après pedagogy)
tests/demo_f2/demo.sh education-browser  # J3-D2 : même question Éducation, Alice et Bruno, dans Chromium : 11 contrôles
tests/demo_f2/demo.sh education          # J3-D2 : même démonstration par HTTPS, 18 contrôles (après pedagogy)
tests/demo_f2/demo.sh bidirectional      # J3-D3 : apprendre dans Éducation, en bénéficier dans Décrypter, 27 contrôles (après pedagogy)
tests/demo_f2/demo.sh bidirectional-browser  # J3-D3 : Alice et Chloé dans Chromium, 11 + 4 contrôles (après pedagogy)
tests/demo_f2/demo.sh coach              # J3-E : Coach et le profil commun, cas A, B et C, 31 contrôles (après pedagogy)
tests/demo_f2/demo.sh coach-browser      # J3-E : Alice, Bruno et Chloé dans Chromium, 18 + 6 contrôles (après pedagogy)
tests/demo_f2/demo.sh portfolio          # J3-F : Portefeuille et le profil commun, cas A, B et C, 43 contrôles (après pedagogy)
tests/demo_f2/demo.sh portfolio-browser  # J3-F : Alice, Bruno et Chloé dans Chromium, 23 + 14 contrôles (après pedagogy)
tests/demo_f2/demo.sh progression        # J3-G : progression réelle dans Profil, cas A à E, 29 contrôles (après pedagogy)
tests/demo_f2/demo.sh progression-browser  # J3-G : quatre profils dans Chromium, 16 + 6 contrôles (après pedagogy)
tests/demo_f2/demo.sh up-automatic       # J4-A : à la place de up, avec le traitement pédagogique automatique
tests/demo_f2/demo.sh automatic          # J4-A : la chaîne avance seule, cas A à E, 46 contrôles (après up-automatic)
tests/demo_f2/demo.sh automatic-browser  # J4-A : Alice et Chloé dans Chromium, 7 contrôles (après up-automatic)
tests/demo_f2/demo.sh invitation alice   # lien d'activation à ouvrir dans le navigateur (opérateur)
tests/demo_f2/demo.sh down               # arrêt normal + contrôle du compte rendu
tests/demo_f2/demo.sh destroy            # suppression du cluster et de l'état
```

`decrypter` n'est joué qu'une fois par base ; s'il faut les deux, lancer `decrypter-browser` d'abord sur une base
et `decrypter` sur une autre (chaque connexion attend l'intervalle OTP de 60 s).
Les démonstrations `education*` se connectent deux fois par personne ; F2 accorde cinq codes par heure et par adresse.
`bidirectional*`, `coach*`, `portfolio*` et `progression*` créent Chloé et de nouvelles preuves : une seule de ces démonstrations par base, après
`pedagogy` ; `decrypter`, `education` et `guidance`, qui supposent les profils J3-B intacts, refusent ensuite.
`automatic` et `automatic-browser` demandent chacun une base fraîche créée par `up-automatic` ; les autres démonstrations
pédagogiques, où l'opérateur évalue lui-même, demandent `up`. `down` arrête aussi le traitement automatique.

`check`, `browser` et `pedagogy` consomment les invitations : relancer `up` après `down` réinitialise la base (destination vérifiée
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

## Interface web (J2-B)

### Lancer la démonstration dans un navigateur

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh invitation alice   # affiche https://localhost:8443/demo-f2/#invitation=…
```

1. Ouvrir le lien affiché (certificat local auto-signé : l'accepter pour `localhost` seulement, ou importer
   `tls-cert.pem`). Le jeton est dans le fragment `#…` : il n'est jamais envoyé au serveur ni journalisé, et
   l'interface le retire de la barre d'adresse dès sa lecture.
2. **Activer**, puis lier l'adresse `alice.demo@oryx-demo.invalid` : le code « reçu » s'obtient par
   `tests/demo_f2/demo.sh otp alice.demo@oryx-demo.invalid`.
3. Menu → **Recherche** : `orexia`, `velunor` ou `kambrel` → **Décrypter cette entreprise**.
4. **Décrypter** : six échanges mènent à la synthèse ; menu → **Thèses** affiche la thèse.
5. Menu → **Portefeuille** : ajouter une position. Recharger la page : la session reprend.
6. **Déconnexion** (bandeau du haut). Reconnexion : « Se connecter » avec l'adresse, puis le code (au moins
   60 s après le précédent code envoyé à la même adresse).
7. `tests/demo_f2/demo.sh down` (puis `destroy` pour tout supprimer).

`demo.sh browser` joue ce parcours dans Chromium (Playwright local, outil hors CI, épinglage SPKI du seul
certificat de la démonstration) : activation, liaison, recherche, Décrypter jusqu'à la thèse, portefeuille,
niveau, rechargement, déconnexion, connexion OTP (code faux refusé puis bon code), perte de session puis
activation de bruno dans le même navigateur ; requêtes coupées volontairement (ajout et suppression de
position, déconnexion) pour vérifier qu'aucun succès n'est affiché sans confirmation F2 ; puis cookies
`__Host-` HttpOnly / Secure / SameSite=Lax, `document.cookie` vide, aucun secret ni donnée financière en
stockage navigateur, aucun état après déconnexion, aucune requête externe ni historique, aucune erreur
JavaScript ni violation CSP. Sortie sans jeton ni code ; captures si `ORYX_DEMO_SHOTS=<répertoire>`.

### Dispositif

| Élément | Rôle |
|---|---|
| `frontend.py` | `DemoFrontend` (ASGI, en amont de `F2Envelope`) : sert la liste fermée `/demo-f2/`, `/demo-f2/f2-adapter.js`, `/demo-f2/f2-adapter.css` (GET / HEAD, sans query) et transmet tout le reste, inchangé, à F2. Page = `web-v2/index.html` lu tel quel + insertion de l'adaptateur avant son script, sans les trois liens Google Fonts. CSP `default-src 'none'`, script en ligne autorisé par son empreinte sha256, `connect-src 'self'`, `frame-ancestors 'none'`. |
| `web/f2-adapter.js` | Traduit dans le navigateur les appels historiques de web-v2 vers les routes F2 ; panneau d'authentification ; tout appel sans équivalent F2 est **refusé localement**, sans requête réseau (`__oryxDemoF2.refused`), sans aucun repli. |
| `web/f2-adapter.css` | Panneau et bandeau de session ; masque la suppression de thèse et l'analyse de portefeuille (sans route F2). |
| `web/browser_check.js` | Contrôle navigateur réel (local, hors CI). |
| `tests/web/demo_f2_adapter.test.js` | Contrats de l'adaptateur sous jsdom (CI, job `web`). |

Règles de l'adaptateur (audit J2-B) :

- **Déconnexion** : réussie seulement sur `200 {"status": "logged_out"}` (purge, rechargement, « Déconnexion
  confirmée par F2 »). `401` : présentée comme une session expirée, jamais comme une déconnexion. Tout autre
  résultat (refus, 503, réseau) : rien n'est effacé, la session reste active, un avertissement est affiché.
- **Perte de session** (401 sur `/api/v2/*`, session stockée refusée au démarrage, `user_id` différent sur
  `/me`, changement de génération dans un autre onglet) : purge de toutes les clés `oryx_*` puis
  rechargement complet ; au démarrage sans session, tout reste `oryx_*` est purgé avant le script web-v2.
- **Portefeuille** : l'affichage est toujours une copie des positions confirmées par F2 (liste relue, ou
  réponse `201 created` / `200 replaced` / `200 deleted`) ; une mutation non confirmée ne crée, ne modifie
  ni ne retire rien à l'écran et affiche « Position non enregistrée ».

Le registre F2 n'est pas modifié : `/web-v2` reste 404, les routes historiques 410 ; l'adaptateur n'appelle
que des routes `F2_AUTH`, `F2_PERSONAL` et, pour Éducation, Coach et Portefeuille, leurs routes facultatives (vérifié par `tests/test_demo_f2.py`).

| Appel historique de web-v2 | Traduction |
|---|---|
| `GET /api/user/{id}` | `GET /api/v2/me` + `GET /api/v2/me/portfolio` (l'identifiant local est ignoré) |
| `PUT …/level` | `PUT /api/v2/me/level` avec `expected_revision` (valeur locale ignorée avant connexion) |
| `POST` / `PUT` / `DELETE …/portfolio` | `/api/v2/me/portfolio[/{id}]`, `X-Oryx-Operation-Id` (réutilisé si renvoi), `X-Oryx-Expected-Revision`, puis relecture F2 |
| `GET …/theses` | `GET /api/v2/me/analysis-overview` + `GET /api/v2/me/theses/{id}` |
| `POST /decryptage` | `POST /api/v2/me/decryptage/turns` (202 : même intention renvoyée) |
| `POST /api/runtime/assistant-deliveries/{id}/ack` | `POST /api/v2/me/decryptage/ack` (`reservation_id` conservé du tour) |
| `GET /web-v2/search` | catalogue fictif local (aucune requête, aucun cours) |
| `POST /web-v2/portfolio-analyze` | `POST /api/v2/me/portfolio-analysis/turns` ; le résumé calculé par web-v2 est ignoré, F2 relit tout ; ACK après affichage, réponse facultative sous le rapport (J3-F) |
| fx-rate, checklist, suppression de thèse | refus local |
| `POST /web-chat` (session de la vue Éducation) | `POST /api/v2/me/education/turns` ; historique en mémoire dans la page (J3-D2) ; ACK lié à l'élément réellement inséré (J3-D3) |
| `POST /web-chat` (session de la vue Coach) | `POST /api/v2/me/coach/turns`, mêmes règles ; ACK de la vue Coach seulement (J3-E) |

### Limites

- Aucune route F2 de recherche ni de cotation : la recherche porte sur le catalogue fictif local ; F2
  identifie l'entreprise au premier tour Décrypter (ticker ou nom exact) ; aucun cours affiché.
- Non raccordés (aucune route F2) : Checklist, taux de change,
  suppression de thèse. Le moteur pédagogique n'est raccordé que par `demo.sh pedagogy` (J3-B,
  `docs/j3_b_pedagogical_inference.md`) et `demo.sh guidance` (J3-C, `docs/j3_c_pedagogical_guidance.md`). J3-D1 (`docs/j3_d1_decrypter_guidance.md`) :
  dans ce serveur de démonstration seulement, Décrypter adapte sa réponse au profil validé ; l'interface
  n'affiche aucun profil et aucune route n'est ajoutée. J3-D2 (`docs/j3_d2_education_guidance.md`) : de même pour
  Éducation, par une route facultative montée dans ce seul serveur. J3-D3 (`docs/j3_d3_bidirectional_learning.md`) :
  ce serveur enregistre aussi les tours Éducation, que l'opérateur fait évaluer. J3-E (`docs/j3_e_coach_guidance.md`) :
  de même pour Coach, par ses deux routes facultatives. J3-F (`docs/j3_f_portfolio_guidance.md`) : de même pour l'analyse
  de portefeuille, avec des cours synthétiques étiquetés dans le rapport.
  J3-G (`docs/j3_g_progression_profile.md`) : la vue Profil lit la progression par une route facultative, en lecture seule.
  J4-A (`docs/j4_a_automatic_chain.md`) : après `up-automatic`, un processus distinct évalue et infère sans opérateur.
- Après rechargement, l'historique des messages Décrypter n'est pas réaffiché (la thèse et l'étape le sont).
- Polices Google retirées (aucune ressource externe) : polices de repli du système.
- `browser_check.js` est local (Playwright non ajouté aux dépendances ni à la CI).

## Garde-fous d'exploitation

- **Ressources dédiées** (`guard.sh`, refus en code 3, rien n'est modifié) : répertoire d'état absolu, jamais
  `/`, `$HOME`, le dépôt ni un répertoire système, marqué `.oryx-demo-f2-state` ; données du cluster nommées
  `oryx-demo-f2-*`, jamais sous `/var/lib/postgresql`, marquées `.oryx-demo-f2-cluster` (arrêt et suppression
  exigent ce marqueur) ; port PostgreSQL jamais 5432. `destroy` ne supprime que les fichiers connus de la
  démonstration, jamais `rm -rf` sur l'état.
- **Arrêt** : `server.pid` porte l'identité du serveur (démarrage de la machine, instant de démarrage du
  processus, ligne de commande, répertoire d'état) ; `stop.py` la vérifie avant tout signal et signale par
  pidfd. Un PID réattribué ou un autre programme n'est jamais signalé.
- **Proxy** : Uvicorn sans confiance aux en-têtes proxy (`proxy_headers=False`, `forwarded_allow_ips=[]`,
  `FORWARDED_ALLOW_IPS` ignorée) ; seul le pair TCP fait foi. Ne valide pas P1 / F04-D.
- **Réinitialisation** : `seed` refuse tant qu'un serveur de démonstration est actif (identité vérifiée) et
  tant que le verrou consultatif de démonstration est tenu sur la base (le serveur le garde toute sa vie).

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
`smoke.py` contrôles · `frontend.py` interface web-v2 de la démonstration · `web/` adaptateur F2 et contrôle
navigateur · `stop.py` arrêt normal · `demo.sh` orchestration · `guard.sh` ressources dédiées ·
`pedagogy.py` démonstration J3-B · `pedagogy_evaluator.py` évaluateur simulé ·
`guidance.py` démonstration J3-C · `decrypter.py` et `web/decrypter_check.js` démonstration J3-D1 ·
`education.py` et `web/education_check.js` démonstration J3-D2 ·
`bidirectional.py` et `web/bidirectional_check.js` démonstration J3-D3 ·
`coach.py` et `web/coach_check.js` démonstration J3-E ·
`portfolio.py` et `web/portfolio_check.js` démonstration J3-F ·
`progression.py` et `web/progression_check.js` démonstration J3-G ·
`automation.py` traitement automatique, `automatic.py` et `web/automatic_check.js` démonstration J4-A ·
`guidance_classifiers.py` classificateurs simulés · `process.py` identité du serveur · `dblock.py` verrou serveur / réinitialisation · `serving.py` configuration Uvicorn.
