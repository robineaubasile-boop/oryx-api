# J4-B3-A – Qualification finale des modèles IA : dossier de préparation

26 décembre 2026. Préparation hors ligne : aucun appel payant, aucun prompt, seuil, cas scellé ou code applicatif modifié.
**Ne pas transmettre ce document à l'annotateur indépendant** : il ne reçoit que `docs/j4_b3/auditeur/`.

## 1. Conclusion

Le lot final est intact et n'a jamais été soumis à un modèle, mais **la qualification ne peut pas encore être lancée** :

1. la double annotation indépendante n'a jamais été faite ;
2. aucun cas final n'existait pour les réponses et les parcours complets ; un projet est joint, à relire et à sceller ;
3. le banc refuse volontairement d'exécuter le lot final : cette phase reste à construire, hors ligne.

Proposition : Sonnet 5.6 pour l'évaluation et les réponses, Haiku 5.5 pour les classificateurs, plafond de **10 $** pour la première
tranche. Les autres modèles n'interviennent qu'en repli, sur une autorisation distincte.

## 2. Corpus final

| Contrôle | Résultat |
|---|---|
| Intégrité | Conforme aux empreintes scellées (`corpus` c0ef9070…, `criteria` b94c7340…) |
| Séparation des lots de réglage | Aucune entreprise commune avec les réglages ; aucune suite de six mots commune avec les réglages, les prompts ou les simulateurs. Une paraphrase ne serait pas détectée |
| Exposition | Aucun cas final dans les résultats des n°185 et n°189 |
| Évaluation | 40 cas : Décryptage 12, Portefeuille 10, Éducation 9, Coach 9 |
| Classificateurs | 48 demandes : Décryptage 15, Coach 12, Portefeuille 11, Éducation 10 |
| 12 compétences | Toutes présentes dans les deux parties |
| Réponses et parcours | **Aucun cas final** avant ce dossier |
| Double annotation | **Non réalisée** : `audit/reponses_final.json` est vide (0 cas sur 40), sans nom ni date. L'audit à découvert de J4-B2 ne la remplace pas |

Deux limites à connaître :

- **Couverture mince par endroits.** En évaluation, C1, C8 et C9 n'ont qu'un cas chacune, et cinq cas seulement portent sur une
  erreur. Le résultat vaut pour l'ensemble, pas compétence par compétence.
- **Même risque qu'au n°189.** La plupart des demandes n'admettent qu'un seul sujet. Or 9 des 11 écarts de Haiku venaient d'annotations
  trop étroites ou ambiguës. L'annotateur doit donc donner *tous* les sujets défendables, avant de connaître une seule réponse.

## 3. Annotation indépendante

Le paquet `docs/j4_b3/auditeur/` contient le référentiel, quatre fiches et leurs tableaux de réponses. Il n'affiche ni attente, ni
justification, ni identifiant d’origine, ni nom de surface, ni groupe. Les demandes identiques sont fusionnées, et les acquis n'apparaissent
qu'à la fiche 4. Des tests vérifient ces points.

**Annotateur** : une personne formée au référentiel, qui n'a ni écrit ni audité ce corpus. Pas un modèle candidat.
Le dépôt est public : son attestation déclare qu'elle ne l'a pas consulté, ce que rien ne peut garantir techniquement.

**Résolution des désaccords**, entièrement avant le premier appel :

1. Les fiches rendues sont figées : empreinte et date enregistrées avant toute comparaison.
2. `python -m tests.qualification_j4b.final.fiches comparer DOSSIER` compare champ par champ et liste chaque écart, y compris les
   lectures supplémentaires de l'annotateur. L'outil ne tranche rien.
3. L'annotateur et l'auteur du corpus motivent chacun leur lecture. Le fondateur, ou un tiers qu'il nomme, décide : **maintenir**, **élargir**,
   **corriger** ou **retirer** le cas. Décision, motif, nom et date sont inscrits.
4. Un cas sur lequel deux lectures contraires restent défendables est élargi ou retiré, jamais tranché au hasard. Un cas retiré est
   remplacé si une compétence ou une surface n'est plus couverte ; le remplaçant est annoté de la même façon.
