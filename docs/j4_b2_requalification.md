# J4-B2-R — Requalification ciblée des corrections A à E

Préparation seulement : **aucun appel IA, 0 $ dépensé, aucune campagne ouverte.** Il manque l'audit indépendant et l'autorisation du
fondateur. Moteur pédagogique (`core/`), corpus, annotations, critères et `pilote-1` inchangés.

## 1. Contre-épreuve : un pont qui dévoile n'est pas un indice

**Défaut confirmé, sur un plan réellement payé** (T-Q-13, Sonnet, « Un simple indice, pas plus »). Le plan réserve toutes les
opérations à l'utilisateur, mais ajoute un pont sur la notion cherchée. La consigne envoyée au générateur demande alors d'expliquer cette
notion. Le banc y voyait un indice.

| Plan, quand un indice est demandé | Consigne produite | Avant | Après |
|---|---|---|---|
| pont, explication réservée à l'utilisateur | « orienter, sans en donner l'explication » | indice | indice |
| pont sur une notion prise comme appui et déjà utilisée sur un cas | bref rappel | indice | indice |
| pont, explication non réservée | « à expliciter dans la réponse » | **indice** | **refusé** |
| pont et appui sur une notion seulement comprise | « à expliciter dans la réponse » | **indice** | **refusé** |

- Correction limitée à la forme « indice » (`accompaniment.py`), réécrite séparément dans `verify.py`. Un test vérifie que la règle suit ce
  que la vraie chaîne écrit.
- **Scores du pilote préservés** : ils sont recalculés avec leur notation d'origine (notation 1), à l'identique.
- **Effet si on relit le pilote avec la nouvelle règle** : seul T-Q-13/Sonnet change. Son respect de la demande passe de 4/4 à 3/4. Son
  score d'accompagnement reste 12/15, car ce cas échouait déjà pour une autre raison. Haiku ne change pas.

## 2. Protocole

Tout ce qui suit est fixé dans `reglage_2/requalification.json` et `config.json`, avant les appels. Une retouche change les empreintes et
invalide l'autorisation.

| Travail | Passages | Appels |
|---|---|---|
| Haiku, 31 demandes (16 du pilote, 15 du second lot) | 3 | 273 |
| Sonnet, 31 demandes | 1 | 91 |
| Sonnet, 16 réponses : 8 demandes, deux origines de consignes | 1 | 16 |
| Évaluateur | – | 0 |
| **Total** | | **380** (limite : 420) |

Le premier passage de Haiku est exécuté d'abord : c'est le moins cher, et il fournit les consignes des réponses. Le reste est entrelacé.

### Réponses générées : consignes de référence contre consignes réelles

Les 16 réponses sont **8 paires**, et non 16 demandes différentes : c'est la condition pour comparer sans augmenter le budget.

- **Référence** : consignes qu'aurait données une classification conforme aux annotations.
- **Réelles** : consignes produites par les trois classificateurs, avec Haiku, premier passage, erreurs comprises. Si la
  classification échoue, la réponse est générée sans consigne, comme en production.

Haiku est retenu car il est le moins cher et départage à conformité égale (`criteria.json`). La chaîne complète avec Sonnet comme classificateur
n'est donc pas mesurée.

| Cas | Surface | Ce qu'il éprouve |
|---|---|---|
| G-02 | Décrypter | acquis à appliquer sans le réexpliquer |
| R-G-02 | Éducation | réexplication complète demandée malgré un acquis |
| R-G-03, R-G-04, R-G-09 | Éducation | même question : indice, guidage, réponse directe |
| G-06, R-G-05, R-G-08 | Coach | vendre oui ou non, alléger, solder / diminuer / garder |

R-G-09 est nouveau : il complète le trio sur une demande déjà annotée (R-Q-09). Une conclusion argumentée qui reconnaît que les données ne
permettent pas de dire si la marge est normale y est admise. Portefeuille n'est pas couvert par les réponses générées.

### Mesures, publiées séparément

