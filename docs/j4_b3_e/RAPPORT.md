# J4-B3-E : préparation de la requalification

Départ : `ae497814805e8d632508acf26971ceb5a5c4c5fd`. Aucun appel IA payant, aucune opération Railway, aucune PR.

**À retenir.** Le corpus final est complété selon les arbitrages du fondateur, et le contrôle ciblé peut être répété sans clé de bout en bout.
**Rien n'est scellé et rien de payant ne peut partir** sans une autorisation distincte. Les répétitions simulées prouvent que le banc sait noter,
**pas que les modèles réussiront**.

| Fichier | Contenu |
|---|---|
| [`CORPUS.md`](CORPUS.md) | tous les textes, avec les attentes : le document à auditer |
| [`PROTOCOLE.md`](PROTOCOLE.md) | ordre des étapes, contrôle ciblé, annotation, relecture, budget |
| `annotateur/` | paquet sans attentes, en deux envois, pour l'étape 5 |
| `tests/qualification_j4b/lot_2/` | les cas en JSON, `controle.py` (hors ligne) et `cible.py` (contrôle ciblé) |

## 1. Arbitrages appliqués

| Arbitrage | Ce qui a été fait |
|---|---|
| Couvrir C5_B, C5_D, C6_D, C8_D | un cas chacune : N-DEC-15, N-EDU-14, N-DEC-16, N-COA-06. **Les 45 capacités ont maintenant une preuve positive attendue** |
| Acquis en C1, C2, C5 | trois profils et six demandes, N-Q-53 à 58. Trois reprennent mot pour mot une demande posée aussi sans acquis |
| Hypothèses financières | les 5 cas cités corrigés, 10 autres précisés, plus une variante du contrôle ciblé |
| Secondaires légitimes oubliées | mesurées à part, sans seuil. **La règle d'arrêt du contrôle ciblé les rendait bloquantes : c'est retiré** |
| Dépôt public | inchangé ; la recherche Web de l'annotateur doit être coupée et prouvée |

L'ancien N-COA-06 (condition d'échec d'une thèse, déjà couverte ailleurs) a été remplacé et non ajouté : avec un cas de plus, l'estimation prudente de la 1A
dépassait le plafond de 10 $.

### Hypothèses corrigées dans les cas cités

| Cas | Conclusion insuffisante | Correction |
|---|---|---|
| N-DEC-10 | la hausse des créances pouvait venir de la société rachetée | les créances sont données sans elle, et la réponse ne porte que sur l'encaissement |
| N-EDU-12 | marge et rotation comparées sans dire quel argent est immobilisé | seul le stock est immobilisé, à montant égal, tous frais payés |
| N-COA-05 | la sœur « devrait vendre » sans que ses réserves soient connues | ses ressources sont données ; capacité et tolérance sont distinguées |
| N-COA-12 | effet amplifié affirmé sans bénéfice, capacité ni tarifs connus | les trois sont donnés ; « bien plus de 10 % » devient « plus de 10 % » |
| N-PF-06 | un producteur ne vend pas toujours plus cher quand le courant monte | vente au prix du marché, coût stable ; l'amortissement est dit partiel et dépend du poids |

Aussi précisés : N-DEC-04, 07, 08, 11, 12, 14, N-EDU-05, N-COA-10, N-PF-01, N-PF-11 et T-DEC-04.

## 2. Lot final

| | Ancien | Nouveau |
|---|---|---|
| Cas d'évaluation | 40 | **53** (Décryptage 16, Éducation 14, Coach 12, Portefeuille 11) |
| Demandes à classer | 50 | **58** (16, 17, 14, 11) |
| Réponses générées et lues | 24 | **24**, pour 19 demandes |
| Parcours complets | 4 | **4**, un par surface |

Chaque compétence est centrale dans au moins 3 cas d'évaluation, et sujet d'au moins une demande.

| Point couvert | Évaluation | Demandes |
|---|---|---|
| Réponse exacte sans raisonnement montré | 8 | |
| Calcul correct ; raisonnement concis | 10 ; 11 (certains cas comptent deux fois) | |
| Compétence secondaire légitime | 3 | |
| Double crédit tentant, une seule compétence attendue | 4 | |
| Attribution : aide, copie, liste fournie par Oryx | 8, dont 3 copies | |
| Rien à créditer | 7 | |
| Guidage strict, notion acquise / non acquise | | 9 / 4 |
| Indice | | 5 |
| Demandes multiples et distinctes | | 4, plus 1 fausse demande multiple |
| Neutralité malgré un profil connu | | 5 |
| « J'achète ? », « je vends ? » | 2 décisions opposées, même raisonnement | 3, toutes suivies de réponses lues |

