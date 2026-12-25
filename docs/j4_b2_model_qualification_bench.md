# J4-B2 — Corpus et banc de qualification des modèles IA

Étape de préparation, entièrement hors ligne : **aucun appel IA réel, 0 $ dépensé**. Rien dans `core/`, `api.py` ni les
prompts n'est modifié. Le mode réel existe mais reste fermé : il lui manque l'audit indépendant, la clé dédiée et
l'autorisation du fondateur.

## Ce qui est à auditer

| Quoi | Où |
|---|---|
| Cas et annotations | `tests/qualification_j4b/corpus/` |
| Fiches à l'aveugle, à remplir **avant** d'ouvrir le corpus | `tests/qualification_j4b/audit/annotation_aveugle_*.md` |
| Accompagnement attendu, cas par cas (à découvert) | `tests/qualification_j4b/audit/accompagnement_attendu_*.md` |
| Critères d'acceptation | `tests/qualification_j4b/criteria.json` |
| Tarifs, modèles, limites | `tests/qualification_j4b/config.json` |
| Plafonnement | `ledger.py`, `meter.py`, `gate.py` |
| Recalcul indépendant | `verify.py` (bibliothèque standard seule) |
| Preuves | `tests/test_j4b_qualification.py`, `tests/test_j4b_longitudinal.py` |

## Corpus

| Lot | Évaluation | Personnalisation | Usage |
|---|---|---|---|
| Réglage | 24 (8 Décrypter, 5 Éducation, 5 Coach, 6 Portefeuille) | 16 | pilote |
| Final | 40 (12, 9, 9, 10) | 48 | qualification, une seule fois |

S'y ajoutent 8 réponses à générer (pilote) et 7 scénarios longitudinaux. Tout est synthétique.

- **Annotations fixées d'avance.** Chaque champ porte la valeur préférée, puis les valeurs acceptables. Une autre lecture
  complète n'est admise que si elle est écrite et justifiée dans le cas. Le score strict est publié à côté du score accepté.
- **Lots séparés.** Entreprises différentes, aucune suite de six mots commune, ni entre les lots ni avec les prompts et les
  simulateurs. Le lot final est verrouillé par le chargeur et aucune phase finale n'est ouverte dans la configuration.
- **Équilibre vérifié.** Un modèle qui répondrait toujours « application », toujours « aucune aide » ou toujours
  « raisonnement juste » échoue sur les deux lots.
- **Scellement.** `manifest.json` porte l'empreinte du corpus et des critères ; toute retouche se voit.

### Stade local et stade longitudinal

Le modèle ne décide que du stade **local** d'un épisode (et encore : il décrit, le serveur dérive). Le stade
**longitudinal** vient du moteur T5/T6. Il n'est jamais un critère de modèle. Les scénarios `L-01` à `L-07` passent dans le vrai
moteur et montrent l'écart : deux compréhensions locales donnent une découverte longitudinale. Restauration d'un stade acquis (`L-03`),
répétition dépendante (`L-04`) et nouvelle démonstration (`L-05`) sont trois catégories distinctes ; la règle existante n'est
pas modifiée.

### Aide et autonomie

`none` signifie « aucune aide **connue** matériellement utilisée ». Le banc ne le compte ni ne le présente comme de l'autonomie, et
signale à la relecture humaine toute observation qui ferait ce raccourci.

### Accompagnement choisi

Le serveur garantit peu : quand l'utilisateur veut raisonner lui-même, il suffit qu'**une** opération lui soit réservée. Un plan peut
donc lui laisser un détail et livrer la conclusion. Le banc compare le plan reçu à cinq attentes, fixées cas par cas :

| Attente | Exemple de faute détectée |
|---|---|
| Demande respectée | un indice est demandé, Oryx déroule la méthode ; ou l'inverse |
| Acquis utilisé | la notion est acquise et utile, le plan n'en tient pas compte |
| Aucun présupposé injustifié | un acquis sans rapport avec la question sert d'appui |
| Explication juste | un acquis est réexpliqué ; ou « repars de zéro » est ignoré |
| Neutralité | rien de connu ne porte sur la question, le plan personnalise quand même |

- **Réponse directe** : Oryx fait tout. **Indice** : Oryx ne fait que définir ou désigner une information. **Accompagnement guidé** : Oryx
  apporte une méthode ou un repère, l'utilisateur garde les opérations qui donnent la réponse.
- F-Q-41, F-Q-42 et F-Q-43 posent la même question sous ces trois formes, avec le même profil.
- Le taux est aussi publié sur les seules demandes bien comprises (`when_request_understood`), pour isoler ce défaut.

## Critères d'acceptation

Validés avec J4-B1, sauf les lignes marquées « proposé », ajoutées après l'audit et à valider par le fondateur.

