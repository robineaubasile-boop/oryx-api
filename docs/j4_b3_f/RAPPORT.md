# J4-B3-F : diagnostic et corrections après le contrôle ciblé `cible-1`

Départ : `5843848`. Campagne lue : run GitHub n°196 (52557928685), commit exécuté `7fb1779`. Aucun appel IA payant, aucun workflow lancé,
aucune opération Railway, aucune PR, aucune fusion.

**Suite.** Audit favorable sous deux réserves, traitées dans [`RESERVES_AUDIT.md`](RESERVES_AUDIT.md) ; clôture officielle produite depuis : STOP.

**À retenir.** Chaque défaut a une cause générale identifiée et une correction qui ne cite aucun cas du corpus. **Ces corrections ne sont pas
encore éprouvées sur les vrais modèles** : hors ligne, on prouve ce que le serveur refuse et ce que le banc voit, pas ce que les modèles répondront.

## 1. Clôture de la campagne

| Élément | Résultat |
|---|---|
| Verdict automatique, recalculé depuis l'export | **STOP**, identique bloc par bloc au rapport d'origine |
| Recalcul indépendant (`verify.py`) | aucun écart |
| Lecture humaine | **STOP**, prononcé par le fondateur |
| **Commande officielle `reading-cible`** | **non produite : les deux fichiers remplis par le fondateur ne sont ni dans le dépôt, ni dans les artefacts** |

Seuls les modèles vierges sont disponibles. La commande les refuse (« lecteur ou date absents »), et je ne les ai pas remplis à la place du fondateur.
Le STOP du rapport suffit à imposer un STOP final, quelle que soit la lecture ; il manque le document officiel, pas la conclusion. Avec les deux fichiers :

```bash
python -m tests.qualification_j4b reading-cible export.json reponses_lecture.json cle_generations.json
```

Le code corrigé relit `cible-1` dans la notation de sa publication (3) : même verdict, qu'on l'exécute avant ou après ces corrections.

## 2. Causes et corrections

| Axe | Cause racine | Preuve | Correction |
|---|---|---|---|
| **A** F-EDU-05 | Le serveur refusait un stade après une réponse fournie seulement si **aucune** opération n'était laissée à l'utilisateur. Le modèle a déclaré « reformuler » comme opération, ce qui rouvrait le crédit. Le prompt ne disait pas que redire n'est pas un travail | passage 5 : `reformulation`, `answer_given`, Découverte ; passages 2 à 4 : rien | Prompt : écarter ce que l'aide disait déjà, n'observer que l'ajout. Serveur : une reformulation d'une réponse fournie ne porte plus aucun stade |
| **B** F-PF-04, T-PF-06 | La règle C3 / C12 dépendait de la **profondeur** : C12 seulement si un mécanisme relie les lignes, sinon C3. Une réponse courte sur le rôle d'une ligne tombait donc en C3 | 10 passages sur 10 en C3, et déjà 3 sur 3 en phase 1A | Choix selon l'**objet** : C3 = combien et de quoi ; C12 = ce que les lignes font ensemble, dont le rôle d'une ligne |
| **C1** T-Q-05 | Le sujet était mal classé (C11 au lieu de C12). Or seuls les acquis du sujet choisi sont lus : l'acquis C12 n'arrivait jamais au plan | C11 4 fois, ambigu 1 fois | Ce qui touche plusieurs entreprises ensemble relève de C12, même sans le mot « portefeuille » ; une seule thèse reste en C11 |
| **C2** F-Q-04 | L'acquis était bien transmis, mais « directement » était compris comme « explique la notion depuis le début » | bon sujet, acquis disponible, notion réexpliquée 3 fois sur 5 | « Directement » dit qui fait le travail, pas que la notion est inconnue. Une demande explicite de repartir des bases l'emporte toujours |
| **D1** T-Q-01 | « Donne-moi ta conclusion » n'avait **aucune place** entre la compréhension de la demande et le plan : l'information se perdait, et la réserve posée sur Beta débordait sur Alpha | passage 1 : conclusion d'Alpha rendue à l'utilisateur ; passages 2 et 5 : analyse partagée changée en réponse directe | Nouveau champ `requested_operations`, par partie. Un plan qui réserve ou oublie une opération demandée est **refusé par le serveur** |
| **D2** T-G-01 | Même avec un bon plan, le prompt de Décrypter interdit de conclure | « La conclusion t'appartient : je ne tranche pas à ta place » | L'articulation distingue la conclusion d'une analyse, due si elle est demandée, du verdict sur l'action et du conseil, toujours interdits |
| **D3** banc | La forme « à deux » n'exigeait qu'**une** opération partagée, sans regarder la conclusion | plan du passage 1 accepté | Notation 4 : une opération demandée doit revenir à Oryx ou aux deux. Le vérificateur indépendant réécrit la même règle |
| F-Q-48 | La règle ne réservait que « l'interprétation ou la conclusion » quand l'utilisateur refuse la réponse sans nommer d'opération | passage 3 : interprétation confiée à Oryx | Tout ce qui donnerait la réponse est réservé ; s'il nomme une seule opération, elle seule l'est |

Aucun seuil, aucune attente et aucun corpus n'a changé. Les anciens contrats d'évaluation restent servis tels quels aux évaluations déjà commencées.