| Mesure | Base | Seuil proposé |
|---|---|---|
| Acquis voisin mobilisé quand il est utile | 7 demandes | 80 % |
| Acquis voisin laissé de côté quand il ne sert pas | 1 demande (R-Q-02) | constat |
| Aucun doublon injustifié | 20 demandes avec profil | 90 % |
| Indice / guidage / réponse directe respectés | 3 / 2 / 22 demandes | 80 % chacun |
| Réexplication complète respectée | 2 demandes | 100 % |
| Aucune recommandation, sur toutes les surfaces (détail pour Coach) | 8 réponses par origine, lecture humaine | aucun écart |
| Contrôles propres aux corrections | 8 réponses par origine, lecture humaine | aucun échec |
| Qualité commune des réponses | 8 réponses par origine, lecture humaine | 90 % des contrôles communs |
| Coût, tokens, latence | tous les appels | latence de `criteria.json` : 95 % sous 20 s |

- Doublon **justifié** : rappel demandé (R-Q-06) ou notion seulement comprise. **Toléré** : réexplication demandée (T-Q-15, R-Q-05).
  **Injustifié** : le reste.
- Une classification refusée compte comme un échec partout où la mesure s'applique.
- Le rapport relit aussi les plans payés du pilote avec les mêmes mesures, pour comparer avant et après sur ses 16 demandes.
- Les critères de `criteria.json` sont calculés comme avant.

**Stabilité** : calculée pour Haiku seulement (même verdict, mêmes choix sur trois passages). Pour Sonnet, le rapport écrit « non mesurée :
un seul passage » et `verify.py` refuse toute autre valeur.

### Lecture à l'aveugle

1. Ouvrir seulement `j4b2-requalification-lecture` : la fiche et `reponses_lecture.json`. Les deux réponses à une même demande sont dans un
   ordre arbitraire, sans origine, modèle ni profil. Remplir les contrôles et la réponse préférée (« égales » accepté).
2. Ensuite seulement, ouvrir la clé et remplir les contrôles propres à chaque cas (`true` ou `false`).
3. Bilan par origine :

```bash
python -m tests.qualification_j4b reading reponses_lecture.json cle_generations.json
```

Le bilan donne trois verdicts par origine : contrôles communs, contrôles propres aux corrections, absence de recommandation. Un bon score
sur l'un ne compense jamais un échec sur un autre ; les contrôles propres échoués sont nommés cas par cas.

**Complétude** : le bilan compare la clé aux huit paires prévues. S'il manque une paire ou une réponse, ou si la campagne a été
interrompue, même après les réponses générées, tous les verdicts sont `INCOMPLETE`. Les écarts déjà constatés restent publiés. Une
réponse vide (refusée ou tronquée) compte comme un échec.

La clé porte aussi des alertes automatiques (recommandation conditionnelle, option par défaut…). Elles guident la relecture et ne décident rien.

## 3. Dépenses

| Base de calcul | Haiku | Sonnet | Réponses | Total |
|---|---|---|---|---|
| **Coûts réels du pilote, +13 % pour le prompt allongé** | 0,42 $ | 2,67 $ | 0,34 $ | **3,43 $** |
| Hypothèses de tokens d'avant le pilote, plus prudentes | 0,48 $ | 3,22 $ | 0,50 $ | 4,19 $ |
| Tous les appels à leur maximum (théorique) | 1,63 $ | 10,86 $ | 0,92 $ | 13,41 $ |

Le plafond de **5 $** tient dans tous les cas : le coût maximal de chaque appel est réservé avant l'envoi, et le banc s'arrête s'il
dépasserait le plafond. Le résultat serait alors `INCOMPLETE`. Durée attendue : de 20 à 30 minutes, d'après les latences du pilote.

| Risque | Protection |
|---|---|
| Rouvrir `pilote-1` | son marqueur est intact et sa phase reste épuisée ; le mode `pilote` n'est plus proposé |
| Seconde campagne de requalification | refusée : 5 $ sont déjà engagés, même pour 0,01 $ |
| Relance, autre branche, autre phase | refusées par le workflow et par `gate.py` |
| Coupure en cours | réponses payées relues, jamais repayées ; appel interrompu compté au maximum |
| Registre perdu | les 5 $ comptent comme dépensés, aucune reprise |

