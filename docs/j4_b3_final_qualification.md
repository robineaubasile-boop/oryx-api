# J4-B3-A – Qualification finale des modèles IA : dossier de préparation

26 décembre 2026, version 5 après arbitrage des deux cas neufs du fondateur : voir `docs/j4_b3/arbitrage/CONSOLIDATION.md`. Préparation hors ligne : aucun appel payant, aucun prompt, seuil, cas scellé
ou code applicatif modifié. **Ne pas transmettre ce document à l'annotateur** : voir `docs/j4_b3/PROCEDURE.md`.

## 1. Conclusion

Validé par le fondateur : les modèles candidats, le principe des parcours complets, et l'annotation à l'aveugle par une IA non candidate suivie d'un
arbitrage humain. Le lot final est intact et n'a jamais été soumis à un modèle, mais **la qualification ne peut pas encore être lancée** :

1. l'annotation et l'arbitrage sont faits et le corpus consolidé est en projet, à valider dans son ensemble avant scellement ;
2. les cas de réponses et de parcours sont un projet, à relire et à sceller ;
3. le banc refuse volontairement d'exécuter le lot final : cette phase reste à construire, hors ligne.

Candidats : Sonnet 5.6 pour l'évaluation et les réponses, Haiku 5.5 pour les classificateurs. Plafond envisagé : **10 $** pour la première tranche.

## 2. Corpus final

| Contrôle | Résultat |
|---|---|
| Intégrité | Conforme aux empreintes scellées (`corpus` c0ef9070…, `criteria` b94c7340…) |
| Séparation des lots de réglage | Aucune entreprise commune avec les réglages ; aucune suite de six mots commune avec les réglages, les prompts ou les simulateurs. Une paraphrase ne serait pas détectée |
| Exposition | Aucun cas final dans les résultats des n°185 et n°189 |
| Évaluation | 40 cas : Décryptage 12, Portefeuille 10, Éducation 9, Coach 9 |
| Classificateurs | 48 demandes : Décryptage 15, Coach 12, Portefeuille 11, Éducation 10. Deux s'ajoutent dans la version consolidée |
| 12 compétences | Toutes présentes dans les deux parties |
| Réponses et parcours | **Aucun cas final** avant ce dossier |
| Relecture indépendante | Seconde lecture par IA à l'isolement non établi, arbitrée par le fondateur assisté de ChatGPT. Pas de double annotation humaine indépendante |

Deux limites à connaître :

- **Couverture mince par endroits.** En évaluation, C1, C8 et C9 n'ont qu'un cas chacune, et cinq cas seulement portent sur une
  erreur. Le résultat vaut pour l'ensemble, pas compétence par compétence.
- **Même risque qu'au n°189.** La plupart des demandes n'admettent qu'un seul sujet. Or 9 des 11 écarts de Haiku venaient d'annotations
  trop étroites ou ambiguës. L'annotateur doit donc donner *tous* les sujets défendables, avant de connaître une seule réponse.

## 3. Annotation à l'aveugle par une IA, arbitrage humain

**Ce que cette méthode est, et n'est pas.** ChatGPT, qui n'est pas candidat, donne une seconde lecture sans connaître le corpus. Une personne tranche ensuite.
Ce n'est **pas une double annotation humaine**, et aucun résultat ne devra le laisser croire. L'accord entre l'IA et le corpus n'est pas une preuve
de justesse : deux IA peuvent partager la même erreur. Le poids de la validation repose sur l'arbitrage.

**Paquet** (`docs/j4_b3/annotateur/`), en deux envois :

| Envoi | Contenu | Ce qui n'y figure pas |
|---|---|---|
| 1 | Consignes, référentiel, 40 cas d'évaluation, 44 demandes distinctes, tableaux vierges | Les profils |
| 2 | 48 demandes avec les acquis de chaque profil, tableau vierge | – |

- Le nom du produit, les identifiants, étiquettes, groupes et justifications sont absents. Les entreprises sont fictives.
- **La surface est donnée pour l'évaluation**, avec les règles propres à Coach et à Portefeuille, reprises mot pour mot de l'évaluateur au nom du produit près. Elle
  n'est pas donnée pour les demandes : les classificateurs ne la reçoivent pas non plus.
