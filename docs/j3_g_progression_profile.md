# J3-G — La progression pédagogique réelle dans Profil

Démonstration isolée, données exclusivement synthétiques ; générateur, classificateurs et évaluateur simulés. Le
raccordement est dans le vrai chemin F2, **inactif par défaut** : aucune composition de production ne monte sa route.
Aucun moteur, aucune règle d'inférence, aucune migration, aucun privilège SQL ajoutés ou modifiés.

## Résultat

**Cas A — chacun voit son propre profil.** Alice et Bruno ont déclaré le même niveau ; leurs douze cartes diffèrent.

| | Alice | Bruno |
|---|---|---|
| Compréhension du business | Utilisé en situation | Notion reconnue |
| Rentabilité | Pas encore observé par Oryx | Utilisé en situation |
| Cash-flow | Encore peu observé par Oryx | Pas encore observé par Oryx |
| Les neuf autres | Pas encore observé par Oryx | Pas encore observé par Oryx |
| Capture | ![Alice](j3_g/alice-1-avant.png) | ![Bruno](j3_g/bruno-1-avant.png) |

**Cas B — un nouveau raisonnement fait évoluer le Profil.** Alice construit sa décision dans Coach. La chaîne existante
évalue sa réponse, puis infère. Chloé, partie du même profil, recopie une explication lue dans Décrypter.

| Thèse & risques | Avant | Après |
|---|---|---|
| Alice | Pas encore observé par Oryx | **Utilisé en situation**, avec trois points précis |
| Chloé | Pas encore observé par Oryx | Encore peu observé par Oryx : aucun acquis |
| Alice, les onze autres compétences | — | inchangées |

| Alice après | Chloé après |
|---|---|
| ![Alice après](j3_g/alice-2-apres.png) | ![Chloé après](j3_g/chloe-2-apres.png) |

**Cas C — une nouvelle utilisatrice.** Daphné a accepté une vraie invitation et n'a encore rien écrit : douze fois
« Pas encore observé par Oryx », sans acquis ni échec ([capture](j3_g/daphne-1-avant.png)).

**Cas D — rechargement, déconnexion, reconnexion.** Les mêmes cartes reviennent ; après déconnexion, aucune ne reste.

**Cas E — un profil inutilisable n'est jamais montré comme un profil vide.** Une preuve de Bruno a été retirée sans
recalcul : son Profil est refusé et la page le dit ([capture](j3_g/bruno-2-apres.png)).
Autre capture : [Alice après être passée au niveau « Avancé »](j3_g/alice-1b-niveau-avance.png), cartes inchangées.

## Inventaire : ce qui existait, et qui est réutilisé tel quel

| Composant | Rôle ici |
|---|---|
| `core/adaptation_state.py` (6.1A) | lecture validée de l'état, refusée si elle est périmée ou incohérente |
| `core/authz_f2/pedagogical_context.py`, commande `ReadPedagogicalGuidanceContext` | frontière de lecture F2, limitée à l'utilisateur de la session |
| `core/progress_projection.py` (6.4A) | les douze cartes : ordre, libellés, périmètre démontré |
| `core/progression_view.py` (6.4D) | vue composée, sans Académie ni Rallye |
| `core/pedagogical_orchestrator.py` (J3-B) | inférence, appelée par l'opérateur seulement, jamais par la consultation |
| `core/authz_f2_http/consultation.py` (R1 PR 8) | contrôles, refus et en-têtes des lectures personnelles |
| Vue Profil de `web-v2/index.html` | inchangée ; l'adaptateur de la démonstration y ajoute la section |

Les vues détaillées 6.4B et 6.4C (preuves, historique, limitations) ne sont pas exposées.

## Raccordements

| Raccordement | Où |
|---|---|
| Lecture `GET /api/v2/me/progression` | `core/authz_f2_http/progression.py` (nouveau) |
| Contrôles de lecture rendus partageables (déplacement sans changement de comportement) | `core/authz_f2_http/consultation.py` |
| Composition facultative, `False` par défaut | `core/authz_f2_http/isolated.py`, `core/f2_runtime/` |
| Section « Ce qu'Oryx a observé », sous le niveau déclaré | `tests/demo_f2/web/f2-adapter.js` et `.css` |

| Inventaire F2 | J3-F | J3-G |
|---|---|---|
| Registre de routage | V0.6, 64 couples | V0.7, 65 couples : `GET /api/v2/me/progression`, catégorie `f2_personal_progression` |
| Couples répondant 503 quand le service F2 est inerte | 33 | 34 |
| Commandes du runner | 23 | 23 |
| Opérations du pont ORM | 6 | 6 |
| Verrouillage, privilèges SQL, tables, migrations | — | aucun changement |

