# J3-E — Coach et le profil pédagogique commun

Démonstration isolée, données exclusivement synthétiques, fournisseurs et évaluateur simulés. Le raccordement est
dans le vrai chemin F2, **inactif par défaut** : aucune composition de production ne monte les routes Coach. Aucune
migration, aucun privilège SQL, aucune règle d'inférence ou d'adaptation modifiés.

## Résultat

**Coach se personnalise.** Même question, même contexte, même niveau déclaré : « Velunor a perdu un cinquième de ses
clients industriels. Comment raisonner pour décider de ce que je fais de ma position ? »

| | Alice | Bruno |
|---|---|---|
| Profil inféré (J3-B) | C4 application, C7 non établi | C4 découverte, C6 application |
| Ventes | rappelées en une phrase | **expliquées** |
| Coûts | **expliqués** | rappelés en une phrase |
| Capture | ![Alice](j3_e/alice-1-coach-decision.png) | ![Bruno](j3_e/bruno-1-coach-decision.png) |

**Coach enrichit le profil.** Alice et Chloé partent du même profil et voient les mêmes réponses. Dans Coach, Alice
construit son raisonnement ; Chloé réclame la décision, puis recopie une phrase d'Oryx.

| | Alice avant | Alice après | Chloé avant | Chloé après |
|---|---|---|---|---|
| C11 Thèse, dans Chromium | aucun état | **application** | aucun état | non établi |
| Décrypter, thèse et nouvelle | expliquées | **rappelées en une phrase** | expliquées | expliquées |
| Éducation, thèse et nouvelle | expliquées | **rappelées en une phrase** | expliquées | expliquées |

| Le raisonnement d'Alice | Décrypter avant | Décrypter après |
|---|---|---|
| ![Coach](j3_e/alice-4-coach-reponse.png) | ![Avant](j3_e/alice-2-decrypter-avant.png) | ![Après](j3_e/alice-5-decrypter-apres.png) |

| Éducation avant | Éducation après | Chloé, Décrypter après |
|---|---|---|
| ![Avant](j3_e/alice-3-education-avant.png) | ![Après](j3_e/alice-6-education-apres.png) | ![Chloé](j3_e/chloe-5-decrypter-apres.png) |

Le parcours de Chloé : [dans Coach](j3_e/chloe-4-coach-reponse.png), [Éducation après](j3_e/chloe-6-education-apres.png).

## Inventaire : ce qui existait

| Composant historique | Constat | Décision |
|---|---|---|
| `core/coach_engine.py` | prompt, interdits, validation socratique, question finale | réutilisé **sans modification** |
| Méthodes canoniques (`core/pedagogie_library.py`) | même sélecteur qu'Éducation | réutilisé ; le verrou de construction de thèse reste propre à Décrypter |
| `/coach`, `/web-chat` | `/web-chat` partagé avec Éducation ; un classificateur d'intention pouvait changer de moteur | restent fermées (410) ; Coach a ses routes, la vue choisit la surface |
| Portefeuille, ticker | la vue Coach de web-v2 n'en transmettait aucun | inchangé : rien n'est inventé |

## Raccordements nécessaires

Le tour, ses budgets, la lecture du profil, les consignes, la livraison canonique, l'ACK, la capture, le worker,
l'inférence et l'adaptation sont ceux de J3-B à J3-D3. Le code d'Éducation sert maintenant deux surfaces.

| Raccordement | Où |
|---|---|
| Surface `education` ou `coach`, vocabulaire fermé, **fixée par la route** et jamais lue dans la requête | `core/authz_f2/commands.py`, pont ORM, `core/authz_f2_http/education.py` |
| Prompt, articulation et protocole de question propres à Coach | `core/authz_f2/coach_generation.py` (nouveau), `core/authz_f2/education_capture.py` |
| Provenance propre : origine, versions et clés distinctes | `core/education_cognitive_runtime.py`, `core/evaluation_input.py` |
| Aides relevées sur les trois surfaces, attribution v3 | `core/cross_surface_support.py` |
| Contrat d'évaluation Coach `coach-v1` | `core/local_evaluator.py`, `core/evaluation_runtime.py` |
| Composition facultative | `core/authz_f2_http/isolated.py`, `core/f2_runtime/` |

