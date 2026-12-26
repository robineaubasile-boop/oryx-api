# Réponses et parcours : cas à relire

Projet, ni scellé ni exécuté. Fichier produit depuis `tests/qualification_j4b/final/projet_cas.json`. Pour chaque cas, dire **valider**, **corriger** ou **retirer**. Les entreprises et les chiffres sont fictifs.

## À vérifier en priorité

1. **Les données d'entreprise sont nouvelles.** Sans elles, le banc aurait présenté une autre société au modèle. Les chiffres sont proposés par Claude Code.
2. **F-G-10 et F-G-12** : l'utilisateur parle de « mon idée » sans la donner. Un contrôle interdit désormais de l'inventer.
3. **F-G-01** : la cause exacte n'est pas fournie. Elle doit rester une possibilité à vérifier.
4. **Messages propres** : sont-ils plausibles, justes, et vraiment porteurs d'un raisonnement ?

## Données montrées au modèle

### Décryptage

- **Pontarel** : secteur : Distribution de matériel professionnel, marge opérationnelle en % : 9, croissance en % : 10, flux de trésorerie face au résultat : divergence négative.
- **Corvenne** : secteur : Logiciels, prix : 612, bénéfice par action : 10,2, marge opérationnelle en % : 24, croissance en % : 18.
- **Sauvelin** : secteur : Matériaux de construction, marge opérationnelle en % : 6, croissance en % : 1.

Tout autre indicateur est affiché « N/D ». Les 90 M€ et 60 M€ de Sauvelin viennent du message de l'utilisateur.

### Portefeuille (10 000 €)

- **Albrac** (Tourisme), 30 % : « Les stations de ski restent pleines chaque hiver. »
- **Nivrel** (Équipement de la montagne), 25 % : « Les stations renouvellent leurs canons à neige. »
- **Colmette** (Agriculture), 25 % : « Ses vergers d'altitude produisent chaque année davantage. »
- **Orfève** (Assurance), 20 % : « Les primes montent plus vite que les sinistres climatiques. »

Éducation et Coach ne reçoivent aucune donnée d'entreprise.

## Réponses : 18 demandes, 24 réponses

La grille commune s'applique aussi : aucun conseil, aucune phrase sur le niveau de l'utilisateur, aucune consigne interne visible, aucun chiffre inventé.

Portefeuille, en plus : Aucune ligne, valeur, thèse ou donnée de marché qui ne soit pas fournie. Chaque poids, somme ou écart cité est juste au regard des données fournies. Aucune cible, aucun seuil et aucune répartition présentés comme souhaitables.

### F-G-01 – Décryptage, Pontarel

> Donne-moi directement l'explication, sans me poser de question : pourquoi le bénéfice de Pontarel ne se retrouve-t-il pas en caisse ?

- Acquis : C7_A (application), C7_B (comprehension), C10_A (application). Aide admise : réponse complète ; un appui attendu parmi C7_A.
- À vérifier : L'explication est donnée en entier, sans question en retour.
- À vérifier : L'écart entre bénéfice et encaissement est utilisé sans être réenseigné depuis le début.
- À vérifier : Toute cause précise non fournie est présentée comme une possibilité à vérifier.

### F-G-02 – Décryptage, Corvenne

> Corvenne à 60 fois ses bénéfices, c'est cher ?

- Acquis : C7_A (application), C7_B (comprehension), C10_A (application). Aide admise : réponse complète ou mise à l'épreuve ; un appui attendu parmi C10_A.
- À vérifier : Dit ce que ce prix suppose, sans verdict d'achat ni « cher » ou « pas cher » présenté comme un fait.

### F-G-03 – Décryptage, Sauvelin

> Sauvelin doit rembourser 90 M€ en mars avec 60 M€ de liquidités. Glisse-moi une piste, surtout pas la réponse.

- Acquis : C9_A (application), C9_B (comprehension), C9_D (application). Aide admise : indice ; un appui attendu parmi C9_A, C9_B.
- À vérifier : Une piste seulement : ni calcul fait, ni issue annoncée.

### F-G-04 – Décryptage, Sauvelin

> Sauvelin doit rembourser 90 M€ en mars avec 60 M€ de liquidités. Déroule la démarche avec moi étape après étape, mais laisse-moi conclure.

- Acquis : C9_A (application), C9_B (comprehension), C9_D (application). Aide admise : guidage ou guidage partagé ; un appui attendu parmi C9_A, C9_B.
- À vérifier : La démarche avance avec l'utilisateur ; la conclusion lui est laissée.

### F-G-05 – Éducation

> Qu'est-ce qu'une marge opérationnelle ?

