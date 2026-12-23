# J3-D2 — Éducation adaptée au profil pédagogique commun

Démonstration isolée, données exclusivement synthétiques, fournisseurs simulés. Le raccordement est dans le vrai
chemin F2, **inactif par défaut** : aucune composition de production ne monte la route ni ne fournit
l'accompagnement.

> **Depuis J3-D3** (`docs/j3_d3_bidirectional_learning.md`), une capture facultative enregistre les tours et permet
> de les évaluer. Ce document décrit le comportement sans capture, inchangé et toujours par défaut.

## Un seul profil, un seul moteur

| Élément | Origine | Propre à Éducation ? |
|---|---|---|
| Profil validé, compétences C1–C12, lecture F2 | `ReadPedagogicalGuidanceContext` (J3-D1), lecteurs stricts de l'étape 6 | non |
| Classificateurs, focus, support, consignes | `core/pedagogical_guidance.py` (J3-C) | non |
| Raccordement F2 | `core/authz_f2/decryptage_guidance.py` (J3-D1) | non |
| Prompt, message, méthodes canoniques | `core/education_engine.py`, `lookup_method` (route historique `/education`) | oui, inchangés |
| Texte `ARTICULATION` | `core/authz_f2/education_generation.py` | oui, seul texte ajouté |

À profil et demande identiques, les consignes reçues dans Décrypter et dans Éducation sont les mêmes au caractère
près (`test_pg_the_shared_profile_shapes_the_answer`).

## Déroulement d'un tour

`POST /api/v2/me/education/turns` `{"question", "context"}` → `200 {"response"}`

1. Admission : celle des mutations Décrypter (origine, cookies, CSRF, génération, corps fermé et borné).
2. Lecture du profil F2 : session et identité autorisées.
3. Consignes (facultatives) : tâche → focus → lecture validée → support.
4. Session relue ; niveau déclaré ; méthode canonique ; prompt d'Éducation + articulation + consignes.
5. Générateur, contrôle de la réponse, puis session relue avant la remise.

Aucune transaction n'est ouverte pendant un appel externe. Le client n'envoie ni identité, ni niveau, ni profil.
Un tour n'écrit rien (hors activité de session) : ni conversation, ni événement cognitif, ni preuve. **Il ne peut
donc être ni évalué, ni enrichir un profil.**

## Identité pédagogique d'Éducation

| Tension | Règle de l'articulation |
|---|---|
| Interdictions absolues, interdiction de conseil | s'appliquent toujours |
| Demande explicite contre forme habituelle | la demande d'abord, avec le détail demandé |
| Consignes contre rôle d'Éducation | expliquer librement, construire un modèle mental ; ni quiz, ni évaluation, ni parcours imposé |
| Acquis démontré | utilisable sans le réexpliquer, jamais une limite |
| Niveau déclaré | vocabulaire et rythme ; il ne modifie pas les consignes |

## Évolutions de F2

| Inventaire | Avant | Après | Justification |
|---|---|---|---|
| Registre de routage | V0.2, 58 couples | V0.3, 59 couples | Éducation n'avait aucun chemin F2 ; un seul couple ajouté |
| Catégories | 8 | 9 (`F2_PERSONAL_OPTIONAL`) | distingue une route connue mais non montée ; les 13 routes personnelles de production restent exactes |
| Couples transmis par la porte | 27 | 28 | 14 + 13 + 1 facultatif |
| Commandes du runner | 21 | 21 | `ReadProfile` et `ReadPedagogicalGuidanceContext` suffisent |
| Opérations du pont ORM | 4 | 4 | inchangé |
| Privilèges SQL, tables, migrations | — | — | aucun |

Les gardes nominatives des tests de dormance sont étendues à ces deux seuls modules nouveaux. Les empreintes gelées
de `core/route_policy/{__init__,gate,registry}.py` (`tests/test_f04b_dormancy.py`) sont mises à jour : c'est la
révision V0.3 autorisée par le fondateur ; `canonical.py` est inchangé.

`F2Resources.education` vaut `False` ; `build_f2_resources` ne le modifie jamais et aucune variable
d'environnement ne l'active. Seul `tests/demo_f2/server.py` passe `True`.

