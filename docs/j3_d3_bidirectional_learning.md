# J3-D3 — Apprentissage bidirectionnel Décrypter ↔ Éducation

Démonstration isolée, données exclusivement synthétiques, fournisseurs et évaluateur simulés. Le raccordement est
dans le vrai chemin F2, **inactif par défaut** : aucune composition de production ne monte la route Éducation ni
n'active la capture. Aucune migration, aucun privilège SQL supplémentaire.

> **Depuis J3-E** (`docs/j3_e_coach_guidance.md`), les mêmes mécanismes servent Coach : les aides relevées viennent des
> trois surfaces (attribution `cross-surface-support-v3`). Les règles ci-dessous sont inchangées.

## Résultat

Même demande Décrypter, mêmes données financières, même niveau déclaré : « Si Velunor perdait un cinquième de ses
clients industriels, que deviendraient ses ventes et sa marge ? » Entre les deux, une leçon et deux exercices dans
Éducation. Alice raisonne ; Chloé, partie du même profil, recopie les explications d'Oryx.

| | Alice avant | Alice après | Chloé avant | Chloé après |
|---|---|---|---|---|
| C4 Moteur de revenus | application | application | application | application |
| C6 Structure de coûts | aucun état | **application** | aucun état | non établi |
| Ventes, dans la réponse | rappel | rappel | rappel | rappel |
| Coûts, dans la réponse | expliqués | **rappelés en une phrase** | expliqués | expliqués |

| Alice avant | Alice après | Chloé après |
|---|---|---|
| ![Alice avant](j3_d3/alice-1-decrypter-avant.png) | ![Alice après](j3_d3/alice-3-decrypter-apres.png) | ![Chloé après](j3_d3/chloe-3-decrypter-apres.png) |