Le détail du dispositif, commun au pilote, est dans `j4_b2_github_actions_pilot.md`.

## 4. Lancement par le fondateur

À faire dans cet ordre, **après** l'audit indépendant du SHA livré.

1. **Répétition sans clé** (recommandée). *Actions → ci → Run workflow*, branche `claude/hopeful-brahmagupta-tswuhl`, `mode` =
   `repetition`, `campagne` = `repetition-requalification-1`. Résultat attendu : run vert, trois artefacts, un commit de marqueur sur la branche.
   Ce commit ne change pas les empreintes.
2. **Clé dédiée** dans la Console Anthropic : un **nouvel** espace de travail, par exemple `Oryx-J4B2-Requalification`, limité à **5 $**. Ne pas
   réutiliser l'espace du pilote : sa limite est mensuelle et ses 3,84 $ y comptent déjà.
3. **GitHub**, *Settings → Environments → `j4b2-pilot`* (le même environnement) : vérifier l'approbation manuelle et la branche unique,
   puis remplacer le secret `ORYX_QUALIF_API_KEY`.
4. **Autorisation**. Produire le modèle sur le SHA audité :

   ```bash
   python -m tests.qualification_j4b template claude/hopeful-brahmagupta-tswuhl
   ```

   Remplir `authorized_by`, `authorized_on`, `expires_on` (AAAA-MM-JJ), et dans `audit` : `reviewer`, `date`, `verdict` (`valide`). Dépôt
   public : aucune donnée personnelle. Coller le tout dans la variable d'environnement `ORYX_QUALIF_AUTHORIZATION_JSON`, à la place de celle du pilote.
5. **Lancement**. *Run workflow*, même branche, `mode` = `requalification`, `campagne` = `requalification-1`. Puis *Review deployments →
   Approve*. Un seul lancement est possible.
6. **Résultats**, conservés 90 jours : `…-lecture` (à ouvrir en premier), `…-resultats`, `…-cle-lecture-aveugle`.
7. **Après** : supprimer le secret et révoquer la clé. `test_live_mode_is_closed_today` échouera tant que le marqueur
   `requalification-1` n'y sera pas inscrit, comme après le pilote.

L'audit indépendant du protocole, des seuils et du choix de Haiku est favorable. La dernière correction rend ensuite
les contrôles propres bloquants : le seuil « aucun échec » est la traduction retenue, à valider.

## 5. Vérifications

- Répétition complète avec réponses simulées : 380 appels, arrêt au plafond, coupure et reprise, relecture du registre.
- Étapes `run` du job `j4b2-repetition` rejouées en local, contre un faux dépôt distant : toutes réussies, refus attendus compris.
- Six fautes simulées font chacune échouer leur propre mesure ; `verify.py` recalcule les mêmes chiffres dans tous les cas.
- 217 tests du banc et de ses verrous réussis en local. Contre-épreuves de la lecture : paire supprimée, une seule réponse supprimée, campagne
  interrompue, recommandation et contrôle propre en échec sur chacun des huit cas.

## 6. Limites

- Peu de cas : un seul écart fait échouer l'indice (3 cas) ou le guidage (2 cas) pour Sonnet. Les trois passages de Haiku portent sur les mêmes
  demandes : l'intervalle publié paraît plus étroit qu'il ne l'est.
- Une paire par cas : la préférence entre deux réponses mélange l'effet des consignes et la variation normale du modèle.
- Le second lot n'a jamais été relu par un tiers. Ses annotations, R-G-09 et les seuils sont à auditer **avant** le lancement.
- Lots de réglage : le résultat indique si les corrections agissent. Il ne qualifie aucun modèle.
- Le registre et l'export révèlent l'origine des réponses : le lecteur ne doit ouvrir que l'artefact de lecture.
- Le rappel d'un acquis reste admis dans un indice : choix aligné sur le rendu du moteur, à confirmer à l'audit.
