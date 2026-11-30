# V0-T08 Lot 2C — correctif de clôture B1 — preuves d'exécution

Complément de preuves demandé par l'audit indépendant de la PR #260 (NO GO MERGE sur
`472e567d40d243db61905f4f0340aa737058b9d1`, insuffisances B1-AUDIT-01 et B1-AUDIT-02). Description et
lecture : `docs/v0_t08_2c_pr5.md` § 33.11. Données exclusivement synthétiques, bases PostgreSQL jetables locales ou
de CI ; aucun secret, aucune URL de connexion, aucune donnée de production.

## 1. Preuves de référence : journaux GitHub Actions

Le harnais `tests/test_activity_orchestrator_closure_b1_evidence.py` fait partie de la suite complète. Il
s'exécute donc dans les jobs `postgres-16` et `postgres-18` de chaque commit de la PR. Chaque sortie est publiée
dans le journal du job, entre les marqueurs `B1-EVIDENCE| ===== BEGIN <titre> =====` et `… END <titre> =====`,
une ligne par ligne de sortie.

| Bloc publié | Contenu |
|---|---|
| `REFERENTIAL` | commit et arbre testés, fichiers modifiés depuis `877ae1c` (seul fichier de production : `core/_activity_lifecycle_diagnostics.py`) |
| `INITIAL WORKTREE 877ae1c…` | SHA de la copie `git worktree`, `git status --porcelain` (seuls ajouts : le fichier de contre-épreuves et la sonde), prédicat du module de diagnostics |
| `PROBE ON INITIAL 877ae1c…` | sortie pytest, puis JSON des rapports SQL et des transitions émises par le superviseur à chaque étape (B1-A, B1-B, S1 = 10.1, S2 = 10.2, S3 = 10.3, ensemble mixte, portée du parcours) |
| `B1 COUNTER-PROOFS ON INITIAL 877ae1c…` | sortie brute `pytest -rA --tb=line` des 75 contre-épreuves sur le SHA initial |
| `PROBE ON TESTED HEAD <sha>` | mêmes scénarios sur la tête testée |
| `MUTANT Mn (…) FROM <sha> (tree <arbre>)` | patch exact (`git diff`), sortie brute `pytest -rA --tb=short`, bloc de l'assertion discriminante |

Pour retrouver ces blocs : PR #260 → Checks → `ci / postgres-16` ou `ci / postgres-18` → étape « Suite Python
complète », puis rechercher `B1-EVIDENCE`. Le harnais échoue, et la CI devient rouge, dans chacun des cas suivants :

- la copie n'est pas exactement `877ae1c` ;
- les transitions `recovered` injustifiées ne sont pas émises sur le SHA initial ;
- le correctif en émet ;
- la récupération légitime n'a pas lieu ;
- un mutant n'est pas détecté avec le nombre d'échecs déclaré et l'assertion attendue ;
- un échec est technique : erreur, fixture, contrainte ou exception autre qu'une assertion.

## 2. Exécution locale du même harnais

`harness-local-pg16.15-3db3305.log` est la sortie brute complète du harnais sur PostgreSQL 16.15 local (base ICU
`en-US`), au commit `3db3305e`. Ce commit porte le code et les tests de `472e567` plus le harnais, et ne contient
aucune autre modification. Commande :

```
env -i PATH=… HOME=… LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=UTC PYTHONDONTWRITEBYTECODE=1 \
  ORYX_TEST_DATABASE_URL=postgresql://<utilisateur>@127.0.0.1:<port>/oryx_b1_test \
  python -m pytest -p no:cacheprovider -q -rA tests/test_activity_orchestrator_closure_b1_evidence.py
```

Résultat : `7 passed in 75.51s`.

## 3. Traces originales (première campagne, 29 novembre 2026, partielles)

Ces traces ont servi à renseigner les § 33.3 à 33.5. Les sorties brutes complètes de pytest n'avaient **pas**
été conservées : seuls des extraits ont été gardés (listes d'échecs, JSON de sonde, mesures).

| Fichier | Nature | Code exécuté |
|---|---|---|
| `original/probe-initial-877ae1c.json` | JSON de la sonde d'observation initiale (`original/scripts/test_zz_b1_probe.py.txt`) | copie `git worktree` de `877ae1c` + contre-épreuves (version à 55 tests) |
| `original/probe-fixed-working-tree-equal-to-dc642eb-diagnostics.json` | même sonde, arbre corrigé (avant commit, module identique à `dc642eb`) | correctif |
| `original/b1-counter-proofs-on-initial-877ae1c-75-tests.txt` | issues individuelles (`-rA`) des 75 contre-épreuves sur `877ae1c` : 39 échecs, 36 réussites | `877ae1c` + fichier de contre-épreuves |
| `original/mutant-Mn-failed-55-tests.txt` | contre-épreuves en échec par mutant, fichier à 55 tests (avant les 20 contre-épreuves de frontière T04) | copie de `dc642eb` mutée (`original/scripts/mutate.py.txt`) |
| `original/mutant-Mn-failed-75-tests.txt` | idem, fichier final à 75 tests (mêmes échecs) | idem |
| `original/mutants-vs-historical-suites-359-tests.txt` | chaque mutant contre les 359 tests historiques de l'orchestrateur (`original/scripts/mut_old.sh.txt`) | idem |
| `original/full-suite-local-pg16.15-dc642eb.log` | journal de la suite complète locale (15 844 réussis, 5 ignorés) | `dc642eb` |
| `original/cost-100k-proofs-4-rounds.jsonl` | mesures de coût, quatre tours alternés (`original/scripts/bench_b1.py.txt`) | `877ae1c` / correctif, même base |

Les scripts sont versionnés en `.txt` : ils ne sont jamais importés, collectés ni pris pour du code du dépôt par les inventaires. Dans ces scripts, le chemin du répertoire de travail est remplacé par `<scratchpad>`. Une première campagne de
coût, sur un jeu défectueux (résolutions futures involontaires dans les campagnes actives), a été écrasée puis
refaite. Elle n'est ni conservée ni utilisée.