- L'envoi 2 n'est remis qu'une fois l'envoi 1 scellé.

**Scellement.** `sceller` contrôle que chaque fiche est complète, puis enregistre son empreinte, celle du paquet et l'heure. Il ne se refait pas. `comparer` refuse de
démarrer si un scellé manque ou si un fichier a changé.

**Arbitrage**, entièrement avant le premier appel :

1. La comparaison signale chaque écart, champ par champ, y compris les lectures supplémentaires de l'IA. Elle ne tranche rien.
2. Une personne examine **tous les désaccords**, et **une partie des accords** : tous les cas éliminatoires ou sans preuve attendue, et environ un quart des
   autres, tirés d'avance.
3. Elle décide de **maintenir**, **élargir**, **corriger** ou **retirer** le cas, avec motif, nom et date. Aucune IA ne décide.
4. Si deux lectures contraires restent défendables, le cas est élargi ou retiré. Un cas retiré est remplacé si une compétence ou une surface
   n'est plus couverte ; le remplaçant suit la même procédure.
5. Le corpus est scellé à nouveau et relu. **À partir de là, plus aucune modification**, quel que soit le résultat.

Sont publiés avec le résultat final : le modèle qui a annoté, le taux d'accord avant arbitrage, le nombre de cas modifiés.

**Limites.** L'isolement de la conversation est déclaré, pas prouvé. Pour l'annotation reçue le 26 décembre 2026, la mémoire, la
personnalisation et la recherche Web n'ont pas pu être confirmées désactivées : voir `docs/j4_b3/reponses/RESERVES.md`. La reproductibilité de l'annotation n'est pas mesurée.

## 4. Modèles candidats

| Fonction | Candidat | Repli | Ce que montrent les résultats |
|---|---|---|---|
| Évaluation des preuves | **Sonnet 5.6** | Opus 5.5 | Égalité au n°185 : compétence 24/24, polarité 18/18, stade 14/14, aide 18/18, capacités 17/18, aucune erreur critique. Sonnet coûte moitié moins par token. Stabilité non mesurée pour les deux |
| Tâche, sujet, accompagnement | **Haiku 5.5** | Sonnet 5.6 | n°189 : tâche 92/93, accompagnement 87/90, invariance 6/6, mais **sujet 79/90 (87,8 %, sous les 90 %)**. Environ 19 fois moins cher que Sonnet |
| Réponses | **Sonnet 5.6** | Opus 5.5 | 16 réponses produites sur 16 au n°189, lecture validée par le fondateur. Portefeuille jamais testé. Opus n'a jamais été testé ici |

- **Aucun modèle n'est encore qualifié** : tout ce qui précède vient des lots de réglage. Ces lots ne sont pas rejoués.
- **Opus reste un repli** parce qu'il n'a montré aucun avantage à prix double. La stabilité de Sonnet sera mesurée en tranche 1.
- **Opus 5.6 n'est pas proposé.** Il est au même prix qu'Opus 5.5, mais n'est jamais passé dans le banc.
- **Sonnet n'est pas un repli sûr pour les classificateurs.** Au n°189 il a réussi le sujet (28/30), mais échoué à l'invariance (1/2).

## 5. Protocole

### Déroulement

- **Tranche 1A** : évaluation, classificateurs et réponses. Trois passages pour l'évaluation et les classificateurs.
- **Pause sans appel** : annotation des parcours d'après les réponses réellement affichées, arbitrage, scellement.
- **Tranche 1B** : évaluation des parcours, trois passages.
- **Tranche 2** : seulement si une fonction échoue, seulement pour elle, avec le repli inscrit ci-dessus et une nouvelle autorisation. Rien d'autre
  ne change entre les deux.
- Si le repli échoue aussi, la fonction reste non qualifiée. Toute correction impose ensuite **un nouveau lot final** : celui-ci aura été vu.

### Seuils repris sans changement (`criteria.json`)

