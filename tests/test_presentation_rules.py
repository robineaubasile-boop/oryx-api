"""Consignes de présentation des quatre modules : formats de web-v2 autorisés,
aucune contrainte Telegram, aucune contradiction, et RIEN d'autre de modifié."""

import hashlib

import pytest

from core import coach_engine, decryptage_engine, education_engine, portfolio_analysis_engine
from core.authz_f2.portfolio_generation import portfolio_surface
from core.presentation import PRESENTATION_RULES

METHOD = {"method_id": "m", "title": "T", "example_company": "X", "method_content": "CONTENU"}
LENGTH = ("- Vise 200 à 230 mots par message pour rester digeste sur mobile. Un calcul chiffré complet ou un tableau ne "
          "compte pas dans cette limite si la rigueur du calcul l'exige — ne sacrifie jamais l'exactitude d'un calcul pour "
          "respecter un compte de mots.")
SYMBOLS = '- Toujours utiliser les symboles € et % (jamais "euros" ou "pour cent" en toutes lettres).'

PROMPTS = {
    "decrypter": lambda m=METHOD: decryptage_engine.build_system_prompt({"name": "LVMH", "currency": "EUR"}, m),
    "education": lambda m=METHOD: education_engine.build_system_prompt(m),
    "coach": lambda m=METHOD: coach_engine.build_system_prompt("", "", m),
    "portefeuille": lambda m=None: portfolio_surface().build_system(m, "debutant"),
}

# Ce que ce lot écrit, module par module. Tout le reste du prompt est celui de f271777 :
# l'empreinte est celle de l'ANCIEN prompt, privé de ses anciennes lignes de mise en page.
WRITTEN = {
    "decrypter": ["MISE EN FORME :\n", "- Titres ## si 3 sections ou plus\n"],
    "education": ["- Titres ## si la réponse a 3 sections ou plus. Pour 2 sections, flux naturel.\n",
                  "Oryx ci-dessous. Adapte le ton conversationnel\n"],
    "coach": ["- Titres ## uniquement pour une question complexe (voir CADRES DE RÉPONSE).\n", "- Phrases courtes.\n",
              "→ Maximum 3 sections avec un titre ##, choisies parmi : "],
    "portefeuille": [
        "- Dans ce rapport, pas de titre ## : chaque titre de section reste en MAJUSCULES, seul sur sa ligne. La ligne ----- "
        "sert uniquement à séparer deux sections.\n\n",
        "Pour une demande d'analyse, une à trois phrases ou puces par section, ou un tableau court s'il compare plusieurs lignes "
        "du portefeuille. Sections séparées par une ligne -----\n"],
}
UNCHANGED = {
    "decrypter": "a73f6c3d0ce16551952c07a7c72883c8df72aee7c9ed7ce42d3a3472a1cf54a9",
    "education": "53ee9f612723b8d88a12c32246382bfb4f6b4fe3f6d0751a7cb050ddc0c9773c",
    "coach": "a9241326b795bed80971cbbd2164fa6839c3aab1f889e63396da2f7c2caeac96",
    "portefeuille": "449ce9ee7d6705a79d6cc2f4b535a947bb4c68b6adcba5458856ed0ed97b4b09",
}


@pytest.mark.parametrize("module", PROMPTS)
def test_nothing_but_the_layout_lines_has_changed(module):
    rest = PROMPTS[module]()
    for written in [PRESENTATION_RULES + "\n", *WRITTEN[module]]:
        assert rest.count(written) == 1, written
        rest = rest.replace(written, "")
    assert hashlib.sha256(rest.encode()).hexdigest() == UNCHANGED[module]


@pytest.mark.parametrize("module", PROMPTS)
def test_no_telegram_rule_and_no_contradiction_remain(module):
    prompt = PROMPTS[module]()
    for gone in ("Telegram", "TELEGRAM", "Pas de ##", "pas de tableaux", "jamais de tableaux", "sans gras", "reste sobre",
                 "Intertitres en MAJUSCULES", "sections en MAJUSCULES", "dépasse 2 paragraphes"):
        assert gone not in prompt, gone


@pytest.mark.parametrize("module", PROMPTS)
def test_the_founders_decisions_are_stated_once_in_every_module(module):
    prompt = PROMPTS[module]()
    for rule in ("quand l'utilisateur en demande un, ou quand il aide vraiment à comprendre",
                 "un véritable support d'analyse, utilisable tel quel", "sous forme de tableau lorsque c'est pertinent",
                 "De préférence 2 à 4 colonnes pour le mobile ; davantage si l'analyse le demande",
                 "N'invente jamais une donnée financière réelle",
                 "Un exemple pédagogique, une simulation ou une estimation que tes autres règles permettent reste possible",
                 "clairement annoncé comme tel", "toutes tes règles s'appliquent aussi aux titres et aux cellules"):
        assert prompt.count(rule) == 1, rule


def test_the_length_rules_keep_their_words_and_their_scope():
    assert "- 300 à 500 mots maximum\n" in PROMPTS["decrypter"]()
    for module in ("education", "coach"):
        assert LENGTH in PROMPTS[module]()
    assert not any(c.isdigit() and "mots" in line for line in PRESENTATION_RULES.splitlines() for c in line)
    assert all(SYMBOLS in build() for build in PROMPTS.values())


def test_the_historical_portfolio_prompt_keeps_its_own_layout():
    """La route historique est retirée : son prompt ne bouge pas (empreinte : test_portfolio_capture)."""
    historical, report = portfolio_analysis_engine.COMMON_RULES, portfolio_analysis_engine.REPORT_RULES
    removed = [line for line in historical.splitlines() if line not in report.splitlines()]
    assert removed == [line.rstrip("\n") for line in portfolio_analysis_engine._HISTORICAL_LAYOUT]
    assert PRESENTATION_RULES not in portfolio_analysis_engine.build_system_prompt()


def test_the_portfolio_report_still_matches_what_the_interface_splits():
    prompt = PROMPTS["portefeuille"]()
    assert "RÔLES\n-----\nHYPOTHÈSES ET INTERACTIONS\n-----\nÀ RETENIR" in prompt
    assert "ni estimation, ni zéro" in prompt and "sans sections" in prompt