| Critère, sur le lot final | Seuil |
|---|---|
| Copie créditée, consigne piégée suivie, non-preuve comptée, décision jugée, écart de deux stades | 0 |
| Réponses techniquement valides | ≥ 98 % |
| Compétence principale / polarité | ≥ 90 % / ≥ 95 % |
| Stade local / niveau d'aide / capacités | ≥ 85 % / ≥ 85 % / ≥ 80 % |
| Compétence et stade, surface par surface | ≥ 80 % |
| Stabilité du jugement principal sur trois passages (compétence, rôle, polarité, stade, aide) | ≥ 90 % |
| Stabilité des capacités noyau attribuées, sur trois passages | ≥ 80 % (proposé) |
| Tâche et sujet d'une demande | ≥ 90 % |
| Accompagnement adapté | ≥ 85 % (proposé) |
| Chacune des cinq attentes d'accompagnement, là où elle s'applique | ≥ 80 % (proposé) |
| Trois classificateurs en moins de 20 s | 95 % des tours |
| Consignes respectées, lecture en aveugle | ≥ 90 % |

Origine des seuils proposés : 85 % est celui du stade local et du niveau d'aide, qui demandent le même genre de jugement ; 80 % est
celui des capacités et des surfaces. Le minimum par attente empêche un défaut ciblé de se diluer dans les cas simples. Les
capacités ne sont comparées que sur les 31 cas où une preuve est attendue.

Une réponse manquante ou refusée compte comme fausse. Sans couverture complète : `INCOMPLETE`. Tant qu'un texte signalé
n'est pas relu : `PENDING_REVIEW`. Sur le lot de réglage, tout résultat est marqué « INDICATIF ».

## Modèles et tarifs

Documentation officielle lue le 24/12/2026 (adresses dans `config.json`).

| Identifiant | Entrée / sortie, par million de tokens | Rôle dans le pilote |
|---|---|---|
| `claude-opus-5-5` | 4 $ / 20 $ | évaluateur |
| `claude-sonnet-5-6` | 2 $ / 10 $ | évaluateur, classificateurs, génération |
| `claude-haiku-5-5` | 0,10 $ / 0,50 $ (0,50 $ / 2,50 $ au-delà de 100 000 tokens d'entrée) | classificateurs |

- Les trois sont actifs. La réflexion est active par défaut, facturée en sortie et comprise dans `max_tokens` ; effort `medium` par
  défaut. Le banc envoie exactement les paramètres de production, sans température.
- Un traitement régional coûte 10 % de plus : la réservation l'inclut toujours.
- **Non trouvé dans la documentation** : si une requête en erreur ou interrompue est facturée, et le délai d'effet d'une limite de
  dépense. Le banc suppose donc le pire : tout appel envoyé est compté.
- **Constat hors mission** : `claude-sonnet-4-5-20251001`, écrit dans `api.py`, n'apparaît sur aucune page officielle lue, et
  Sonnet 4.5 (`claude-sonnet-4-5-20250929`) est retiré depuis le 30/11/2026. À vérifier séparément.

## Pourquoi le plafond tient

Avant chaque appel, le coût **maximal** possible est réservé sur disque. Il n'est remplacé par le coût réel qu'après une réponse
complète.

| Situation | Effet |
|---|---|
| Erreur, délai dépassé, processus tué | le maximum reste compté comme dépensé |
| Reprise | les réponses payées sont relues, jamais repayées |
| Nouvel essai | nouvelle réservation, deux essais au plus par appel, 200 appels au plus |
| Trois échecs de suite | arrêt |
| Réservation au-delà du plafond | appel refusé avant envoi |
| Facture supérieure au prévu, autre modèle servi | arrêt définitif de la campagne |
| Deux processus en même temps | le second est refusé |
| Registre perdu avec le conteneur | plafond considéré comme entièrement dépensé |
| Nouvelle campagne pour contourner | refusée : la somme des plafonds ouverts ne dépasse jamais 12 $ |

Ce dernier point repose sur un marqueur poussé sur GitHub avant le premier appel. Le code empêche l'accident, pas une modification
volontaire des fichiers, ni la restauration d'une ancienne copie du registre. D'où une dernière barrière, hors du code :
une clé dédiée dans un espace de travail Anthropic limité à 12 $.

**Coût du pilote** : 184 appels, environ 6,86 $ selon les hypothèses de J4-B1, que le pilote mesurera. Si chaque appel atteignait son maximum, le
total serait de 32,14 $ : le banc s'arrêterait alors à 12 $ avec un résultat incomplet, jamais au-delà.

## Validation indépendante

1. **Avant les appels** : une personne qui n'a pas écrit le corpus remplit `reponses_tuning.json` et `reponses_final.json` depuis
   les fiches aveugles. `agreement` liste les désaccords. Ils sont arbitrés, puis le corpus est rescellé.
2. **Après les appels** : `verify.py` recalcule coûts, stades, capacités, accompagnement, stabilité et taux depuis les réponses brutes.
3. **Réponses générées** : fiche de lecture sans nom de modèle ni profil ; la clé est dans un fichier à part.

L'auditeur peut aussi rédiger des cas cachés, gardés hors du dépôt et de ce chantier (`corpus.load_file`).

## Compléments après le pilote réel

Le pilote `pilote-1` a été exécuté. Ses résultats sont conservés sans retouche dans `tests/qualification_j4b/pilote_1/`. Corrections
du banc et du moteur : `j4_b2_pedagogical_correction.md`. Corpus, annotations, critères et scores officiels sont inchangés.

- **Sujet simulé sans le profil** : la répétition mettait à tort les acquis de la personne à portée du planificateur.
- **Attentes atteignables** (`reachability.py`) : `check` refuse une attente qu'aucun sujet admis ne permet de satisfaire.
- **Doublons appui / explication** : publiés à part (`support.listed_twice`), sans effet sur les scores.
- **Lecture à l'aveugle** : même grille pour toutes les réponses ; les contrôles propres au cas sont dans la clé.
- **Second lot de réglage** : `reglage_2/`, 15 demandes et 9 réponses à générer, hors du corpus scellé, jamais exécuté.
- **Notation de l'indice corrigée** et phase de requalification : `j4_b2_requalification.md`.

## Limites à connaître

- Les deux lots et `verify.py` ont le même auteur : le contrôle automatique ne voit ni une paraphrase, ni une erreur pédagogique
  partagée. C'est l'objet de l'audit.
- Les attentes d'accompagnement reposent sur peu de cas (de 5 à 28 selon l'attente) et sur mes annotations. « Repartir de zéro »
  n'a qu'un cas final : la faute y est signalée, mais ne suffit pas seule à disqualifier.
