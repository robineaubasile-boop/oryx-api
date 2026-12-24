# J4-A — La chaîne pédagogique avance seule

Démonstration isolée, données exclusivement synthétiques, fournisseurs d'IA simulés. L'automatisation est **inactive par
défaut** : rien en production ne l'importe ni ne la démarre, et le worker de production n'est pas modifié. Aucune règle
d'inférence, compétence, migration, table ni privilège SQL ajoutés ou modifiés.

## Résultat

Après `up-automatic`, personne ne lance plus rien : les utilisateurs écrivent, leurs profils suivent.

**Cas A et B — Alice raisonne dans trois surfaces, un seul traitement met son profil à jour.**

| Alice, dans Profil | Départ | Après Éducation | Après Coach | Après Portefeuille |
|---|---|---|---|---|
| Compréhension du business (déjà acquise dans Décrypter) | Utilisé en situation | = | = | = |
| Rentabilité | Pas encore observé | **Utilisé en situation** | = | = |
| Thèse & risques | Pas encore observé | = | **Utilisé en situation** | = |
| Raisonnement portefeuille | Pas encore observé | = | = | **Utilisé en situation** |
| Les huit autres | Pas encore observé | = | = | = |

Son tour suivant dans Décrypter utilise ce nouveau profil ; Éducation tient compte de Coach, et Coach de Portefeuille.

**Cas C — aucun acquis artificiel.** Chloé part du même profil. Elle recopie une explication, navigue, pose une question
sans raisonner, puis envoie une réponse dont l'évaluation est refusée. Rentabilité passe à « Encore peu observé par
Oryx » : sa copie a été examinée, sans acquis. Le reste ne bouge pas et Décrypter continue de lui expliquer cette notion.

| | Avant | Après, sans intervention |
|---|---|---|
| Alice | ![Alice avant](j4_a/alice-1-avant.png) | ![Alice après](j4_a/alice-2-apres.png) |
| Chloé | ![Chloé avant](j4_a/chloe-1-avant.png) | ![Chloé après](j4_a/chloe-2-apres.png) |

**Cas D — le processus est tué (SIGKILL), puis relancé.**

| Arrêt brutal | Profil pendant la panne | Après relance |
|---|---|---|
| Avant la persistance des observations (tué deux fois, dont une pendant la reprise) | dernier profil validé | même profil que sans panne |
| Après la persistance, avant l'inférence | dernier profil validé | même profil que sans panne |
| Entre la mise à jour longitudinale et l'inférence | refusé (503) | même profil que sans panne |
| Pendant l'inférence | refusé (503) | même profil que sans panne |

Aucun doublon d'évaluation, d'observation, de dossier ni d'inférence. Un profil périmé n'est jamais montré comme vide.

**Cas E — concurrence et rejeu.** Deux personnes sont traitées en parallèle par deux processus, avec plusieurs
observations pour l'une d'elles : aucun doublon, aucun croisement. Rejouer un tour, redémarrer ou consulter Profil ne
change rien.

## Inventaire : ce qui existait, et qui est réutilisé

| Composant | Rôle ici | Modifié |
|---|---|---|
| `core/evaluation_worker.py` (`run_once`) | évalue les épisodes ; leases, reprise, refus | non |
| `core/evaluation_runtime.py` | persiste une évaluation et ses observations en une transaction | non |
| `core/longitudinal_service.py` (T5) | dossier longitudinal, admissibilité, déduplication, verrous | non |
| `core/inference_service.py` (T6) | inférence, déduplication, verrous | non |
| `core/pedagogical_orchestrator.py` (J3-B) | enchaîne T5 puis T6, deux transactions par compétence | un paramètre facultatif : la liste des compétences à recalculer |
| `core/adaptation_state.py` (6.1A) | lecture validée ; refuse un profil périmé | non |
| Route Profil (J3-G) et surfaces (J3-D à J3-F) | lisent le profil | non |

Il manquait une seule chose : décider **quand** appeler l'orchestrateur, et pour qui.

## Raccordement

`core/pedagogical_automation.py` (nouveau) répète un cycle : recalculer les profils en attente, puis lancer un cycle du
vrai worker d'évaluation. S'il a travaillé, il recommence aussitôt ; sinon il dort.

**Pas de file d'attente.** Le travail restant n'est noté nulle part : il est déduit, en lecture seule, de ce qui est déjà
enregistré. Une compétence d'une personne est recalculée seulement si :

1. une observation admissible manque à son dossier actif ;
2. son dossier actif contient une preuve qui n'est plus admissible ;
3. son dossier actif n'a pas d'inférence active.

Une interruption après la persistance laisse donc une trace visible au cycle suivant. Avant la persistance, c'est la
reprise existante du worker qui termine l'évaluation.

| Exigence | Comment |
|---|---|
| Aucun traitement historique | un instant de départ (*cutoff*) est obligatoire : épisode fermé, ou dossier produit, avant lui → ignoré |
| Aucun recalcul de masse | un changement de version des règles n'est pas un motif de recalcul |
| Aucune boucle active | pause entre les cycles sans travail ; un couple en échec attend 5 s, puis le double, jusqu'à 300 s |
| Évaluations refusées | règle existante : jamais réessayées |
| Concurrence | garanties existantes des services (leases, verrous, clés de déduplication) |
| Lecture indépendante | Profil n'appelle ni n'attend l'automatisation |

