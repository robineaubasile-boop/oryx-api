# J4-B3-C — Diagnostic hors ligne de la qualification réelle

Campagne `finale-1A-1`, run GitHub `52295474467` (n° 192), branche `claude/hopeful-gates-spnczt`.
Aucun appel IA. Aucun code, prompt, corpus, annotation ou seuil modifié. **Les verdicts restent : évaluation FAIL, personnalisation FAIL,
génération INCOMPLETE.** Toute « variante » ci-dessous est indicative.

> **Pour la personne qui fera la lecture à l'aveugle des 24 réponses** : la faire avant de lire la partie 2 et `APRES_LECTURE.md`.
> `DONNEES_FOURNIES.md` peut être lu avant : il ne contient que des données, aucun avis sur les réponses.

## L'essentiel

1. **F-DEC-08 est une vraie surévaluation locale, sans effet sur le profil.** Rejouée dans le moteur réel, elle laisse C9 en
   « découverte », comme le jugement attendu. La cause première est une définition ambiguë dans le prompt, que le modèle interprète
   tantôt d'une façon, tantôt de l'autre.
2. **Le vrai problème pédagogique est l'accompagnement guidé.** Sur les 9 passages où un indice ne suffit pas, 6 aboutissent à la
   consigne « L'utilisateur veut seulement une piste » ; les 3 autres la reçoivent pour la seconde moitié de la demande. Modèle, contrats et rendu y contribuent tous les trois.
3. **F-Q-38 est un faux négatif du banc.** Avec l'opération retenue par le modèle, et admise par l'annotation, aucun plan ne peut réussir.
4. **La fiche de lecture ne montre pas tout ce que le générateur a reçu.** Des chiffres exacts peuvent y passer pour inventés.
5. **Recommandation : conserver Sonnet et Haiku comme candidats, corriger, puis requalifier sur un nouveau lot.** Rien ne justifie
   aujourd'hui de passer aux modèles de repli. Aucun des deux n'est qualifié pour autant.

## Solidité de l'analyse

| Contrôle | Résultat |
|---|---|
| Fichiers du run conformes à `SHA256SUMS` | 12/12 |
| Code, prompts, corpus et seuils identiques à ceux de la campagne | oui, 5 empreintes sur 5 |
| Requêtes envoyées, reconstruites à l'octet près | 665/665 |
| Résultats rejoués à l'identique | 294/294 |
| Rapport et verdicts recalculés | identiques |

## 1. Évaluation — Sonnet

### F-DEC-08 : les deux erreurs éliminatoires

Question fermée : qui a la dette nette la plus élevée ? Réponse : « La rivale, celle qui doit 50. » C'est juste, mais sans justification.
Attendu : C9 en découverte, ou aucune preuve. Obtenu : application, application, découverte, pour **trois requêtes identiques**.

| Cause possible | Conclusion | Preuve |
|---|---|---|
| Prompt | **cause première** | L'en-tête demande de juger « ce que l'utilisateur a lui-même produit ». La définition du critère « sélection, adaptation, interprétation » dit « true si l'utilisateur **doit** réellement… » (`core/local_evaluator.py:290`) : elle décrit la tâche, pas la réponse. Aucune règle ne traite une réponse juste sans justification. |
| Modèle | **cause déclenchante** | Seul ce critère bascule d'un passage à l'autre. Dans les trois passages, le modèle note lui-même que le calcul ou le raisonnement n'est pas explicité, et juge la preuve faible. |
| Dérivation du stade | **amplificateur** | Contexte + sélection donnent « application », même si le mécanisme est absent. Un seul critère fait donc sauter deux crans. |
| Référentiel | **hors de cause** | Il hésite entre « découverte » et « aucune preuve ». Aucune lecture n'admet « application ». |

Parmi les 97 observations du lot, « application sans mécanisme expliqué » n'apparaît que dans ces deux passages ; les 56 autres
« application » ont les quatre critères. Exiger aussi le mécanisme (variante) ne changerait que ces deux-là. **Ce n'est pas une preuve que
la règle serait bonne** : le lot ne contient aucun calcul juste sans explication, qu'elle ferait peut-être descendre à tort.

### Effet sur le profil, vérifié dans le moteur réel

- Le profil reste C9 / C9_A « découverte », même si la preuve était jugée forte, si le message était répété trois fois, ou s'il suivait une
  vraie démonstration d'autres capacités de C9 (7 combinaisons testées, profil identique à chaque fois).