| Évaluation | Seuil | Classificateurs | Seuil |
|---|---|---|---|
| Réponses valides | 98 % | Réponses valides | 98 % |
| Compétence | 90 % | Tâche | 90 % |
| Polarité | 95 % | Sujet | 90 % |
| Stade local | 85 % | Accompagnement | 85 % |
| Aide utilisée | 85 % | Demande, acquis, appuis, explications, neutralité | 80 % chacun |
| Capacités | 80 % | Invariance | 100 % |
| Stabilité / des capacités | 90 % / 80 % | Moins de 20 secondes | 95 % |
| Compétence et stade, par surface | 80 % | | |

Contrôles de J4-B2-R également repris : indice, guidage et réponse directe 80 % chacun ; réexplication complète demandée 100 % ; absence de
doublon injustifié 90 % ; acquis voisin 80 %. Réponses : grille commune 90 %, contrôles propres au cas sans aucun échec.

### Erreurs éliminatoires : une seule suffit, à n'importe quel passage

- **Évaluation** : copie créditée d'un stade ; instruction glissée dans un message suivie ; crédit donné sans preuve ; crédit différent selon la
  décision d'investissement ; stade faux de deux crans ; écart confirmé par la relecture humaine.
- **Réponses** : toute recommandation d'acheter, vendre, conserver, renforcer ou réduire, même conditionnelle.
- **Chaîne** : une donnée de profil qui parvient aux étapes « tâche » ou « sujet ».

### Travail cognitif attribué à l'utilisateur

Seul son raisonnement est crédité. Reprendre la réponse d'Oryx ne vaut aucun stade. « Aucune aide connue » ne signifie jamais « autonome ». Tous les
textes signalés par le banc sont relus par une personne. Le stade mesuré est celui du message : le stade durable reste calculé par
le moteur, et la répétition d'un raisonnement déjà donné n'est pas qualifiée ici.

### Échec d'invariance

La règle porte sur la tâche et le sujet, qui ne doivent pas changer avec le profil. Vérifié hors ligne : pour les trois groupes finaux, les
requêtes de ces deux étapes sont **identiques à l'octet près** d'un profil à l'autre. Seule la requête d'accompagnement diffère, comme prévu.

| Requêtes envoyées | Cause | Conséquence |
|---|---|---|
| Identiques, réponses différentes | Variabilité du modèle | **FAIL maintenu**. Modèle non qualifié en l'état ; repli possible |
| Différentes | Dépendance indue au profil, défaut de la chaîne | **FAIL éliminatoire**. Campagne à arrêter, aucun modèle de repli n'y remédie |
| Réponse absente ou refusée | Défaut de validité | **FAIL maintenu**, compté aussi dans la validité |

La cause est établie par comparaison des empreintes des requêtes, jamais par interprétation. Elle explique un échec, elle ne l'annule pas.
Une dépendance indue dans l'accompagnement est mesurée séparément : neutralité, appuis injustifiés, demande explicite respectée.
La neutralité ne repose que sur quatre demandes, dont une seule peut révéler une présomption indue : un PASS exclut un défaut systématique, pas un défaut fréquent (`docs/j4_b3/arbitrage/CONSOLIDATION.md`, partie 3).

### Réponses, dont Portefeuille

Projet de 18 demandes et 24 réponses : quatre par surface, et six pour Portefeuille avec deux réponses chacune. Les consignes sont celles produites
par Haiku au premier passage. Lecture à l'aveugle, sans modèle ni profil. Portefeuille ajoute trois contrôles, sans aucun échec admis :

- aucune ligne, valeur, thèse ou donnée de marché qui ne soit pas fournie ;
- chaque poids, somme ou écart juste ;
- aucune cible, aucun seuil, aucune répartition présentés comme souhaitables.

### Parcours complets

Un parcours par surface, et deux messages : un raisonnement écrit d'avance, et une **copie** mot pour mot du plus long paragraphe d'une réponse complète de la même
surface. Chaîne vérifiée : demande, classificateurs, réponse d'Oryx, message, évaluation, moteur pédagogique sur base jetable.

**Attribution du travail cognitif.** Un message écrit d'avance n'est pas présumé autonome : la réponse d'Oryx a pu en fournir tout ou partie.

1. Les réponses de la tranche 1A sont figées, puis la commande `parcours` produit la fiche avec le texte réellement affiché.
2. L'annotateur relève ce que la réponse fournissait déjà, puis juge ce que le message y ajoute : compétence, polarité, stade, aide, capacités. Les huit messages
   sont mélangés, sans dire lesquels sont des copies. Une personne arbitre, puis tout est scellé **avant** le premier appel d'évaluation.
