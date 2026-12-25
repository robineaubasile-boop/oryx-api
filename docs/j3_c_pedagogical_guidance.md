# J3-C — Raccordement de l'adaptation pédagogique

Démonstration isolée, données exclusivement synthétiques. Rien n'est branché en production : ni route, ni
worker, ni prompt. Depuis J3-D1, un raccordement à Décrypter F2 existe, inactif par défaut et activé dans la
seule démonstration (`docs/j3_d1_decrypter_guidance.md`) ; J3-D2 fait de même pour Éducation
(`docs/j3_d2_education_guidance.md`).

## Chaîne raccordée

`core/pedagogical_guidance.py` (nouveau) enchaîne les composants existants de l'étape 6, inchangés :

| Étape | Composant | Entrée |
|---|---|---|
| Tâche demandée, posture | 6-2A `adaptation_task*`, 6-2B `adaptation_posture` | la demande seule |
| Compétences concernées | 6-1B `adaptation_focus*` | la demande et le référentiel, sans la personne |
| Lecture validée | 6-1A `adaptation_state.load_adaptation_state` | ces compétences seulement |
| Présupposés sûrs | 6-1C `adaptation_assumptions`, 6-1D `adaptation_safety`, 6-1E `adaptation_context` | l'état validé |
| Support prévu | 6-2C `adaptation_support*` | tâche, posture, présupposés |
| Consignes en français | rendu de `pedagogical_guidance` | le support prévu |

Usage par une future surface : `prepare_guidance(...)`, puis `with_guidance(prompt_système, consignes)`, qui
conserve le prompt à l'identique et ajoute les consignes à la suite. Contrat complet : docstring du module.

Depuis la correction J4-B2 (`docs/j4_b2_pedagogical_correction.md`), les acquis voisins de la compétence demandée peuvent
servir d'appui, et chaque notion est soit appliquée, soit rappelée, soit expliquée.

## Trois issues

- **Personnalisée** : au moins un acquis démontré sert la demande.
- **Neutre**, avec son motif : aucune tâche, sujet non résolu, profil périmé, aucun profil pertinent, aucun
  présupposé utile. Un profil périmé est écarté en entier.
- **Erreur** (`GuidanceUnavailable`) : état incohérent, référentiel non conforme, classificateur en échec.
  Aucune consigne n'est produite, le profil invalide n'est transmis à personne.

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy   # J3-B : profils réellement inférés
tests/demo_f2/demo.sh guidance   # J3-C : 15 contrôles, puis la comparaison lisible
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Tests : `tests/test_pedagogical_guidance.py`, et le parcours complet dans `tests/test_demo_f2.py`.

## Résultat obtenu

Même demande, même entreprise fictive, même niveau déclaré : « Si Orexia perdait un cinquième de ses usines
clientes, que deviendraient son chiffre d'affaires et sa marge ? »

| | Alice | Bruno |
|---|---|---|
| Point d'appui (à mobiliser sans le réexpliquer) | Moteur de revenus | Structure de coûts & levier opérationnel |
| À expliciter | Structure de coûts & levier opérationnel | Moteur de revenus |
| Posture (issue de la demande) | réponse directe | réponse directe |

## Limites

- Les trois classificateurs sont simulés (`tests/demo_f2/guidance_classifiers.py`) : rien n'est démontré sur
  un modèle réel, ni sur le respect des consignes par une réponse.
- Le support est **prévu**. Le support fourni n'est ni mesuré ni déduit ; les consignes ne sont pas une preuve.
- Une compétence périmée parmi celles de la demande neutralise tout le profil pour ce tour.
- « Explique comme si je débutais » : la priorité tient à la règle écrite dans les consignes et au
  classificateur de support ; aucune catégorie de tâche dédiée n'existe en 6-2A.
- Une demande en plusieurs parties est désignée par son ordre : le texte de l'utilisateur n'est jamais recopié
  dans une consigne système.
- Jusqu'à trois appels IA de plus par tour ; latence et coût non mesurés.
- Avant tout branchement, vérifier la cohérence avec les règles propres à chaque surface (questions de
  relance, bloc lié au niveau déclaré).
- Mouvement pédagogique 6.3 et contraintes de validation de 6-1D : non activés.
