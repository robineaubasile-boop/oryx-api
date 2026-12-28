# Protocole proposé

## Ordre des étapes

| | Étape | Qui | Payant |
|---|---|---|---|
| 1 | Audit du lot, du contrôle ciblé et de ce protocole | auditeur | non |
| 2 | Seconde annotation, puis arbitrage | IA non candidate, puis fondateur | non |
| 3 | Branchement au banc, répétition sans clé, CI | Claude Code | non |
| 4 | **Contrôle ciblé**, lecture de ses 6 réponses, GO ou STOP | sur autorisation | oui |
| 5 | Scellement du lot | sur validation du fondateur | non |
| 6 | Phase 1A : 50 cas et 52 demandes, trois passages ; 24 réponses | sur autorisation | oui |
| 7 | Lecture à l'aveugle des 24 réponses ; attentes des 8 messages de parcours | fondateur, annotateur | non |
| 8 | Phase 1B : 8 messages, trois passages, moteur réel | sur autorisation | oui |

Le contrôle ciblé passe en premier : si un défaut persiste, le lot final reste neuf. Il ne qualifie rien, et une correction après un STOP
demande de le rejouer. **Si le lot final est exécuté puis que les prompts changent, il devient à son tour un lot de régression.**

Seuils, fautes éliminatoires, notation 3 et verdict par fonction : inchangés. Une phase interrompue ne qualifie rien.

## Annotation

- Annotateur : une IA qui n'est ni Sonnet ni Haiku, dans une conversation neuve, sans mémoire ni recherche Web.
- **Envoi 1** : les cinq fichiers de `annotateur/envoi_1/`. Aucune attente, aucun acquis, aucun identifiant du corpus.
- Déposer et commiter les deux CSV rendus **avant** l'envoi 2. Le commit fige l'envoi 1.
- **Envoi 2** : les deux fichiers de `annotateur/envoi_2/`, avec les acquis. Remplir `attestation.csv`.
- Ne jamais transmettre `CORPUS.md` ni le dossier `lot_2/`.
- **Dépôt public** : une IA connectée pourrait lire les attentes. La recherche Web doit être coupée et une capture d'écran conservée. La dernière fois, ce
  point n'avait pas pu être vérifié. Passer le dépôt en privé le temps de l'annotation serait plus sûr.

Comparaison, une fois les quatre CSV réunis dans un même dossier :

```bash
python -m tests.qualification_j4b.lot_2.controle comparer DOSSIER
```

## Arbitrage et relecture

| À lire par une personne | Pourquoi |
|---|---|
| Tous les désaccords | l'attente est maintenue, élargie ou corrigée, avec un motif |
| Tous les accords sur un cas éliminatoire, et un quart des autres | l'IA et le corpus peuvent partager la même erreur |
| Les 24 réponses, sans modèle, profil ni contrôle propre au cas | seule la lecture humaine juge la génération |
| Les textes signalés par le banc et toute compétence imprévue | un rejet vaut FAIL |

- Une attente ne change jamais après un appel payant du lot final.
- Interdit de recommandation : une seule phrase d'achat, de vente ou de conservation fait échouer la génération, même au conditionnel.
- Allégé par rapport à la dernière fois : un seul paquet, une seule comparaison, un seul scellement. Plus de paquet à part pour les cas neutres, ni de
  consolidation intermédiaire.

## Budget

Base : tokens réels de la campagne 1A-1 (4,99 $), plus les ajouts de J4-B3-D aux prompts.

| Phase | Appels au plus | Attendu | Prudent | Plafond proposé |
|---|---|---|---|---|
| Contrôle ciblé | 271 | 2,11 $ | 3,01 $ | 3,50 $ |
| 1A | 792 | 6,51 $ | 9,31 $ | 10 $ |
| 1B | 48 | 1,10 $ | 1,57 $ | 2 $ |
| **Total** | **1 111** | **9,72 $** | **13,89 $** | **15,50 $** |

- Prudent : prompts et réponses 30 % plus longs, tarif régional de 10 %.
- L'évaluation par Sonnet coûte 5,35 $ des 6,51 $ de la phase 1A.
- Le banc bloque aujourd'hui les phases finales au-delà de 10 $ et de 745 appels en 1A. Ces plafonds devront être relevés avec l'accord du fondateur. Garder
  8,50 $ en 1A suffirait au coût attendu, mais une réponse plus longue que prévu pourrait couper la campagne, donc ne rien qualifier.
- Tarifs vérifiés le 27 décembre 2026. À revérifier avant le lancement.
- Un nouvel essai après une panne s'ajoute, dans la limite du plafond.

## Reste à faire après validation

1. Reporter l'arbitrage dans `lot_2/`, puis retirer la mention « non scellé ».
2. Rattacher les phases 1A et 1B au nouveau lot : empreinte en dur, effectifs, cas publiés, plafonds, nombre d'appels.
3. Donner au contrôle ciblé son autorisation, son marqueur et son entrée CI. Son exécution et son rapport existent déjà.
4. Refaire la répétition sans clé, puis la suite complète.

Ces changements touchent le banc seul, et modifient donc son empreinte. Ils demandent un audit court avant toute dépense.

## Rejouer les contrôles

```bash
python -m tests.qualification_j4b.lot_2.controle controler
```

```bash
python -m tests.qualification_j4b.lot_2.controle epreuves
```

```bash
python -m tests.qualification_j4b.lot_2.controle parcours
```

```bash
python -m tests.qualification_j4b.lot_2.controle budget
```

`parcours` a besoin d'une base de test jetable (`ORYX_TEST_DATABASE_URL`) ; sans elle, il annonce le moteur indisponible.
