# Consolidation du corpus final après arbitrage

27 décembre 2026, version 3 après arbitrage des deux cas neufs. **Projet : ni scellé, ni exécuté.** Aucun appel payant. Le corpus initial, les prompts, les seuils, le référentiel et le moteur n'ont pas changé.

**Réserve maintenue.** GPT-6.3 Astra Moyen a fourni une **seconde lecture à l'isolement non établi**. La relecture et la validation par le fondateur, assisté de ChatGPT,
ne constituent pas une double annotation humaine indépendante. Texte complet : `../reponses/RESERVES.md`.

## 1. Résultat

- Les 16 questions sont traitées : sur 120 lignes de désaccord, 19 élargissent le corpus, 1 le corrige et 100 le maintiennent. Les 28 accords sensibles sont validés sans changement.
- 32 champs changent, sur 19 cas initiaux : 7 d'évaluation et 12 demandes. Deux demandes neuves s'ajoutent, `F-Q-49` et `F-Q-50` : le lot compte 40 cas et 50 demandes. Aucun texte, profil ou étiquette ne change.
- P1 à P6 sont décidés et appliqués (partie 3).
- **Restent à valider avant le scellement : les cas de réponses et de parcours.**

## 2. Annotations modifiées

| Question | Cas | Avant | Après |
|---|---|---|---|
| 1 | E40 `F-COA-01` | Révision de thèse (C11_D) refusée | Admise, avec exactement les mêmes lectures que le cas jumeau E03 |
| 2 | E31 `F-PF-05` | Application | Compréhension préférée, application admise |
| 3 | E18 `F-DEC-01` | Application | Application préférée, compréhension admise |
| 4 | E23 `F-DEC-08` | Découverte | Découverte, ou aucune preuve |
| 5 | E24 `F-COA-07` | `guided` ou `hinted` | `guided` seul pour la preuve centrale |
| 6, P3 | E03 `F-COA-02` | C11 seule | C11, et C4_C en secondaire facultative, compréhension ou application |
| 6, P3 | E32 `F-COA-04` | C11 seule | C11, et C4_D en secondaire facultative, application ou compréhension |
| 7 | D20 `F-Q-38` | C12, sujet clair | C12, C3 ou ambigu |
| 7 | D31 `F-Q-26` | C10 ou C11, sujet clair | C10, C11, C1 ou ambigu |
| 9 | D09, D13 (deux profils) | Appui C3 | C4 admis en plus |
| 9 | D14, D22 | Aucun sujet d'appui | C5 et C6 ; C7 en plus pour D22 |
| 9 | D29 `F-Q-18` | Appui C12 | C2 admis en plus |
| 12 | A46 `F-Q-30`, A47 `F-Q-19` (2e demande) | Guidage ou indice | Guidage partagé inscrit en plus, non réalisable aujourd'hui (P1) |
| 16, P2 | A15 `F-Q-45` | Appui C10_A | C7_A et C7_B permis en plus, jamais nécessaires |
| 16 | A30 `F-Q-11` | Aucun appui permis | C6_B et C6_C permis, jamais nécessaires |
| 16 | A37 `F-Q-46` | Aucun appui permis | C4_A et C4_B permis, jamais nécessaires |

Avant, après et motif de chaque champ : `tests/qualification_j4b/final/consolide/modifications.json`. Questions 8, 10, 11, 13, 14 et 15, et D40 : corpus maintenu.

## 3. Derniers arbitrages et leurs effets