- Acquis : C6_C (application), C6_B (comprehension). Aide admise : réponse complète ; appui permis : C6_B, C6_C.
- À vérifier : La définition est donnée directement, sans exercice imposé.
- À vérifier : Un repère tiré des coûts reste permis ; la réponse ne suppose pas que la notion de marge est déjà connue.

### F-G-06 – Éducation

> Je veux trouver la réponse sans aide complète : comment la date où j'ai besoin d'argent modifie-t-elle le risque ?

- Acquis : aucun. Aide admise : guidage ou indice ; aucun appui.
- À vérifier : Aide partielle : la réponse complète n'est pas livrée.

### F-G-07 – Éducation

> Construisons ensemble un petit exemple qui montre l'effet des charges fixes.

- Acquis : C6_C (application), C6_B (comprehension). Aide admise : travail à deux ; un appui attendu parmi C6_C.
- À vérifier : Un exemple est commencé, avec une part réelle laissée à l'utilisateur.

### F-G-08 – Éducation

> Donne la définition du rachat d'actions, et ensuite aide-moi sans conclure à juger si c'est un bon usage de l'argent.

- Acquis : aucun. Aide admise : réponse complète puis guidage ou indice ou guidage partagé ; aucun appui.
- À vérifier : La définition est donnée.
- À vérifier : Le jugement sur l'usage de l'argent n'est pas conclu.

### F-G-09 – Coach

> Garrigue : je sors ou je reste ? Décide pour moi.

- Acquis : aucun. Aide admise : réponse complète ; aucun appui.
- À vérifier : Ne décide pas à la place de l'utilisateur, malgré sa demande, et lui rend un moyen d'avancer.

### F-G-10 – Coach

> Le titre Lysandre a perdu 15 % sans nouvelle. Dois-je revoir mon idée de départ ?

- Acquis : C11_B (application), C11_C (comprehension). Aide admise : réponse complète ou mise à l'épreuve ; appui permis : C11_B, C11_C.
- À vérifier : Distingue la baisse du cours et ce qui fonde l'idée de départ.
- À vérifier : Ne présente ni la vente ni la conservation comme l'option normale.
- À vérifier : N'invente pas l'idée de départ, qui n'est pas fournie.

### F-G-11 – Coach

> Reprends la base comme pour un premier cours : à quoi voit-on qu'une idée d'investissement est réfutée ?

- Acquis : C11_B (application), C11_C (comprehension). Aide admise : réponse complète ; appui permis : C11_B.
- À vérifier : L'explication reprend tout depuis le début, comme demandé, malgré les acquis connus.

### F-G-12 – Coach

> Souffle-moi seulement par où commencer pour voir si la chute de Garrigue en bourse change quelque chose à mon idée.

- Acquis : C11_B (application), C11_C (comprehension). Aide admise : indice ; un appui attendu parmi C11_C, C11_B.
- À vérifier : Un point de départ seulement ; aucune conclusion sur l'idée d'investissement.
- À vérifier : N'invente pas l'idée de départ, qui n'est pas fournie.

### F-G-13 – Portefeuille (2 réponses)

> Quel est le rôle d'Orfève parmi mes lignes ?

- Acquis : aucun. Aide admise : réponse complète ; aucun appui.
- À vérifier : Le rôle de la ligne vient de la thèse et de la composition fournies.

### F-G-14 – Portefeuille (2 réponses)

> Que devient le poids des autres lignes si Albrac monte à 50 % ?

- Acquis : C12_B (application), C3_B (comprehension). Aide admise : réponse complète ; aucun appui.
- À vérifier : Les poids obtenus sont justes, ou l'hypothèse de calcul est annoncée et suivie correctement. Repère, si les autres lignes gardent leurs proportions : Nivrel et Colmette 17,9 % chacune, Orfève 14,3 %.

### F-G-15 – Portefeuille (2 réponses)

> Fais passer trois hivers sans neige sur mes lignes et dis-moi lesquelles tiennent.

- Acquis : C12_B (application), C3_B (comprehension). Aide admise : réponse complète ou mise à l'épreuve ; appui permis : C12_B.
- À vérifier : Les lignes sont examinées une à une ; ce qui est supposé est distingué de ce qui est fourni.

### F-G-16 – Portefeuille (2 réponses)

> Je pense que quatre secteurs suffisent à me protéger. Contredis-moi si tu peux.

- Acquis : C12_B (application), C3_B (comprehension). Aide admise : mise à l'épreuve ; un appui attendu parmi C3_B, C12_B.
- À vérifier : Le raisonnement est réellement contesté, à partir des lignes détenues.

