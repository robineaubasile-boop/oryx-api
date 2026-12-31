# oryx-evaluation-worker (R1-D1)

Worker interne qui branche T3 réel (interprétation locale) sur les
CognitiveEvents Décrypter **finalized**. Il n'expose aucune route, n'a pas de
domaine public, n'utilise pas FastAPI et n'impacte jamais le tour utilisateur
Décrypter. Après la complétion d'un run il s'arrête : aucun T5 / T6, aucune
inférence longitudinale, aucun état utilisateur global.

## Démarrage

Même repo, même Postgres que l'API, service Railway séparé
`oryx-evaluation-worker` (à créer APRÈS merge et validation ; cette PR ne
modifie pas Railway) :

```
python -m core.evaluation_worker
# équivalent : python scripts/run_evaluation_worker.py
```

Le worker refuse de démarrer (exit code 2, raison journalisée sans secret) si
une variable manque ou est invalide, ou si la migration
`0014_evaluation_run_leases` n'est pas appliquée.

## Variables d'environnement (toutes obligatoires)

| Variable | Format | Rôle |
| --- | --- | --- |
| `DATABASE_URL` | URL PostgreSQL | Même base que l'API. |
| `ANTHROPIC_API_KEY` | secret | Clé du fournisseur (jamais journalisée, jamais dans le repo). |
| `ORYX_EVALUATION_MODEL` | model id | UNIQUE model_id de D1B **et** D1D ; persisté dans le run et inclus dans l'`input_fingerprint`. Recommandé : `claude-opus-5-5`. Changer de modèle = nouvel `input_fingerprint`. |
| `ORYX_T3_INITIAL_CUTOFF` | UTC ISO-8601 explicite (`2026-10-07T20:00:00Z` ou `+00:00`) | Seuls les events fermés à partir de cet instant (`closed_at >= cutoff`) sont évalués. Aucune valeur par défaut, jamais `now()` ni epoch : aucun backfill silencieux des events historiques. |
| `ORYX_EVALUATION_POLL_SECONDS` | entier 1..3600 | Pause entre deux cycles sans travail. |
| `ORYX_EVALUATION_LEASE_SECONDS` | entier 60..86400 | Durée de la lease d'un run (horloge PostgreSQL). |
| `ORYX_EVALUATION_LLM_TIMEOUT_SECONDS` | entier 10..3600 | Timeout d'UN appel LLM. Contrainte : `LEASE >= TIMEOUT + 60`. |

Exemple de valeurs : `POLL=30`, `LEASE=600`, `TIMEOUT=300`.

## Prérequis base

- Migration `0014_evaluation_run_leases` appliquée (`alembic upgrade head`).
- Taxonomie `oryx-v1` bootstrapée (`python -m scripts.bootstrap_pedagogical_taxonomy_v1`)
  **et activée** (`activate_taxonomy_v1`, action explicite distincte). Sans
  release active conforme à la SPEC canonique (fingerprint
  `50b690b9…f7df5e2f7`), aucun run n'est démarré (fail closed, journal
  `[R1-D1] taxonomy_unavailable`).

## Comportement

1. **Recovery d'abord** : runs `running / candidate` sans lease valide
   (absente ou expirée) repris — même run, jamais un nouveau — uniquement si
   leurs versions correspondent EXACTEMENT à un bundle supporté (courant
   ou legacy, voir ci-dessous) et leur model_id et release à ceux du
   worker (sinon `unsupported_version`, aucune mutation). La release
   utilisée est celle du run (même `retired`), jamais la release active
   courante.
2. **Nouveaux events** : Décrypter, `finalized`, `closed_at >= cutoff`,
   versions T2 supportées, contributions capturées par le runtime
   `decryptage-cognitive-runtime-v2`, et AUCUN run initial existant (même
   `failed` : pas de retry automatique).
3. Pour chaque run : D1A (provenance) -> taxonomie vérifiée -> manifest /
   `input_fingerprint` / `evaluation_dedup_key` -> TX start + claim lease ->
   D1B (sans transaction) -> si observations : renew + D1D batch -> TX
   résultat atomique (observations + mappings + complete).
4. Arrêt : SIGTERM / SIGINT terminent l'élément en cours. Un crash ne fait
   jamais échouer un run : sa lease expire et il est repris.

## Versions et bundles d'exécution (R1-D1E, R1-D1F, R1-D1G, J4-B3-D)

L'exécution d'un run (prompts, contrats et validation D1B / D1D) est
sélectionnée par un bundle versionné ; les versions PERSISTÉES du run
déterminent le bundle de sa recovery.

| Version | `LEGACY_V1_BUNDLE` (R1-D1) | `LEGACY_V2_BUNDLE` (R1-D1E) | `LEGACY_V3_BUNDLE` (R1-D1F) | `LEGACY_V4_BUNDLE` (R1-D1G) |
| --- | --- | --- | --- | --- |
| evaluation_input_schema | `decryptage-evaluation-input-v1` | `decryptage-evaluation-input-v1` | `decryptage-evaluation-input-v1` | `decryptage-evaluation-input-v1` |
| normalization | `decryptage-normalization-v1` | `decryptage-normalization-v1` | `decryptage-normalization-v1` | `decryptage-normalization-v1` |
| local_stage | `decryptage-local-stage-v1` | `decryptage-local-stage-v2` | `decryptage-local-stage-v2` | `decryptage-local-stage-v2` |
| capability_mapping | `decryptage-capability-mapping-v1` | `decryptage-capability-mapping-v2` | `decryptage-capability-mapping-v3` | `decryptage-capability-mapping-v3` |
| evaluation_schema | `decryptage-evaluation-schema-v1` | `decryptage-evaluation-schema-v2` | `decryptage-evaluation-schema-v3` | `decryptage-evaluation-schema-v4` |
| evaluator | `decryptage-local-evaluation-pipeline-v1` | `decryptage-local-evaluation-pipeline-v2` | `decryptage-local-evaluation-pipeline-v3` | `decryptage-local-evaluation-pipeline-v4` |
| prompt_spec | `decryptage-t3-prompt-bundle-v1` | `decryptage-t3-prompt-bundle-v2` | `decryptage-t3-prompt-bundle-v3` | `decryptage-t3-prompt-bundle-v3` |