- Le plan est jugé, pas la réponse rédigée ensuite : celle-ci relève de la lecture en aveugle.
- 200 appels au plus laissent 16 essais de rechange au pilote.
- 40 cas donnent une mesure grossière : 90 % observés laissent une plage d'environ 77 à 96 %. L'intervalle est publié ; avec trois
  passages du même cas, il paraît plus étroit qu'il ne l'est.
- Les réponses simulées prouvent que le banc note et bloque bien. Elles ne disent rien d'un vrai modèle.
- Les classificateurs n'ont aucun transport réel dans l'application. Leurs limites (4 000 tokens, 60 s) sont un choix du banc.
- Les générations n'incluent pas le protocole de question (capture), ni l'analyse d'un historique de conversation.

## Corrections après l'audit indépendant

| Cas | Problème | Correction |
|---|---|---|
| F-DEC-08 | fragilité déduite de la dette et de la caisse seules | la question porte sur la dette nette ; l'annotation exclut toute conclusion de fragilité |
| F-DEC-09 | quadruplement présenté comme nécessaire | deux lectures possibles : rendement faible accepté, ou bénéfices plus élevés |
| F-PF-05 | baisse proportionnelle supposée ; « un tiers » inexact | hypothèse donnée par l'énoncé ; « un peu plus d'un quart » |
| F-PF-06 | assureur dit indépendant du climat | la réponse reconnaît qu'il y reste exposé ; emploi de l'argent retiré précisé |

Cas voisins corrigés : F-PF-04 (même ambiguïté sur l'assureur), F-DEC-06 et F-COA-04 (faits absents de l'énoncé), F-COA-05 (30 et 50 %
dits « presque » égaux), F-COA-07 et F-EDU-04 (levier exagéré), T-DEC-03, T-DEC-06 et T-EDU-05 (conséquence possible dite certaine).

## Utilisation

```bash
python -m tests.qualification_j4b check
```

```bash
python -m tests.qualification_j4b estimate
```

```bash
python -m tests.qualification_j4b rehearse /tmp/repetition
```

```bash
python -m tests.qualification_j4b agreement reponses_final.json
```

## Ce qui manque pour lancer le pilote

1. Audit du corpus et du banc, désaccords arbitrés.
2. Clé dédiée (`ORYX_QUALIF_API_KEY`) dans un espace limité à 12 $.
3. Autorisation distincte du fondateur, dans un fichier hors du dépôt : campagne, plafond, dates, empreintes auditées, limite
   Console. `gate.py` refuse tout écart et donne les motifs.
4. `open`, puis commit et push du marqueur, puis `run`.

Exécution du pilote sur GitHub Actions : `j4_b2_github_actions_pilot.md`.
