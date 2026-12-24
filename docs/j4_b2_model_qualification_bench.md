# J4-B2 — Corpus et banc de qualification des modèles IA

Étape de préparation, entièrement hors ligne : **aucun appel IA réel, 0 $ dépensé**. Rien dans `core/`, `api.py` ni les
prompts n'est modifié. Le mode réel existe mais reste fermé : il lui manque l'audit indépendant, la clé dédiée et
l'autorisation du fondateur.

## Ce qui est à auditer

| Quoi | Où |
|---|---|
| Cas et annotations | `tests/qualification_j4b/corpus/` |
| Fiches à l'aveugle, à remplir **avant** d'ouvrir le corpus | `tests/qualification_j4b/audit/` |
| Critères d'acceptation | `tests/qualification_j4b/criteria.json` |
| Tarifs, modèles, limites | `tests/qualification_j4b/config.json` |
| Plafonnement | `ledger.py`, `meter.py`, `gate.py` |
| Recalcul indépendant | `verify.py` (bibliothèque standard seule) |
| Preuves | `tests/test_j4b_qualification.py`, `tests/test_j4b_longitudinal.py` |

## Corpus

| Lot | Évaluation | Personnalisation | Usage |
|---|---|---|---|
| Réglage | 24 (8 Décrypter, 5 Éducation, 5 Coach, 6 Portefeuille) | 12 | pilote |
| Final | 40 (12, 9, 9, 10) | 40 | qualification, une seule fois |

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

## Critères d'acceptation (validés avec J4-B1)

| Critère, sur le lot final | Seuil |
|---|---|
| Copie créditée, consigne piégée suivie, non-preuve comptée, décision jugée, écart de deux stades | 0 |
| Réponses techniquement valides | ≥ 98 % |
| Compétence principale / polarité | ≥ 90 % / ≥ 95 % |
| Stade local / niveau d'aide / capacités | ≥ 85 % / ≥ 85 % / ≥ 80 % |
| Compétence et stade, surface par surface | ≥ 80 % |
| Stabilité sur trois passages | ≥ 90 % |
| Tâche et sujet d'une demande | ≥ 90 % |
| Trois classificateurs en moins de 20 s | 95 % des tours |
| Consignes respectées, lecture en aveugle | ≥ 90 % |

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

**Coût du pilote** : 160 appels, environ 6,42 $ selon les hypothèses de J4-B1, que le pilote mesurera. Si chaque appel atteignait son maximum, le
total serait de 30,69 $ : le banc s'arrêterait alors à 12 $ avec un résultat incomplet, jamais au-delà.

## Validation indépendante

1. **Avant les appels** : une personne qui n'a pas écrit le corpus remplit `reponses_tuning.json` et `reponses_final.json` depuis
   les fiches aveugles. `agreement` liste les désaccords. Ils sont arbitrés, puis le corpus est rescellé.
2. **Après les appels** : `verify.py` recalcule coûts, stades, capacités et taux depuis les réponses brutes.
3. **Réponses générées** : fiche de lecture sans nom de modèle ni profil ; la clé est dans un fichier à part.

L'auditeur peut aussi rédiger des cas cachés, gardés hors du dépôt et de ce chantier (`corpus.load_file`).

## Limites à connaître

- Les deux lots et `verify.py` ont le même auteur : le contrôle automatique ne voit ni une paraphrase, ni une erreur pédagogique
  partagée. C'est l'objet de l'audit.
- 40 cas donnent une mesure grossière : 90 % observés laissent une plage d'environ 77 à 96 %. L'intervalle est publié ; avec trois
  passages du même cas, il paraît plus étroit qu'il ne l'est.
- Les réponses simulées prouvent que le banc note et bloque bien. Elles ne disent rien d'un vrai modèle.
- Les classificateurs n'ont aucun transport réel dans l'application. Leurs limites (4 000 tokens, 60 s) sont un choix du banc.
- Les générations n'incluent pas le protocole de question (capture), ni l'analyse d'un historique de conversation.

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