Les exercices : [Alice](j3_d3/alice-2-education-exercice.png), [Chloé](j3_d3/chloe-2-education-exercice.png). Les
consignes et réponses complètes, avant et après, sont écrites par la démonstration dans
`bidirectional_comparison.md` (répertoire d'état).

**Ce que le moteur a refusé d'accorder.** Dans une première version de l'exercice, Alice ne raisonnait que sur les
volumes. Le moteur n'en a déduit qu'un stade *découverte* en C6 (`localized_scope_not_representative` : une seule
capacité couverte) et Décrypter n'a pas changé. La règle n'a pas été touchée ; c'est l'**exercice** qui demande
désormais aussi l'effet d'une baisse de prix. L'étape intermédiaire reste visible : après la seule reformulation,
Alice est en découverte.

## Le chemin

| Étape | Composant | Nouveau ? |
|---|---|---|
| Réponse Éducation canonique, puis ACK | `core/assistant_delivery.py`, table `assistant_deliveries` | surface `education` ajoutée |
| Capture | primitives de `core/cognitive_capture.py` | réutilisées ; règles propres dans `core/education_cognitive_runtime.py` |
| Aides affichées, deux surfaces | `core/cross_surface_support.py` | oui |
| Entrée de l'évaluateur | `core/evaluation_input.py` | contrôle de provenance propre à chaque origine |
| Évaluation | `core/evaluation_runtime.py` : mêmes prompts, contrats et validations que Décrypter V4 | versions propres `education-v1` |
| Observations, dossier, inférence, lecture validée | étapes 3 à 6, `core/pedagogical_orchestrator.py` (J3-B) | non |
| Consignes Décrypter | `core/pedagogical_guidance.py`, `core/authz_f2/decryptage_guidance.py` (J3-C, J3-D1) | non |

La restriction de surface de `evaluation_input.py` n'est pas levée : elle devient une liste fermée d'origines,
chacune avec sa provenance exacte (versions, propriétaire, conversation, livraison qui pose la tâche, livraison de
chaque contribution, livraison de chaque aide, textes identiques). Les empreintes, versions et reprises des
évaluations Décrypter existantes sont inchangées ; un run est toujours repris avec son propre jeu de versions.

## Conversation ou tâche

Une question posée dans Éducation ne démontre rien. Un événement ne s'ouvre que si Oryx **pose** un exercice et
que l'interface a déclaré l'avoir affiché. Le générateur le signale par un marqueur privé
(`<!--ORYX_TASK:new|done-->`), retiré avant affichage. Le marqueur ne fait que découper : il n'est ni une preuve,
ni un jugement, et n'est pas transmis à l'évaluateur. Marqueur ambigu ou absent : rien ne s'ouvre.

## Prévu, affiché, raisonné

| | Source | Effet |
|---|---|---|
| Support prévu (consignes, focus, plan) | jamais enregistré dans la capture | aucun |
| Support affiché | livraison canonique confirmée par l'ACK | aide **disponible**, transmise à l'évaluateur avec sa surface |
| Raisonnement produit | message envoyé après l'affichage d'une tâche | seule preuve possible |

- L'ACK établit l'affichage déclaré par l'interface, jamais la compréhension.
- L'historique envoyé par le navigateur sert à générer la réponse ; il n'est jamais une aide attestée.
- L'évaluateur ne reçoit ni stade courant, ni consignes, ni résultat espéré, ni marqueur.
- Aides relevées : toute la conversation, plus les 24 dernières heures sur les deux surfaces.
- Le niveau d'aide ne plafonne rien. L'évaluateur décide si une aide a servi ; il l'indique, sans pénalité
  automatique.

### Contexte causal d'un message

Un message répond à ce qui était affiché **quand le serveur l'a reçu**, pas à ce qui l'est quand sa réponse est
enregistrée, plusieurs secondes plus tard. L'instant de réception est pris par le serveur avant toute génération :
entrée de la route pour Éducation, création de la réservation du tour pour Décrypter (une reprise garde la première
réception). Il est conservé avec la livraison et revérifié par `evaluation_input.py`.

| Pendant la génération | Effet |
|---|---|
| Une tâche est confirmée | elle ne reçoit pas le message |
| La tâche est close ou remplacée | le message n'est rattaché ni à l'une ni à l'autre |
| Une aide déjà générée est confirmée | affichage incertain au moment du message : exclusion `unconfirmed_help` |
| Une aide est générée | elle n'est ni une aide de ce message, ni un motif d'exclusion |
| Un message reçu plus tard est enregistré avant | chronologie inconnue : exclusion `unordered_turn` |

Règles versionnées : capture `education-cognitive-runtime-v2`, attribution `cross-surface-support-v2`. Une capture
v1 n'a pas cette garantie : elle n'est plus évaluable. Une base de démonstration antérieure est à recréer (`destroy`, puis `up`).

L'ACK est lié à l'élément que web-v2 a réellement inséré pour cette réponse, jamais à un nombre de messages. Une
réponse sans élément, ou indiscernable d'une autre attendue en même temps, n'est pas confirmée.

### Exclusions techniques

Le motif est écrit dans les métadonnées immuables de la livraison. Il est appliqué deux fois : la découverte ne
propose pas l'événement (SQL), et la construction de l'entrée le refuse (`ExcludedFromEvaluation`).

| Motif | Cas |
|---|---|
| `guided_response` | l'événement s'appuie sur une réponse **personnalisée** de Décrypter (limite relevée en J3-D1) |
| `unconfirmed_help` | une réponse récente n'a pas été confirmée : l'autonomie ne peut pas être établie |
| `too_much_help` | plus de 40 aides : l'inventaire n'est jamais tronqué en silence |
| `unordered_turn` | un message reçu plus tard a été enregistré avant celui-ci |

## Les sept cas, tels qu'enregistrés

| Cas | Enregistré par le moteur |
|---|---|
| Demande une définition | aucune observation, aucune faiblesse |
| « J'ai compris. » | aucune observation |
| Recopie Oryx | observation sans stade, « réponse fournie par Oryx » : aucun crédit |
| Reformule avec ses mots | C6 compréhension, explication d'Oryx utilisée |
| Applique à un cas nouveau | C6 application, indice d'Oryx utilisé |
| Se trompe (Bruno) | C6 contradictoire ; son état C6 reste « application » |
| Utilise une aide de l'autre surface (Bruno) | C4 application, **explication reçue dans Décrypter** ; son état C4 reste « découverte » |

Aucun de ces résultats n'établit un **transfert autonome** : les raisonnements d'Alice ont été produits avec aide.

## Contre-épreuves

`tests/test_education_capture.py`, sur PostgreSQL :

| Risque | Preuve |
|---|---|
| Conversation prise pour une preuve | `…a_conversation_without_a_task_is_never_evidence` |
| Tâche jamais affichée | `…a_task_exists_only_once_displayed` |
| Historique du navigateur | `…the_browser_history_is_never_authenticated_support` |
| Aide non confirmée, sur l'une ou l'autre surface | `…a_pending_reply_excludes…`, `…unconfirmed_education_help_excludes_the_decrypter_turn` |
| Aide croisée | `…decrypter_help_reaches_education…`, `…education_help_reaches_decrypter` |
| Tour personnalisé évalué comme autonome | `…a_personalized_decrypter_reply_is_never_an_autonomous_stimulus` |
| Double crédit | `…a_replayed_turn_returns_the_first_reply_and_adds_nothing`, `…evaluates_an_education_event_once` |
| Provenance altérée ou d'autrui | `…any_provenance_gap_is_refused`, `…users_are_isolated` |
| Tâche confirmée ou remplacée pendant la génération | `…a_task_confirmed_during_the_generation…`, `…a_task_replaced_during_the_generation…`, `…a_done_reply_never_closes_another_task` |
| Aide confirmée ou générée pendant la génération, Éducation | `…help_confirmed_during_the_generation…`, `…help_generated_after_the_message…` |
| Les mêmes, vers Décrypter | `…education_help_confirmed_during_a_decrypter_generation…`, `…education_help_generated_during_a_decrypter_generation…` |
| Messages croisés, reprise d'un tour | `…a_later_message_recorded_first…`, `…a_decrypter_turn_overtaken…`, `…a_resumed_decrypter_turn_keeps_its_first_reception` |
| Aide Éducation sans provenance dans Décrypter | `…every_help_of_a_decrypter_contribution_is_proven` |
| Panne pendant l'ACK | `…a_fault_during_the_ack_leaves_the_reply_unconfirmed` : tout est annulé, l'ACK peut être rejoué |

`tests/web/demo_f2_adapter.test.js`, sur la vraie page web-v2 : un autre message inséré, une seule réponse insérée sur
deux, vue vidée pendant la génération, réponses identiques attendues ensemble, plusieurs ACK refusés puis rejoués.

## Évolutions de F2

| Inventaire | J3-D2 | J3-D3 |
|---|---|---|
| Registre de routage | V0.3, 59 couples | V0.4, 60 couples : `POST /api/v2/me/education/ack`, facultatif |
| Commandes du runner | 21 | 23 : `RecordEducationTurn`, `AcknowledgeEducationDelivery` |
| Opérations du pont ORM | 4 | 6, avec la seule sonde de transaction |
| Plans de verrouillage, privilèges SQL, tables, migrations | — | aucun changement |

Avec la capture, le corps du tour ajoute `conversation_key` et `client_turn_id`, sa réponse `assistant_turn_id` et
`delivery_status`. Sans elle, le contrat J3-D2 est inchangé et l'ACK répond toujours 404. Seul
`tests/demo_f2/server.py` l'active (`F2Resources.education_capture`).

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy                # J3-B : profils réellement inférés
tests/demo_f2/demo.sh bidirectional           # par HTTPS, sept cas, 27 contrôles
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Dans Chromium (15 contrôles, captures avec `ORYX_DEMO_SHOTS=<répertoire>`), sur une autre base fraîche :
`up`, `pedagogy`, puis `bidirectional-browser`. Aucune observation ni aucun profil n'est inséré directement.

## Vérifications

- Démonstrations sur bases fraîches : `bidirectional` 27, `bidirectional-browser` 11 + 4 contrôles réussis.
- Non-régression : `check` 61, `browser` 34, `pedagogy` 20, `guidance` 15, `decrypter` 17, `decrypter-browser` 9,
  `education` 18, `education-browser` 11, tous réussis.
- Tests web : 82 réussis. Suite Python complète : voir la CI du commit.

## Limites

- **Rien n'est démontré sur un modèle réel.** Les jugements de l'évaluateur simulé sont écrits à l'avance pour les
  textes connus ; seules la copie et l'aide disponible sont calculées. La chaîne, l'attribution et l'inférence sont
  réelles. Qu'un modèle place correctement le marqueur reste à mesurer.
- Une copie est reconnue par le simulateur si elle est littérale. Reconnaître une paraphrase servile dépendra du
  modèle d'évaluation.
- Une réponse jamais confirmée (page fermée ou rechargée) exclut les productions des 24 heures suivantes, et toute
  la suite de sa conversation. C'est prudent, mais des preuves valables seront perdues.
- Une aide vue il y a plus de 24 heures dans une autre conversation n'est pas transmise à l'évaluateur. Une aide
  reçue hors d'Oryx est inconnue.
- Un exercice laissé sans clôture reste ouvert et n'est jamais évalué.
- Un renvoi du même tour relance le générateur, mais seule la première réponse enregistrée est rendue. Si le premier
  envoi Éducation avait échoué avant tout enregistrement, le renvoi est daté de sa propre réception : le serveur n'a
  aucune trace du premier. L'interface de démonstration ne le fait jamais (nouvel identifiant à chaque envoi).
- La réception d'un tour Décrypter est datée par PostgreSQL, les confirmations par l'application. La démonstration
  tient sur une seule machine ; ailleurs, les horloges devront être synchronisées avant toute activation.
- « Affiché » veut dire inséré dans la page, même si l'utilisateur regardait une autre vue à cet instant.
- Les réponses à une question personnalisée de Décrypter ne sont plus évaluées du tout : dans la démonstration,
  Décrypter ne produit donc plus de preuve après un tour personnalisé, jusqu'à une réponse ordinaire.
- La dépendance entre preuves (plusieurs exercices proches) relève des règles longitudinales existantes, non
  requalifiées ici.
- Le worker d'évaluation n'est lancé que par l'opérateur de la démonstration.
