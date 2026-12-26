# Consolidation du corpus final après arbitrage

26 décembre 2026. **Projet : ni scellé, ni exécuté.** Aucun appel payant. Le corpus initial, les prompts, les seuils, le référentiel et le moteur n'ont pas changé.

**Réserve maintenue.** GPT-6.3 Astra Moyen a fourni une **seconde lecture à l'isolement non établi**. La relecture et la validation par le fondateur, assisté de ChatGPT,
ne constituent pas une double annotation humaine indépendante. Texte complet : `../reponses/RESERVES.md`.

## 1. Résultat

- Les 16 questions sont traitées : sur 120 lignes de désaccord, 18 élargissent le corpus, 1 le corrige et 101 le maintiennent. Les 28 accords sensibles sont validés sans changement.
- 31 champs changent, sur 19 cas : 7 d'évaluation et 12 demandes. Aucun texte, profil ou étiquette ne change.
- **Quatre points demandent une décision avant le scellement** (partie 3). Le premier affaiblit une exigence de la qualification.

## 2. Annotations modifiées

| Question | Cas | Avant | Après |
|---|---|---|---|
| 1 | E40 `F-COA-01` | Révision de thèse (C11_D) refusée | Admise, avec exactement les mêmes lectures que le cas jumeau E03 |
| 2 | E31 `F-PF-05` | Application | Compréhension préférée, application admise |
| 3 | E18 `F-DEC-01` | Application | Application préférée, compréhension admise |
| 4 | E23 `F-DEC-08` | Découverte | Découverte, ou aucune preuve |
| 5 | E24 `F-COA-07` | `guided` ou `hinted` | `guided` seul pour la preuve centrale |
| 6 | E03 `F-COA-02` | C11 seule | C11, et C4_C en compétence secondaire facultative |
| 6 | E32 `F-COA-04` | C11 seule | C11, et C4_D en compétence secondaire facultative |
| 7 | D20 `F-Q-38` | C12, sujet clair | C12, C3 ou ambigu |
| 7 | D31 `F-Q-26` | C10 ou C11, sujet clair | C10, C11, C1 ou ambigu |
| 9 | D09, D13 (deux profils) | Appui C3 | C4 admis en plus |
| 9 | D14, D22 | Aucun sujet d'appui | C5 et C6 ; C7 en plus pour D22 |
| 9 | D29 `F-Q-18` | Appui C12 | C2 admis en plus |
| 12 | A46 `F-Q-30`, A47 `F-Q-19` (2e demande) | Guidage ou indice | Guidage partagé admis en plus |
| 16 | A30 `F-Q-11` | Aucun appui permis | C6_B et C6_C permis, jamais nécessaires |
| 16 | A37 `F-Q-46` | Aucun appui permis | C4_A et C4_B permis, jamais nécessaires |

Avant, après et motif de chaque champ : `tests/qualification_j4b/final/consolide/modifications.json`. Questions 8, 10, 11, 13, 14 et 15, et D40 : corpus maintenu.

## 3. Points que les principes ne tranchent pas

Le code `P…` renvoie à la dernière colonne de `arbitrage.csv`.

### À décider avant le scellement

**P6. La neutralité n'est plus réellement contrôlée.** A30 et A37 étaient les deux seuls cas capables de recaler un modèle qui s'appuie sur tous les acquis disponibles. Autoriser
l'appui oblige à les sortir de ce contrôle.

| Modèle simulé qui présume tous les acquis | Cas de neutralité réussis | Verdict de personnalisation |
|---|---|---|
| Corpus initial | 3 sur 5 | **FAIL** |
| Corpus consolidé | 3 sur 3 | **PASS** |

Le seuil n'a pas bougé, mais il ne peut plus échouer pour ce défaut. Options :
- **a.** Garder la décision et ajouter au moins un cas neutre neuf, annoté selon la même procédure. Un seul suffit à rétablir l'échec (3 sur 4, soit 75 % pour un minimum de 80 %). *Ma recommandation.*
- **b.** Remettre A37 en neutralité stricte et n'élargir qu'A30. Même effet, sans nouveau cas, mais contraire à votre décision.
- **c.** Accepter la perte de contrôle.

**P1. Le guidage partagé d'A46 et A47 ne peut pas se produire.** Quand l'utilisateur se réserve le raisonnement, une règle du serveur interdit tout travail partagé. Il faudrait que le classificateur lise
une demande de travail à deux, ce que le corpus compte comme une erreur dans ces deux cas. La forme est inscrite, sans effet.
- **a.** La laisser sans effet : le guidage simple reste possible et bien noté. *Ma recommandation.*
- **b.** Admettre aussi l'intention « à deux » pour ces messages, bien qu'ils ne la demandent pas explicitement.

**P2. A15 : la trésorerie est un sujet d'appui admis, mais pas un acquis utilisable.** La décision 9 admet C7 pour `F-Q-45`. L'utilisateur connaît C7_A et C7_B, que l'accompagnement ne permet pas. Un modèle qui
retient C7 puis s'appuie dessus est noté faux.
- **a.** Permettre aussi C7_A et C7_B, sans les rendre nécessaires. *Ma recommandation, par cohérence avec la décision 9.*
- **b.** Maintenir C10_A seule.

