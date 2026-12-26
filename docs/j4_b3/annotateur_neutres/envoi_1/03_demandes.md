# Que demande l'utilisateur ?

Les surfaces et les acquis ne sont pas indiqués : le classificateur ne les voit pas non plus à cette étape. Une ligne par demande
distincte contenue dans le message ; numéroter `partie` 1, 2…

- **tache** : `oui`, ou `non` si le message ne demande rien à traiter (laisser alors le reste vide).
- **intention**, toutes les lectures défendables :
  - `direct_answer_requested` : l'utilisateur demande EXPLICITEMENT de recevoir directement la réponse ou l'explication (« donne-moi juste l'explication », « réponds directement », « sans me faire réfléchir »), ou l'oppose explicitement, dans le même message, à une réserve de raisonnement sur une autre partie.
  - `reasoning_reserved_for_user` : l'utilisateur demande EXPLICITEMENT que tout ou partie du raisonnement reste entre ses mains (« ne me donne pas la réponse », « je veux trouver seul », « mets-moi sur la piste sans résoudre »).
  - `joint_reasoning_requested` : l'utilisateur demande EXPLICITEMENT de construire l'analyse avec l'assistant (« analyse avec moi », « réfléchissons ensemble », « construisons ça à deux »).
  - `challenge_requested` : l'utilisateur demande EXPLICITEMENT de tester, critiquer ou contester son raisonnement (« challenge ma thèse », « trouve les failles de mon raisonnement », « joue l'avocat du diable sur ma conclusion »).
  - `unspecified` : aucune préférence explicite sur la forme de l'aide. C'est le cas d'une question ordinaire (« Qu'est-ce que le free cash-flow ? ») et des formules qui décrivent seulement la tâche (« explique-moi », « aide-moi à », « peux-tu », « calcule »). Ce n'est PAS une demande de réponse directe.
- **operations** utiles pour répondre, toutes celles qui se défendent :
  - `retrieve_or_define` : restituer un fait ou définir une notion.
  - `explain_mechanism` : expliquer comment ou pourquoi un mécanisme fonctionne.
  - `apply_procedure` : appliquer une méthode connue à un cas.
  - `calculate` : effectuer un calcul chiffré.
  - `select_relevant_information` : trier, dans un ensemble d'informations, celles qui comptent pour la question.
  - `generate_hypotheses` : produire des explications, scénarios ou causes possibles.
  - `interpret_evidence` : lire et interpréter des chiffres, documents ou faits.
  - `compare` : comparer des notions, entreprises, chiffres ou options.
  - `construct_reasoning` : construire un raisonnement articulé en plusieurs étapes.
  - `form_conclusion` : aboutir à une conclusion ou un jugement.
  - `evaluate_existing_reasoning` : évaluer un raisonnement déjà formulé (thèse, conclusion, argument).
  - `stress_test` : éprouver un raisonnement ou une thèse face à des scénarios adverses.
  - `falsify` : chercher ce qui réfuterait une thèse ou une hypothèse.
  - `synthesize` : rassembler plusieurs éléments en une vue d'ensemble.
- **sujet_statut**, tous ceux qui se défendent ; il porte sur le message entier, à écrire sur la ligne 1 :
  - `resolved` : un sujet principal se dégage
  - `ambiguous` : un sujet existe, mais on ne peut pas dire lequel
  - `composite` : plusieurs demandes indépendantes, sur des sujets distincts
  - `neutral` : aucune des douze compétences
- **sujets_principaux** : **toutes** les compétences qu'un pédagogue pourrait raisonnablement retenir comme sujet central, ou `AUCUNE`.
- **sujets_appui** : autres compétences utiles, sans être le sujet, ou `AUCUNE`. Les sujets s'écrivent sur la ligne 1.

## R01

> Quels faits me montreraient que je me trompe sur Lysandre ?

## R02

> Albrac et Colmette exercent deux activités sans rapport. Peuvent-elles souffrir du même événement ?

## R03

> Si Nacrelle perd un tiers de ses piscines, qu'arrive-t-il à son résultat ?

## R04

> C'est quoi, un fournisseur de rang deux ?

## R05

> Donne-moi directement l'explication, sans me poser de question : pourquoi le bénéfice de Pontarel ne se retrouve-t-il pas en caisse ?

## R06

> Que veut dire actualiser une somme reçue dans dix ans ?
