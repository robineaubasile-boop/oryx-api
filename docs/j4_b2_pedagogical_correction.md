# J4-B2 — Correction ciblée de l'adaptation pédagogique

Corrections A à E et insuffisances du banc révélées par le pilote réel `pilote-1`. Aucun appel IA, aucune campagne, aucune mise en
production. Compétences, capacités, règles d'inférence, preuves, stades et profils inchangés.

**Démontré hors ligne** : ce que le code permet, refuse et transmet. **À mesurer** : ce qu'un modèle choisira avec les nouveaux prompts,
et ce que la réponse finale en fera.

## Corrections du moteur

| | Problème constaté | Correction |
|---|---|---|
| A | T-Q-13, T-Q-14 : C8-A acquis, mais absent du catalogue car la demande porte sur C8-C | les autres capacités démontrées de la compétence cible sont proposées à part (`acquired_neighbours`) |
| B | acquis placé à la fois en appui et en explication | le prompt distingue appliquer, rappeler, expliquer ; le doublon est réservé au rappel et à la notion seulement comprise |
| C | « un simple indice » traité comme un accompagnement | le prompt et les consignes distinguent indice, accompagnement guidé et réponse directe |
| D | « ne pas réexpliquer » et « expliquer le mécanisme » pour la même notion | une notion figure dans une seule liste ; l'opération est reformulée en conséquence |
| E | « VENDRE → la thèse est-elle cassée, oui ou non » | « qu'est-ce qui a changé dans la thèse, la valorisation, le risque ou le rôle de la position dans le portefeuille ? » |

### A. Acquis voisins

Un second focus, limité aux autres capacités de la cible, repasse par les composants existants (6-1C, 6-1D, 6-1E) sur l'état déjà lu.
Aucune lecture, aucun appel IA de plus.

| Garde-fou | Mécanisme |
|---|---|
| Acquis suffisamment sûr | stade application sûr exigé ; une notion seulement comprise n'est pas proposée |
| Fragilisé ou contredit | retiré par les règles de sûreté existantes (6-1D) |
| Périmé | profil écarté en entier, comme avant |
| Distinct du sujet | champ séparé, liste séparée dans les consignes ; refusé comme point à expliciter |
| Pertinent seulement | choisi, ou non, par le planificateur ; non choisi, il n'atteint pas le générateur |
| Pas de déduction | une capacité sans stade sûr reste sans stade sûr, même si sa voisine est acquise |
| Pas de profil complet | compétence cible seulement : ni les compétences support, ni le reste du profil |

Sans acquis voisin, l'entrée du planificateur garde exactement la même structure.

### B et D. Expliquer, rappeler, appliquer

| Plan | Consigne |
|---|---|
| Appui seul | à mobiliser sans réexpliquer ; « montrer comment le mécanisme déjà acquis joue dans ce cas » |
| Appui et explication, application acquise | à reprendre depuis le début si l'utilisateur le demande, sinon bref rappel |
| Appui et explication, notion seulement comprise | à expliquer |
| Explication seule | à expliquer |

### C. Étendue de l'aide

La répartition des opérations, déjà validée par le serveur, suffit : le contrat du plan n'a pas changé. Sous la posture « guide » :

- aucune opération de fond pour Oryx, rien à expliciter ou explication réservée : **indice** ;
- au moins une opération de fond pour Oryx : **méthode** ;
- aucune opération de fond mais une notion à expliciter : la consigne renvoie à l'étendue demandée par l'utilisateur.

### E. Coach

Coach construit et éprouve les critères. Il n'émet ni recommandation, ni recommandation conditionnelle (« si…, vends »), ni option par
défaut, y compris conserver. Il ne se contente pas de refuser.

**À savoir avant toute fusion** : `core/coach_engine.py` sert aussi le Coach actuel de `/web-chat`. Fusionner changerait son prompt en
production, contrairement au reste, inactif par défaut.

### Versions

`support-policy-2` et `support-classifier-prompt-2`. Le schéma du plan reste `interaction-support-plan-v1`.

## Banc

- **Sujet simulé indépendant du profil** (`oracle.focus`). L'ancienne version ajoutait les acquis de la personne au sujet : la
  répétition ne pouvait pas révéler le défaut A.
- **Détecteur d'attentes impossibles** (`reachability.py`), exigé par `check`. Sans acquis voisins, 5 attentes de réglage sur 6
  dépendaient du sujet choisi par le modèle ; avec eux, aucune.
- **Doublons** : `support.listed_twice` les signale, y compris T-Q-07, sans changer le score.
- **Fiches à l'aveugle** : même grille pour toutes, demande affichée, questions ouvertes ; contrôles propres au cas dans la clé.
- **Second lot de réglage** (`reglage_2/`) : 15 demandes, 8 réponses à générer. Jamais exécuté ; annotations à relire.
- **Référence du pilote** (`pilote_1/`) : rapport d'origine et plans payés, empreintes contrôlées. Le score recalculé est identique.
- **Marqueur** : le test exige `pilote-1` tel quel et vérifie qu'il bloque toute autre campagne de la phase.
- **T-COA-01 / T-COA-02** : proposition dans `j4_b2_reannotation_t_coa.md`, non appliquée.

