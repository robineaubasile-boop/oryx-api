# J3-B — Raccordement du moteur d'inférence pédagogique

Démonstration isolée, données exclusivement synthétiques. Rien n'est branché à la production : ni route, ni
worker, ni démarrage automatique. L'adaptation à partir de ces profils :
`docs/j3_c_pedagogical_guidance.md`.

## Chaîne raccordée

| Étape | Composant existant (inchangé) | Appelé par |
|---|---|---|
| Interaction et capture | routes F2 Décrypter, `core/cognitive_capture.py` | navigateur de contrôle HTTPS |
| Évaluation, observation | `core/evaluation_worker.run_once`, `core/evaluation_runtime.py` (D1B V2, D1D V3) | `tests/demo_f2/pedagogy.py` |
| Référentiel oryx-v1 (C1–C12, 45 capacités) | `core/pedagogy/taxonomy_bootstrap.py` | démonstration (base jetable seulement) |
| Dossier T5, inférence T6 | `core/longitudinal_service.py`, `core/inference_service.py`, `core/inference_engine.py` | **`core/pedagogical_orchestrator.py`** (nouveau) |
| Lecture validée | `core/adaptation_state.load_adaptation_state` | démonstration |

Seul double : le fournisseur IA (`tests/demo_f2/pedagogy_evaluator.py`), derrière l'interface du worker. Les
sorties simulées passent par les prompts, contrats et validations stricts du pipeline réel.

`refresh_user_competencies(sessions, user_id=...)` ne prend aucune décision pédagogique. Contrat complet
(transactions, rejeu, concurrence, échec) : docstring du module.

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy   # 20 contrôles, puis l'exemple lisible (base fraîche exigée)
tests/demo_f2/demo.sh profiles   # relit les profils depuis la base, dans un nouveau processus
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Tests : `tests/test_pedagogical_orchestrator.py`, et le parcours complet dans `tests/test_demo_f2.py`.

## Résultat obtenu

Deux utilisateurs au même niveau déclaré, même entreprise fictive, même question de départ.

| | Raisonnement déterminant | État inféré |
|---|---|---|
| Alice | relie clients, raison de payer et calcul du chiffre d'affaires dans un même raisonnement | C4 application |
| Alice | assimile marge opérationnelle et cash encaissé (erreur observée) | C7 non établi |
| Bruno | explique qui paie et pourquoi ; plus tard, séparément, volume × prix | C4 découverte |
| Bruno | explique la marge par la structure de coûts et anticipe une baisse d'activité | C6 application |

Bruno recopie aussi mot pour mot une explication d'Oryx : l'observation est conservée (`answer_given`, stade
local aucun, selon le jugement simulé) mais n'est la base d'aucun état (voir « Limites »).

## Dépendances, transferts, revalidations

Aucun détecteur n'existe ; aucune relation n'est ajoutée. Chaque dossier porte des versions
`…-not-assessed-1`. Conséquence observée et voulue : les deux capacités de C4 montrées par Bruno dans deux
épisodes ne donnent pas la compréhension (`not_established:independence_not_established`). Mastery n'est
atteinte par personne.

## Limites

- Les jugements du fournisseur simulé sont écrits à la main : la démonstration prouve le raccordement et les
  règles, rien sur la qualité d'un modèle réel.
- **Aide d'Oryx.** Depuis R1-D1G (runs V4), une sortie qui déclare « réponse fournie par Oryx », aucune
  opération laissée à l'utilisateur et pourtant un stade est refusée avant persistance (`invalid_d1b_output` ;
  voir `docs/evaluation_worker.md`). Restent hors de ce contrôle : une déclaration fausse mais cohérente
  (l'évaluateur n'a pas vu la copie, ou invente un travail propre), une aide `hinted` / `guided` sans opération
  déclarée, et les runs antérieurs à V4. `support_level` seul n'est jamais un plafond, ni ici ni dans T6.
- Un run refusé n'est pas réessayé automatiquement (règle existante) : l'épisode entier reste sans observation.
- L'influence d'une aide reçue dans un épisode antérieur n'est pas évaluée (détecteur de dépendance absent).
- Entre les deux transactions d'une compétence, ou si la seconde échoue, le profil est refusé à la lecture
  jusqu'au recalcul suivant : jamais périmé, mais momentanément indisponible.
- Chaque appel examine les douze compétences ; aucun déclencheur ni mesure de charge n'est défini.