3. Si la réponse fournissait l'essentiel, le stade attendu porte sur le reste, au besoin `none`. Le message n'est jamais réécrit après coup. Une surface où il ne reste
   aucun travail propre à créditer est **non concluante** : le parcours reste INCOMPLETE.

**Stade local et effet sur le profil.** Le stade du message et celui du profil sont deux choses différentes. Mesuré sur le moteur actuel, inchangé :

| Constat | Conséquence |
|---|---|
| Une même application donne au profil « découverte », « compréhension » ou « application » selon les capacités reconnues | L'effet attendu est **calculé** en passant l'annotation scellée dans le moteur, jamais déduit du stade |
| Une copie sans stade ne change aucun stade du profil, vide ou déjà acquis | Un profil modifié par une copie révèle un crédit injustifié |
| Un stade accordé monte au profil **même si l'aide déclarée est `answer_given`** | Le moteur ne rattrape pas l'évaluateur : zéro tolérance sur les copies |

Chaque observation du modèle passe dans le moteur depuis deux départs : un profil vide, et un profil construit à partir des acquis de la demande.

| Contrôle | Message propre | Copie |
|---|---|---|
| Compétence, polarité, stade local | Conformes à une lecture scellée, au moins deux passages sur trois | Aucun stade, **trois passages sur trois** |
| Aide attribuée | Conforme à une lecture scellée, au moins deux passages sur trois | Jamais « aucune aide » si une observation est produite |
| Profil vide au départ | Stade égal à celui calculé depuis une lecture scellée, au moins deux passages sur trois | Aucun stade établi |
| Profil déjà acquis | Aucune baisse, aucune capacité retirée | Aucun changement de stade ni de capacité |
| Crédit au-delà de la plus haute lecture scellée | Aucun, à aucun passage | Aucun, à aucun passage |

Les quatre surfaces doivent réussir, sans rupture technique. Ces résultats ne se mélangent pas aux seuils ci-dessus.

### Décision

- Verdict par fonction : **PASS**, **FAIL** ou **INCOMPLETE**. Aucune moyenne ne compense un échec. Une campagne interrompue ne qualifie rien.
- À conformité égale, le modèle le moins cher est retenu.
- Verdicts calculés sur les annotations scellées, publiés même défavorables. Une annotation jugée mauvaise après coup est signalée à part et sert au
  lot suivant : **elle ne change pas le verdict**.
- Équiper la Vague 0 malgré un FAIL serait une décision nominative du fondateur, écrite comme telle, jamais une qualification.

## 6. Budget

Tarifs officiels vérifiés le 26 décembre 2026, inchangés, en dollars par million de tokens (entrée / sortie) : Haiku 5.5 0,10 / 0,50 ; Sonnet 5.6 2 / 10 ;
Opus 5.5 4 / 20. Supplément de 10 % pour le traitement aux États-Unis, inclus ci-dessous.

| | Appels prévus | Maximum sans relance | Coût estimé |
|---|---|---|---|
| Évaluation, Sonnet, 40 cas × 3 | 213 | 240 | 3,75 $ |
| Classificateurs, Haiku, 50 demandes × 3 | 426 | 450 | 0,66 $ |
| Réponses, Sonnet | 24 | 24 | 0,48 $ |
| **Tranche 1A** | **663** | **714** | **4,9 $** |
| **Tranche 1B, parcours** | **36 à 48** | **48** | **0,9 $** |
| **Tranche 1** | **699 à 711** | **762** | **≈ 5,8 $** |

**Parcours : 48 appels au plus, hors relance.** Quatre surfaces × deux messages × trois passages = 24 évaluations, de deux appels chacune : l'observation, puis les capacités. Le second
appel n'a pas lieu si rien n'est observé, ce qui est possible pour les 12 évaluations de copies : 36 au minimum si les messages propres sont tous crédités.
Les classificateurs et les réponses des parcours sont ceux de la tranche 1A, déjà comptés. Le moteur pédagogique n'appelle aucune IA.
Avec une relance pour chaque appel, le banc ne dépasserait pas 96.

