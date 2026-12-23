# J3-D1 — Décrypter adapté au profil pédagogique validé

Démonstration isolée, données exclusivement synthétiques, fournisseurs simulés. Le raccordement est dans le vrai
chemin F2, **inactif par défaut** : aucune composition de production ne le fournit.

## Chaîne raccordée

| Étape de la génération F2 (B2) | J3-D1 |
|---|---|
| Réservation, réautorisation, 1re lecture du contexte, instrument, données financières | inchangé |
| **Accompagnement (nouveau, facultatif)** : tâche → focus → lecture validée du profil → support → consignes | `core/authz_f2/decryptage_guidance.py`, qui appelle le moteur J3-C |
| 2de lecture du contexte (revalide la session après les classificateurs) | inchangé |
| Prompt : texte de Décrypter à l'identique, puis articulation, puis consignes | un seul ajout, à la fin |
| Générateur, validation, finalisation, rejeu, ACK, affichage | inchangé |

**Activation** : `F2Resources.guidance` (`None` par défaut) → `DecryptageHttpConfig.guidance` →
`DecryptageGenerationOrchestrator(guidance=…)`. Seul `tests/demo_f2/server.py` en fournit un. Pour un futur
produit, il faudrait y passer un `DecryptageGuidance` construit avec trois transports réels.

## Évolution de l'autorisation interne

Le plus petit ajout compatible, **aucun privilège PostgreSQL, aucune route, aucune migration** :

- une commande de lecture au registre fermé (21e) : `ReadPedagogicalGuidanceContext(competency_codes)`, plan
  `READ` existant, sans trousseau. Elle ne porte **aucun identifiant** : l'utilisateur est le principal autorisé ;
- une opération de lecture au pont ORM (4e) : `PedagogicalContextReading`, qui rend le référentiel ou l'état
  validé par les lecteurs stricts de l'étape 6, et refuse toute écriture.

Les inventaires figés des tests F2 sont mis à jour nominativement (20 → 21 commandes, 3 → 4 opérations).

## Conflits entre Décrypter et l'accompagnement

Les deux textes sont conservés. Un court bloc `ARTICULATION`, présent seulement avec des consignes, tranche :

| Tension | Règle |
|---|---|
| Données, règles absolues, interdiction de conseil | s'appliquent toujours |
| « Terminons d'abord l'étape » contre demande explicite | réponse à la demande d'abord ; l'étape est proposée, jamais imposée |
| « À faire dans la réponse » contre étapes de calcul | jamais de ratio calculé ni de thèse conclue à la place de l'utilisateur |
| Niveau déclaré contre acquis inférés | le niveau règle vocabulaire et rythme ; il ne modifie pas les consignes |
| Acquis démontré | point de départ du seul périmètre démontré, jamais une limite |

L'étape ouverte, son marqueur et la progression restent ceux de Décrypter.

## Comportement en cas d'absence ou d'échec

| Situation | Réponse | Appels aux classificateurs |
|---|---|---|
| Accompagnement désactivé (production) | Décrypter, prompt inchangé | 0 |
| Aucune tâche dans le message | Décrypter, prompt inchangé | 1 |
| Demande traitée, profil utile, absent, sans rapport ou périmé | consignes personnalisées ou neutres | 3 |
| Profil incohérent | Décrypter, sans consignes ; le profil n'est transmis à personne | 2 |
| Classificateur en panne ou trop lent | Décrypter, sans consignes | 1 à 3 |
| Budget déjà consommé | Décrypter, sans consignes | 0 |
| Session révoquée pendant l'accompagnement | refus ; le générateur n'est pas appelé | — |

Un rejeu ne rappelle ni classificateur ni générateur. Budget : 30 s au plus, prises sur le temps que la
génération, la validation et les lectures F2 ne peuvent plus réclamer. Aucune transaction n'est ouverte pendant
un appel. Journal : une ligne avec l'issue, le type d'erreur et le nombre d'appels, sans utilisateur ni contenu.

## Résultat

Même demande, même entreprise fictive (`VELU.PA`), mêmes données, même niveau déclaré : « Si Velunor perdait un
cinquième de ses clients industriels, que deviendraient ses ventes et sa marge ? »

| | Alice (J3-B : revenus démontrés) | Bruno (J3-B : coûts démontrés) |
|---|---|---|
| Rappelé en une phrase | moteur de revenus | structure de coûts |
| Expliqué | pourquoi la marge réagit davantage | d'où viennent les ventes |
| Données affichées | marge opérationnelle 9.0 %, croissance 3.19 % | identiques |
| Après reprise de session | même adaptation | même adaptation |

| Alice | Bruno |
|---|---|
| ![Réponse à Alice](j3_d1/alice-1-demande.png) | ![Réponse à Bruno](j3_d1/bruno-1-demande.png) |
| ![Alice après reprise](j3_d1/alice-2-apres-reprise.png) | ![Bruno après reprise](j3_d1/bruno-2-apres-reprise.png) |

Le générateur simulé ne lit que le prompt reçu. À acquis égaux, les deux prompts sont identiques
(`test_pg_the_guidance_reaches_the_generator_and_nothing_else_changes`).

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy            # J3-B : profils réellement inférés
tests/demo_f2/demo.sh decrypter-browser   # Alice puis Bruno dans web-v2 (captures : ORYX_DEMO_SHOTS=<répertoire>)
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

`demo.sh decrypter` joue la même démonstration par HTTPS (17 contrôles, base fraîche après `pedagogy`).
Tests : `tests/test_decryptage_guidance.py` et `tests/test_demo_f2.py`.

## Support cognitif : ce qui n'est pas attribuable

- **Prévu** : les consignes. Elles n'entrent ni dans le candidat, ni dans la livraison, ni dans une trace.
- **Fourni** : l'ACK n'enregistre que le texte affiché. Il n'est ni analysé, ni relié aux consignes prévues.
- **Accompli** : le runtime actuel traite tout message envoyé pendant une étape ouverte comme une contribution,
  même une simple question.

Les réponses personnalisées **ne sont donc pas évaluées** et n'alimentent aucun profil ; la démonstration vérifie
que preuves et états sont inchangés. Ce n'est pas un verrou technique : l'évaluateur n'est simplement pas lancé
sur ces tours. Avant toute activation avec le worker d'évaluation, il faut une attribution fiable du support.

> **Depuis J3-D3** (`docs/j3_d3_bidirectional_learning.md`), l'exclusion est technique : une production qui répond à
> une réponse personnalisée est refusée par l'évaluation, quel que soit le worker lancé.

## Autres limites

- Classificateurs et générateur simulés : rien n'est démontré sur la qualité ni l'obéissance d'un modèle réel.
  Le générateur simulé répète le même texte à la question suivante, car il ne suit que les consignes.
- Jusqu'à trois appels IA de plus par demande : coût et latence réels non mesurés. Un transport réel doit
  respecter `timeout_s` ; l'orchestrateur constate un dépassement, il n'interrompt pas l'appel.
- Le contexte envoyé par le client n'est pas structuré en tours : il n'est pas transmis aux classificateurs. Une
  question qui dépend de l'échange précédent peut être mal classée.
- Avec l'accompagnement actif, le premier message sans question est classé sous sa forme par défaut
  (« Aide-moi à analyser… »).
- Une compétence périmée parmi celles de la demande neutralise tout le profil pour ce tour (règle J3-C).
- Observé, antérieur à J3-D1 et non modifié : `core/decryptage_progress.py` journalise l'identifiant utilisateur
  (`[DB-TRACKING]`), sans donnée pédagogique.
