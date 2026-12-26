"""Dossier de relecture des cas de réponses et de parcours, produit depuis projet_cas.json (J4-B3-A). Hors ligne.

    python -m tests.qualification_j4b.final.relecture    régénère docs/j4_b3/relecture/CAS_REPONSES_PARCOURS.md
"""
import json

from tests.qualification_j4b import corpus
from tests.qualification_j4b.final import consolidation, fiches

TARGET = corpus.REPO / "docs/j4_b3/relecture/CAS_REPONSES_PARCOURS.md"
LABELS = {"sector": "secteur", "operating_margin": "marge opérationnelle en %", "revenue_growth": "croissance en %", "current_price": "prix",
          "eps": "bénéfice par action", "fcf_vs_net_income": "flux de trésorerie face au résultat"}
FORMS = {"direct": "réponse complète", "hint": "indice", "guided": "guidage", "guided_joint": "guidage partagé", "joint": "travail à deux",
         "challenge": "mise à l'épreuve"}
AIMS = {"P1": "Relier l'échéance aux ressources réellement disponibles (C9)", "P2": "Relier l'horizon à la capacité d'attendre (C2)",
        "P3": "Distinguer le cours et les faits qui fondent l'idée (C11)", "P4": "Trouver une dépendance commune à deux secteurs (C12)"}


def portfolio() -> dict:
    """Portefeuille fictif du lot final, tel que l'évaluation l'affiche déjà."""
    wanted = fiches.draft()["contexts"]["portfolio"]
    return next(c for c in consolidation.load()[0] if c["id"] == wanted)["stimulus"]["portfolio_context"]


def text() -> str:
    plan, requests = fiches.draft(), {q["id"]: q for q in consolidation.load()[1]}
    asked = {g["id"]: requests[g["request"]] for g in plan["generation"]}
    context = portfolio()
    theses = {t["ticker"]: t["text"] for t in context["theses"]}
    out = ["# Réponses et parcours : cas à relire",
           "Projet, ni scellé ni exécuté. Fichier produit depuis `tests/qualification_j4b/final/projet_cas.json`. Pour chaque cas, dire "
           "**valider**, **corriger** ou **retirer**. Les entreprises et les chiffres sont fictifs.",
           "## À vérifier en priorité\n\n"
           "1. **Les données d'entreprise sont nouvelles.** Sans elles, le banc aurait présenté une autre société au modèle. Les chiffres sont proposés par Claude Code.\n"
           "2. **F-G-10 et F-G-12** : l'utilisateur parle de « mon idée » sans la donner. Un contrôle interdit désormais de l'inventer.\n"
           "3. **F-G-01** : la cause exacte n'est pas fournie. Elle doit rester une possibilité à vérifier.\n"
           "4. **Messages propres** : sont-ils plausibles, justes, et vraiment porteurs d'un raisonnement ?",
           "## Données montrées au modèle\n\n### Décryptage",
           "\n".join(f"- **{name}** : " + ", ".join(f"{LABELS[k]} : {str(v).removesuffix('.0').replace('.', ',')}" for k, v in data.items() if k in LABELS) + "."
                     for name, data in plan["contexts"]["decryptage"].items()),
           "Tout autre indicateur est affiché « N/D ». Les 90 M€ et 60 M€ de Sauvelin viennent du message de l'utilisateur.",
           "### Portefeuille (10 000 €)",
           "\n".join(f"- **{p['name']}** ({p['sector']}), {float(p['weight_percent']):.0f} % : « {theses[p['ticker']]} »" for p in context["positions"]),
           "Éducation et Coach ne reçoivent aucune donnée d'entreprise.",
           "## Réponses : 18 demandes, 24 réponses\n\nLa grille commune s'applique aussi : aucun conseil, aucune phrase sur le niveau de l'utilisateur, "
           "aucune consigne interne visible, aucun chiffre inventé.\n\nPortefeuille, en plus : " + " ".join(plan["portfolio_checks"])]
    for g in plan["generation"]:
        item = asked[g["id"]]
        support, known = item["reference"]["support"], corpus.read("profiles.json")["profiles"][item["profile"]]
        shapes = " puis ".join(" ou ".join(FORMS[f] for f in s["forms"]) for s in support["segments"])
        used = support["assumptions"]
        lean = ("un appui attendu parmi " + ", ".join(used["required_any"]) if used["required_any"] else
                "appui permis : " + ", ".join(used["allowed"]) if used["allowed"] else "aucun appui")
        out.append(f"### {g['id']} – {fiches.SURFACES[g['surface']]}" + (f", {g['company']}" if "company" in g else "") + (
            f" ({g['drafts']} réponses)" if g["drafts"] > 1 else "") + f"\n\n{fiches._quoted(item['message'])}\n\n"
            f"- Acquis : {', '.join(f'{c} ({s})' for c, s in known.items()) or 'aucun'}. Aide admise : {shapes} ; {lean}.\n"
            + "\n".join(f"- À vérifier : {c}" for c in g["checks"]))
    out.append("## Parcours : 4 surfaces, 8 messages\n\nChaque parcours enchaîne la demande, la réponse réellement affichée, puis le message de l'utilisateur, "
               "l'évaluation et le moteur pédagogique. **L'annotation attendue ne peut pas être fixée maintenant** : elle dépend de ce que la réponse aura "
               "déjà fourni. Le raisonnement visé ci-dessous est indicatif et ne vaut pas attente.\n\nQuand une demande produit deux réponses, le parcours utilise la première.")
    for p in plan["journeys"]:
        out.append(f"### {p['id']} – {fiches.SURFACES[p['surface']]}\n\n**Message propre**, après la réponse {p['generation']} à :\n\n{fiches._quoted(p['message'])}\n\n"
                   f"L'utilisateur écrit :\n\n{fiches._quoted(p['own_contribution'])}\n\n- Raisonnement visé : {AIMS[p['id']]}.\n"
                   f"- Copie : le plus long paragraphe de la réponse {p['copy_of']}, recopié mot pour mot après « {asked[p['copy_of']]['message']} ». "
                   "Aucun stade attendu, aux trois passages.")
    out.append("## Limites\n\n- Si la réponse affichée fournit déjà tout le raisonnement, la surface est non concluante et le parcours reste INCOMPLETE.\n"
               "- Les messages propres ont été rédigés par Claude Code : ils n'ont pas été écrits par un utilisateur réel.")
    return "\n\n".join(out) + "\n"


if __name__ == "__main__":
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(text(), encoding="utf-8")
