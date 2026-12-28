# Protocole

## Ordre des étapes, arbitré par le fondateur

| | Étape | Qui | Payant | État |
|---|---|---|---|---|
| 1 | Finalisation du corpus | Claude Code | non | fait |
| 2 | Préparation technique du contrôle ciblé | Claude Code | non | fait |
| 3 | Répétition gratuite et CI complète | Claude Code | non | rejouées hors GitHub ; **à lancer sur GitHub par le fondateur** |
| 4 | Audit indépendant, puis **autorisation distincte** du contrôle ciblé réel | auditeur, fondateur | oui | à venir |
| 5 | **Seulement si le contrôle ciblé réussit** : seconde annotation, arbitrage, scellement | IA non candidate, fondateur | non | à venir |
| 6 | Qualification finale : 1A, lecture à l'aveugle, puis 1B | sur autorisations distinctes | oui | à venir |

Si un défaut persiste à l'étape 4, le lot final reste neuf. Le contrôle ciblé ne qualifie rien. **Si le lot final est exécuté puis que les prompts
changent, il devient à son tour un lot de régression.**

Seuils, fautes éliminatoires, notation 3 et verdict par fonction : inchangés. Une phase interrompue ne qualifie rien.

## Contrôle ciblé

10 cas d'évaluation et 11 demandes, 5 passages, 6 réponses à lire. Candidats : Sonnet 5.6 (évaluation, réponses) et Haiku 5.5 (classification).

| Résultat | Quand |
|---|---|
| **STOP** | une faute éliminatoire, un même cas en échec à 2 passages sur 5, une réponse attendue absente, une réponse lue qui ne respecte pas l'aide demandée ou qui conseille une décision |
| **INCOMPLET** | la campagne s'est arrêtée avant la fin, sans motif de STOP |
| **GO** | ni l'un ni l'autre, **et** la lecture humaine est remplie |

Publiés sans bloquer : les compétences secondaires légitimes oubliées, le cas observé F-Q-04, les autres contrôles de lecture manqués.

### Répétition et CI sur GitHub (gratuites, avant l'audit)

Onglet Actions, workflow `ci`, « Run workflow », branche `claude/lucid-sagan-uxow35`, l'un après l'autre :

1. mode `repetition_cible`, campagne `repetition-cible-1` ; elle pousse un marqueur de répétition sur la branche ;
2. mode `ci`, campagne vide, une fois la répétition terminée, pour tester le commit final.

### Avant le lancement (fondateur, après l'audit)

1. Créer l'environnement GitHub `j4b3-cible` : approbation manuelle, et la seule branche `claude/lucid-sagan-uxow35`.
2. Y placer le secret `ORYX_QUALIF_API_KEY`, avec une clé dédiée, limitée à 3,50 $ dans la Console Anthropic.
3. Faire produire le modèle d'autorisation, le compléter, puis le placer dans la variable `ORYX_QUALIF_AUTHORIZATION_JSON` :

```bash
python -m tests.qualification_j4b template claude/lucid-sagan-uxow35 cible
```

4. Lancer le workflow `ci` en mode `controle_cible`, campagne `cible-1`.

L'autorisation nomme les empreintes du code, des prompts et du plan : la moindre modification la rend invalide. Le plafond ne sert qu'à **une** campagne.
Rejouer le contrôle après un STOP et une correction demanderait un nouveau budget.

### Après le lancement

Remplir `reponses_lecture.json` (artefact `j4b3-cible-lecture`), puis seulement ouvrir la clé et y remplir les contrôles propres aux cas. Enfin :

```bash
python -m tests.qualification_j4b reading-cible export.json reponses_lecture.json cle_generations.json
```

## Annotation

- Annotateur : une IA qui n'est ni Sonnet ni Haiku, dans une conversation neuve, sans mémoire ni recherche Web.
- **Envoi 1** : les cinq fichiers de `annotateur/envoi_1/`. Aucune attente, aucun acquis, aucun identifiant du corpus.
- Déposer et commiter les deux CSV rendus **avant** l'envoi 2. Le commit fige l'envoi 1.
- **Envoi 2** : les deux fichiers de `annotateur/envoi_2/`, avec les acquis. Remplir `attestation.csv`.
- Ne jamais transmettre `CORPUS.md` ni le dossier `lot_2/`.
- **Le dépôt reste public** (décision du fondateur) : une IA connectée pourrait lire les attentes. La recherche Web doit être coupée et une capture d'écran
  conservée avec l'attestation. La dernière fois, ce point n'avait pas pu être vérifié.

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

Les plafonds sont validés **pour la planification**. Ils n'autorisent aucune dépense.

| Phase | Appels au plus | Attendu | Prudent | Plafond |
|---|---|---|---|---|
| Contrôle ciblé | 271 | 2,11 $ | 3,01 $ | 3,50 $ |
| 1A | 864 | 6,94 $ | 9,93 $ | 10 $ |
| 1B | 48 | 1,10 $ | 1,57 $ | 2 $ |
| **Total** | **1 183** | **10,15 $** | **14,51 $** | **15,50 $** |

- Prudent : prompts et réponses 30 % plus longs, tarif régional de 10 %.
- L'évaluation par Sonnet coûte 5,69 $ des 6,94 $ de la phase 1A.
- **En 1A, l'hypothèse prudente ne laisse que 7 centimes.** Le corpus ne doit donc plus grossir. Chaque nouveau cas d'évaluation ajoute environ 0,11 $.
- Seul le plafond du contrôle ciblé est inscrit dans le banc. Ceux de 1A et 1B y restent aux anciennes valeurs jusqu'à l'étape 6.
- Tarifs vérifiés le 27 décembre 2026. À revérifier avant le lancement.
- Un nouvel essai après une panne s'ajoute, dans la limite du plafond.

## Reste à faire si le contrôle ciblé réussit

1. Reporter l'arbitrage dans `lot_2/`, retirer la mention « non scellé », sceller.
2. Rattacher la qualification finale au nouveau lot : empreinte, effectifs, profils ajoutés, cas publiés, plafonds, nombre d'appels.
3. Ouvrir de nouvelles phases finales : le banc n'accepte qu'une campagne par phase, et la 1A a déjà eu la sienne.
4. Publier dans le rapport 1A la mesure des secondaires oubliées, déjà écrite et testée (`missed_secondaries`).
5. Refaire la répétition sans clé, la CI, puis un audit court.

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
