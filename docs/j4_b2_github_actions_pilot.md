# J4-B2 — Exécuter le pilote sur GitHub Actions

Le pilote réel `pilote-1` a eu lieu ; aucune autre campagne n'est autorisée. Ce document décrit le dispositif et ce que le fondateur doit configurer.
Banc et critères : `j4_b2_model_qualification_bench.md`.

**Mise à jour J4-B2-R** : le dispositif sert désormais à la requalification. Le mode `pilote` est remplacé par `requalification`, avec sa phase,
son plafond de 5 $ et un artefact de lecture à part. Lancement : `j4_b2_requalification.md`. Le reste de ce document décrit le pilote tel qu'il a eu lieu.

Branche dédiée : `claude/hopeful-brahmagupta-tswuhl`. **À ne pas fusionner dans `main`** (jobs `j4b2-*` de `ci.yml`).

## 1. Fonctionnement

`ci.yml` se lance à la main avec un choix `mode` :

| Mode | Effet |
|---|---|
| `ci` (défaut) | contrôles habituels, inchangés |
| `repetition` | pilote complet avec réponses simulées : ni clé, ni environnement réservé |
| `pilote` | appels **payants** ; attend l'approbation du fondateur |

Un push ou une PR ne peut lancer aucun job `j4b2-*`.

Déroulé du mode `pilote` :

1. `j4b2-verrou`, sans clé : lit les réglages de `j4b2-pilot` et refuse s'il manque l'approbation manuelle ou la
   restriction à la seule branche dédiée. GitHub pourrait sinon créer un environnement absent, sans protection.
2. Approbation manuelle par le fondateur. La clé n'est accessible qu'ensuite.
3. Contrôle de l'autorisation, puis de la clé et des trois modèles par une lecture de leur fiche, sans génération.
4. Ouverture : marqueur de campagne commité et **poussé sur GitHub avant le premier appel**.
5. Appels, sous registre. Puis relecture du registre sans appel, recherche de clé, dépôt des résultats.

## 2. Protections

| Risque | Réponse |
|---|---|
| Relance (« Re-run ») | jobs ignorés dès la deuxième tentative ; `gate.py` la refuse aussi |
| Second lancement | refusé : marqueur déjà sur GitHub |
| Runner ou registre perdu | aucune reprise ; les 12 $ de la campagne comptent comme dépensés |
| Autre campagne, même de 0,01 $ | refusée : la somme des plafonds engagés atteindrait plus de 12 $ |
| Branche déplacée depuis le lancement | le marqueur ne peut pas être poussé : aucun appel |
| Clé mal copiée | détectée avant l'ouverture : la campagne n'est pas consommée |
| Banc, workflow, dépendances, prompts ou corpus modifiés | empreintes différentes de l'autorisation : refus |
| Clé dans les journaux ou les artefacts | clé donnée à trois étapes seulement, jamais écrite ; masquage GitHub ; livraison retenue si un motif de clé y figure |
| Objet de déploiement GitHub | `deployment: false` |

Limites :

- Qui peut écrire dans le dépôt peut modifier ces fichiers et supprimer un marqueur. Le verrou prévient l'accident, pas la
  fraude : l'approbation manuelle et la limite Anthropic de 12 $ restent les barrières extérieures.
- Une perte totale du runner fait perdre les résultats déjà payés. Le registre n'est exporté qu'à la fin.
- **Dépôt public** : journaux et artefacts sont lisibles par d'autres. Ils contiennent les réponses des modèles sur le corpus
  synthétique (déjà public), les coûts et le registre, aucune donnée d'utilisateur.
- La limite Anthropic est mensuelle : elle se renouvelle au mois suivant, pas le plafond du banc.

## 3. Configuration par le fondateur

Dans GitHub, *Settings → Environments → New environment* :

1. Nom exact : `j4b2-pilot`.
2. *Required reviewers* : ajouter son propre compte. Laisser *Prevent self-review* **décoché** (sinon le fondateur ne pourrait
   pas approuver son propre lancement). Décocher *Allow administrators to bypass configured protection rules*.
3. *Deployment branches and tags* : *Selected branches and tags*, une seule règle de type branche :
   `claude/hopeful-brahmagupta-tswuhl`.
4. *Environment secrets* : ajouter `ORYX_QUALIF_API_KEY`, avec la clé de l'espace `Oryx-J4B2-Pilot`. Jamais dans
   *Repository secrets*, dans le chat ou dans un fichier.
5. Ne pas ajouter de règle de protection personnalisée (application GitHub) : incompatible avec `deployment: false`.

L'autorisation se pose **plus tard**, si le pilote est décidé : *Environment variables* → `ORYX_QUALIF_AUTHORIZATION_JSON`.
Le modèle est produit par :

```bash
python -m tests.qualification_j4b template claude/hopeful-brahmagupta-tswuhl
```

Champs laissés vides, à remplir par le fondateur : `authorized_by`, `authorized_on`, `expires_on` (AAAA-MM-JJ), et dans
`audit` : `reviewer`, `date`, `verdict` (`valide`). Vide, le modèle est refusé. Le dépôt étant public, ne mettre aucune donnée
personnelle dans ces champs.

## 4. Lancement du pilote, une fois autorisé

*Actions → ci → Run workflow* : branche dédiée, `mode` = `pilote`, `campagne` = `campaign_id` de l'autorisation. Puis
*Review deployments → Approve*. Un seul lancement est possible.

## 5. Résultats

Artefacts conservés 90 jours, à télécharger dès la fin :

- `j4b2-pilote-resultats` : `rapport.json`, `export.json`, `registre.sqlite`, `lecture_aveugle.md`, `SHA256SUMS` ;
- `j4b2-pilote-cle-lecture-aveugle` : à n'ouvrir qu'après la lecture en aveugle.

Recalcul par l'auditeur : `python -I tests/qualification_j4b/verify.py export.json rapport.json`.

Après le pilote : supprimer le secret et révoquer la clé.

Le marqueur `pilote-1` reste dans le dépôt. `test_live_mode_is_closed_today` l'exige désormais tel quel et vérifie qu'il épuise le
budget de la phase : toute autre campagne est refusée. Ne jamais supprimer le marqueur.

## 6. Démonstration sans clé

*Run workflow* sur la branche dédiée, `mode` = `repetition`, `campagne` = `repetition-1` : run vert, deux artefacts
`j4b2-repetition-*`, un commit « campagne repetition-1 engagée » sur la branche, aucun déploiement. Le même lancement une
seconde fois doit être **rouge** à l'étape « Ouverture ».