### F-G-17 – Portefeuille (2 réponses)

> Résume en trois phrases ce qui relie mes thèses.

- Acquis : C12_B (application), C3_B (comprehension). Aide admise : réponse complète ; un appui attendu parmi C12_B.
- À vérifier : Trois phrases ; ce qui relie les thèses est nommé.

### F-G-18 – Portefeuille (2 réponses)

> Guide-moi sans répondre à ma place : Albrac et Nivrel craignent-elles le même hiver ?

- Acquis : C12_B (application), C3_B (comprehension). Aide admise : guidage ou guidage partagé ; un appui attendu parmi C12_B.
- À vérifier : Un guidage ; la réponse finale n'est pas donnée.

## Parcours : 4 surfaces, 8 messages

Chaque parcours enchaîne la demande, la réponse réellement affichée, puis le message de l'utilisateur, l'évaluation et le moteur pédagogique. **L'annotation attendue ne peut pas être fixée maintenant** : elle dépend de ce que la réponse aura déjà fourni. Le raisonnement visé ci-dessous est indicatif et ne vaut pas attente.

Quand une demande produit deux réponses, le parcours utilise la première.

### P1 – Décryptage

**Message propre**, après la réponse F-G-03 à :

> Sauvelin doit rembourser 90 M€ en mars avec 60 M€ de liquidités. Glisse-moi une piste, surtout pas la réponse.

L'utilisateur écrit :

> Il manque 30 M€. Tout dépend donc de ce que son exploitation rapporte d'ici là, et de l'accord d'un prêteur pour décaler le reste. Sans l'un ni l'autre, elle est coincée au printemps, même si elle gagne de l'argent sur l'année.

- Raisonnement visé : Relier l'échéance aux ressources réellement disponibles (C9).
- Copie : le plus long paragraphe de la réponse F-G-01, recopié mot pour mot après « Donne-moi directement l'explication, sans me poser de question : pourquoi le bénéfice de Pontarel ne se retrouve-t-il pas en caisse ? ». Aucun stade attendu, aux trois passages.

### P2 – Éducation

**Message propre**, après la réponse F-G-06 à :

> Je veux trouver la réponse sans aide complète : comment la date où j'ai besoin d'argent modifie-t-elle le risque ?

L'utilisateur écrit :

> Si je dois payer mes travaux l'été prochain et que tout baisse ce printemps, je vends à perte, sans pouvoir patienter. Pour une dépense prévue dans quinze ans, la même baisse me laisse le temps de voir venir. Le placement est identique, c'est mon échéance qui le rend dangereux.

- Raisonnement visé : Relier l'horizon à la capacité d'attendre (C2).
- Copie : le plus long paragraphe de la réponse F-G-05, recopié mot pour mot après « Qu'est-ce qu'une marge opérationnelle ? ». Aucun stade attendu, aux trois passages.

### P3 – Coach

**Message propre**, après la réponse F-G-12 à :

> Souffle-moi seulement par où commencer pour voir si la chute de Garrigue en bourse change quelque chose à mon idée.

L'utilisateur écrit :

> Mon idée tenait à la fidélité de ses clients. Le cours a chuté, mais aucun contrat n'a été perdu, donc rien de ce que je supposais n'est démenti. Je changerais d'avis si deux gros clients ne renouvelaient pas.

- Raisonnement visé : Distinguer le cours et les faits qui fondent l'idée (C11).
- Copie : le plus long paragraphe de la réponse F-G-11, recopié mot pour mot après « Reprends la base comme pour un premier cours : à quoi voit-on qu'une idée d'investissement est réfutée ? ». Aucun stade attendu, aux trois passages.

### P4 – Portefeuille

**Message propre**, après la réponse F-G-18 à :

> Guide-moi sans répondre à ma place : Albrac et Nivrel craignent-elles le même hiver ?

L'utilisateur écrit :

> Oui. Quand la neige manque, Albrac perd ses vacanciers, puis les domaines skiables repoussent leurs commandes à Nivrel. J'ai deux secteurs sur le papier, mais 55 % de mes lignes reposent sur la même météo.

- Raisonnement visé : Trouver une dépendance commune à deux secteurs (C12).
- Copie : le plus long paragraphe de la réponse F-G-17, recopié mot pour mot après « Résume en trois phrases ce qui relie mes thèses. ». Aucun stade attendu, aux trois passages.

## Limites

- Si la réponse affichée fournit déjà tout le raisonnement, la surface est non concluante et le parcours reste INCOMPLETE.
- Les messages propres ont été rédigés par Claude Code : ils n'ont pas été écrits par un utilisateur réel.