| Inventaire F2 | J3-D3 | J3-E |
|---|---|---|
| Registre de routage | V0.4, 60 couples | V0.5, 62 couples : `POST /api/v2/me/coach/turns` et `/ack`, catégorie `f2_personal_coach` |
| Commandes du runner | 23 | 23 ; `RecordEducationTurn` et `AcknowledgeEducationDelivery` reçoivent un champ `surface` |
| Opérations du pont ORM | 6 | 6 |
| Plans de verrouillage, privilèges SQL, tables, migrations | — | aucun changement |

Éducation et Coach peuvent être montés séparément, mais la composition refuse que l'un enregistre et pas l'autre :
une aide reçue sur la surface muette serait inconnue de l'autre.

### Pourquoi un contrat d'évaluation propre

Le prompt d'évaluation commun ne dit rien d'une conclusion de décision, d'une incertitude argumentée ni d'un critère
fourni, et il admet plusieurs compétences principales. `coach-v1` ajoute ces règles au prompt commun, sans rien en
retirer, et refuse un résultat qui a plus d'une compétence principale ou plus d'une secondaire. La taxonomie, les
stades locaux, le rattachement aux capacités et l'inférence restent communs. Les versions Décrypter et Éducation
sont inchangées.

## Règles pédagogiques

| Règle | Mise en œuvre |
|---|---|
| Une demande de décision n'est ni preuve ni contradiction | sans question de Coach affichée, aucun événement ; sinon l'évaluateur ne retient rien |
| Deux conclusions peuvent être également solides | doctrine d'évaluation ; articulation : ne jamais juger une décision parce qu'elle diffère |
| Critère fourni ≠ critère choisi | la question affichée est transmise à l'évaluateur ; le critère fourni ne compte pas comme sélection |
| Aucune aide connue ≠ autonomie | un critère absent des aides n'est pas présumé venir de l'utilisateur ; seul le travail visible dans ses messages (justifier, adapter, relier, en tirer une condition) est crédité (prompt `coach-t3-prompt-bundle-v2`) |
| Information financière ≠ aide au raisonnement | doctrine d'évaluation |
| Travail propre distinct du raisonnement d'Oryx | aides affichées transmises avec leur surface ; copie sans crédit |
| Incertitude argumentée admissible | doctrine d'évaluation ; « je ne sais pas » seul n'est rien |
| Une erreur ne fait pas régresser | règle existante du moteur ; vérifiée sur Bruno |
| Une compétence principale, une secondaire au plus | contrôlé par le code |
| Comportement distinct de C1–C12 | doctrine d'évaluation ; aucun signal comportemental enregistré |
| Aucun stade, score ou XP attribué | l'évaluateur ne donne que des observations ; le moteur seul infère |
| Pas de plafond selon l'aide | aucun ; l'aide est indiquée, jamais convertie en limite |

## Les cas, tels qu'enregistrés