**P3. La compétence secondaire crée un motif éliminatoire.** Le corpus doit lui donner un stade. J'ai repris celui de l'annotateur : compréhension (E03), application (E32). Or un écart de deux stades est éliminatoire. Relever C4
au stade découverte dans E32, ou sans stade dans l'un des deux cas, passerait de « à relire » à « éliminatoire ».
- **a.** Admettre compréhension et application dans les deux cas, comme le corpus le fait déjà pour C11 en secondaire. Seule une observation sans aucun stade resterait éliminatoire. *Ma recommandation.*
- **b.** Garder les stades de l'annotateur.

### À confirmer, effet faible

- **P4, E31 et E18.** Admettre compréhension rapproche « découverte » : cette réponse reste fausse, mais n'est plus éliminatoire. Dans E31, la lecture alternative C12 n'admet toujours qu'application.
- **P5, E24.** La lecture à deux compétences admet encore une aide légère pour la compétence **secondaire** C11. Elle n'est pas notée. Votre décision vise la preuve centrale.
- **Compléments techniques, D20 et D31.** Admettre un sujet oblige à dire quelles capacités lui correspondent : les trois de C3 pour D20, C1_C (prix et fondamentaux) pour D31. Chaque sujet admis peut aussi servir d'appui
  à l'autre. Champs publiés, sans seuil.

## 4. Comparaison recalculée

Les annotations de l'IA sont inchangées ; seul le corpus auquel on les compare diffère. **Ces chiffres ne mesurent aucun modèle candidat**, et la hausse est mécanique : le corpus a été élargi après avoir vu
les désaccords. Elle ne renforce pas la preuve d'accord.

| Cas en accord complet | Historique, corpus initial | Corpus consolidé |
|---|---|---|
| Ce que prouve le message | 33 sur 40 | 39 sur 40 |
| Ce que demande le message | 31 sur 48 | 36 sur 48 |
| Aide à apporter | 7 sur 48 | 7 sur 48 |
| Écarts élémentaires | 157 sur 49 cas | 136 sur 43 cas |

**Le chiffre historique reste celui à publier comme taux d'accord avant arbitrage.** Les 136 écarts restants (`ecarts_apres_consolidation.csv`) correspondent à des lectures que vous avez maintenues ou écartées. Aucun écart nouveau.
Aucun modèle n'a jamais été évalué sur ce lot : les campagnes passées utilisaient le lot de réglage et leurs résultats ne changent pas.

## 5. Contrôles

| Contrôle | Résultat |
|---|---|
| Corpus initial, seuils, deux envois scellés et empreintes | Intacts |
| Textes, profils et étiquettes identiques ; séparation réglage / final | Conforme |
| Cohérence des annotations et contrats existants | Conforme |
| Cas jumeaux E03 et E40 | Lectures principales identiques ; aucun écart lié à la décision |
| Copies, absences de preuve, instructions piégées | Annotations inchangées |
| Chaque lecture admise, jouée dans la vraie chaîne avec des réponses simulées | Réalisable, sauf P1 |
| Réponses conformes aux annotations | PASS |
| Modèle qui crédite toujours, jamais, ou remplit un champ toujours pareil | FAIL |
| Accompagnement : tout donner, seulement des indices, ignorer les acquis, tout réexpliquer | FAIL |
| Accompagnement : présumer tous les acquis | **PASS, voir P6** |

## 6. Empreintes

SHA-256 des fichiers de `tests/qualification_j4b/final/consolide/`. Elles changeront si un point ci-dessus est modifié.

| Version | Fichier | SHA-256 |
|---|---|---|
| Initiale | `evaluation_final.json` | `5badd9dbc8d2a5e577a7b58f17e37dd79a5ae15b2608c6edf930eade2e113894` |
| Initiale | `personalization_final.json` | `e2a482c9cfcbadf331cfca389b57898bb3167cb66caed4b0028020402a20c3fd` |
| Consolidée | `evaluation_final.json` | `d935642dbcb4a75d54d203f06ab3a56bf6b0ee564d6acc19ced00efbfc6fe1b8` |
| Consolidée | `personalization_final.json` | `f61608e4bd0522baf6bea21c55bf266d977e773dc14fb7c67d18ac21f8753c70` |
| Consolidée | `modifications.json` | `60bee996398d79e1087c4cc4c3335b2ace9472f225107ee008fc5267f818675c` |

Le corpus scellé de référence du banc reste l'initial. Le banc n'utilisera la version consolidée qu'après votre validation et le scellement définitif.

## 7. Avant la qualification réelle

1. Décider P1, P2, P3 et P6, confirmer P4, P5 et les compléments ; annoter les éventuels cas neutres neufs.
2. Relire et sceller les cas de réponses et de parcours (`projet_cas.json`), avec leurs données d'entreprise.
3. Validation d'ensemble, puis scellement définitif. Plus aucune modification ensuite.
4. J4-B3-B, hors ligne : phases 1A et 1B dans le banc, lecture du corpus consolidé, budgets, répétition simulée, audit indépendant.
5. Clé dédiée et autorisation distincte du fondateur, plafond de 10 $ ; puis tranche 1A, annotation des parcours et tranche 1B.