Conséquence visible si l'enveloppe F2 était servie sans la route : `POST` donne 404 (application personnelle) et
une autre méthode 405 avec `Allow: POST` (porte), au lieu de 404 dans les deux cas. `/education` et `/web-chat`
restent retirées (410). `decryptage.admit` a été sorti de sa fonction pour être partagé : même code, mêmes
contrôles, même ordre.

## Absence ou échec

| Situation | Réponse | Appels aux classificateurs |
|---|---|---|
| Accompagnement non fourni | Éducation, prompt d'origine | 0 |
| Aucune tâche dans le message | Éducation, prompt d'origine | 1 |
| Demande traitée, profil utile | consignes personnalisées | 3 |
| Demande traitée, profil absent ou périmé | consignes neutres, identiques dans les deux cas | 3 |
| Profil incohérent | Éducation, prompt d'origine ; le profil n'est transmis à personne | 2 |
| Classificateur en panne ou trop lent | Éducation, prompt d'origine | 1 à 3 |
| Session révoquée pendant le tour | 401, rien n'est remis | — |

**Appels supplémentaires mesurés** : 3 par question traitée, 1 pour un message sans tâche, en plus de l'appel au
générateur. Budget facultatif : 30 s au plus, sans réduire le temps de la génération. Journal : issue, type
d'erreur et nombre d'appels, sans utilisateur ni contenu.

## Résultat

Même question, même niveau déclaré, requêtes navigateur identiques : « Pourquoi le résultat opérationnel d'une
entreprise peut-il diminuer plus rapidement que son chiffre d'affaires ? »

| | Alice (J3-B : revenus démontrés) | Bruno (J3-B : coûts démontrés) |
|---|---|---|
| Rappelé en une phrase | d'où vient la baisse des ventes | les coûts fixes restent |
| Expliqué | coûts fixes et variables, levier opérationnel | volumes et prix, effets différents sur le résultat |
| Après déconnexion et nouvelle connexion | réponse identique | réponse identique |

| Alice | Bruno |
|---|---|
| ![Réponse à Alice](j3_d2/alice-1-question.png) | ![Réponse à Bruno](j3_d2/bruno-1-question.png) |

Les captures prises après reconnexion étaient identiques à l'octet près ; elles ne sont pas dupliquées ici. Le
générateur simulé ne lit que le prompt reçu. Lorsque les deux profils contiennent les mêmes acquis, les deux
prompts sont identiques.

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy            # J3-B : profils réellement inférés
tests/demo_f2/demo.sh education-browser   # Alice et Bruno dans web-v2, 11 contrôles (captures : ORYX_DEMO_SHOTS=<répertoire>)
tests/demo_f2/demo.sh education           # même démonstration par HTTPS, 18 contrôles
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Chaque démonstration se connecte deux fois par personne ; F2 limite les codes à cinq par heure et par adresse
(`pedagogy` en utilise un). Tests : `tests/test_education_guidance.py`, `tests/test_demo_f2.py`,
`tests/web/demo_f2_adapter.test.js`.

## Limites

- Classificateurs et générateur simulés : rien n'est démontré sur la qualité ni l'obéissance d'un modèle réel.
  Les textes affichés sont écrits à l'avance ; seul leur choix dépend des consignes.
- Seules les deux questions connues des classificateurs simulés reçoivent des consignes dans Éducation.
- Le support réellement fourni n'est pas qualifié. Avant toute évaluation des échanges Éducation, il faudrait une
  attribution fiable du support et une trace des échanges : c'est l'objet de J3-D3.
- Pas de rejeu : une réponse perdue en route est perdue, et la reposer relance les classificateurs et le
  générateur. L'historique ne vit que dans la page ; un rechargement l'efface.
- Le contexte envoyé par le client n'est pas transmis aux classificateurs : une question qui dépend de l'échange
  précédent (« et dans ce cas ? ») peut être mal classée.
- Deux tours Éducation simultanés au plus par instance, sans quota par utilisateur : à décider avant une
  activation, comme le modèle (celui de Décrypter est réutilisé), le coût et la latence réels.
- Coach partage `/web-chat` dans web-v2. Depuis J3-E (`docs/j3_e_coach_guidance.md`), l'adaptateur de démonstration
  l'envoie à ses propres routes.
