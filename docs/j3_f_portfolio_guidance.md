# J3-F — Portefeuille et le système de preuve transversal

Démonstration isolée, données exclusivement synthétiques ; cours, générateur, classificateurs et évaluateur simulés.
Le raccordement est dans le vrai chemin F2, **inactif par défaut** : aucune composition de production ne monte ses
routes. Aucune migration, aucun privilège SQL, aucune règle d'inférence ou d'adaptation modifiés.

## Résultat

**Cas A — le rapport se personnalise, les faits non.** Mêmes lignes, mêmes thèses, même niveau déclaré, même demande.

| | Alice | Bruno |
|---|---|---|
| Profil inféré (J3-B) | C4 application, C7 non établi | C4 découverte, C6 application |
| Valeurs, poids, composition, thèses | identiques, écrits par le serveur | identiques |
| Ventes | rappelées en une phrase | **expliquées** |
| Coûts | **expliqués** | rappelés en une phrase |
| Attentes communes, scénario | expliqués | expliqués |
| Capture | ![Alice](j3_f/alice-rapport-avant.png) | ![Bruno](j3_f/bruno-rapport-avant.png) |

**Cas B — ce qui est construit dans Portefeuille sert partout.** Alice et Chloé partent du même profil. Après le
rapport, Alice relie deux lignes de secteurs différents à une même attente et suit un scénario ligne par ligne ;
Chloé recopie une phrase du rapport.

| | Alice avant | Alice après | Chloé avant | Chloé après |
|---|---|---|---|---|
| C12 Raisonnement portefeuille | aucun état | **application** | aucun état | non établi |
| Rapport Portefeuille | expliqué | **rappelé** | expliqué | expliqué |
| Décrypter, Éducation et Coach | expliqué | **rappelé** | expliqué | expliqué |

« Expliqué » et « rappelé » portent sur les attentes communes et le scénario, pour des demandes identiques avant et
après une nouvelle connexion.

| La réponse d'Alice | Coach avant | Coach après |
|---|---|---|
| ![Réponse](j3_f/alice-reponse-au-rapport.png) | ![Avant](j3_f/alice-coach-avant.png) | ![Après](j3_f/alice-coach-apres.png) |