**Nouvelle annotation du banc.** `operations_demandees.json` porte une seule demande, repérée par son texte exact et justifiée par une citation. Elle s'ajoute
à part et ne vaut qu'à partir de la notation 4. Elle est à auditer : c'est une exigence nouvelle, plus stricte.

## 3. Contre-épreuves

`tests/test_j4b3f_corrections.py`, 46 tests :

| Axe | Refusé ou corrigé | Voisin préservé |
|---|---|---|
| A | reformulation créditée, sur les quatre surfaces et trois niveaux | cas personnel ajouté, lien ajouté, reformulation après simple guidage, explication sans aide |
| B | règle fondée sur la profondeur | poids, nombre de lignes, recouvrements : toujours C3 |
| C | risque partagé ; « directement » | une seule thèse ; un seul critère comparé ; demande de repartir des bases |
| D | conclusion réservée, oubliée ou jamais mentionnée ; calcul demandé puis rendu | conclusion gardée par l'utilisateur ; simple indice ; calcul demandé mais lecture gardée |
| Tous | aucun message ni nom du corpus dans les prompts | |

Pour B et C, ces tests vérifient le texte des règles, pas le choix du modèle.

**Réponses réelles relues** (`contre_epreuves.py`, sortie dans `resultats.txt`) :

| Relecture | Résultat |
|---|---|
| `cible-1`, notation 3 | identique à l'origine |
| `cible-1`, notation 4 | un seul changement : T-Q-01, passage 1, désormais en défaut |
| 274 plans de la phase 1A et de la requalification | aucun changement |
| 129 observations favorables réelles sous la nouvelle validation | une seule refusée : le crédit fautif de F-EDU-05 |
| Plan réel du passage 1 de T-Q-01 | refusé par le nouveau contrat ; les plans des quatre autres passages gardent la conclusion chez Oryx |

## 4. Vérifications exécutées

| Contrôle | Résultat |
|---|---|
| Suite Python complète, PostgreSQL 16.16 | **17 412 réussis, 7 ignorés**, 4 parts en parallèle. 2 tests de volume (`test_activity_campaign_lifecycle_stress.py`) ont d'abord dépassé leur budget de temps de 10 s sous cette charge ; le fichier rejoué seul passe, 16 sur 16 |
| Conformité du corpus, étanchéité, scellement | conformes |
| Épreuves simulées du lot final et du contrôle ciblé | 14 simulations, verdicts identiques à ceux de J4-B3-E |
| Migrations, PostgreSQL 16.16 | conformes |
| Suite web | 95 réussis (code web inchangé) |
| Démonstrations sur vrai moteur, évaluateur simulé | Coach 31 sur 31, Portefeuille 43 sur 43, Décrypter 17 sur 17, Éducation 18 sur 18 |
| Corpus, campagnes, évaluations, `controle_cible.json` | aucun fichier modifié |

Les 7 tests ignorés tiennent à l'environnement : 4 à l'historique git tronqué, 2 au tri de la base, 1 à Python 3.11.9 (3.13 ici). Non vérifiés : PostgreSQL 18 et la CI GitHub.

Deux tests échouaient déjà au départ, car ils affirmaient qu'aucune campagne ciblée n'avait eu lieu. Ils constatent maintenant que `cible-1` a épuisé
son budget et ne peut pas être rouverte.

## 5. Défauts résiduels

1. **L'effet sur les vrais modèles n'est pas mesuré**, surtout pour B et C, qui reposent uniquement sur le prompt.
2. A : le refus du serveur dépend de ce que le modèle déclare. Une copie étiquetée « analyse » passerait encore ; seul le prompt la vise.
   Quand le refus joue, toute l'évaluation du message échoue, sans crédit ni nouvel essai : c'est le comportement déjà en place.
3. D : si le modèle ne relève pas la demande, le serveur ne peut pas le savoir. Un plan refusé donne une réponse sans personnalisation.
   L'annotation du banc ne couvre qu'un message.
4. C : le classificateur de sujet ne sait pas sur quelle surface la question est posée. C'est un choix d'architecture, laissé tel quel.
5. D : le prompt d'Éducation transforme encore en question tout verdict sur une entreprise réelle. Non modifié : aucun défaut observé.
6. Les prompts s'allongent un peu ; le coût par appel est à remesurer.

## 6. Avant une nouvelle répétition gratuite

1. **Audit indépendant** de ce commit, dont l'annotation `operations_demandees.json`.
2. **Les deux fichiers de lecture remplis**, pour produire la clôture officielle.
3. **La branche** : le mode `repetition_cible` n'est autorisé que sur `claude/lucid-sagan-uxow35`. Il faut y reporter ces commits, ou changer la branche dans
   `ci.yml`. Je n'ai fait ni l'un ni l'autre.
4. **Le lancement par le fondateur**, dans l'onglet Actions. Le banc ayant changé, ses marqueurs de répétition repartent dans un nouveau dossier.

Pour une campagne **payante** ensuite, il faudra en plus une décision de budget : `cible-1` a engagé tout le plafond de la phase (3,50 $), et le banc refuse
une seconde campagne. Les cas de `cible-1` ont servi au diagnostic : ils mesureront une régression, pas une généralisation.