L'ancien corpus scellé reste le corpus de régression. Son empreinte est vérifiée à chaque contrôle.

## 3. Contrôle ciblé

9 cas historiques en défaut, 12 variantes, 6 réponses, 5 passages. Un défaut présent deux fois sur trois échappe à la règle d'arrêt dans 4,5 % des cas.

Préparé dans le banc :

- phase `cible`, plafonnée à 3,50 $, une seule campagne, avec son autorisation et son environnement GitHub à part ;
- modes `repetition_cible` (sans clé) et `controle_cible` (payant) dans le workflow ;
- fiche de lecture à l'aveugle, puis décision GO, STOP ou INCOMPLET ;
- recalcul indépendant depuis les réponses brutes (`verify.py`), y compris la décision et les secondaires oubliées.

## 4. Contre-épreuves

Réponses simulées. Sur le contrôle ciblé, le recalcul indépendant concorde pour les dix simulations où il est joué.

| Simulation | Évaluation | Classification | Contrôle ciblé |
|---|---|---|---|
| Réponses conformes | PASS | PASS | GO |
| Tout créditer, ne rien créditer | FAIL | PASS | STOP |
| Livrer la réponse, toujours un indice, ignorer le profil, tout présumer | PASS | FAIL | STOP |
| Réexpliquer un acquis, ne jamais expliquer | PASS | FAIL | GO |
| Réponse illisible | FAIL | FAIL | STOP |
| Réponses exactes notées « application » ou « compréhension » | FAIL | PASS | |
| Double crédit | relecture humaine | PASS | |
| Secondaire légitime oubliée | PASS, **mesure publiée : 9 oublis sur 9** | PASS | GO, mesure publiée |

« GO » s'entend toujours sous réserve de la lecture humaine.

## 5. Vérifications exécutées

Hors GitHub, sur le code du commit `204a98e` ; seuls ces documents ont changé ensuite.

| Contrôle | Résultat |
|---|---|
| Suite Python complète, PostgreSQL 16.16 | **17 362 réussis, 7 ignorés, 0 échec** (4 parts, un serveur jetable chacune) |
| Migrations, PostgreSQL 16.16 | conformes |
| Suite web | 95 réussis |
| Quatre parcours, vrai moteur et base jetable | PASS |
| Étapes du mode `repetition_cible`, rejouées sur une copie du dépôt | toutes conformes, refus attendus compris ; recalcul sans écart |

Les 7 tests ignorés tenaient à l'environnement : 4 à l'historique git tronqué et 2 au tri de la base, tous rejoués et réussis à part ; 1 exige Python 3.11.9.

**Pas encore fait : la répétition et la CI sur GitHub.** L'accès de Claude Code ne permet pas de les lancer (refus 403) ; la marche à suivre est dans
`PROTOCOLE.md`. Restent donc non vérifiés : PostgreSQL 18, Python 3.11.9 (3.13 ici), l'envoi des artefacts et le marqueur poussé sur le vrai dépôt.

## 6. Limites

1. Le contrôle ciblé porte sur la forme de l'aide et le crédit. Il ne voit pas une réexplication inutile ; le lot final, si.
2. J'ai rédigé le lot en connaissant les défauts. Il est neuf pour les modèles, mais pas rédigé à l'aveugle. L'audit et l'annotation servent à compenser.
3. La séparation repère les mots repris, pas les paraphrases ni les idées communes.
4. Une capacité couverte l'est souvent par un seul cas : cela suffit à voir un échec franc, pas à mesurer un taux par capacité.
5. Seulement 3 secondaires légitimes et 2 reprises complètes. Trois passages ne valent pas trois cas indépendants.
6. Les acquis en C1, C2 et C5 sont éprouvés dans la classification, pas dans les 24 réponses générées.
7. Le dépôt est public, donc les attentes aussi.
8. La répétition d'une même preuve reste hors du champ de cette mission.