`coach` par HTTPS (la liste complète des messages est dans `coach_comparison.md`, répertoire d'état) :

| Cas | Enregistré par le moteur |
|---|---|
| Demande directe de décision, approbation, navigation, « Je ne sais pas » | aucune observation |
| Recopie d'Oryx | sans stade, « réponse fournie par Oryx », reçue **dans Décrypter** : aucun crédit |
| Critère fourni par Coach | C11 compréhension |
| Critère choisi, conclut « garder » (Alice) | C11 application, aucune aide connue utilisée |
| Critère choisi, conclut « réduire » (Bruno) | C11 application, explication reçue dans Décrypter |
| Incertitude argumentée (Bruno) | C11 application, indice reçu dans Décrypter |
| Se trompe (Bruno) | C6 contradictoire ; son état C6 reste « application » |
| Dans Éducation, avec une aide de Coach (Bruno) | C4 application, **explication reçue dans Coach** ; son état C4 reste « découverte » |

| Profil par HTTPS | Avant | Après |
|---|---|---|
| Alice | C4 application, C7 non établi | + C11 **application** |
| Bruno | C4 découverte, C6 application | + C11 **application** |
| Chloé | C4 application, C7 non établi | + C11 découverte |

### Deux écarts au résultat espéré

- **Alice est d'abord restée en découverte.** Au premier passage, le jugement simulé ne citait que les capacités
  C11_B et C11_C. Le moteur demande aussi C11_A (formuler la thèse) pour aller au-delà. Alice et Bruno énoncent bien
  leur thèse (« j'avais acheté parce que… ») : c'est l'**annotation simulée** qui était incomplète, et elle seule a été
  corrigée. L'incertitude argumentée et le critère fourni, qui n'énoncent pas de thèse, gardent C11_B seul.
- **Chloé obtient « découverte »** par HTTPS pour avoir raisonné avec un critère fourni. Ce n'est pas une sélection
  spontanée, et ses réponses Décrypter et Éducation ne changent pas.

## Attribution entre les trois surfaces

Les garanties J3-D3 (réception datée par le serveur, exclusions, provenance revérifiée) s'appliquent telles quelles à
Coach. Preuves dans `tests/test_coach_capture.py`, sur PostgreSQL :

| Risque | Preuve |
|---|---|
| Une demande de décision devient une preuve | `…a_decision_request_without_a_question_from_coach…` |
| Une tâche d'une surface est close par l'autre | `…a_task_of_one_surface_is_untouched_by_the_other` |
| ACK d'une autre surface ou d'autrui | `…a_conversation_and_an_ack_belong_to_one_surface` |
| Double crédit | `…a_replayed_coach_turn_is_credited_once…`, `…the_worker_evaluates_a_coach_event_once…` |
| Question confirmée pendant la génération, messages croisés | `…only_what_was_displayed_at_reception_counts` |
| Aide Éducation ↔ Coach | `…help_shown_in_one_conversation_reaches_the_other` |
| Aide Décrypter → Coach, Coach → Décrypter | `…decrypter_help_reaches_coach`, `…coach_help_reaches_decrypter_or_excludes_it` |
| Aide non confirmée ailleurs | `…an_unconfirmed_reply_elsewhere_excludes_the_reasoning` |
| Aide d'un autre utilisateur | `…help_never_crosses_users` |
| Provenance altérée | `…any_provenance_gap_is_refused` |
| Même raisonnement répété dans deux surfaces | `…the_same_reasoning_repeated_on_two_surfaces_earns_nothing_more` |
| Attribution enregistrée avant Coach | `…an_attribution_recorded_before_coach_stays_readable` |

### Le même raisonnement, deux fois

La même tâche est posée dans Éducation et dans Coach, et l'utilisateur y donne le même texte. Six variantes, par le
vrai chemin capture → évaluation → inférence → consignes : les deux ordres, avec un raisonnement complet, un
raisonnement partiel, et un raisonnement partiel que l'évaluateur juge différemment d'une surface à l'autre.

Les deux épisodes sont enregistrés, chacun avec sa provenance. Le stade, le statut des acquis et les consignes de
Décrypter restent ceux du premier. Aucun fait d'indépendance, de remobilisation ou de durabilité n'apparaît :
l'indépendance est notée « non établie », et deux moitiés d'un même raisonnement ne se complètent pas. Une seule
chose change : la note descriptive de confiance passe d'« un seul épisode » à « épisodes positifs distincts ». Le
besoin de confirmation perd alors le motif « un seul épisode », mais reste ouvert, car l'indépendance n'est pas
établie. Les règles existantes suffisent ; aucune n'a été modifiée.

L'exclusion `guided_response` de Décrypter personnalisé est **conservée**. L'aide de Coach y est donc prouvée par les
tests, sur des tours ordinaires, et non par la démonstration, où Décrypter est personnalisé.

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy                # J3-B : profils réellement inférés
tests/demo_f2/demo.sh coach                   # par HTTPS, cas A, B et C, 31 contrôles
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Dans Chromium, sur une autre base fraîche : `up`, `pedagogy`, puis `coach-browser` (18 + 6 contrôles, captures avec
`ORYX_DEMO_SHOTS=<répertoire>`). Aucune observation ni aucun profil n'est inséré directement.

## Vérifications

- Démonstrations sur bases fraîches : `coach` 31, `coach-browser` 18 + 6 contrôles réussis.
- Non-régression : `check` 61, `browser` 34, `pedagogy` 20, `guidance` 15, `decrypter` 17, `decrypter-browser` 9,
  `education` 18, `education-browser` 11, `bidirectional` 27, `bidirectional-browser` 11 + 4, tous réussis.
- Tests web : 89 réussis.
- Suite Python complète, en local (PostgreSQL 16, quatre bases) : 16 591 réussis, 87 échecs, 7 ignorés. Les 87 échecs
  sont tous dans `tests/test_v0_t08_a3.py` : une autre série locale utilisait encore la même base. Rejoué seul sur ce
  même cluster, le fichier passe entièrement (191). La CI n° 174 est verte sur `548fe2c` ; les
  corrections de clôture qui suivent n'ont que des tests ciblés, voir la CI du commit final.

## Écarts et dette à arbitrer

- **Documents de référence absents.** `Oryx_Coach_Systeme_Preuve_FINAL` et `Oryx_Systeme_Preuve_Transversal_FINAL` ne
  sont pas dans le dépôt. Seules les règles reprises dans la demande J3-E ont été appliquées.
- **Vente trop binaire, dette toujours présente.** `core/coach_engine.py` dit « VENDRE → la thèse est-elle cassée, oui
  ou non ». Réduire, une thèse partiellement affaiblie, le poids de la position ou un besoin de liquidité n'y ont pas
  de place. Non corrigé ici.
- **Une compétence principale, règle non transversale.** Le contrat commun de Décrypter et d'Éducation admet toujours
  plusieurs compétences principales. L'aligner changerait des évaluations validées.
- **« Application » sur un seul raisonnement.** Le moteur l'accorde à Alice pour C11 sur un unique événement ; il
  l'inscrit dans la confiance (un seul épisode). C'est la règle existante, non modifiée ; aucune maîtrise n'est déduite.

## Limites

- **Rien n'est démontré sur un modèle réel.** Les jugements simulés sont écrits à l'avance pour les textes connus ;
  seules la copie et l'aide disponible sont calculées. Qu'un modèle applique la doctrine Coach reste à mesurer.
- Le respect de « une compétence principale » est strict : un résultat non conforme est refusé, pas réparé, et la
  preuve est perdue.
- Un raisonnement spontané, avant toute question de Coach affichée, n'est pas capturé.
- Coach ne connaît ni le portefeuille ni le titre concerné, comme dans web-v2.
- Coach réutilise le modèle configuré pour Décrypter ; coût, latence et quotas réels sont à décider.
- Une réponse non confirmée sur **une** surface exclut pendant 24 heures les productions des **trois**.
- Un même texte envoyé à deux surfaces fait deux tours distincts : chacun n'est évalué que si une tâche y était
  affichée. Aucune règle ne rapproche les deux textes ; la répétition n'apporte simplement aucun crédit de plus.
- **Après une erreur, une répétition peut rétablir un stade.** Si des contradictions fortes ont fait baisser un stade, une
  nouvelle démonstration jugée « strong » le rétablit, même avec un raisonnement déjà donné ; jugée « medium », non.
  C'est la règle commune existante (démonstration exceptionnellement diagnostique) : elle rétablit, sans dépasser le
  stade antérieur (`tests/test_pedagogical_orchestrator.py`). Non modifiée, à arbitrer.
- Les autres limites de J3-D3 demeurent (fenêtre de 24 heures, « affiché » = inséré dans la page, copie littérale,
  synchronisation des horloges) : `docs/j3_d3_bidirectional_learning.md`.