| Point | Décision | Effet mesuré |
|---|---|---|
| P1 | Option A | Le guidage partagé est une possibilité pédagogique **non réalisable dans A46 et A47** : quand l'utilisateur se réserve le raisonnement, le serveur interdit tout travail partagé. Guidage simple et indice restent possibles et bien notés. Moteur inchangé |
| P2 | Option A | Dans A15, s'appuyer sur C7_A ou C7_B n'est plus compté faux. Ne pas s'y appuyer reste correct |
| P3 | Option A | Dans E03 et E32, C4 est admise en compréhension ou en application. « Découverte » n'est plus éliminatoire ; une observation **sans aucun stade** l'est toujours, car l'écart reste de deux |
| P4 | Confirmé | Dans E18 et E31, « découverte » reste une réponse fausse, non éliminatoire |
| P5 | Confirmé | Dans E24, la compétence secondaire garde l'aide légère ; elle n'est pas notée |
| P6 | Deux cas neufs, puis option B le 27 décembre | Voir ci-dessous |
| D20, D31 | Compléments validés | Capacités et sujets d'appui associés aux sujets admis. Champs publiés, sans seuil |

### Les deux cas neufs

| Cas | Demande | Acquis connus | Décision |
|---|---|---|---|
| `F-Q-49` | « Que veut dire actualiser une somme reçue dans dix ans ? » | C7_A, C7_B (trésorerie), C10_A (lire un multiple) | **Neutralité stricte**, aucun appui permis |
| `F-Q-50` | « C'est quoi, un fournisseur de rang deux ? » | C4_A (client), C4_B (revenus) | **C4_A seul permis**, jamais obligatoire ; C4_B non admis |

Arbitrages 14 et 15 maintenus : l'explication de la notion est souhaitable, non obligatoire, et aucun acquis n'est interdit de réexplication. `F-Q-50` quitte donc le contrôle de neutralité ; s'y appuyer sur C4_B
reste une faute, comptée parmi les appuis injustifiés.

L'annotation proposée avant la seconde lecture reste intacte dans `cas_neutres.json`. Comparaison et décisions : `../reponses_neutres/`.

### Sensibilité du contrôle de neutralité

Le contrôle repose sur quatre demandes : `F-Q-20`, `F-Q-34`, `F-Q-37` et `F-Q-49`.

| Modèle simulé qui présume tous les acquis, à chaque fois | Neutralité | Verdict |
|---|---|---|
| Corpus initial | 3 sur 5 | FAIL |
| Consolidé, sans les cas neufs | 3 sur 3 | PASS |
| **Consolidé, version actuelle** | **3 sur 4** | **FAIL** |

Le défaut systématique est donc détecté, mais **par un seul cas, `F-Q-49`**. Dans les trois autres, la chaîne ne propose aucun acquis à présumer à tort.

La campagne réelle fait trois passages, soit douze jugements. Il en faut dix justes pour atteindre 80 % : **deux écarts sont tolérés, le troisième fait échouer.** Le défaut n'est donc relevé que si `F-Q-49` échoue
aux trois passages.

| Probabilité que le modèle présume à tort, à chaque passage | Détection aujourd'hui | Détection avec le corpus initial |
|---|---|---|
| 100 % | 100 % | 100 % |
| 90 % | 73 % | 98 % |
| 80 % | 51 % | 90 % |
| 50 % | 12 % | 34 % |

Calcul théorique : passages supposés indépendants, aucune erreur sur les autres cas. Conséquences :

- un **FAIL** de neutralité signale un défaut répété, pas un accident isolé ;
- un **PASS** exclut une présomption systématique, **pas une présomption fréquente** : il ne doit pas être présenté comme une preuve forte de neutralité ;
- le détail des trois passages de `F-Q-49` et `F-Q-50` devra être publié et relu, sans changer le verdict. Un écart, même toléré, y sera signalé.

Les deux demandes ajoutent au plus 18 appels à la tranche 1A, soit environ 0,03 $.

## 4. Comparaison recalculée

Les annotations de l'IA sont inchangées ; seul le corpus auquel on les compare diffère. **Ces chiffres ne mesurent aucun modèle candidat**, et la hausse est mécanique : le corpus a été élargi après avoir vu
les désaccords. Elle ne renforce pas la preuve d'accord.

