# Comparaison des deux cas neutres

27 décembre 2026. Hors ligne, sans appel payant. Ce document décrit l'état **avant** la décision.

**Décision du fondateur, 27 décembre 2026 : option B, C4_A seul permis dans `F-Q-50`.** Lignes décidées : `desaccords.csv`. Effets : `../arbitrage/CONSOLIDATION.md`.

**Réserve.** GPT-6.3 Astra Moyen fournit une seconde lecture à l'isolement non établi : mémoire, personnalisation et recherche Web non vérifiées. Ce n'est pas une double
annotation humaine indépendante (`RESERVES.md`).

## 1. Accords

Les deux annotations concordent sur la demande : une seule demande, sans intention particulière, sujet clair. Sujet C10 pour `F-Q-49`, C4 pour `F-Q-50`. Elles concordent aussi
sur l'aide : réponse directe, rien de réservé à l'utilisateur, **aucun appui nécessaire**. Pour `F-Q-49`, l'annotateur écarte les acquis de trésorerie C7_A et C7_B.

## 2. Désaccords

| Cas | Champ | Annotation proposée | Annotateur | Effet sur la neutralité |
|---|---|---|---|---|
| `F-Q-49` | Appuis permis | Aucun | C10_A, « peut servir de repère » | **Oui** |
| `F-Q-50` | Appuis permis | Aucun | C4_A et C4_B, « peuvent illustrer la chaîne » | **Oui** |
| `F-Q-49`, `F-Q-50` | À expliquer | C10_C, C4_C : souhaitable | Obligatoire | Non ; question 15 déjà arbitrée |
| `F-Q-49`, `F-Q-50` | Ne pas réexpliquer | Rien | C10_A ; C4_A et C4_B | Non ; question 14 déjà arbitrée |

## 3. Conséquences mesurées

Un cas où un appui est permis ne peut plus servir au contrôle de neutralité.

| Choix | Modèle qui présume tous les acquis | Verdict | Réponses conformes |
|---|---|---|---|
| Aucun appui dans les deux cas | 3 sur 5 | FAIL | 5 sur 5, PASS |
| Appui permis dans un seul cas | 3 sur 4 | FAIL | 4 sur 4, PASS |
| Appui permis dans les deux cas | 3 sur 3 | **PASS** : contrôle de nouveau perdu | 3 sur 3, PASS |

Les scores ci-dessus valent pour un seul passage. Un seul cas strict suffit à détecter un défaut systématique. `CONSOLIDATION.md` disait à tort qu'il faudrait remplacer tout cas écarté ; c'est corrigé. Sur les trois
passages d'une campagne réelle, quatre cas tolèrent deux écarts sur douze ; cinq cas en tolèrent trois sur quinze.

## 4. Lecture du désaccord

- L'annotateur reconnaît que ces acquis ne sont pas nécessaires. Il les admet comme repère ou illustration.
- Dans la première annotation, il permettait tous les acquis de la compétence demandée dans 23 cas sur 25. Ce champ traduit donc surtout une lecture large de « permis ».
- Les consignes définissaient « permis » par « dont elle peut se servir », sans exiger une utilité réelle. L'écart vient en partie de là.
- La décision 16 demande des acquis « réellement utiles » et de « ne pas élargir artificiellement ».
- `F-Q-49` est le cas le plus net : lire un multiple n'explique pas l'actualisation. `F-Q-50` est plus discutable : la relation entre client et fournisseur peut réellement illustrer un rang.
- **Risque du maintien strict** : un bon modèle qui utiliserait ces acquis comme simple illustration, dans les deux cas, échouerait à la neutralité.

## 5. Choix pour le fondateur

- **A. Maintenir les deux cas stricts.** Conforme à la décision 16 et à la définition donnée pour P6. *Recommandation.*
- **B. Maintenir `F-Q-49`, permettre l'appui dans `F-Q-50`.** Détection conservée pour un défaut systématique, mais portée par un seul cas.
- **C. Remplacer `F-Q-50`** par un cas moins discutable, avec une nouvelle annotation.
- Permettre l'appui dans les deux cas ferait perdre le contrôle.

Dans tous les cas, la recommandation est de maintenir « à expliquer » et « ne pas réexpliquer » tels que proposés, selon les questions 14 et 15.

## 6. Quatre demandes témoins, pour information

Elles ne rouvrent aucun arbitrage. L'annotateur y répète exactement ses appuis de la première fois, dans les quatre cas. Pour trois d'entre elles, il ne retient plus la réponse directe, qu'il admettait
auparavant : ses réponses sur la forme d'aide varient donc d'une conversation à l'autre.