Autres captures : [rapport d'Alice après](j3_f/alice-rapport-apres.png) ;
Éducation [avant](j3_f/alice-education-avant.png) et [après](j3_f/alice-education-apres.png) ;
Décrypter [avant](j3_f/alice-decrypter-avant.png) et [après](j3_f/alice-decrypter-apres.png) ;
Chloé, [sa réponse](j3_f/chloe-reponse-au-rapport.png) et [Coach après](j3_f/chloe-coach-apres.png).

## Inventaire : ce qui existait

| Composant | Constat | Décision |
|---|---|---|
| `core/portfolio_analysis_engine.py` | un prompt, alimenté par un résumé écrit par le navigateur | interdits, identité et style réutilisés ; logique d'analyse remplacée dans le nouveau chemin seulement. Prompt historique identique à l'octet près (testé) |
| `/web-v2/portfolio-analyze` | route historique | reste retirée (410) |
| F2 `ListPositions`, `ListTheses` | lectures limitées à l'utilisateur connecté | réutilisées telles quelles |
| Cours | aucune source dans F2 | source injectée ; synthétique dans la démonstration, absente sinon |
| Historique de portefeuille | n'existe pas | non construit ; le rapport dit qu'il manque |
| Profil, consignes, livraison, ACK, capture, worker, inférence | J3-B à J3-E | réutilisés |
| Vue Portefeuille de web-v2 | bouton, zone de rapport ; aucune réponse possible | `index.html` inchangé ; l'adaptateur de la démonstration ajoute la zone de réponse |

Aucun arbitrage architectural majeur n'a été nécessaire.

## Raccordements

| Raccordement | Où |
|---|---|
| Contexte factuel figé, et rendu des sections SITUATION et COMPOSITION | `core/authz_f2/portfolio_context.py` (nouveau) |
| Surface Portefeuille : consignes, thèses, lecture des faits | `core/authz_f2/portfolio_generation.py` (nouveau) |
| Surface `portfolio`, fixée par la route ; faits portés par l'enregistrement du tour | `core/authz_f2/commands.py`, pont ORM, `core/authz_f2/education_generation.py` |
| Question facultative : une au plus, sans rien donner de la réponse | `core/authz_f2/education_capture.py` |
| Provenance propre, faits revérifiés avant évaluation | `core/education_cognitive_runtime.py`, `core/evaluation_input.py` |
| Aides relevées sur quatre surfaces, attribution v4 (v2 et v3 restent lisibles) | `core/cross_surface_support.py` |
| Contrat d'évaluation `portfolio-v1` | `core/local_evaluator.py`, `core/evaluation_runtime.py` |
| Composition facultative | `core/authz_f2_http/`, `core/f2_runtime/` |

| Inventaire F2 | J3-E | J3-F |
|---|---|---|
| Registre de routage | V0.5, 62 couples | V0.6, 64 couples : `POST /api/v2/me/portfolio-analysis/turns` et `/ack` |
| Commandes du runner | 23 | 23 ; `RecordEducationTurn` reçoit un champ `facts` |
| Opérations du pont ORM | 6 | 6 |
| Verrouillage, privilèges SQL, tables, migrations | — | aucun changement |

### Le contexte factuel

Le serveur lit les positions et les thèses, demande les cours, calcule valeurs et poids, puis fige le tout. Il écrit
lui-même SITUATION et COMPOSITION ; le générateur ne rédige que l'analyse. Le résumé du navigateur n'est pas transmis,
et un corps qui en contient un est refusé (400).

- Le contexte est enregistré avec la livraison, dans la même transaction, et ne change plus. La preuve porte une copie
  de ce contexte ; une différence entre les deux la fait refuser. Un rejeu rend le premier rapport.
- Un cours absent rend la valeur de la ligne, le total et **tous** les poids indisponibles, jamais nuls. Plusieurs
  devises : total et poids indisponibles, aucun taux n'est supposé.
- Toute réponse qui **ouvre une question** affiche ses propres faits, pas seulement le premier rapport (voir
  « Cohérence entre faits affichés et faits évalués »).
- Une ligne sans thèse est dite sans thèse. Seule la dernière thèse d'un titre détenu est lue.
- L'évaluateur reçoit ces faits comme contexte, sans identifiant ni date.

### Cohérence entre faits affichés et faits évalués

L'audit indépendant a relevé un risque, **confirmé** sur `049cb1c`. Les faits étaient relus à chaque tour, mais affichés
au premier rapport seulement. Si le portefeuille ou un cours changeait et qu'une nouvelle question s'ouvrait dans la même
conversation, la preuve et l'évaluateur recevaient les faits actualisés sans que l'utilisateur les ait vus. Un
« contexte » non vide envoyé par le navigateur suffisait aussi à masquer les faits d'un premier rapport.

| Situation | Avant | Maintenant |
|---|---|---|
| Nouvelle question après un changement | faits actualisés, non affichés, transmis à l'évaluateur | affichés = conservés = transmis |
| Réponse à une ancienne question après un changement | faits de cette question | inchangé |
| Précision ou indice sur la question en cours | aucun rappel des faits | inchangé |
| Ligne sans valeur calculable, ou fonds avec secteur | cours ou secteur transmis, non affiché | affiché |

Le serveur décide après la génération : si la réponse ouvre une question, il place SITUATION et COMPOSITION devant.
L'évaluation, l'inférence, les contrats et le format enregistré ne changent pas. Une question déjà ouverte par l'ancien
code garde ses faits d'alors ; cela ne concerne que d'éventuelles bases de démonstration.

![Nouvelle question avec ses faits](j3_f/alice-nouvelle-question.png)

## Règles pédagogiques

| Règle | Mise en œuvre |
|---|---|
| Rapport, composition, enveloppe, nombre de lignes, transaction ≠ preuve | seule une réponse à une question affichée peut être évaluée |
| C3 (poids, diversification visible, allocation) distinct de C12 (dépendances, rôles, thèses, scénarios) | doctrine de `portfolio-v1` |
| Une compétence principale, une secondaire au plus | contrôlé par le code |
| Donnée fournie ≠ raisonnement fourni | faits et aides sont transmis séparément à l'évaluateur |
| Concentration élevée ≠ contradiction ; fonds ≠ diversification | doctrine ; Bruno assume un poids de 53,6 % et obtient une observation favorable |
| Une erreur ne fait pas régresser automatiquement | règle existante du moteur |
| Aucun stade, score ou XP attribué | l'évaluateur ne donne que des observations |

## Les cas, tels qu'enregistrés

`portfolio` par HTTPS :

| Message | Enregistré par le moteur |
|---|---|
| Lire un rapport, ajouter ou supprimer une ligne | aucune observation |
| « Et toi, tu garderais Orexia ? » | aucune observation |
| Relie des lignes à une attente commune, suit un scénario (Alice) | C12 application, aucune aide connue utilisée ; C12_A, C12_B, C12_C |
| Le même texte, répété (Alice) | une seconde observation ; stade inchangé, aucune indépendance |
| « Deux secteurs différents, donc rien ne peut les toucher en même temps » (Alice) | C12 contradictoire ; tension ouverte, stade inchangé |
| Raisonne avec une méthode lue dans Coach (Bruno) | C12 application, **explication reçue dans Coach** |
| Poids élevé, assumé et chiffré (Bruno) | C3 application |
| « J'ai un fonds et trois secteurs, donc je suis diversifiée » (Chloé) | C3 contradictoire |
| Recopie le rapport (Chloé) | sans stade, « réponse fournie par Oryx » : aucun crédit |
| Répond avant l'affichage confirmé de la question (Bruno) | aucune observation |

| Profil par HTTPS | Avant | Après |
|---|---|---|
| Alice | C4 application, C7 non établi | + C12 **application** |
| Bruno | C4 découverte, C6 application | + C12 **application**, C3 découverte |
| Chloé | C4 application, C7 non établi | + C12 non établi, C3 non établi |

**Deux résultats à noter.** Bruno reste en *découverte* pour C3 : le moteur ne monte pas plus haut sur cette seule
preuve. Il atteint *application* pour C12 en s'aidant d'une explication : l'aide est enregistrée, mais ne plafonne pas
le stade (règle existante). Aucun stade n'a été ajusté.

## Attribution et sécurité

Preuves sur PostgreSQL, dans `tests/test_portfolio_capture.py` :

| Risque | Preuve |
|---|---|
| Lignes d'un autre utilisateur, résumé du navigateur | `…reads_the_owner_only_and_ignores_any_browser_summary` |
| Portefeuille modifié pendant ou après la génération | `…a_portfolio_change_never_rewrites_the_context_of_the_evidence` |
| Nouvelle question sur des faits changés et non affichés | `…a_task_opened_later_shows_the_facts_it_will_be_judged_on` |
| Ancienne question évaluée sur les faits d'une autre | `…an_older_task_keeps_its_facts_beside_a_newer_one` |
| Faits masqués par un historique déclaré | `…a_context_declared_by_the_client_never_hides_the_facts` |
| Fait transmis à l'évaluateur mais non affiché | `test_every_financial_fact_given_to_the_evaluator_is_displayed` |
| Rejeu | `…a_replayed_report_keeps_its_first_facts`, `…a_replayed_answer_is_credited_once` |
| Rapport ou transaction pris pour une preuve | `…reports_and_transactions_are_never_evidence` |
| Copie du rapport | `…the_worker_gives_no_credit_to_a_copied_report` |
| Aide Portefeuille ↔ Éducation, Coach, Décrypter | `…portfolio_and_conversations_know_each_others_help`, `…decrypter_and_portfolio_know_each_others_help` |
| Aide d'un autre utilisateur, tâche ou ACK d'une autre surface | `…help_never_crosses_users`, `…a_task_and_an_ack_belong_to_portfolio_alone` |
| Question confirmée après la réponse | `…only_what_was_displayed_at_reception_counts` |
| Provenance ou faits altérés | `…any_provenance_gap_is_refused` |
| Même raisonnement dans deux surfaces | `…the_same_reasoning_repeated_elsewhere_earns_nothing_more` |
| Erreur réelle | `…a_real_mistake_is_a_contradiction_but_not_a_demotion` |

Les exclusions existantes, dont `guided_response` de Décrypter personnalisé, sont **conservées**.

## Dettes de contenu

| Dette | Nouveau rapport | Reste à traiter |
|---|---|---|
| Seuils de 20 % et 30 % | absents ; interdits par la consigne | `core/portfolio_analysis_engine.py`, dont la route est retirée |
| « ETF = Diversifié » | le contenu connu du fonds et ses recoupements comptent | idem |
| Même secteur = corrélation | la consigne demande le mécanisme commun | idem |
| Thèses ignorées | lues et citées ; absence dite | — |
| Seuils des méthodes canoniques | méthodes non utilisées ici | `core/pedagogie_library.py`, toujours lue par les autres surfaces |
| Vente binaire | sans objet | `core/coach_engine.py`, déjà signalé en J3-E |

Écart au référentiel transversal : « une principale, une secondaire au plus » n'est contrôlé que pour Coach et
Portefeuille. Le contrat commun de Décrypter et d'Éducation admet toujours plusieurs compétences principales.

## Travaux futurs : détecter les dépendances entre preuves

Trois situations à garder distinctes, conformément à la décision du fondateur à la clôture de J3-E :

1. **Rétablissement d'un acquis** : après des erreurs, une démonstration déjà donnée est refaite et le stade antérieur
   revient. La règle actuelle est maintenue.
2. **Répétition dépendante** : le même raisonnement est redonné, ici ou sur une autre surface. Aucun crédit de plus.
3. **Nouvelle démonstration diagnostique** : un raisonnement autonome, sur un cas réellement différent.

Le moteur ne sait pas encore qualifier ces relations : faute de preuve, l'indépendance reste « non établie ».

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy                # J3-B : profils réellement inférés
tests/demo_f2/demo.sh portfolio               # par HTTPS, cas A, B et C, 43 contrôles
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Dans Chromium, sur une autre base fraîche : `up`, `pedagogy`, puis `portfolio-browser` (24 + 14 contrôles, captures
avec `ORYX_DEMO_SHOTS=<répertoire>`). Aucune observation ni aucun profil n'est inséré directement.

## Vérifications

Correctif de cohérence des faits (contre-épreuves : 7 échecs sur `049cb1c`, toutes réussies ensuite) :

- `portfolio` 43 ; `portfolio-browser` 24 + 14 ; `check` 61, `browser` 34, `decrypter-browser` 9, `education-browser` 11,
  `coach-browser` 18 + 6, `bidirectional-browser` 11 + 4 ; `tests/test_demo_f2.py` rejoue les démonstrations HTTPS (40).
- Tests ciblés sur PostgreSQL 16 (Portefeuille, Coach, Éducation, registre, inventaires) et tests web réussis.
- La suite complète n'a pas été rejouée en local pour ce correctif ; la CI du commit final reste à lancer.

Livraison initiale (`049cb1c`, CI n°176 verte) :

- Démonstrations sur bases fraîches : `portfolio` 41, `portfolio-browser` 23 + 14 contrôles réussis.
- Non-régression : `check` 61, `browser` 34, `pedagogy` 20, `guidance` 15, `decrypter` 17, `decrypter-browser` 9,
  `education` 18, `education-browser` 11, `bidirectional` 27, `bidirectional-browser` 11 + 4, `coach` 31,
  `coach-browser` 18 + 6, tous réussis.
- Tests web : 91 réussis.
- Suite Python complète, en local (PostgreSQL 16, quatre bases) : 16 747 réussis, 2 échecs, 7 ignorés. Les 2 échecs
  sont dans `tests/test_activity_campaign_lifecycle_stress.py` (50 000 événements, hors de ce lot) : budget de
  balayage de 10 s dépassé (`scan_budget_exceeded`), des démonstrations tournant sur la même machine. Rejoué seul, le fichier passe entièrement (16).

## Limites

- Les faits affichés listent les thèses par titre, sans en répéter le texte, que l'évaluateur reçoit : c'est l'écrit de
  l'utilisateur, et le recopier ne donne aucun crédit.
- Entre deux questions, une simple précision est rédigée à partir des faits actualisés, sans les afficher en tête. Elle
  peut donc citer un chiffre différent de celui de la question en cours. L'évaluateur la reçoit comme aide, avec les
  faits de la question.
- **Rien n'est démontré sur un modèle réel.** Les jugements simulés sont écrits à l'avance pour les textes connus ;
  seules la copie et l'aide disponible sont calculées. Qu'un modèle distingue bien C3 de C12, respecte les faits et ne
  livre pas la réponse reste à mesurer.
- Le rapport simulé dit qu'une attente commune existe sans la nommer. C'est un indice léger, transmis à l'évaluateur
  comme aide disponible, mais l'évaluateur simulé ne l'a pas compté comme utilisé.
- Aucune source de cours réelle : sans source, le rapport raisonne sans valeurs ni poids.
- La liste des lignes de web-v2 n'affiche toujours aucun cours dans la démonstration. Son total, que web-v2 affichait
  « 0.00 € », est maintenant dit indisponible par l'adaptateur ; web-v2 lui-même n'est pas corrigé.
- Positions et thèses sont lues dans deux transactions courtes successives : une modification entre les deux peut
  associer des positions et des thèses de deux instants très proches.
- 50 lignes détaillées au plus ; une thèse est coupée à 600 caractères, et le générateur en est averti.
- Un raisonnement spontané, avant toute question affichée, n'est pas capturé.
- Une réponse non confirmée sur **une** surface exclut pendant 24 heures les productions des **quatre**.
- Un résultat d'évaluation non conforme est refusé, pas réparé : la preuve est perdue.
- Modèle, coût, latence et quotas réels de Portefeuille restent à décider.
- Les autres limites de J3-D3 et J3-E demeurent : `docs/j3_d3_bidirectional_learning.md`, `docs/j3_e_coach_guidance.md`.