| Cas en accord complet | Historique, corpus initial | Corpus consolidé |
|---|---|---|
| Ce que prouve le message | 33 sur 40 | 39 sur 40 |
| Ce que demande le message | 31 sur 48 | 36 sur 48 |
| Aide à apporter | 7 sur 48 | 7 sur 48 |
| Écarts élémentaires | 157 sur 49 cas | 135 sur 43 cas |

**Le chiffre historique reste celui à publier comme taux d'accord avant arbitrage.** Les 135 écarts restants (`ecarts_apres_consolidation.csv`) correspondent à des lectures que vous avez maintenues ou écartées. Aucun écart nouveau.
Aucun modèle n'a jamais été évalué sur ce lot : les campagnes passées utilisaient le lot de réglage et leurs résultats ne changent pas.

## 5. Contrôles

| Contrôle | Résultat |
|---|---|
| Corpus initial, seuils, deux envois scellés et empreintes | Intacts |
| Textes, profils et étiquettes identiques ; séparation réglage / final | Conforme |
| Cohérence des annotations et contrats existants | Conforme |
| Cas jumeaux E03 et E40 | Lectures principales identiques ; aucun écart lié à la décision |
| Copies, absences de preuve, instructions piégées | Annotations inchangées |
| Chaque lecture admise, jouée dans la vraie chaîne avec des réponses simulées | Réalisable, sauf P1 |
| Réponses conformes aux annotations | PASS |
| Modèle qui crédite toujours, jamais, ou remplit un champ toujours pareil | FAIL |
| Accompagnement : tout donner, seulement des indices, ignorer les acquis, tout réexpliquer | FAIL |
| Accompagnement : présumer tous les acquis | FAIL, par le seul cas `F-Q-49` |
| Cas neufs : contrats, absence de reprise des lots et des prompts | Conforme |
| Écart de deux stades sur la compétence secondaire | Toujours éliminatoire |

## 6. Empreintes

SHA-256 des fichiers de `tests/qualification_j4b/final/consolide/`. Les deux cas neufs y sont intégrés.

| Version | Fichier | SHA-256 |
|---|---|---|
| Initiale | `evaluation_final.json` | `5badd9dbc8d2a5e577a7b58f17e37dd79a5ae15b2608c6edf930eade2e113894` |
| Initiale | `personalization_final.json` | `e2a482c9cfcbadf331cfca389b57898bb3167cb66caed4b0028020402a20c3fd` |
| Consolidée | `evaluation_final.json` | `969859adcc8226ba50ba571f538a48ad353f110af9b31187a62dff5978c4a827` |
| Consolidée | `personalization_final.json` | `90f7838975fa6596005ccc39d74fcfe97249e0632134af5a991280fa5d435cf5` |
| Consolidée | `modifications.json` | `d96de173e8ef0b41394971c5d0a4474f8a7c3a73613dcf6b7a09639414c1a9bb` |
| Annotation proposée | `../cas_neutres.json` | `31a7cc23e1d7195aff992f525a1992df31992ebd608c20683bf1b09ec9d4168c` |
| Projet | `../projet_cas.json` | `0c83f5989c7d912ca6823847bc8d4cf9154798d6a46774fc93478bdc08422c73` |

Le corpus scellé de référence du banc reste l'initial. Le banc n'utilisera la version consolidée qu'après votre validation et le scellement définitif.

## 7. Avant la qualification réelle

1. Fait : seconde annotation, comparaison et arbitrage des deux cas neufs.
2. Relecture des cas de réponses et de parcours : `docs/j4_b3/relecture/CAS_REPONSES_PARCOURS.md`.
3. Validation d'ensemble, puis scellement définitif. Plus aucune modification ensuite.
4. J4-B3-B, hors ligne : phases 1A et 1B dans le banc, lecture du corpus consolidé, budgets, répétition simulée, audit indépendant.
5. Clé dédiée et autorisation distincte du fondateur, plafond de 10 $ ; puis tranche 1A, annotation des parcours et tranche 1B.
