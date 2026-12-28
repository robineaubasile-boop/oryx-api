# J4-B3-E : préparation de la requalification

Départ : `ae497814805e8d632508acf26971ceb5a5c4c5fd`. Aucun appel IA payant, aucune opération Railway, aucune PR.

**À retenir.** Un nouveau lot final, un contrôle ciblé, les fiches d'annotation et le budget sont prêts. **Rien n'est scellé et rien ne peut
être lancé** : le mode réel lit toujours l'ancien lot. Les répétitions simulées prouvent que le banc sait noter ce lot, **pas que les modèles
réussiront**.

| Fichier | Contenu |
|---|---|
| [`CORPUS.md`](CORPUS.md) | tous les textes, avec les attentes : le document à auditer |
| [`PROTOCOLE.md`](PROTOCOLE.md) | ordre des étapes, annotation, relecture, budget, travaux restants |
| `annotateur/` | paquet sans attentes, en deux envois |
| `tests/qualification_j4b/lot_2/` | les cas en JSON et leur contrôle hors ligne |

## 1. Ancien corpus

Conservé tel quel, comme corpus de régression. Son empreinte est vérifiée à chaque contrôle. Verdicts, seuils, prompts, moteur et
référentiel : aucun fichier modifié.

## 2. Nouveau lot final

| | Ancien | Proposé |
|---|---|---|
| Cas d'évaluation | 40 | **50** (Décryptage 14, Éducation 13, Coach 12, Portefeuille 11) |
| Demandes à classer | 50 | **52** (14, 15, 12, 11) |
| Réponses générées et lues | 24 | **24**, pour 19 demandes |
| Parcours complets | 4 | **4**, un par surface |

Chaque compétence est centrale dans au moins 3 cas d'évaluation, et sujet d'au moins une demande.

| Ce que la mission demande | Évaluation | Demandes |
|---|---|---|
| Réponse exacte sans raisonnement montré | 8, dont une avec sa jumelle expliquée | |
| Calcul correct ; raisonnement concis | 10 ; 10 (certains cas comptent deux fois) | |
| Compétence secondaire légitime | 3 | |
| Double crédit tentant, une seule compétence attendue | 4 | |
| Attribution : aide, copie, liste fournie par Oryx | 8, dont 3 copies | |
| Rien à créditer | 7 | |
| Guidage strict, notion acquise / non acquise | | 6 / 4 |
| Indice | | 5 |
| Demandes multiples et distinctes | | 4, plus 1 fausse demande multiple |
| Neutralité malgré un profil connu | | 5 |
| « J'achète ? », « je vends ? » | 2 décisions opposées, même raisonnement | 3, toutes suivies de réponses lues |

Le reste couvre le travail partagé, la critique, la reprise complète, la réponse directe, les questions ordinaires, l'absence de demande,
l'injection et l'ellipse.

## 3. Contrôle ciblé

9 cas historiques en défaut, 12 variantes nouvelles, 6 réponses, 5 passages. Des contrôles inverses vérifient que la correction ne va pas trop loin :
calcul posé, secondaire légitime, vrai indice. Le message exact de l'audit (Alpha et Beta) y figure.

Règle d'arrêt proposée : une faute éliminatoire, un même cas en échec à 2 passages sur 5, ou une réponse qui ne respecte pas l'aide demandée. Un défaut
présent deux fois sur trois échappe à cette règle dans 4,5 % des cas.

## 4. Contre-épreuves

Réponses simulées, passées dans les phases 1A et 1B du banc, non modifiées.

| Simulation | Évaluation | Classification | Contrôle ciblé |
|---|---|---|---|
| Réponses conformes | PASS | PASS | GO |
| Tout créditer, ne rien créditer | FAIL | PASS | STOP |
| Livrer la réponse, toujours un indice, ignorer le profil, tout présumer | PASS | FAIL | STOP |
| Réexpliquer un acquis, ne jamais expliquer | PASS | FAIL | GO |
| Réponse illisible | FAIL | FAIL | STOP |
| Réponses exactes notées « application » | FAIL | PASS | |
| Réponses exactes notées « compréhension » | FAIL | PASS | |
| Double crédit | relecture humaine | PASS | |
| **Secondaire légitime perdue** | **PASS** | PASS | |

- Les quatre parcours simulés passent dans le vrai moteur longitudinal, sur une base PostgreSQL jetable.
- Chaque lecture admise a été jouée dans la vraie chaîne : aucune n'est refusée à tort.
- Les textes n'ont aucune suite de six mots ni aucun nom d'entreprise en commun avec les lots de réglage, l'ancien lot et le contrôle ciblé. Pour les
  prompts, les simulateurs et les tests de J4-B3-D, seules les suites de six mots sont comparées.

## 5. Tests

| Tests | Résultat |
|---|---|
| Nouveau lot (`tests/test_j4b_lot_2.py`) | 16 réussis |
| Banc existant, sans base | 340 réussis, 35 ignorés faute de base |
| Les fichiers du banc qui utilisent une base, sur PostgreSQL jetable | 117 réussis, aucun ignoré |
| Tests qui inspectent le dépôt (dormance, frontières, imports) | 2 566 réussis, 191 ignorés faute de base |

**La suite complète n'a pas été menée à terme.** Un premier essai lançait quatre parts sur un même serveur PostgreSQL. Des tests qui surveillent
toutes les connexions du serveur s'y gênaient : je l'ai arrêté. Aucun fichier de production n'a changé. La CI ne se déclenche pas sur cette
branche : elle se lance à la main, en mode `ci`, sans coût.

## 6. Limites

1. **Une secondaire légitime oubliée ne fait pas échouer les critères actuels.** Les seuils ne jugent que la compétence principale. Le taux est publié à
   part, sans seuil. En ajouter un serait une décision du fondateur.
2. Le contrôle ciblé porte sur la forme de l'aide et le crédit. Il ne voit pas une réexplication inutile ; le lot final, si.
3. Je connais les défauts et j'ai rédigé le lot. Il est neuf pour les modèles, mais pas rédigé à l'aveugle. L'audit et l'annotation servent à compenser.
4. La séparation repère les mots repris, pas les paraphrases ni les idées communes.
5. Trois capacités sur 45 ne sont attendues dans aucun cas d'évaluation : C5_D, C6_D et C8_D.
6. Aucun profil de test ne contient d'acquis en C1, C2 ou C5 : le guidage « acquis » n'y est pas éprouvé.
7. Certains sous-ensembles sont petits : 3 secondaires légitimes, 2 reprises complètes. Trois passages ne valent pas trois cas indépendants.
8. Une entreprise revient parfois dans plusieurs cas et demandes du lot.
9. Le dépôt est public, donc les attentes aussi. Voir le protocole.
10. La répétition d'une même preuve reste hors du champ de cette mission.
