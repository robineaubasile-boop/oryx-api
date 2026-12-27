# J4-B3-B – Banc de qualification finale : rapport technique

27 décembre 2026. Préparation entièrement hors ligne : aucun appel payant, aucune clé. Corpus scellé, moteur, prompts et seuils inchangés.
Protocole et seuils : `docs/j4_b3_final_qualification.md`.

## 1. Conclusion

Le banc exécute les deux phases de bout en bout en simulation, avec le vrai moteur longitudinal sur une base jetable. **Rien n'est autorisé** : il reste
l'audit indépendant, la répétition sur GitHub Actions et l'autorisation du fondateur, phase par phase.

Une simulation prouve que le banc fonctionne et sait refuser. Elle ne dit rien de la qualité des modèles : ses réponses sont écrites pour être conformes.

## 2. Ce que fait chaque phase

| | 1A | 1B |
|---|---|---|
| Contenu | 40 cas d'évaluation et 50 demandes, trois passages ; 24 réponses | 8 messages des 4 parcours, trois passages, puis moteur réel |
| Modèles | Sonnet 5.6 et Haiku 5.5 | Sonnet 5.6 |
| Condition | Corpus conforme à l'empreinte `8f66dc7b…`, écrite en dur dans le banc | Attentes annotées, arbitrées et scellées ; campagne 1A complète et publiée sur GitHub ; autorisation distincte |
| Plafond | 8,50 $, 745 tentatives | 1,50 $, 55 tentatives |
| Fin | S'arrête toujours avant les parcours | Verdict par surface |

Aucun repli : le banc refuse de démarrer avec d'autres modèles, et une réponse servie par un autre modèle arrête la campagne.

**Entre les deux phases**, sans aucun appel :

1. la livraison 1A contient les fiches des huit messages, avec les réponses réellement affichées ;
2. une personne ou une IA non candidate les annote à l'aveugle, puis le fondateur arbitre ;
3. `python -m tests.qualification_j4b.final.parcours arbitrer`, puis `sceller`, contrôlent et figent le tout dans `final/parcours/` ;
4. ces fichiers sont versionnés. Toute modification ultérieure ferme la phase 1B.

Une copie ne peut pas être scellée avec un stade, ni comme « sans aide ».

## 3. Contrôles demandés

| Demande | Réponse du banc | Preuve |
|---|---|---|
| Corpus ou manifeste altéré | Refusé, même si le manifeste est refait pour concorder | `test_an_altered_corpus…`, `test_a_manifest_rewritten…` |
| 1B prématurée | Refusée à l'autorisation, à l'ouverture et à la reprise | `test_phase_1b_cannot_start…`, `test_phase_1b_needs…` |
| Plafonds, panne, registre perdu | Coût maximal réservé avant l'appel ; un appel perdu reste compté au maximum ; registre perdu = budget entier consommé, aucune reprise | `test_the_cap_holds…`, `test_a_lost_ledger…`, `test_a_lost_call…` |
| Campagne unique | Une seule par phase, même si le budget n'est pas dépensé | `test_the_final_budget…` |
| Campagne incomplète | INCOMPLETE, jamais PASS. Un échec déjà établi reste FAIL | `test_an_incomplete_campaign…`, `test_a_known_failure…` |
| Passages copiés | Règle scellée appliquée par deux programmes séparés, même résultat | `test_the_copied_passage…` |
| F-Q-49 et F-Q-50 | Trois passages publiés en détail ; appui indu signalé même toléré par le seuil | `test_the_three_passes…` |
| Recalcul indépendant | `verify.py`, sans rien importer du banc : coûts, taux, erreurs éliminatoires, complétude, parcours | 18 falsifications, toutes détectées |
| Réserves | Les trois réserves figurent dans chaque rapport ; leur retrait est détecté | idem |
| Surface non concluante | INCOMPLETE ; ne masque pas un échec de copie | `test_an_inconclusive_surface…` |
| Échecs de génération | Publiés en 1A, rappelés en 1B, jamais remplacés | `test_a_failed_generation…`, `test_no_eligible_passage…` |

Tests : `tests/test_j4b_final_phases.py` et `tests/test_j4b_actions.py`.

Résultats locaux, sur PostgreSQL 16 : 357 tests J4 réussis. Reste de la suite, 16 893 tests : 16 888 réussis, 3 ignorés, 2 en échec dans
`test_activity_orchestrator_stress.py`. Ces deux échecs existent à l'identique sur `6e2db29` : le test reconstruit l'adresse de la base avec un mot de passe masqué (`***`).
Avec une base locale dont le mot de passe est réellement `***`, ils réussissent. La CI habituelle ne se déclenche pas sur cette branche.

**Défaut corrigé, présent depuis J4-B2.** Après un seul délai dépassé côté évaluateur, la relecture du registre s'interrompait : les résultats payés
n'auraient pas été livrés automatiquement. Il n'a pas joué au n°189, qui n'a perdu aucun appel.

**Appel perdu.** À la fin d'une phase, chaque appel perdu (délai, erreur du fournisseur) a droit à un second et dernier essai. Une réponse reçue mais mauvaise n'est jamais redemandée.

## 4. Tarifs et budget

