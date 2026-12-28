# J4-B3-D : corrections après la qualification réelle

Point de départ : `c0ec749b6bf871c395d5a3ddb0762dcd9a68257f`. Aucun appel IA, aucune opération Railway, aucune activation.

**À retenir.** Les défauts reconnus sont corrigés dans les prompts, le contrat du plan, les consignes et le banc. **Aucun gain des modèles
n'est démontré** : les réponses rejouées ont été données aux anciens prompts. Les verdicts historiques restent FAIL, inchangés.

## 1. Évaluation

| Défaut | Correction |
|---|---|
| F-DEC-08 : le critère « application » demandait ce que la tâche **exigeait** | il demande ce que la réponse **montre** (`core/local_evaluator.py`, prompts V3) |
| une réponse exacte faisait présumer son raisonnement | seule, elle atteste au mieux une reconnaissance ; ce qui n'est pas montré n'est ni crédité ni reproché |
| risque inverse : exiger une justification rédigée | un calcul posé ou une comparaison en quelques mots suffit |
| F-DEC-01 : C4 et C5 crédités pour un seul travail | une secondaire exige un second raisonnement, complet sans le premier ; dans le doute, la principale seule |

- Le principe « une principale, une secondaire au plus » vaut désormais sur les quatre surfaces. Le serveur refuse le reste. Il n'était
  imposé que pour Coach et Portefeuille.
- Le serveur ne peut pas reconnaître un double comptage : une principale et une secondaire restent valides. Seul le prompt vise F-DEC-01.
- Dérivation du stade, 12 compétences, 45 capacités : inchangées. Nouvelles versions de contrat ; les évaluations en cours gardent les leurs.

## 2. Personnalisation

Le plan ne disait pas si l'utilisateur voulait un indice ou un accompagnement. Le rendu le devinait d'après la répartition des opérations :
un accompagnement où tout restait à l'utilisateur, donc surtout sur une notion acquise, devenait « seulement une piste ».

- **Forme déclarée.** Le plan porte `help_form`, `hint` ou `guided`, obligatoire quand l'utilisateur garde le raisonnement, absente sinon.
  Dans le doute : `guided`. Un plan qui l'omet est refusé.
- **Méthode sur une notion acquise** (F-Q-45, F-Q-48). Un accompagnement donne toujours la démarche du cas, même sans notion à expliquer.
- **Indice.** Il oriente sans expliquer. Un indice qui livre une opération de fond est refusé.
- **Conclusion gardée** (F-Q-43). Le classificateur ne doit plus en faire une seconde demande. S'il le fait encore, chaque partie garde sa
  forme d'aide, et une ligne limite la réserve au même objet. Corrigé après audit, voir la section 7.
- **Contradiction supprimée.** Une conclusion confiée à Oryx n'est plus interdite dans la même consigne.

Réponse directe et neutralité : consignes inchangées.

## 3. Banc, notation 3

Les notations 1 et 2 restent figées, pour que les anciens résultats soient toujours recalculables. Seuils et corpus : inchangés.

- **F-Q-38, F-Q-47** : un indice fait seulement de repérage est reconnu. Aucune répartition n'était acceptable jusque-là.
- **Segmentation** : un découpage différent compte pour une erreur de forme. Appuis et explications sont jugés pour eux-mêmes. Le plan reste
  compté comme inadapté.
- **Guidage** : `guided_strict` (seul l'accompagnement convient, seuil 0,80, celui de `guided`) et `guided_or_hint` (F-Q-13 et F-Q-30, sans
  verdict propre). La mesure `guided` d'origine et son seuil demeurent.
- **Fiches de lecture** : le bloc est découpé dans la requête elle-même. Quantités, cours, total, source, date, libellés et N/D y figurent. Un
  repère disparu arrête la fiche.
- **Marqueur** : le test attend maintenant les trois campagnes terminées et vérifie que chacune épuise son budget. Marqueurs non touchés.

## 4. Contre-épreuves

Script : `contre_epreuves.py` ; sortie complète : `resultats.txt`.

| Contre-épreuve | Avant | Après |
|---|---|---|
| Rapport de la campagne, recalculé en notation 2 | FAIL évaluation, FAIL classification | identique, bloc par bloc |
| 120 réponses d'évaluation réelles, anciens et nouveaux validateurs | | aucune différence de stade ni de refus |
| Consigne F-Q-45 et F-Q-48, forme due déclarée | « seulement une piste » | « la méthode à suivre pour ce cas » |
| Consigne F-Q-43, même découpage | « construire ensemble » puis « seulement une piste » | « construire ensemble » puis accompagnement, conclusion gardée |
| Les mêmes plans, demande respectée | 24/36 | 27/36 |
| Indices | 9/12 | 12/12 |
| Acquis voisins attendus | 6/9 | 9/9 |
| Accompagnement guidé | 6/15 | 6/15, dont **0/9 en guidage strict** et 6/6 quand l'indice convient aussi |

Les quatre dernières lignes mesurent le banc, pas les modèles : mêmes réponses, notation corrigée. Même ainsi, la demande respectée
(0,75) et le guidage (0,40) restent sous leur seuil. F-Q-47 portait le défaut de notation sans l'avoir subi pendant la campagne.