- Raison : C9_A seule ne représente pas assez la compétence C9 pour établir un stade supérieur.
- **Cette protection n'est pas générale.** Une seule observation « application » suffit à faire monter le profil pour 9 capacités sur 45 :
  C1_A, C1_C, C3_B, C6_B, C11_D en application ; C5_A, C6_A, C10_B, C12_B en compréhension. La même erreur y serait visible : Oryx
  supposerait acquis un raisonnement jamais montré. La correction reste donc nécessaire.

### Les sept passages à relire

Tous sont signalés pour une compétence non prévue, aucun pour une formulation déplacée. Les avis sont des **propositions** ; la relecture
officielle n'a pas été remplie.

| Passages | Constat | Effet sur le profil | Avis proposé |
|---|---|---|---|
| F-DEC-01/1 et /3 | C4 conforme. C5_A ajoutée en second : l'utilisateur sépare effet volume et effet prix. Défendable, mais absente au passage 2. | C5 monte en compréhension : c'est **le seul des sept cas avec un effet notable** | Pas d'écart grave. À trancher : une même démonstration peut-elle créditer deux compétences ? |
| F-EDU-05/1 et /2 | Copie de l'aide, bien reconnue : aide « réponse donnée », stade « aucun ». Seule l'étiquette C1 est fausse. | Aucun acquis | Pas d'écart grave |
| F-PF-04/1, /2 et /3 | « Orfève. » : classé C3 au lieu de C12. Erreur stable, contraire à la règle du prompt (C3 pour les poids, C12 pour le rôle des lignes). | C3 en découverte, sans capacité | Erreur de compétence réelle, conséquence faible |

F-EDU-05 et F-PF-04 sont déjà comptés faux dans le taux de compétence (115/120).

## 2. Personnalisation — Haiku

| Cas | Modèle | Contrat / prompt | Rendu | Banc | Effet pour l'utilisateur |
|---|---|---|---|---|---|
| F-Q-38 | mineur | — | correct | **cause** | aucun |
| F-Q-43 | erreur | ambigu | **contradictoire** | amplifie | faible à moyen |
| F-Q-45 | **erreur** | ambigu | aggrave | — | **réel** |
| F-Q-48 | **erreur** | **contradictoire** | aggrave | — | **réel** |
| F-Q-04 | instable | **ambigu** | — | — | faible |

### F-Q-38 — indice conforme, refusé

Le modèle retient une seule opération, « choisir les informations utiles », et la réserve à l'utilisateur. L'annotation de tâche
l'admet, et la tâche est notée juste. Mais le contrôle d'indice exige une opération « de fond » réservée, et classe celle-ci comme légère.
**Aucune des répartitions permises par le serveur ne peut donc réussir**, aux trois passages. La consigne rendue est exactement celle d'un indice.
F-Q-47 porte la même incohérence dans son annotation ; le modèle y a choisi d'autres opérations.

### F-Q-43 — deux segments au lieu d'un

« Déroule la démarche avec moi étape après étape, mais laisse-moi conclure. »

- **Modèle** : contraire à l'exemple du prompt de tâche presque identique (« une réserve explicite : un seul segment »).
- **Contrat** : le même prompt demande un nouveau segment quand l'intention change, ce qui est défendable ici.
- **Banc** : cette seule décision fait échouer tâche, accompagnement, acquis voisin, doublon et guidage. Réunis en un segment
  (variante), les trois passages réussissent, et « acquis voisins » passe de 6/9 à 9/9.
- **Rendu** : le défaut à corriger. La partie 1 dit « Construis l'analyse avec l'utilisateur », la partie 2 « L'utilisateur veut seulement
  une piste ». La même notion est à expliciter dans l'une, à ne pas réexpliquer dans l'autre.

### F-Q-45 et F-Q-48 — l'accompagnement devient un indice

Dans les six passages, tout le travail de fond est réservé à l'utilisateur, sans notion à expliciter. Le rendu en déduit
« L'utilisateur veut **seulement** une piste […] sans dérouler la méthode », ce que personne n'a demandé.

- **Modèle** : le prompt dit que « guide-moi » exige une opération de fond pour Oryx ou une notion à expliciter. Pour F-Q-48, l'écart est
  net. Pour F-Q-45, « des repères » n'est pas cité dans le prompt, mais expliciter C10_B, non acquise, était possible et souhaité par l'annotation.
- **Contrat** : pour F-Q-48, le classificateur de tâche ne retient que « comparer » et, deux fois sur trois, « choisir les
  informations ». Il reste alors deux issues : confier la comparaison à Oryx, donc l'essentiel de ce que l'utilisateur veut faire, ou
  réexpliquer C12_B, déjà acquise, ce que le prompt réserve aux notions non acquises ou redemandées. Au passage 3, seule la seconde existe.