Tarifs relus sur la page officielle d'Anthropic le 27 décembre 2026, en dollars par million de tokens (entrée / sortie) : Sonnet 5.6 2 / 10 ; Haiku 5.5 0,10 / 0,50
jusqu'à 100 000 tokens, 0,50 / 2,50 au-delà ; 10 % de plus pour un traitement aux États-Unis. Ils sont identiques à ceux du banc. À revérifier si le lancement tarde.

| | Appels | Estimé | Simulé | Plafond |
|---|---|---|---|---|
| Évaluation | 213 | 3,76 $ | 3,84 $ | |
| Classification et accompagnement | 426 | 0,71 $ | 0,66 $ | |
| Réponses | 24 | 0,48 $ | 0,43 $ | |
| **Phase 1A** | **663** | **4,95 $** | **4,93 $** | **8,50 $** |
| **Phase 1B** | **36 à 48** | **0,90 $** | **0,76 $** | **1,50 $** |
| **Total** | **699 à 711** | **5,85 $** | **5,69 $** | **10 $** |

- **Estimé** : coûts réels des n°185 et n°189. Celui de l'évaluation, 0,0313 $ par cas, vient de l'audit ; je n'ai pas pu relire l'archive.
- **Simulé** : tokens moyens réels du n°189 pour Haiku ; pour Sonnet, tokens déduits de la taille des prompts et de ce coût.
- **Maximum théorique** : 48,22 $ en 1A et 8,79 $ en 1B si chaque réponse atteignait sa longueur maximale. Le plafond arrête la campagne bien avant.
- **Durée** : l'étape payante du n°185 a pris 14 minutes pour 184 appels. La 1A devrait durer moins d'une heure, pour 300 minutes disponibles.

**Risque à accepter ou non pour la 1B.** Chaque appel réserve environ 0,21 $ avant de partir. La phase s'arrête donc dès que la dépense réelle dépasse environ 1,29 $,
soit 43 % de plus que l'estimation. Elle serait alors INCOMPLETE, et la campagne unique serait consommée. En 1A, la marge est plus large : arrêt vers 8,28 $.

## 5. Répétition sur GitHub Actions

À faire **après l'audit**, sur le SHA audité. Elle ne coûte rien et n'utilise aucune clé.

1. Actions → CI → « Run workflow », branche `claude/hopeful-gates-spnczt`.
2. Mode `repetition_finale`, campagne `repetition-finale-1`.
3. Attendre le job `j4b3-repetition`, prévu pour moins de 30 minutes.
4. Contrôler : toutes les étapes vertes ; « Aucun écart » en 1A et en 1B ; deux artefacts, `j4b3-repetition-1A` et `j4b3-repetition-1B`.

La répétition ajoute deux commits de marqueurs à la branche : **le SHA distant change**, mais pas l'empreinte du banc. Elle ne se refait pas pour un même banc ;
un banc corrigé peut être répété. Le job refuse lui-même, avant d'ouvrir : mauvaise branche, relance, déclencheur automatique, 1B prématurée, corpus altéré.
Il refuse après : attente modifiée, registre perdu, second budget.

J'ai rejoué les commandes de ce job localement, avec un dépôt Git local à la place de GitHub : toutes réussissent. N'ont pas été testés : le téléchargement de l'image PostgreSQL,
l'envoi des artefacts et les droits du jeton.

## 6. Lancement réel, après validation

1. Créer l'environnement GitHub `j4b3-finale` : approbation manuelle, seule branche autorisée `claude/hopeful-gates-spnczt`.
2. Créer un espace Console dédié limité à 10 $ et une clé. La déposer dans cet environnement, secret `ORYX_QUALIF_API_KEY`.
3. Produire le modèle d'autorisation avec `template claude/hopeful-gates-spnczt 1A`, le compléter, le déposer dans la variable `ORYX_QUALIF_AUTHORIZATION_JSON`.
4. Lancer le mode `phase_1A`, campagne `finale-1A-1`.
5. Lire les 24 réponses à l'aveugle avant d'ouvrir l'artefact `j4b3-cles`. Annoter, arbitrer, sceller et versionner les parcours.
6. Nouvelle autorisation pour `1B`, puis mode `phase_1B`, campagne `finale-1B-1`.
7. Révoquer la clé.

`bilan` réunit enfin les verdicts, fonction par fonction, sans moyenne.

## 7. Limites à connaître

- **Acquis voisins** : ce contrôle ne repose que sur F-Q-41, 42 et 43, soit neuf passages. Une règle tirée des annotations les désigne, je ne les ai pas choisis.
- **Moteur** : `verify.py` recalcule les contrôles à partir des états du profil publiés, sans rejouer le moteur. Seule la relecture du registre le rejoue.
- **Compétence non prévue** par les attentes d'un parcours : ni acceptée ni refusée automatiquement, elle attend une lecture humaine.
- **Fiche Portefeuille** : elle montre désormais à l'annotateur le portefeuille que l'évaluateur reçoit. Sans cela, ils n'auraient pas jugé sur les mêmes éléments.
- **Échec en 1A** : il n'interdit pas techniquement la 1B. C'est au fondateur d'en décider avant de la payer.
- **Neutralité** : F-Q-49 seule peut révéler une présomption indue. Un PASS exclut un défaut systématique, pas un défaut fréquent.
