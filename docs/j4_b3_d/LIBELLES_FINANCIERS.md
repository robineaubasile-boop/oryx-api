# Libellés financiers à corriger dans un autre lot

Constats de lecture du code. **Rien n'a été modifié** : ni le fournisseur de données, ni les prompts qui affichent ces libellés.

## 1. « Croissance CA (CAGR) » n'est pas toujours un CAGR

| Source | Ce que contient `revenue_growth` | Libellé affiché et envoyé |
|---|---|---|
| Principale (`core/data_fetcher.py:497-507`) | taux annuel moyen entre le premier et le dernier exercice disponibles | Croissance CA (CAGR) |
| FMP, repli (`core/data_fetcher.py:995-999`) | croissance sur **un an** ; le journal le dit, « YoY (not CAGR) » | Croissance CA (CAGR), donc faux |

- Le libellé est fixe : `core/decryptage_engine.py:80` et `:235`. Il ne dépend pas de la source.
- La durée du CAGR n'est jamais transmise. Avec deux exercices, le « CAGR » est lui aussi une croissance sur un an.
- Effet : le modèle peut présenter une année isolée comme une tendance, sans rien inventer. L'erreur vient de la donnée reçue.
- Les seuils de `core/scoring.py` lisent le même champ sans distinguer les deux cas.

Correction possible : transmettre la nature (`cagr` ou `annuelle`) et le nombre d'années, puis en déduire le libellé.

## 2. « FCF vs Résultat net » : quatre situations, trois mots

`core/data_fetcher.py:394-406`, repris pour yfinance en `:1150-1163`. Seuls les deux exercices extrêmes, sur trois au plus, sont comparés.

| Résultat net | Flux de trésorerie disponible | Mot envoyé |
|---|---|---|
| hausse | baisse | divergence négative |
| hausse | hausse ou stable | cohérent |
| baisse ou stable | baisse | détérioration générale |
| baisse ou stable | hausse ou stable | **cohérent** |

- « Divergence négative » se lit facilement comme « le flux est négatif » ou « le flux est inférieur au résultat ». Le mot dit seulement que
  l'un monte et l'autre descend. Ni la définition, ni les montants, ni les années ne sont transmis.
- La dernière ligne appelle « cohérent » deux grandeurs qui évoluent en sens contraire.
- Les exercices sans donnée sont retirés de chaque série séparément : les deux extrêmes comparés peuvent ne pas être les mêmes années.
- Le titre « SIGNAUX QUALITÉ COMPTABLE (3 ans) » reste affiché quand seuls deux exercices sont connus.

Correction possible : envoyer le constat en clair, avec les années et les montants, par exemple « résultat net en hausse, flux disponible en
baisse, de 2023 à 2025 », et aligner les deux séries sur les mêmes exercices.

## Conséquence pour la lecture des réponses

Une phrase qui reprend « CAGR », « 3 ans » ou « divergence négative » cite la donnée reçue. Les nouvelles fiches montrent ces libellés mot
pour mot, afin que le lecteur ne prenne pas une citation pour une invention.