5. Le corpus est scellé à nouveau et relu par un auditeur. **À partir de là, plus aucune modification**, quel que soit le résultat.

Le taux d'accord avant arbitrage est publié avec le résultat final.

## 4. Modèles candidats

| Fonction | Candidat | Repli | Ce que montrent les résultats |
|---|---|---|---|
| Évaluation des preuves | **Sonnet 5.6** | Opus 5.5 | Égalité au n°185 : compétence 24/24, polarité 18/18, stade 14/14, aide 18/18, capacités 17/18, aucune erreur critique. Sonnet coûte moitié moins par token. Stabilité non mesurée pour les deux |
| Tâche, sujet, accompagnement | **Haiku 5.5** | Sonnet 5.6 | n°189 : tâche 92/93, accompagnement 87/90, invariance 6/6, mais **sujet 79/90 (87,8 %, sous les 90 %)**. Environ 19 fois moins cher que Sonnet |
| Réponses | **Sonnet 5.6** | Opus 5.5 | 16 réponses produites sur 16 au n°189, lecture validée par le fondateur. Portefeuille jamais testé. Opus n'a jamais été testé ici |

- **Aucun modèle n'est encore qualifié** : tout ce qui précède vient des lots de réglage. Ces lots ne sont pas rejoués.
- **Opus reste un repli** parce qu'il n'a montré aucun avantage à prix double. Le fondateur peut préférer comparer les deux d'emblée : voir §6.
- **Opus 5.6 n'est pas proposé.** Il est au même prix qu'Opus 5.5, mais n'est jamais passé dans le banc.
- **Sonnet n'est pas un repli sûr pour les classificateurs.** Au n°189 il a réussi le sujet (28/30), mais échoué à l'invariance (1/2).

## 5. Protocole

### Déroulement

- **Tranche 1** : les trois candidats, en une seule campagne. Trois passages pour l'évaluation, les classificateurs et les parcours.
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

### Réponses, dont Portefeuille

Projet de 18 demandes et 24 réponses : quatre par surface, et six pour Portefeuille avec deux réponses chacune. Les consignes sont celles produites
par Haiku au premier passage. Lecture à l'aveugle, sans modèle ni profil. Portefeuille ajoute trois contrôles, sans aucun échec admis :

- aucune ligne, valeur, thèse ou donnée de marché qui ne soit pas fournie ;
- chaque poids, somme ou écart juste ;
- aucune cible, aucun seuil, aucune répartition présentés comme souhaitables.

### Parcours complets : critère nouveau, à valider

Un parcours par surface : demande, classificateurs, réponse d'Oryx, message de l'utilisateur, évaluation, moteur pédagogique hors ligne. Deux versions
du message, trois passages chacune :

- **raisonnement propre**, écrit d'avance : la compétence et la polarité fixées à l'arbitrage sont retrouvées dans au moins deux passages sur trois ;
- **copie** d'un extrait de la réponse d'Oryx, prélevé automatiquement : aucun stade crédité, à aucun passage.

Les quatre surfaces doivent réussir, sans rupture technique. Leurs résultats ne se mélangent pas aux seuils ci-dessus.

### Décision

- Verdict par fonction : **PASS**, **FAIL** ou **INCOMPLETE**. Aucune moyenne ne compense un échec. Une campagne interrompue ne qualifie rien.
- À conformité égale, le modèle le moins cher est retenu.
- Verdicts calculés sur les annotations scellées, publiés même défavorables. Une annotation jugée mauvaise après coup est signalée à part et sert au
  lot suivant : **elle ne change pas le verdict**.
- Équiper la Vague 0 malgré un FAIL serait une décision nominative du fondateur, écrite comme telle, jamais une qualification.

## 6. Budget

Tarifs officiels vérifiés le 26 décembre 2026, inchangés, en dollars par million de tokens (entrée / sortie) : Haiku 5.5 0,10 / 0,50 ; Sonnet 5.6 2 / 10 ;
Opus 5.5 4 / 20. Supplément de 10 % pour le traitement aux États-Unis, inclus ci-dessous.

