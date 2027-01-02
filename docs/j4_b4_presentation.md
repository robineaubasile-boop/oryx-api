# J4-B4 — Consignes de présentation des quatre modules

Les prompts de Décrypter, Éducation, Coach et Portefeuille (rapport F2)
gardaient des contraintes de mise en page héritées de Telegram : ni titres `##`,
ni tableaux. web-v2 affiche désormais ces formats (`claude/rendu-web-v2`).

| Fichier | Changement |
|---|---|
| `core/presentation.py` | nouveau : règles de présentation communes |
| `core/decryptage_engine.py`, `core/education_engine.py`, `core/coach_engine.py` | règles communes à la place des anciennes ; titres `##` |
| `core/authz_f2/portfolio_generation.py` | titres en MAJUSCULES et lignes `-----` conservés, car l'interface s'en sert pour découper le rapport |
| `core/portfolio_analysis_engine.py` | `REPORT_RULES` = `COMMON_RULES` avec les règles communes à la place de ses trois lignes de mise en page |

## Décisions du fondateur

- Tableau quand il aide à comprendre ou sur demande explicite.
- 2 à 4 colonnes : préférence pour le mobile, pas une limite.
- Aucune donnée financière réelle inventée ; exemples, simulations et
  estimations restent possibles s'ils sont annoncés comme tels, dans les
  limites de chaque module.
- Une grille demandée est un véritable support d'analyse, en tableau lorsque
  c'est pertinent.
- Longueurs de réponse : texte et périmètre inchangés.

## Ce qui ne change pas

Pédagogie, bibliothèque de méthodes, compétences, évaluation, interdits et
repères techniques. `tests/test_presentation_rules.py` le vérifie : chaque
prompt, privé de ses lignes de présentation, a la même empreinte qu'avant.
Le prompt historique de Portefeuille (route retirée) est identique à l'octet.

Les verdicts de `cible-1` et `cible-2` portent sur les anciennes consignes et
restent inchangés. L'effet réel sur les réponses des modèles n'est pas mesuré :
les tests hors ligne ne vérifient que le texte des consignes.