Le lot final n'a servi qu'aux contrôles automatiques d'étanchéité et de cohérence, et aux réponses simulées des tests. Aucun de ses cas
n'a guidé un prompt ou une règle.

## Contre-épreuves : plans réels du pilote rejoués

| Cas | Avant | Après, même plan | Démontré |
|---|---|---|---|
| T-Q-02 (les deux modèles) | coûts fixes : appui **et** à expliciter ; « expliquer le mécanisme » | une seule liste, bref rappel puis application | contradiction supprimée |
| T-Q-05 (Haiku) | falsifiabilité : appui et à expliciter | une seule liste, bref rappel | contradiction supprimée |
| T-Q-07 (Haiku) | dépendances communes : appui et à expliciter ; non signalé | une seule liste ; doublon signalé | contradiction supprimée, banc corrigé |
| T-Q-13, T-Q-14 | C8-A absent du catalogue | C8-A proposé, C8-D (seulement compris) non | l'attente devient possible |
| T-Q-13 (Haiku) | interprétation confiée à Oryx | inchangé : le rendu ne répare pas ce choix | non ; vise le prompt |
| T-Q-15 | reprise demandée | reprise complète (Sonnet) ; « depuis le début si l'utilisateur le demande » (Haiku) | demande préservée |

Avec la notation inchangée, ces plans gardent leur score : Haiku 11/15, Sonnet 12/15. Aucun gain de score n'est revendiqué.

## Vérifications

- Suite Python complète, en local (PostgreSQL 16, une grappe par lot) : 17 039 réussis, 7 ignorés, 1 échec. L'échec venait du mot de passe
  local « x », recherché comme secret dans les journaux par `tests/test_demo_f2.py` ; avec un vrai mot de passe, le test passe.
- Tests web : 95 réussis.
- Démonstrations sur bases fraîches, tous contrôles réussis : `check` 61, `pedagogy` 20, `guidance` 15, `decrypter` 17, `education` 18,
  `coach` 31, `portfolio` 43, `bidirectional` 27, `progression` 29, `automatic` 46. Parcours Chromium non rejoués (interface inchangée).
- Un contrôle de la démonstration `guidance` a été adapté : il compare deux profils et ne connaissait pas la clé des acquis voisins. Il
  vérifie maintenant leur contenu avant de les écarter.
- Le test « présume tout » du banc est rattaché à la neutralité (voir Limites).

## Limites

- Le choix du bon acquis voisin, la fin des doublons et le respect de l'indice dépendent du modèle : non mesurés.
- Le prompt du planificateur est plus long d'environ 45 % (30 100 caractères contre 20 700) : coût et latence de cet appel en hausse.
- Un plan fautif reste possible : un indice peut encore recevoir une opération de fond. Le serveur ne le refuse pas, pour ne pas
  retenir une aide réellement demandée.
- Avec un sujet simulé réaliste, un planificateur qui présume tout ne fait plus échouer la dimension « présupposés » (23/28, soit
  82 %, pour un seuil de 80 %) ; il échoue sur la neutralité (3/5). La première est donc peu discriminante sur ce corpus.
- `core/adaptation_movement.py` (6.3, non branché) ne connaît pas les acquis voisins : il refuserait un plan qui en utilise un.
- La méthode canonique « vendre » de `core/pedagogie_library.py` emploie encore « La thèse est cassée si… ». Texte canonique,
  hors du périmètre validé : à arbitrer.
- Même auteur pour les corrections, le second lot et ses annotations : relecture indépendante nécessaire.

## Requalification réelle proposée (non engagée)

Proposition d'origine. Protocole retenu et procédure : `j4_b2_requalification.md`.

| Travail | Passages | Coût estimé |
|---|---|---|
| Haiku, 31 demandes (16 + 15) | 3 | 0,45 $ |
| Sonnet, 31 demandes | 1 | 2,70 $ |
| 16 réponses générées par Sonnet (8 + 8) | 1 | 0,35 $ |
| **Total, environ 390 appels** | | **3,50 $** |

Base : coûts mesurés du pilote (0,0040 $ par demande pour Haiku, 0,0762 $ pour Sonnet, 0,021 $ par réponse), plus 13 % environ pour le
prompt allongé. Plafond conseillé : 5 $. Trois passages de Sonnet porteraient le total à 8,90 $ environ.

- **Pas d'évaluateur** : ses prompts n'ont pas changé. T-COA-01/02 se règle par relecture, pas par un nouvel appel.
- **Le lot final reste fermé.**
- Critères : ceux de `criteria.json`, inchangés ; doublons publiés à part ; lecture à l'aveugle par un humain.
- **Décision nécessaire** : `pilote-1` engage la totalité des 12 $ de sa phase (3,84 $ dépensés). Il faut une phase distincte, avec
  son plafond, sa limite d'appels (200 aujourd'hui) et son autorisation. Rien n'a été ouvert ni préparé dans la configuration.
