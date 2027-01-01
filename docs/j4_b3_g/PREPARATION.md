# J4-B3-G : préparation de la campagne `cible-2`

**Statut : prête pour l'audit indépendant, non lancée.** Aucun appel payant, workflow, déploiement ou PR.

`cible-2` rejoue les cas de `cible-1` avec les corrections J4-B3-F. Elle mesure des **régressions**, pas une généralisation : ces cas ont servi au
diagnostic, un bon résultat était donc en partie attendu. Elle ne qualifie aucun modèle et n'ouvre pas le lot final.

## 1. Ce qui reste identique, ce qui change

| Élément | `cible-1` | `cible-2` |
|---|---|---|
| Corpus, attentes, seuils, règle d'arrêt | référence | **empreintes identiques**, exigées à l'ouverture |
| Modèles, passages, réponses à lire | Sonnet 5.6 et Haiku 5.5, 5 passages, 6 réponses | identiques |
| Prompts et validateurs (`core/`) | avant J4-B3-F | corrigés par J4-B3-F (`c5847a7`), non modifiés ici |
| Notation du banc | 3 | 4, plus stricte sur une conclusion demandée |
| Plafond du registre | 3,50 $, épuisé | 3,50 $, distinct |
| Limite de la Console Anthropic | 3,50 $ au plus | **4 $ au plus** : la Console n'accepte que des dollars entiers |

Marqueur, livraison et verdict STOP de `cible-1` : intacts. Un test fige l'empreinte du marqueur ; la comparaison refuse tout export différent de celui publié.

## 2. Modifications

| Fichier | Changement |
|---|---|
| `config.json` | `cible-2` nommée d'avance, avec son plafond de 3,50 $ et sa limite Console de 4 $, après `cible-1` |
| `gate.py` | Ouvre cette seule campagne en plus. Conditions : marqueur de `cible-1` sur GitHub, mêmes corpus, attentes, seuils et plan |
| `lot_2/comparaison.py` | Nouveau : comparaison avant / après |
| `__main__.py` | Commande `comparaison-cible` ; le modèle d'autorisation accepte le nom de la campagne |
| `corpus.py` | La comparaison entre dans l'empreinte du banc : ses règles sont fixées avant les résultats |

Le workflow et `core/` ne changent pas.

**Le plafond de la phase n'a pas été relevé à 7 $**, car une seule campagne aurait alors pu dépenser les deux budgets. `cible-2` a le sien, utilisable une fois.
`cible-1` ne peut pas être rouverte, et toute autre campagne (`cible-3`...) reste refusée.

## 3. Protections maintenues

- autorisation nominative, datée, liée aux empreintes exactes et à l'audit ;
- environnement GitHub protégé, branche unique, déclenchement manuel, première tentative seulement ;
- limite Console de 4 $ admise pour `cible-2` seule. C'est un second filet : le registre du banc s'arrête toujours à 3,50 $ ;
- marqueur poussé avant tout appel, registre des dépenses, réservation du coût maximal avant chaque appel ;
- 305 appels au plus, 2 essais par appel, arrêt après 3 échecs de suite.

## 4. Comparaison avant / après

Après la lecture humaine de `cible-2`, avec un dossier par campagne contenant `export.json`, `reponses_lecture.json` et `cle_generations.json` remplis :

```bash
python -m tests.qualification_j4b comparaison-cible DOSSIER_CIBLE_1 DOSSIER_CIBLE_2
```

Seule comparaison admise : `cible-1` en notation 3, puis `cible-2` en notation 4. Une inversion, une autre campagne ou une autre notation est refusée.
La complétude des deux campagnes est **recalculée** depuis les passages présents, sans se fier à ce que l'export déclare : un passage absent ou en double
fait refuser la comparaison, il ne passe jamais pour un défaut corrigé.