Cas construits, dans les tests : réponse exacte sans raisonnement, calcul sans explication, raisonnement concis, secondaire légitime,
seconde principale refusée, guidage sur notion acquise ou non, indice et guidage, neutralité, quatre surfaces
(`tests/test_r1d1h_demonstrated_work.py`, `tests/test_guidance_accompaniment.py`, `tests/test_j4b_bench_corrections.py`).
Pour l'évaluateur, ils vérifient les règles écrites et ce que le serveur fait de chaque réponse possible, **pas le jugement du modèle**.

La relecture d'origine a aussi été refaite sur le code de la campagne : 665 requêtes sur 665 et 294 résultats sur 294 identiques, effet sur
le profil identique.

## 5. Tests

Suite complète, quatre parts parallèles, une base PostgreSQL jetable par part.

| | Réussis | Échoués | Ignorés |
|---|---|---|---|
| Avant (`c0ec749`) | 17 239 | 4 | 7 |
| Après | 17 315 | 2 | 7 |

- Avant : deux échecs réels, le marqueur de campagne et un contrôle d'imports qui lisait le script de diagnostic de `docs/`. Tous deux sont
  corrigés. Les deux autres sont des tests de concurrence (`test_f04b_database`, `test_migration_0017`), réussis une fois rejoués.
- Après, premier échec : le test du marqueur attendait un mauvais message pour la phase 1A. Corrigé, puis fichier rejoué : 97 réussis.
- Après, second échec : `test_f04c_lifecycle.py::test_q1_03…[True-after_check]`, instable. Rejoué seul : 1 échec sur 11 avec
  le nouveau code, 1 sur 19 avec l'ancien. Le code qu'il teste n'a pas été touché.
- Ignorés, les mêmes raisons qu'avant : historique git indisponible (4), collation de la base (2), Python 3.11.9 exigé (1).
- `python -m tests.qualification_j4b check` : corpus conforme, lots étanches, scellement intact.

## 6. Limites

1. L'effet réel des nouveaux prompts est inconnu : F-DEC-08, F-DEC-01, la forme choisie et le découpage dépendent des modèles.
2. Les prompts sont plus longs, donc plus chers : évaluateur +2 252 caractères, classificateur de tâche +2 526, de support +4 455.
3. Un plan sans `help_form` est refusé : la réponse est alors servie sans personnalisation. La fréquence de ce refus est à mesurer.
4. Si le modèle déclare « indice » à tort, le serveur ne peut pas le savoir. Le banc le voit (`guided_strict`).
5. Le pipeline diffère de celui de la campagne 1A-1 : ses résultats ne qualifient pas ce code, et la phase 1B ne peut pas s'y appuyer.
6. Le corpus final a servi au diagnostic : il ne peut plus prouver la correction. Un nouveau corpus est nécessaire.
7. Les erreurs F-EDU-05 et F-PF-04 portent sur la compétence choisie. Une règle générale les vise (la question centrale décide), sans preuve.
8. Libellés financiers : voir `LIBELLES_FINANCIERS.md`. Rien n'y est corrigé.

## 7. Correction après audit indépendant

**Défaut.** Une conclusion gardée qui suivait une partie accompagnée interdisait la conclusion dans toutes les parties précédentes. Elle
remplaçait aussi la forme d'aide demandée. « Analysons ensemble le cash-flow d'Alpha et donne-moi ta conclusion. Ensuite, donne-moi un simple
indice pour que je conclue seul sur la dette de Beta » perdait la conclusion sur Alpha et l'indice sur Beta.

**Correction**, dans le seul rendu (`core/pedagogical_guidance.py`) :

- chaque partie garde toujours sa forme déclarée, indice ou accompagnement ;
- si le plan a déjà réparti la conclusion de la partie précédente, rien n'est dit d'elle ;
- sinon, une ligne donne la portée de la réserve : même objet, conclusion gardée ; autre objet, aucune réserve ;
- seule la partie juste avant est nommée.

**Limite.** Le plan ne dit pas si deux parties portent sur le même objet. Quand il ne dit pas non plus qui conclut sur la première, c'est
le générateur, qui lit le message, qui applique la condition. Non mesuré sur un modèle réel. Si F-Q-43 était à la fois coupée et déclarée « indice »
à tort, l'indice serait rendu : le rendu ne peut pas distinguer cette erreur d'une vraie demande.

**Contre-épreuves** (`tests/test_guidance_accompaniment.py`) : message exact de l'audit par toute la chaîne, conclusion donnée sur Alpha et
gardée sur Beta, deux objets sans conclusion répartie, trois parties, F-Q-43 coupée en deux. 15 cas échouent sur `55a0b84`, tous passent
maintenant. Relecture des plans réels : aucun écart.

**Suite complète**, sur le code du commit `8a44fdd` : 17 329 réussis, 1 échec, 7 ignorés (les mêmes). L'échec est le test de concurrence
instable de la section 5, `test_f04c_lifecycle.py::test_q1_03…`, variante `True-before_check`. Rejoué seul : 1 échec sur 12. Il échouait déjà
parfois sur `c0ec749`, et le code qu'il teste n'a pas changé depuis. L'instabilité reste à traiter à part.