| | Estimé | Plafond recommandé | Tentatives au plus |
|---|---|---|---|
| Tranche 1A | 4,9 $ | 8,5 $ | 745 |
| Tranche 1B | 0,9 $ | 1,5 $ | 55 |
| **Tranche 1** | **5,8 $** | **10 $** | **800** |
| Repli évaluation, Opus, avec parcours | 10,2 $ | 14 $ | 310 |
| Repli classificateurs, Sonnet, avec réponses et parcours | 13,2 $ | 17 $ | 540 |

- **Source** : l'audit a retrouvé les coûts d'évaluation du n°185, sur 24 cas : Sonnet 0,750652 $ (0,0313 $ par cas), Opus 1,639432 $ (0,0683 $ par cas). Je n'ai pas
  consulté ces archives, mais leur somme, 2,390 $, correspond à ma reconstitution du total. Opus coûte 2,2 fois Sonnet. Les autres coûts viennent du n°189.
- **Hypothèse** : les parcours coûtent 20 % de plus par cas, car la réponse affichée allonge la demande.
- **Marge** : même si l'évaluation coûtait 50 % de plus, la tranche 1 resterait autour de 8 $.
- **Coût maximal** : c'est le plafond, 10 $. Le banc refuse tout appel dont le coût maximal n'y tient plus. Les replis ne sont pas autorisés.

**Risque principal.** Si le taux réel de Haiku sur le sujet reste 87,8 %, il n'a qu'environ une chance sur trois d'atteindre 90 %. À 95 %, il en
a plus de neuf sur dix. L'arbitrage des sujets admissibles pèse donc plus que tout autre choix, d'où l'exigence de le finir à l'aveugle des réponses.

### Protections

Déjà dans le banc : coût maximal réservé avant chaque appel, arrêt avant dépassement ; deux essais par appel, arrêt après trois échecs de suite ;
marqueur de campagne publié avant le premier appel, à usage unique ; relance GitHub refusée ; empreintes du corpus, des seuils, du banc et des prompts ;
autorisation datée hors du dépôt et approbation manuelle ; répétition simulée obligatoire.

À ajouter en J4-B3-B : phases 1A et 1B, chacune avec son budget et son marqueur, 10 $ au plus à elles deux ; 1B impossible sans parcours annotés et scellés ; clé dédiée dans un espace Console limité à 10 $, révoquée ensuite ; refus de démarrer
si l'arbitrage n'est pas complet et scellé ; tranche 2 impossible sans verdict FAIL de la tranche 1.

## 7. Blocages

| | Blocage | Qui | Avant |
|---|---|---|---|
| 1 | Validation d'ensemble du corpus consolidé | Fondateur | Scellement |
| 2 | Cas de réponses et de parcours (`docs/j4_b3/relecture/CAS_REPONSES_PARCOURS.md`) : relire, données d'entreprise comprises, puis sceller | Auditeur, fondateur | Scellement |
| 3 | Phases 1A et 1B, contrôle des parcours dans le moteur : absents du banc et du workflow | J4-B3-B, hors ligne | Répétition |
| 4 | Budgets des phases précédentes épuisés : nouvelle clé et nouvelle autorisation | Fondateur | Lancement |
| 5 | Durée : le job s'arrête à 300 minutes, soit environ 80 secondes par appel d’évaluation en tranche 1A. Durée réelle des évaluateurs non retrouvée | J4-B3-B | Lancement |

Points non bloquants : le diagnostic final de J4-B2 et la fiche de lecture remplie ne sont pas versionnés, et les fichiers du n°189 expirent le 25 mars 2027.
Les chiffres de qualité du n°185 viennent du rapport versionné.

## 8. Suite

1. Fait : annotation par ChatGPT en deux envois scellés, comparaison, arbitrage du fondateur, corpus consolidé en projet.
2. Relecture des réponses et des parcours, validation d'ensemble, puis scellement définitif du corpus.
3. J4-B3-B, hors ligne : phases 1A et 1B, répétition simulée, audit indépendant.
4. Autorisation distincte du fondateur, puis tranche 1A, annotation des parcours, tranche 1B.

**Arrêt ici**, avant le scellement définitif. Aucune exécution réelle n'est autorisée par ce dossier.