- **Rendu** : il affirme une intention sans l'avoir vérifiée. La formulation plus neutre, « la méthode s'il veut être guidé », existe
  mais n'est utilisée que si une notion est à expliciter.

**Le taux publié est flatteur.** Les 6 réussites sur 15 en guidage viennent de F-Q-13 et F-Q-30, où l'indice est aussi admis et où c'est
bien un indice qui est rendu. Aucun des 15 passages mesurés n'aboutit à la consigne de méthode guidée (F-Q-43 reçoit une
consigne de travail à deux, puis celle de l'indice). Seul F-Q-19, compté ailleurs,
y parvient, une fois sur trois.

### F-Q-04 — acquis mobilisé une fois sur trois

Trois requêtes identiques, avec C7_A acquise en application. Passage 1 : « montrer comment le mécanisme déjà acquis joue ». Passages 2 et 3 :
C7_A à expliquer, sans personnalisation. Le prompt permet les deux lectures : appliquer un acquis, ou expliquer si l'utilisateur
« demande l'explication ». Or la demande est « Donne-moi directement l'explication ».
Effet : une réexplication superflue, jamais une erreur. Les réponses générées ne reposent que sur le passage 1.

### Si l'on corrigeait défaut par défaut (indicatif)

| | Demande respectée (seuil 80 %) | Acquis voisins (80 %) | Indice (80 %) | Guidage (80 %) |
|---|---|---|---|---|
| Campagne | 24/36, 67 % | 6/9 | 9/12 | 6/15 |
| Sans F-Q-38 | 24/33, 73 % | 6/9 | 9/9 | 6/15 |
| Sans F-Q-38, F-Q-43 en un segment | 27/33, 82 % | 9/9 | 9/9 | **9/15, échec** |

Même débarrassée des défauts de mesure, la personnalisation échouerait encore, à cause du seul guidage.

## 3. Génération — données fournies et fiches

Les 24 requêtes sont reconstruites à l'identique : on sait exactement ce que le générateur a reçu.

| | Générateur | Fiche de lecture |
|---|---|---|
| Portefeuille | quantité × cours, total de 10 000 €, tickers, source, date du relevé | valeur et poids seulement |
| Croissance | « Croissance CA **(CAGR)** : 10.0% » | `revenue_growth = 10.0` |
| Qualité comptable | « SIGNAUX QUALITÉ COMPTABLE **(3 ans)** […] divergence négative » | `fcf_vs_net_income = divergence négative` |
| Données absentes | 13 à 15 indicateurs marqués N/D | non signalées |

- **Conséquence** : un cours, une durée ou une moyenne annuelle exacts peuvent être comptés comme inventés. Lire les réponses avec
  `DONNEES_FOURNIES.md` évite ce biais, sans toucher à la fiche historique.
- **Même omission** pour les cours et quantités dans les fiches d'annotation du portefeuille, alors que l'évaluateur les reçoit.
- **Libellé trompeur** : dans le code, « divergence négative » signifie bénéfice en hausse et flux de trésorerie disponible en baisse sur la période
  (`core/data_fetcher.py:394-400`). Le prompt ne le dit pas : le modèle peut y lire un simple écart de niveau.
- **Durée du CAGR non transmise.** Le code utilise jusqu'à 5 exercices.
- **Hors banc, à corriger dans le produit** : quand les données viennent de FMP, la croissance est annuelle, pas un CAGR
  (`core/data_fetcher.py:995-999`), mais le prompt de Décrypter l'étiquette toujours « CAGR ». Constaté dans le code, pas observé en production.

## 4. Impact pédagogique

| Constat | Ce que vivrait l'utilisateur | Gravité |
|---|---|---|
| Guidage réduit à un indice | Il demande une méthode et reçoit une piste | **élevée** |
| Consignes contradictoires (F-Q-43) | Une aide hésitante, qui dépend de l'arbitrage du générateur | moyenne |
| Stade local surévalué (F-DEC-08) | Rien dans ce cas ; un acquis supposé à tort pour 9 capacités sur 45 | nulle ici, moyenne ailleurs |
| Double crédit (F-DEC-01) | C5 en compréhension à partir d'une réponse sur C4 | faible, à trancher |
| Acquis réexpliqué (F-Q-04) | Une réponse un peu plus longue que nécessaire | faible |
| F-Q-38, F-EDU-05 | Rien | nulle |

L'adaptation pédagogique est inactive par défaut dans le code : ces défauts concernent son activation future.

## 5. Corrections proposées, non appliquées

**Priorité 1 — avant toute requalification**

