# J4-B3-F : traitement des deux réserves de l'audit

Audit indépendant favorable sur `ce5f066`, annotation `operations_demandees.json` validée. Seules les deux réserves sont traitées ici.
Aucun corpus, seuil, attente ou résultat historique modifié. Aucun appel payant, workflow, déploiement, PR ou fusion.

**Depuis le rapport initial**, la clôture officielle de `cible-1` a été produite avec les fichiers remplis par le fondateur : **STOP**
(lecture bloquante : T-G-01).

## 1. Conclusion d'analyse demandée, dans Décrypter

**Cause.** Le prompt principal ordonnait de transformer **toute** conclusion en question. Seule l'articulation pédagogique disait le contraire : les deux
textes se contredisaient, et sans accompagnement l'interdiction restait entière.

**Correction**, dans `core/decryptage_engine.py`, donc avec ou sans accompagnement :

| Situation | Règle |
|---|---|
| Conclusion d'analyse demandée nommément | donnée : ce qui est établi, ce qui reste incertain, ce qui manque |
| Conclusion non demandée, ou que l'utilisateur garde | transformée en question, comme avant |
| Verdict, décision (même conditionnelle), thèse de l'utilisateur | transformés en question, **même s'il les demande** |
| Autre partie du message, avec simple piste | aucune conclusion sur cette partie |
| Étapes et ratios des étapes 3 et 4 | inchangés : aucune étape franchie, aucun calcul à sa place |

Les cinq interdictions d'origine sont conservées mot pour mot. L'interdiction de décider à la place de l'utilisateur est maintenant écrite en toutes lettres.
L'articulation renvoie à cette règle au lieu d'en réinterpréter une autre.

**À savoir.** Ce prompt sert aussi à l'ancienne route de Décrypter (`api.py`) : la règle s'y appliquera au prochain déploiement.

## 2. C12 : reconnaître n'est pas identifier

**Cause.** « Au mieux comme une reconnaissance » mêlait le choix de la compétence et le stade. Une réponse courte pouvait donc être plafonnée à Découverte.

| Réponse | Traitement |
|---|---|
| Un nom, un nombre ou « oui », quand la question donne déjà le rôle, la cause ou le scénario | simple reconnaissance, comme avant |
| Facteur commun trouvé par l'utilisateur, absent de la question, des éléments affichés et des aides | identification autonome : jugée sur ce qui est montré, **sans plafond** |
| Facteur relié aux lignes qu'il touche, ou moyen par lequel il les touche | usage du cas, ou mécanisme expliqué, **même en quelques mots** |

Le choix de C12 ne fixe plus aucun stade. La formulation reprend la définition figée de C12_B. La taxonomie, la dérivation du stade et la règle commune
« la brièveté n'abaisse rien » sont inchangées. Le prompt Portefeuille prend une nouvelle version, `portfolio-t3-prompt-bundle-v4` ; la v3 n'a servi à aucune évaluation.

## 3. Contre-épreuves et vérifications

`tests/test_j4b3f_corrections.py` passe de 46 à 57 tests. Nouveaux : Décrypter **sans accompagnement** dans quatre situations (premier échange, niveau
avancé, méthode, analyse en cours), interdictions conservées, accord entre prompt et articulation ; réponse courte ou longue au même stade,
simple reconnaissance toujours à Découverte, accord avec la taxonomie figée.

| Contrôle | Résultat |
|---|---|
| Suite Python complète, PostgreSQL 16.16 | **17 423 réussis, 7 ignorés** (environnement). Un test de concurrence OTP (`test_migration_0017_oryx_auth_foundations.py`) a échoué sous la charge des quatre parts parallèles ; son fichier rejoué à part passe, 33 sur 33. Les 16 tests de volume ont été exécutés à part |
| Démonstrations sur vrai moteur, évaluateur simulé | Décrypter 17 sur 17, Portefeuille 43 sur 43 |
| Corpus, étanchéité, scellement | conformes |
| Relecture des réponses réelles (`contre_epreuves.py`) | sortie identique à `resultats.txt` |
| Clôture officielle de `cible-1`, recalculée | identique, STOP |

## 4. Limite

Ces contre-épreuves prouvent que les règles ne se contredisent plus et que le serveur ne plafonne pas une réponse courte. **Elles ne mesurent pas ce que les
modèles répondront** : seule une nouvelle campagne autorisée le dira.