L'instant de départ doit rester **le même d'un démarrage à l'autre** : le déplacer ferait oublier le travail interrompu
avant lui. La démonstration le fixe une fois, à la création de l'environnement.

Dans la démonstration, `tests/demo_f2/automation.py` exécute ce module dans un processus distinct du serveur, avec
l'évaluateur simulé. Le scénario ne contient aucun appel au worker, à l'orchestrateur ni à l'évaluateur
(vérifié par `test_the_automatic_demo_never_runs_the_chain_itself`).

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up-automatic
tests/demo_f2/demo.sh automatic               # par HTTPS, cas A à E, 46 contrôles (environ une minute)
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Dans Chromium, sur une autre base fraîche : `up-automatic`, puis `automatic-browser` (7 contrôles, captures avec
`ORYX_DEMO_SHOTS=<répertoire>`). Les profils détaillés et les mesures sont écrits dans `automatic_comparison.md`, dans le
répertoire d'état.

Seules interventions du scénario, sur la base jetable : les arrêts brutaux du cas D, et en dernier le retrait d'une
preuve par le service existant, pour vérifier qu'un profil périmé est refusé puis recalculé seul.

## Mesures d'une exécution

Une seule machine, évaluateur simulé (réponse immédiate), pause d'une seconde. **Ces chiffres ne disent rien d'un délai
en production**, où l'appel au modèle dominerait.

| Mesure | Minimum | Médiane | Maximum | Nombre |
|---|---|---|---|---|
| Fin d'épisode → évaluation enregistrée | 0,34 s | 0,57 s | 0,82 s | 17 |
| Fin d'épisode → profil à jour | 0,50 s | 1,04 s | 1,44 s | 17 |
| Profil refusé pendant un recalcul | 0,16 s | 0,16 s | 0,17 s | 3 |

Les quatre épisodes interrompus volontairement sont exclus des deux premières lignes.

| Recalculs | Lancés | Sans effet |
|---|---|---|
| Un seul processus | 14 | 0 |
| Deux processus concurrents | 12 | 6 |

Au total, 21 observations et 20 inférences. Au repos : 5 cycles en 5,1 s, aucun travail, aucun appel à l'évaluateur.

## Vérifications

- Démonstrations sur bases fraîches : `automatic` 46 contrôles, `automatic-browser` 7, tous réussis.
  `tests/test_demo_f2.py` rejoue `automatic` et les démonstrations HTTPS précédentes. Les autres parcours Chromium
  (J2-B à J3-G) n'ont pas été rejoués : leur adaptateur n'a pas changé.
- `tests/test_pedagogical_automation.py`, sur PostgreSQL 16 : reprise aux quatre points d'interruption (première
  inférence ou non), instant de départ, nouveaux essais, concurrence (quatre fils, deux personnes), repos.
- Tests web : 95 réussis. Empreintes des migrations inchangées.
- Suite Python complète, en local (PostgreSQL 16, quatre serveurs en parallèle) : 16 840 réussis, 2 échecs, 7 ignorés.
  - `test_migration_0005_cognitive_support_traces.py` : cette garde liste les modules autorisés à lire les événements ;
    l'automatisation y manquait. Ajoutée, puis fichier rejoué entièrement (30 réussis).
  - `test_f04c_lifecycle.py` (Q1-03) : un fil d'exécution encore actif à la fermeture, dans du code hors de ce lot.
    Non reproduit : fichier rejoué seul cinq fois, 24 réussis à chaque fois.
- Six gardes de non-raccordement ont une exception nouvelle, pour ce seul module et en lecture : `test_migration_0005`,
  `0006`, `0008`, `0009`, `test_longitudinal_service.py`, `test_inference_service.py`. Aucune garde n'est retirée.
- La CI de ce commit reste à lancer (PostgreSQL 18 n'a pas été testé en local).

## Limites

- **Brève indisponibilité de Profil.** Pendant le recalcul d'une compétence déjà inférée, les douze cartes sont refusées
  entre les deux transactions de J3-B. C'est la règle « tout ou rien » de 6.1A. Si l'arrêt survient là, le refus dure
  jusqu'à la relance ; si le recalcul lui-même échoue, jusqu'au prochain essai réussi (essais espacés de 300 s au plus).
- **Attente non signalée.** Entre la réponse et l'inférence, Profil montre le dernier profil validé, sans dire qu'une
  mise à jour est en cours. Pour une première inférence interrompue, la carte dit donc « Pas encore observé ».
- **Profil se met à jour à l'ouverture de la vue**, pas pendant qu'elle reste affichée.
- **Avant l'instant de départ, rien n'est rattrapé** : ni un dossier interrompu, ni une preuve retirée d'un dossier plus
  ancien. C'est voulu ; un rattrapage demanderait une décision distincte.
- **Une évaluation refusée reste sans observation**, comme avant.
- **Deux processus font parfois le travail en double** : le second recalcul ne trouve rien à écrire.
- **Le délai avant un nouvel essai est en mémoire** : un redémarrage réessaie tout de suite.
- **Coût de la recherche à grande échelle non mesuré** : elle parcourt les observations à chaque cycle ; à évaluer avant
  toute activation réelle.
- Aucun détecteur de dépendance entre preuves : les règles de répétition du moteur restent celles d'avant.
- L'évaluateur est simulé : la démonstration prouve l'enchaînement, ni la qualité d'un modèle, ni un apprentissage réel.