| Publié | Pourquoi |
|---|---|
| Verdict officiel de chaque campagne | il reste celui de sa propre règle |
| Les deux campagnes lues en notation 3 **et** 4 | un écart dû au banc ne passe pas pour un effet des corrections |
| Par cas : échecs sur 5 avant et après, motifs, crédits de chaque passage | voir ce qui a changé, même entre deux réponses admises |
| Corrigés, progrès, inchangés, reculs, **nouveaux bloquants** | les reculs sont l'objet de la campagne |
| Les six réponses côte à côte, avec les contrôles manqués | lecture avant / après, sans le nom du lecteur |
| Coûts et tokens par étape | effet de l'allongement des prompts |

**Limite de lecture.** Avec 5 passages, un écart d'un seul passage peut venir du hasard. Il est publié comme recul ou progrès, sans être une preuve.

## 5. Coût prévisionnel

Calcul de `cout.py` : tokens réels de `cible-1`, allongés appel par appel selon la taille des nouveaux prompts (sortie dans `cout.txt`).

| Hypothèse | Coût |
|---|---|
| `cible-1`, dépense réelle | 2,14 $ |
| **Attendu** : prompts actuels, réponses 10 % plus longues | **2,29 $** |
| Prudent : en plus, entrées et sorties 30 % plus longues, tarif régional de 10 % | 3,28 $ |
| **Plafond absolu** | **3,50 $** |

- 263 appels dans `cible-1`, autant attendus ici. Durée de `cible-1` : 18 minutes.
- Tarifs revérifiés le 1er janvier 2027 sur la page officielle : inchangés, aucune hausse annoncée pour ces modèles.
- Le banc réserve jusqu'à 0,23 $ avant un appel. **Dans l'hypothèse prudente, il pourrait donc s'arrêter juste avant la fin**, avec un résultat INCOMPLET
  si aucun STOP n'est déjà acquis. Il ne dépassera pas le plafond.

## 6. Contrôles réalisés

| Contrôle | Résultat |
|---|---|
| Suite Python complète, PostgreSQL 16.16 | **17 472 réussis, 7 ignorés** (environnement), dont 49 nouveaux tests (`tests/test_j4b3g_cible_2.py`) |
| Étapes de la répétition, rejouées hors GitHub avec un dépôt distant local | conformes, refus attendus obtenus, 1,99 $ fictifs |
| Ouverture réelle de `cible-2` dans cette copie, clé factice, sans aucun appel | ouverte une fois, seconde ouverture refusée, `cible-1` refusée |
| Comparaison avec le **vrai** export de `cible-1` et une `cible-2` simulée | les 7 cas en défaut et les contrôles de lecture manqués de `cible-1` retrouvés |
| Même essai, inversé, avec un passage retiré d'un côté puis de l'autre, ou avec `cible-2` en notation 3 | refusé à chaque fois |
| Clôture officielle de `cible-1`, recalculée | identique, STOP |
| Corpus, étanchéité, scellement | conformes |

Non vérifiés ici : le workflow sur GitHub avec ce banc, et la limite de la Console Anthropic.

## 7. Étapes suivantes (fondateur)

1. **Audit indépendant** de ce commit.
2. Avancer `claude/lucid-sagan-uxow35` jusqu'au commit audité.
3. **Refaire la répétition gratuite** : mode `repetition_cible`, campagne `repetition-cible-2`. Le run n°198 a validé le banc précédent (limite Console de 3,50 $), pas celui-ci ; le même nom reste utilisable.
4. Vérifier la limite de dépense de la clé dans la Console Anthropic : **4 $ au plus**, et **au moins 3,50 $ encore disponibles**. Si `cible-1` a entamé la même
   limite, utiliser un espace et une clé neufs ; sinon le fournisseur pourrait couper la campagne en route.
5. Produire l'autorisation sur le commit audité, la compléter, puis **remplacer** la variable `ORYX_QUALIF_AUTHORIZATION_JSON` de l'environnement `j4b3-cible` :

```bash
python -m tests.qualification_j4b template claude/lucid-sagan-uxow35 cible cible-2
```

6. Lancer le mode `controle_cible`, campagne `cible-2`. **C'est l'étape payante.**
7. Lire les réponses à l'aveugle, puis ouvrir la clé, produire la clôture et enfin la comparaison.

Conserver aussi les artefacts de `cible-1` : GitHub les supprime le 29 mars 2027, et la comparaison en a besoin.