En production, la route est connue du registre mais n'est montée par aucune composition : elle répond 404.

### Ce que contient une carte

| Champ | Contenu |
|---|---|
| `label` | libellé canonique de la compétence |
| `status` | `not_observed`, `without_stage` ou `stage` |
| `stage_label` | libellé validé en 6.4A |
| `coverage` | `none`, `localized`, `competency_only` ou `mixed` (6.4A) |
| `capabilities` | libellés des seules capacités positivement démontrées |

Rien d'autre ne sort : ni code, identifiant, version, confiance, tension, preuve, texte de l'utilisateur ni total. Les
capacités non démontrées ne sont ni listées ni comptées. Les explications courtes autour des libellés sont écrites par
l'adaptateur ; il ne calcule aucun stade.

### Refus

| Situation | Réponse |
|---|---|
| Session absente, expirée, révoquée, ou d'une autre personne | 401 |
| Identité non liée, ou provenance étrangère | 403 |
| Paramètre ou corps, quel qu'il soit | 400 |
| Profil périmé, incohérent ou illisible | 503 ; motif fermé dans le journal seulement |

Sur un refus, la page efface les cartes et affiche : « Ta progression ne peut pas être affichée pour le moment. Cela ne
dit rien de tes compétences. Réessaie plus tard. »

## Lancer

```bash
export PYTHON=.venv-demo/bin/python
tests/demo_f2/demo.sh up
tests/demo_f2/demo.sh pedagogy
tests/demo_f2/demo.sh progression             # par HTTPS, cas A à E, 29 contrôles
tests/demo_f2/demo.sh down && tests/demo_f2/demo.sh destroy
```

Dans Chromium, sur une autre base fraîche : `up`, `pedagogy`, puis `progression-browser` (16 + 6 contrôles, captures avec
`ORYX_DEMO_SHOTS=<répertoire>`).

Aucune observation ni aucun état n'est injecté. Seule exception au parcours normal, sur la base jetable et en dernier :
pour vérifier les refus, la démonstration **provoque deux pannes**. Elle retire une preuve par le service existant
(profil périmé), puis altère un stade enregistré et le remet en place (profil incohérent).

## Vérifications

- Démonstrations sur bases fraîches : `progression` 29, `progression-browser` 16 + 6 ; non-régression : `pedagogy` 20,
  `check` 61, `browser` 34, `decrypter-browser` 9, `education-browser` 11, `bidirectional-browser` 11 + 4,
  `coach-browser` 18 + 6, `portfolio-browser` 24 + 14, tous réussis. `tests/test_demo_f2.py` rejoue les démonstrations HTTPS.
- Tests ciblés sur PostgreSQL 16 : `tests/test_progression_profile.py` (45) et inventaires F2, réussis.
- Tests web : 95 réussis.
- Suite Python complète, en local (PostgreSQL 16, quatre serveurs en parallèle) : 16 814 réussis, 2 échecs, 7 ignorés.
  Les 2 échecs sont des tests de verrou concurrent, hors de ce lot (`test_migration_0016_portfolio_idempotency.py` et
  `test_migration_0017_oryx_auth_foundations.py` : « la seconde transaction n'a jamais attendu le verrou »). Rejoués
  avec deux fichiers en parallèle au lieu de quatre, les deux passent entièrement (10 et 33).
- La CI de ce commit reste à lancer.

## Limites

- **Tout ou rien.** Une seule compétence périmée ou incohérente rend les douze indisponibles : c'est la règle de lecture
  de 6.1A. La page ne dit pas laquelle.
- **Décalage avant l'inférence.** Une réponse n'apparaît qu'après son évaluation puis l'inférence. Entre les deux, le
  dernier profil validé reste affiché, sans date. Dans cette démonstration,
  l'opérateur lance l'inférence ; J4-A l'automatise (`docs/j4_a_automatic_chain.md`).
- **« Encore peu observé par Oryx »** est le libellé validé en 6.4A pour tout dossier évalué sans acquis. Il recouvre
  une copie comme une réponse erronée ; la page ne les distingue pas.
- **Acquis sans périmètre.** Le moteur peut conserver un stade sans capacité représentable (`coverage: none`). La carte
  montre alors le stade seul.
- **Activité de session.** Comme toute lecture F2, la consultation peut mettre à jour l'activité de la session. C'est
  sa seule écriture possible.
- Les jugements viennent d'un évaluateur simulé : la démonstration prouve le raccordement, ni la qualité d'un modèle, ni
  un apprentissage réel.
- L'interface n'existe que dans l'adaptateur de la démonstration ; `web-v2/index.html` est inchangé.
- Académie, Rallye et Checklist : absents de la réponse et de la page.