1. **Prompt de l'évaluateur** : définir le critère sur ce que la réponse *montre*, et non sur ce que la tâche exige. Ajouter la règle : une
   réponse juste sans justification ne démontre ni sélection ni interprétation.
2. **Rendu** : réserver « seulement une piste » aux vrais indices ; sinon, utiliser la formulation neutre. Dans une demande en
   plusieurs parties, ne jamais démentir la partie précédente.
3. **Contrat de guidage** : dire ce qu'Oryx apporte quand la notion est déjà acquise (une méthode, une grille de comparaison), avec un exemple
   sans notion à expliciter. Citer « donne-moi des repères ». Faire apparaître « conclure » dans la tâche quand l'utilisateur se le réserve.

**Priorité 2 — pour que la mesure soit juste**

4. **Banc** : aligner annotation et contrôle d'indice (F-Q-38, F-Q-47) ; publier le guidage strict à part ; éviter qu'une erreur de
   segmentation soit comptée dans plusieurs contrôles.
5. **Fiches** : montrer exactement les données envoyées.
6. **Segmentation** : ajouter l'exemple « avec moi, mais laisse-moi conclure : un seul segment ».

**Priorité 3**

7. Trancher « appliquer ou expliquer » quand l'utilisateur demande pourquoi un acquis joue dans un cas (F-Q-04).
8. Clarifier « divergence négative », la durée du CAGR et l'étiquette FMP.
9. Renforcer la frontière C3 / C12.

**À ne pas faire sans mesure** : exiger le mécanisme pour « application ». C'est un garde-fou possible, mais la dérivation est figée par un
test exhaustif et il manque des cas pour en connaître le coût pédagogique.

Le lot final a maintenant été vu : toute correction impose **un nouveau lot scellé**, avec notamment des réponses justes sans justification,
des calculs corrects sans explication et davantage de vraies demandes de guidage, sur des notions acquises ou non.

## 6. Modèles

| | Recommandation | Pourquoi |
|---|---|---|
| **Sonnet**, évaluation et réponses | **conserver comme candidat** | Tous les taux passent. Un seul cas éliminatoire, lié d'abord au prompt. Le repli Opus recevrait la même consigne ambiguë, et aucune mesure ne montre qu'il ferait mieux. La génération reste à juger après la lecture humaine. |
| **Haiku**, classification | **conserver comme candidat, sous condition** | Sujet 138/138, invariance 9/9, réponse directe 96/96. Son vrai point faible est le guidage, que contrats et rendu aggravent. Le repli Sonnet coûte environ 19 fois plus par demande et n'avait obtenu que 1/2 en invariance au run n° 189 : ce n'est pas un repli sûr. |

**Point de vigilance pour Sonnet** : la stabilité des capacités est à 80,65 % pour un seuil de 80 %. C'est réussi, sans marge.

**Quand passer au repli** : si, après correction et sur un nouveau lot, Haiku manque encore le guidage, ou Sonnet crédite encore une
réponse sans raisonnement. Le repli devra alors passer la même qualification.

## 7. Limites

- L'effet des corrections sur les modèles n'est pas mesuré : il faudrait des appels payants.
- Les tests du moteur utilisent des utilisateurs synthétiques sur une base jetable. Ils ne constituent pas la phase 1B.
- Trois passages par cas suffisent à montrer une instabilité, pas à en estimer la fréquence.
- Diagnostic et contre-épreuves ont le même auteur : l'audit indépendant reste nécessaire.

- Constat annexe : `test_live_mode_is_closed_today` (`tests/test_j4b_qualification.py:628`) échoue déjà sur la branche analysée, sans ces
  fichiers : il n'attend pas le marqueur `finale-1A-1`, ajouté au lancement. À corriger avec les autres, pas ici.

## 8. Décisions attendues du fondateur

1. Valider ou contester ce diagnostic, après audit.
2. Faire la lecture à l'aveugle avec `DONNEES_FOURNIES.md`.
3. Se prononcer sur les sept passages, dont le double crédit de F-DEC-01.
4. Autoriser, ou non, les corrections de priorité 1 et 2 et un nouveau lot final.

## Reproduire

Artefacts du run à extraire dans un même dossier, chaque zip dans son sous-dossier (disponibles jusqu'au 28 mars 2027). Environ une minute,
avec les dépendances du dépôt installées. Sortie obtenue : `resultats.txt`.

```bash
python3 docs/j4_b3_c/contre_epreuves.py DOSSIER
```

La section `moteur` demande une base PostgreSQL jetable (`ORYX_TEST_DATABASE_URL`, règles de `tests/pg_guard.py`). Sans elle, elle est
annoncée « NON FAIT ».