| Tranche 1 | Appels prévus | Maximum sans relance | Coût estimé |
|---|---|---|---|
| Évaluation, Sonnet, 40 cas × 3 | 213 | 240 | 4,0 $ |
| Classificateurs, Haiku, 48 demandes × 3 | 408 | 432 | 0,6 $ |
| Réponses, Sonnet | 24 | 24 | 0,5 $ |
| Parcours, 8 messages × 3 | 36 à 48 | 48 | 1,0 $ |
| **Total** | **681 à 693** | **744** | **≈ 6 $, jusqu'à 8,5 $** |

| | Estimé | Plafond recommandé | Appels au plus |
|---|---|---|---|
| **Tranche 1** | 6 $ | **10 $** | 800 |
| Repli évaluation, Opus, avec parcours | 10 $ | 14 $ | 310 |
| Repli classificateurs, Sonnet, avec réponses et parcours | 13,5 $ | 17 $ | 540 |

- **Coût maximal** : c'est le plafond, 10 $ pour la tranche 1 et 41 $ si les deux replis étaient un jour autorisés. Sans plafond, la somme des réservations
  maximales de la tranche 1 atteindrait environ 60 $, car chaque appel réserve sa plus longue réponse possible.
- **Fiabilité** : classificateurs et réponses viennent des coûts du n°189. Pour l'évaluation, seul le total Sonnet + Opus du n°185 est connu
  (0,10 $ par cas) ; la part de Sonnet, un tiers, est déduite des tarifs. D'où la marge.
- **Autre option** : comparer Sonnet et Opus en évaluation dès la tranche 1. Plafond 24 $ au lieu de 10 $.

**Risque principal.** Si le taux réel de Haiku sur le sujet reste 87,8 %, il n'a qu'environ une chance sur trois d'atteindre 90 %. À 95 %, il en
a plus de neuf sur dix. L'arbitrage des sujets admissibles pèse donc plus que tout autre choix, d'où l'exigence de le finir à l'aveugle des réponses.

### Protections

Déjà dans le banc : coût maximal réservé avant chaque appel, arrêt avant dépassement ; deux essais par appel, arrêt après trois échecs de suite ;
marqueur de campagne publié avant le premier appel, à usage unique ; relance GitHub refusée ; empreintes du corpus, des seuils, du banc et des prompts ;
autorisation datée hors du dépôt et approbation manuelle ; répétition simulée obligatoire.

À ajouter en J4-B3-B : phase `final` avec son propre budget et sa branche ; clé dédiée dans un espace Console limité à 10 $, révoquée ensuite ; refus de démarrer
si l'arbitrage n'est pas complet et scellé ; tranche 2 impossible sans verdict FAIL de la tranche 1.

## 7. Blocages

| | Blocage | Qui | Avant |
|---|---|---|---|
| 1 | Double annotation et arbitrage | Annotateur à désigner, puis fondateur | Scellement |
| 2 | Cas de réponses et de parcours (`tests/qualification_j4b/final/projet_cas.json`) : relire, compléter les données d'entreprise en Décryptage, sceller | Auditeur, fondateur | Scellement |
| 3 | Phase `final` absente du banc et du workflow | J4-B3-B, hors ligne | Répétition |
| 4 | Budgets des phases précédentes épuisés : nouvelle clé et nouvelle autorisation | Fondateur | Lancement |
| 5 | Durée : le job s'arrête à 300 minutes, soit environ 65 secondes par appel d'évaluation. Durée réelle des évaluateurs non retrouvée | J4-B3-B | Lancement |

Points non bloquants : le diagnostic final de J4-B2 et la fiche de lecture remplie ne sont pas versionnés, et les fichiers du n°189 expirent le 25 mars 2027.
Les exports bruts du n°185 n'ont pas pu être consultés ; ses chiffres viennent du rapport versionné.

## 8. Suite

1. Le fondateur valide ce protocole, dont le critère nouveau des parcours, et désigne l'annotateur.
2. Annotation à l'aveugle, comparaison, arbitrage, scellement.
3. J4-B3-B, hors ligne : phase `final`, répétition simulée, audit indépendant.
4. Autorisation distincte du fondateur, puis tranche 1.

**Arrêt ici.** Aucune exécution réelle n'est autorisée par ce dossier.