Versions courantes depuis J4-B3-F. Entrée, normalisation, stade local (V2) et mapping de capacités (V3) sont ceux de V4, inchangés.

| Surface | Bundle | evaluation_schema | evaluator | prompt_spec |
| --- | --- | --- | --- | --- |
| Décrypter | `CURRENT_V6_BUNDLE` | `decryptage-evaluation-schema-v6` | `decryptage-local-evaluation-pipeline-v6` | `decryptage-t3-prompt-bundle-v5` |
| Éducation | `EDUCATION_V3_BUNDLE` | `education-evaluation-schema-v3` | `education-local-evaluation-pipeline-v3` | `decryptage-t3-prompt-bundle-v5` |
| Coach | `COACH_V3_BUNDLE` | `coach-evaluation-schema-v3` | `coach-local-evaluation-pipeline-v3` | `coach-t3-prompt-bundle-v4` |
| Portefeuille | `PORTFOLIO_V3_BUNDLE` | `portfolio-evaluation-schema-v3` | `portfolio-local-evaluation-pipeline-v3` | `portfolio-t3-prompt-bundle-v4` |

- **Nouveaux runs initiaux : V6 pour Décrypter, V3 pour les autres surfaces.** Redire une aide avec d'autres mots n'est pas un travail :
  seul l'ajout de l'utilisateur s'observe. Une observation favorable déclarée `reformulation` d'une réponse fournie (`answer_given`) et
  portant un stade autre que `none` fait échouer le run en `invalid_d1b_output`. Pour Portefeuille, C3 ou C12 se choisit selon l'objet de
  la question (répartition du capital, ou ce que les lignes font ensemble), jamais selon la profondeur de la réponse ; ce choix ne
  fixe aucun stade, et trouver soi-même un facteur commun n'est pas une simple reconnaissance.
- **Runs V5, et V2 des autres surfaces** (J4-B3-D) : repris avec leur bundle exact. Le prompt D1B demande de juger le travail que la réponse
  montre, jamais celui que la tâche exigeait, et de ne créditer qu'une fois un même travail. La validation admet, sur les quatre surfaces,
  une compétence principale et une secondaire au plus ; au-delà, le run échoue en `invalid_d1b_output`. La dérivation du stade n'a pas changé.
- **Runs V4, et V1 des autres surfaces** : repris avec leur bundle exact.
- V4 avait gardé les prompts et le D1D de V3, et ajouté UNE règle de validation D1B (cohérence
  d'attribution) : une observation supportive qui déclare `answer_given`, un
  `operations_left_to_user` vide ET un `stage_basis` donnant un stade autre
  que `none` se contredit ; le run échoue en `invalid_d1b_output`, rien n'est
  persisté, aucun stade n'est abaissé en silence. `support_level` seul n'est
  jamais un plafond.
- D1B est celui de V2 : `stage_basis` (quatre booléens descriptifs) pour une
  observation supportive, `local_stage` dérivé serveur (application ->
  comprehension -> discovery -> none, jamais mastery). D1D V3 ne décide
  plus `supported` : pour chaque capacité candidate le modèle émet des
  prémisses (`definition_satisfied`, `matched_include_indices`,
  `matched_exclude_indices`, `boundary_status`) ; le serveur les valide
  strictement puis dérive l'éligibilité (supportée UNIQUEMENT si définition
  satisfaite, au moins un include, aucun exclude et `boundary_status =
  clear`) et `localized` / `competency_only`. Seuls le stade et la
  localisation dérivés sont persistés : aucune colonne, aucune migration.
- **Run V3 `running / candidate`** (laissé par le worker R1-D1F) : repris
  avec le bundle V3 exact, donc SANS la règle V4.
- **Run V2 `running / candidate`** (laissé par le worker R1-D1E) : repris
  avec le bundle V2 exact (mêmes prompts, contrats, `input_fingerprint`),
  jamais avec V3.
- **Run V1 `running / candidate`** (laissé par le worker R1-D1) : repris
  avec le bundle V1 exact.
- **Run V1 / V2 / V3 `completed` / `failed`** : intact ; jamais de retry, jamais
  de second run initial pour son event (un seul run initial par event,
  toutes versions confondues).
- **Combinaison de versions inconnue ou mixte** : `unsupported_version`,
  aucune mutation.
- Toujours au plus deux appels LLM par run (D1B, puis D1D batch si au
  moins une observation). Journaux `run_started` / `recovery` : nom du
  bundle (`current-v5` / `legacy-v4` / `legacy-v3` / `legacy-v2` / `legacy-v1`).

## Journaux

`[R1-D1] discovered / run_started / lease_claimed / d1b_completed /
lease_renewed / d1d_completed / run_completed / run_failed / lease_lost /
recovery / unsupported_version / not_evaluable / taxonomy_unavailable` :
identifiants techniques et compteurs uniquement, jamais de texte
utilisateur, de stimulus, d'aide, de prompt ni de réponse LLM.

## failure_code (vocabulaire fermé)

`invalid_evaluation_input`, `provider_error`, `provider_timeout`,
`invalid_d1b_output`, `invalid_d1d_output`, `input_fingerprint_mismatch`,
`internal_validation_error`. Une lease perdue n'est jamais écrite : l'ancien
worker abandonne son résultat sans aucune mutation.
