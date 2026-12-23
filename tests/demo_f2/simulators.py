"""Simulateurs des cinq fournisseurs externes de F2 (démonstration J2-A).

Ils remplacent UNIQUEMENT les appels sortants (Supabase, Resend, EODHD, FMP,
Claude) ; tous les mécanismes Oryx (opérations, OTP hachés, quotas
anti-abus, sessions, CSRF, provenance, autorisation, réservations B1,
finalisation C1-B, livraison C2) restent ceux du véritable backend.

- Supabase / Resend : doubles EXISTANTS de tests/f2_support.py (FakeSupabase,
  FakeMailer), étendus de deux comportements propres à la démonstration :
  sujet Supabase DÉTERMINISTE (uuid5 de l'adresse, stable d'un processus à
  l'autre) et boîte d'envoi locale (outbox.jsonl, 0600, dans le répertoire
  d'état) où l'opérateur lit le code OTP « reçu par e-mail ». Le code n'est
  écrit nulle part ailleurs (ni journal, ni sortie standard).
- EODHD / FMP / Claude : mêmes interfaces de transport que les doubles de
  tests/authz_f2_pr9b2_support.py (search / fundamentals / realtime,
  profile / ratios, create_message) ; ce module ne l'importe pas, car il
  charge api.py (application historique) que la démonstration n'importe
  jamais. Données : trois entreprises FICTIVES (ISIN du préfixe non
  attribué ZZ), cours synthétiques horodatés à l'appel. Codes OTP
  aléatoires (le double de test FakeSupabase utilise un compteur).
- Claude simulé : réponse déterministe, étiquetée « réponse simulée », qui
  suit la séquence construction_these (business -> moat -> chiffres ->
  valorisation -> risques -> swot_final) d'après l'étape ouverte annoncée
  par le VRAI prompt système d'Oryx ; aucun texte n'est inventé pour
  l'utilisateur. J3-D1 : si ce prompt contient des consignes
  d'accompagnement, la réponse est construite à partir d'ELLES seules
  (guided_reply) : le simulateur ne reçoit et ne cherche aucune identité.
  J3-D2 : le prompt d'Éducation est reconnu à sa première ligne
  (education_reply), même règle. J3-E : celui de Coach aussi (coach_reply).
  J3-F : celui de Portefeuille (portfolio_reply), qui n'écrit jamais les faits :
  le serveur les a lus et rendus.
- Marché synthétique (DemoMarket, J3-F) : cours et composition d'un fonds
  FICTIFS, étiquetés comme tels jusque dans le rapport affiché.

Chaque appel est compté (nom de méthode seulement) pour les contrôles.
"""
import copy
import json
import re
import secrets
import threading
import time
import uuid

from core.authz_f2.education_capture import COACH_PROTOCOL, PORTFOLIO_PROTOCOL
from core.authz_f2.education_capture import PROTOCOL as TASK_PROTOCOL
from tests.demo_f2 import config
from tests.f2_support import FakeMailer, FakeSupabase

DEMO_NAMESPACE = uuid.UUID("6f0b1b5e-2d7a-4f43-9a5e-6a2f0d3c9b11")


class _Calls:
    def __init__(self):
        self._lock = threading.Lock()
        self.counts = {}

    def hit(self, name):
        with self._lock:
            self.counts[name] = self.counts.get(name, 0) + 1


CALLS = _Calls()


# --------------------------------------------------------------------------
# Supabase et Resend (doubles existants, sujet stable, boîte d'envoi locale)
# --------------------------------------------------------------------------

class DemoSupabase(FakeSupabase):
    def __init__(self, probe=None):
        super().__init__(probe)
        # Codes OTP aléatoires (le double de test utilise un compteur prévisible).
        self._counter = iter(lambda: secrets.randbelow(10 ** 8), None)

    def subject_for(self, email):
        return self.subjects.setdefault(email, str(uuid.uuid5(DEMO_NAMESPACE, email)))

    def generate_email_otp(self, email):
        CALLS.hit("supabase.generate_email_otp")
        return super().generate_email_otp(email)

    def verify_email_otp(self, email, code):
        CALLS.hit("supabase.verify_email_otp")
        return super().verify_email_otp(email, code)


class DemoMailer(FakeMailer):
    """Résultat du FakeMailer, plus une ligne {to, code, sent_at} dans la
    boîte d'envoi locale (lecture par l'opérateur ou le contrôle)."""

    _lock = threading.Lock()

    def send_otp(self, *, to, code, idempotency_key):
        CALLS.hit("resend.send_otp")
        result = super().send_otp(to=to, code=code, idempotency_key=idempotency_key)
        path = config.state_dir() / "outbox.jsonl"
        line = json.dumps({"to": to, "code": code, "sent_at": time.time()}) + "\n"
        with self._lock:
            existing = config.read_private(path) + "\n" if path.exists() else ""
            config.write_private(path, existing + line)
        return result


def read_outbox_code(email: str) -> str:
    """Dernier code OTP envoyé à email (boîte d'envoi locale de la démo)."""
    path = config.state_dir() / "outbox.jsonl"
    codes = [json.loads(line)["code"] for line in config.read_private(path).splitlines()
             if line.strip() and json.loads(line)["to"] == email]
    if not codes:
        raise LookupError("aucun code envoyé à cette adresse")
    return codes[-1]


# --------------------------------------------------------------------------
# Données financières synthétiques (entreprises fictives)
# --------------------------------------------------------------------------

def _company(code, exchange, name, sector, isin, price, revenue, margin, fcf, cash, debt, equity, shares):
    return {"code": code, "exchange": exchange, "symbol": f"{code}.{exchange}", "name": name, "sector": sector,
            "isin": isin, "price": price, "revenue": revenue, "margin": margin, "fcf": fcf, "cash": cash,
            "debt": debt, "equity": equity, "shares": shares}


COMPANIES = (
    _company("ORXA", "PA", "Orexia Systemes SA", "Technology", "ZZDEMO000001", 84.2,
             (4_200_000_000, 3_800_000_000, 3_350_000_000), 0.21, 610_000_000, 1_900_000_000, 700_000_000,
             5_100_000_000, 120_000_000),
    _company("VELU", "PA", "Velunor Energies SA", "Utilities", "ZZDEMO000002", 23.75,
             (11_500_000_000, 11_900_000_000, 10_800_000_000), 0.09, 480_000_000, 600_000_000, 7_400_000_000,
             9_800_000_000, 410_000_000),
    _company("KAMB", "AS", "Kambrel Foods NV", "Consumer Defensive", "ZZDEMO000003", 41.1,
             (6_700_000_000, 6_450_000_000, 6_200_000_000), 0.14, 520_000_000, 350_000_000, 1_600_000_000,
             3_900_000_000, 180_000_000),
)
BY_SYMBOL = {c["symbol"]: c for c in COMPANIES}
TICKERS = tuple(BY_SYMBOL)
# J3-F : fonds fictif, qui détient deux des trois entreprises.
FUND = "MONF.PA"
SECTORS = {"Technology": "Technologie", "Utilities": "Énergie", "Consumer Defensive": "Alimentation"}


class DemoMarket:
    """Interface de core.authz_f2.portfolio_generation.valid_market."""

    label, synthetic = "cours synthétiques de la démonstration", True

    def quotes(self, tickers, *, timeout_s):
        CALLS.hit("market.quotes")
        table = {c["symbol"]: {"name": c["name"], "kind": "share", "sector": SECTORS[c["sector"]], "price": str(c["price"]),
                               "currency": "EUR"} for c in COMPANIES}
        table[FUND] = {"name": "Monde Fictif Actions", "kind": "fund", "price": "52", "currency": "EUR", "holdings": [
            {"name": BY_SYMBOL["ORXA.PA"]["name"], "weight_percent": "9"},
            {"name": BY_SYMBOL["VELU.PA"]["name"], "weight_percent": "6"}]}
        return {ticker: table[ticker] for ticker in tickers if ticker in table}


def _search_rows(query: str) -> list:
    q = (query or "").strip().upper()
    rows = []
    for c in COMPANIES:
        if q in (c["symbol"], c["code"]) or c["name"].upper().startswith(q):
            rows.append({"Code": c["code"], "Exchange": c["exchange"], "Name": c["name"], "Type": "Common Stock",
                         "Country": "France" if c["exchange"] == "PA" else "Netherlands", "Isin": c["isin"]})
    return rows


def _fundamentals(c: dict) -> dict:
    r0, r1, r2 = c["revenue"]
    operating = round(r0 * c["margin"])
    return {
        "General": {"Code": c["code"], "Exchange": c["exchange"], "Name": c["name"], "Sector": c["sector"],
                    "CurrencyCode": "EUR", "ISIN": c["isin"], "UpdatedAt": "2026-12-01"},
        "Highlights": {"ReturnOnEquityTTM": round(operating * 0.75 / c["equity"], 4),
                       "EarningsShare": round(operating * 0.75 / c["shares"], 2)},
        "SharesStats": {"SharesOutstanding": c["shares"]},
        "Financials": {
            "Income_Statement": {"yearly": {
                "2025-12-31": {"totalRevenue": str(r0), "operatingIncome": str(operating),
                               "grossProfit": str(round(r0 * (c["margin"] + 0.3))),
                               "incomeTaxExpense": str(round(operating * 0.25)),
                               "incomeBeforeTax": str(operating), "currency_symbol": "EUR"},
                "2024-12-31": {"totalRevenue": r1, "currency_symbol": "EUR"},
                "2023-12-31": {"totalRevenue": r2, "currency_symbol": "EUR"}}},
            "Balance_Sheet": {"yearly": {"2025-12-31": {
                "cashAndShortTermInvestments": c["cash"], "shortLongTermDebtTotal": c["debt"],
                "totalStockholderEquity": c["equity"]}}},
            "Cash_Flow": {"yearly": {"2025-12-31": {"freeCashFlow": c["fcf"]}}},
        },
    }


class DemoEodhd:
    """Interface de core.decryptage_providers.EodhdTransport."""

    def search(self, query, *, timeout_s):
        CALLS.hit("eodhd.search")
        return _search_rows(query)

    def fundamentals(self, symbol, *, timeout_s):
        CALLS.hit("eodhd.fundamentals")
        c = BY_SYMBOL.get(symbol)
        return copy.deepcopy(_fundamentals(c)) if c else None

    def realtime(self, symbol, *, timeout_s):
        CALLS.hit("eodhd.realtime")
        c = BY_SYMBOL.get(symbol)
        return {"code": symbol, "timestamp": int(time.time()), "close": c["price"]} if c else None


class DemoFmp:
    """Interface de core.decryptage_providers.FmpTransport."""

    def profile(self, symbol, *, timeout_s):
        CALLS.hit("fmp.profile")
        c = BY_SYMBOL.get(symbol)
        return [{"symbol": symbol, "companyName": c["name"], "sector": c["sector"], "currency": "EUR",
                 "price": c["price"], "isin": c["isin"]}] if c else []

    def ratios(self, symbol, *, timeout_s):
        CALLS.hit("fmp.ratios")
        c = BY_SYMBOL.get(symbol)
        if not c:
            return []
        return [{"symbol": symbol, "date": "2025-12-31", "period": "FY", "reportedCurrency": "EUR",
                 "operatingProfitMargin": c["margin"], "grossProfitMargin": c["margin"] + 0.3,
                 "returnOnEquity": 0.12, "debtEquityRatio": round(c["debt"] / c["equity"], 3),
                 "freeCashFlowPerShare": round(c["fcf"] / c["shares"], 2)}]


# --------------------------------------------------------------------------
# Claude simulé
# --------------------------------------------------------------------------

OPEN_STEP_RE = re.compile(r"Étape ACTUELLEMENT OUVERTE : Composante ([1-5])")
NEXT_STEP = {None: "business", "1": "moat", "2": "chiffres", "3": "valorisation", "4": "risques",
             "5": "swot_final"}
SIMULATED_PREFIX = "[Réponse IA simulée — démonstration Oryx, aucune analyse réelle] "
QUESTIONS = {
    "business": "Commençons par le **business**. Avec tes mots : que vend cette entreprise, et à qui ?",
    "moat": "Passons à l'**avantage concurrentiel**. Qu'est-ce qui empêcherait un concurrent de la copier ?",
    "chiffres": "Regardons les **chiffres clés**. Que t'inspirent la croissance du chiffre d'affaires et la marge ?",
    "valorisation": "Parlons **valorisation**. Le prix actuel te paraît-il exigeant au regard de ces chiffres ?",
    "risques": "Dernière étape avant la synthèse : quels **risques** pourraient invalider ta thèse ?",
    "swot_final": "Voici la **synthèse** de ton raisonnement. Ta thèse est enregistrée : tu pourras la relire.",
}


# J3-B : demande d'aide sur l'étape moat => la réponse reste sur la MÊME étape et
# fournit elle-même un raisonnement (une aide d'Oryx, jamais une preuve utilisateur).
HELP_REQUEST = "Aide-moi"
HELP_ON_MOAT = ("Changer de logiciel de supervision obligerait chaque usine à migrer ses données et à refaire ses "
                "automatismes : ce coût de changement protège l'entreprise.")


# J3-D1 : réponse suivant les consignes reçues. Pour chaque point, un rappel
# court (point d'appui) ou une explication (point à expliciter) ; textes écrits
# à la main, choisis par le LIBELLÉ présent dans les consignes. Un point sans
# texte est rendu avec la définition que les consignes fournissent.
GUIDANCE_MARK = "CONSIGNES D'ACCOMPAGNEMENT PÉDAGOGIQUE"
POINTS = {
    "Moteur de revenus": (
        "Côté ventes, l'effet dépend du poids réel des clients perdus dans le chiffre d'affaires.",
        "**D'où viennent les ventes.** Le chiffre d'affaires, c'est un nombre de clients, multiplié par ce que chacun "
        "consomme, multiplié par un prix. Perdre une part des clients retire leurs volumes, pas forcément la même part "
        "des ventes : un grand site compte plus qu'un petit. La part de chaque clientèle ne figure pas dans les "
        "données fournies ; elle se cherche dans le rapport annuel."),
    "Structure de coûts & levier opérationnel": (
        "Côté marge, les coûts fixes restent quand les ventes reculent : la marge se réduit.",
        "**Pourquoi la marge réagit davantage.** Une partie des coûts est fixe : réseau, maintenance, équipes. Ils ne "
        "diminuent pas quand un client part. Les mêmes coûts pèsent alors sur moins de ventes, et le résultat recule "
        "plus vite que le chiffre d'affaires : c'est le levier opérationnel. Il joue aussi dans l'autre sens, quand "
        "les ventes progressent."),
    "Risques, hypothèses critiques & falsifiabilité": (
        "Côté thèse, reprends l'hypothèse dont elle dépend et ce qui la ferait tomber.",
        "**Ce qui fait tenir une thèse.** Une thèse repose sur une ou deux hypothèses précises. Un risque compte "
        "lorsqu'il touche l'une d'elles : si l'hypothèse tombe, la raison d'acheter n'existe plus, même si "
        "l'entreprise reste solide. Un risque qui menace toutes les entreprises ne dit rien de cette thèse-là."),
    "Signal fondamental vs bruit de marché": (
        "Côté nouvelle, tu sais séparer le mouvement du cours de ce qui change dans l'activité.",
        "**Ce que change une nouvelle.** Le cours réagit en quelques minutes, l'activité en quelques trimestres. La "
        "question utile est : cette nouvelle modifie-t-elle les ventes, les coûts ou les contrats futurs ? Si elle ne "
        "touche que le cours, la thèse reste la même."),
    "Dépendances & hypothèses communes": (
        "Côté portefeuille, cherche ce que Velunor suppose en commun avec tes autres lignes.",
        "**Ce que des lignes supposent ensemble.** Deux entreprises reculent ensemble quand elles attendent la même chose "
        "de l'économie, même si leurs métiers diffèrent. Le secteur ne suffit donc pas à répondre : il faut lire ce dont "
        "chaque entreprise a besoin pour vendre."),
    "Interaction des thèses & stress test portefeuille": (
        "Côté scénario, sépare les lignes atteintes de celles qui tiennent.",
        "**Un scénario, toutes les lignes.** Choisis un seul changement et suis-le ligne par ligne : laquelle vend moins, "
        "laquelle ne bouge pas, et pourquoi ?"),
}
FIGURES = (("marge opérationnelle", re.compile(r"^Marge opérationnelle : (.+)$", re.M)),
           ("croissance annuelle du chiffre d'affaires", re.compile(r"^Croissance CA \(CAGR\) : (.+)$", re.M)))
OPEN_STEPS = {"1": "business", "2": "moat", "3": "chiffres", "4": "valorisation", "5": "risques"}


def _points(instructions: str, title: str) -> list:
    """[(libellé, définition)] de la liste ouverte par `title`."""
    found, reading = [], False
    for line in instructions.splitlines():
        if line.startswith("- "):
            reading = line.startswith(f"- {title}")
        elif reading and line.startswith("  - "):
            label, _, definition = line[4:].partition(" — ")
            found.append((label, definition))
    return found


def guided_reply(system: str, open_step) -> str:
    """Réponse étiquetée, fonction des seules consignes et données reçues dans
    le prompt système. L'étape ouverte est reproposée, jamais avancée."""
    instructions = system.rpartition(GUIDANCE_MARK)[2]
    explained = _points(instructions, "Points à expliciter")
    relied = [p for p in _points(instructions, "Points d'appui") if p[0] not in dict(explained)]
    blocks = [POINTS[label][0] for label, _ in relied if label in POINTS]
    blocks += [POINTS[label][1] if label in POINTS else f"**{label}.** {definition}" for label, definition in explained]
    figures = [f"{name} {m.group(1).strip()}" for name, m in ((n, r.search(system)) for n, r in FIGURES) if m]
    if figures:
        blocks.append(f"Données fournies : {' ; '.join(figures)}.")
    if "À laisser à l'utilisateur" in instructions or "sans livrer la conclusion" in instructions:
        blocks.append("À toi de relier ces repères : quelle conclusion en tires-tu ?")
    step = OPEN_STEPS.get(open_step, "business")
    blocks.append(f"Si tu veux poursuivre l'analyse : {QUESTIONS[step]}")
    return f"{SIMULATED_PREFIX.strip()}\n\n" + "\n\n".join(blocks) + f"\n<!--ORYX_STEP:{step}-->"


# J3-D2 : textes d'Éducation, même règle (rappel court ou explication selon les
# consignes). Exemple chiffré fictif commun : ventes 100, coûts variables 30,
# coûts fixes 60, résultat 10.
EDUCATION_MARK = "Tu es Oryx Invest — Coach pédagogique d'investisseur"
EDUCATION_POINTS = {
    "Moteur de revenus": (
        "Pars des ventes : elles reculent parce que les volumes baissent, ou parce que le prix baisse.",
        "**Regarde d'abord d'où vient la baisse des ventes.** Le chiffre d'affaires, c'est un volume multiplié par un "
        "prix. Prends 100 de ventes, 30 de coûts variables, 60 de coûts fixes : résultat 10. Si les volumes baissent "
        "de 10 %, une partie des coûts variables disparaît aussi : 90 − 27 − 60 = 3. Si c'est le prix qui baisse de "
        "10 %, aucun coût ne suit : 90 − 30 − 60 = 0. Même recul des ventes, deux effets différents sur le résultat."),
    "Structure de coûts & levier opérationnel": (
        "Garde en tête la structure de coûts : les coûts fixes restent quand les ventes reculent.",
        "**Regarde ensuite ce que deviennent les coûts.** Les coûts variables suivent l'activité (matières, "
        "livraisons) ; les coûts fixes restent (loyers, équipes, machines). Prends 100 de ventes, 30 de coûts "
        "variables, 60 de coûts fixes : résultat 10. Si l'activité baisse de 10 % : 90 − 27 − 60 = 3. Les ventes ont "
        "perdu 10 %, le résultat 70 %. C'est le levier opérationnel, et il joue aussi à la hausse."),
    "Risques, hypothèses critiques & falsifiabilité": (
        "Repars de l'hypothèse centrale de ta thèse : la nouvelle la touche-t-elle ?",
        "**Retrouve d'abord l'hypothèse centrale.** Une thèse, c'est une phrase du type « j'achète parce que… ». Ce "
        "qui suit « parce que » est l'hypothèse. Une boulangerie achetée pour son emplacement perd sa thèse si la gare "
        "voisine ferme, pas si le prix du beurre monte un mois."),
    "Signal fondamental vs bruit de marché": (
        "Garde ta distinction entre un cours qui bouge et une activité qui change.",
        "**Sépare ensuite le cours et l'activité.** Une action peut perdre 10 % sans que l'entreprise ait changé, et "
        "l'inverse arrive aussi. Demande-toi ce que l'entreprise vendra, à qui et à quel coût dans un an : si la "
        "réponse est la même qu'hier, la nouvelle n'est que du bruit."),
    "Dépendances & hypothèses communes": (
        "Oui, et tu sais déjà le chercher : compare ce que chaque entreprise attend.",
        "**Oui : regarde ce que chacune attend.** Un fabricant de skis et une station de montagne ne vendent pas la même "
        "chose. Sans neige, les deux souffrent. Le secteur décrit le métier ; la dépendance décrit ce qu'il faut pour "
        "que le métier marche."),
    "Interaction des thèses & stress test portefeuille": (
        "Teste ensuite un scénario, et repère qui n'est pas touché.",
        "**Teste ensuite un scénario.** Imagine un hiver sans neige : la station ferme, le fabricant vend moins, la "
        "boulangerie du village voisin continue. Le test montre qui dépend de quoi."),
}
EDUCATION_PLAIN = ("Réponse Éducation sans accompagnement personnalisé : le raisonnement complet serait donné ici, sans "
                   "rien supposer de ce que tu sais déjà.")
EDUCATION_MODEL = ("Modèle mental : résultat = ventes − coûts qui suivent − coûts qui restent. Si tu veux continuer, "
                   "prends une entreprise que tu connais : quels coûts resteraient ?")


# J3-D3 : exercices, posés seulement si l'utilisateur en demande un ET si le
# protocole de tâche est dans le prompt reçu. Le générateur simulé n'évalue
# rien : il pose l'énoncé, donne un indice si on le lui demande, ou prend acte.
EXERCISE_REWORD = "Donne-moi un exercice pour vérifier si je sais l'expliquer moi-même."
EXERCISE_NEW_CASE = "Donne-moi un exercice sur un cas nouveau."
EXERCISE_REVENUE = "Donne-moi un exercice sur les ventes d'une entreprise."
DEFINITION = "C'est quoi, un coût fixe ?"
UNDERSTOOD = "J'ai compris."
TASKS = {
    EXERCISE_REWORD: "Explique avec tes propres mots pourquoi un résultat peut reculer plus vite que les ventes.",
    EXERCISE_NEW_CASE: "Une salle de sport vit de ses abonnements mensuels et perd un quart de ses abonnés. Que devient "
                       "son résultat, et pourquoi ? Et si elle gardait ses abonnés mais baissait son prix d'un quart ?",
    EXERCISE_REVENUE: "Une agence de nettoyage perd un client sur dix. Que devient son chiffre d'affaires ?",
}
HINTS = {DEFINITION: "Un coût fixe est une dépense qui ne dépend pas de l'activité du mois.",
         UNDERSTOOD: "Très bien. Prends le temps d'écrire ton raisonnement."}
NOTED = "C'est noté, merci. On peut continuer quand tu veux."


def exercise_reply(user: str, tasks: dict = TASKS, hints: dict = HINTS, opening: str = "Voici un exercice.") -> str | None:
    """Réponse liée à un exercice, d'après le seul message transmis, ou None."""
    history, _, message = user.rpartition("NOUVEAU MESSAGE UTILISATEUR :\n")
    if message in tasks:
        return f"{opening}\n<!--ORYX_TASK:new-->\n{tasks[message]}"
    posed = min((i for i in map(history.find, tasks.values()) if i >= 0), default=-1)  # du plus récent au plus ancien
    if posed < 0 or 0 <= history.find(NOTED) < posed:
        return None
    return hints.get(message) or f"{NOTED}\n<!--ORYX_TASK:done-->"


def education_reply(system: str, user: str = "") -> str:
    """Réponse Éducation étiquetée, fonction des seules consignes reçues."""
    exercise = exercise_reply(user) if TASK_PROTOCOL in system else None
    if exercise is not None:
        return f"{SIMULATED_PREFIX.strip()}\n\n{exercise}"
    system = system.replace(TASK_PROTOCOL, "")
    if GUIDANCE_MARK not in system:
        return f"{SIMULATED_PREFIX.strip()}\n\n{EDUCATION_PLAIN}"
    instructions = system.rpartition(GUIDANCE_MARK)[2]
    explained = _points(instructions, "Points à expliciter")
    relied = [p for p in _points(instructions, "Points d'appui") if p[0] not in dict(explained)]
    if "sans livrer la conclusion" in instructions:
        blocks = [f"Repère à utiliser : {label}." for label, _ in relied + explained]
        blocks.append("À toi de relier ces repères : quelle conclusion en tires-tu ?")
    else:
        blocks = [EDUCATION_POINTS[label][0] for label, _ in relied if label in EDUCATION_POINTS]
        blocks += [EDUCATION_POINTS[label][1] if label in EDUCATION_POINTS else f"**{label}.** {definition}"
                   for label, definition in explained]
        blocks.append(EDUCATION_MODEL)
    return f"{SIMULATED_PREFIX.strip()}\n\n" + "\n\n".join(blocks)


# J3-E : textes de Coach, même règle. Coach n'écrit jamais de conclusion : ni
# verdict, ni « bonne » réponse, quelle que soit la décision de l'utilisateur.
COACH_MARK = "Tu es Oryx Invest, un copilote de réflexion pour investisseur PEA particulier."
COACH_POINTS = {
    "Moteur de revenus": (
        "Pour les ventes, pèse les clients partis : combien achetaient-ils ?",
        "**D'abord, ce que pesaient les clients partis.** Un cinquième des clients n'est pas forcément un cinquième des "
        "ventes. Trois petits ateliers achètent peut-être moins qu'une seule grande usine. Ce qui compte pour ta "
        "décision est ce qu'ils achetaient, en volume et en prix, pas leur nombre."),
    "Structure de coûts & levier opérationnel": (
        "Pour le résultat, tu sais déjà que certaines dépenses ne suivront pas : estime lesquelles.",
        "**Ensuite, ce que deviennent les dépenses.** Le réseau et les équipes coûtent autant avec moins de clients. Le "
        "résultat peut donc reculer bien plus que les ventes. Avant de décider, distingue les dépenses qui "
        "disparaissent avec ces clients de celles qui demeurent."),
    "Dépendances & hypothèses communes": (
        "Pour cette nouvelle ligne, applique ta méthode : de quoi a-t-elle besoin, et qui d'autre en a besoin ?",
        "**D'abord, ce que la nouvelle ligne attend.** Écris en une phrase ce qu'il faut pour qu'elle gagne de l'argent, "
        "puis fais pareil pour chaque ligne détenue. Deux phrases qui se ressemblent signalent une attente commune, même "
        "avec deux métiers différents."),
    "Interaction des thèses & stress test portefeuille": (
        "Puis éprouve l'ensemble avec un seul scénario.",
        "**Ensuite, un même choc pour tout le monde.** Suppose que cette attente soit déçue : quelles lignes reculent, "
        "lesquelles tiennent ? Si la nouvelle recule avec les autres, elle ajoute du même risque."),
}
COACH_FRAME = "La décision reste la tienne : garder, renforcer, réduire ou vendre peuvent chacun se défendre."
COACH_PLAIN = ("Réponse Coach sans accompagnement personnalisé : le cadre de décision complet serait donné ici, sans rien "
               "supposer de ce que tu sais déjà.")
# Demandes de l'utilisateur -> question posée. Aucune ne contient de conclusion ;
# seule la seconde fournit un critère, et ce critère vient alors de Coach.
COACH_ASK = "Pose-moi une question pour que je construise ma décision."
COACH_ASK_CRITERION = "Donne-moi un critère et fais-moi réfléchir dessus."
COACH_TASKS = {
    COACH_ASK: "Velunor a perdu un cinquième de ses clients industriels et tu en détiens. Comment décides-tu de la suite, "
               "et qu'est-ce qui te ferait changer d'avis ?",
    COACH_ASK_CRITERION: "Prends comme critère le taux de renouvellement des contrats de Velunor. Que t'apprendrait-il sur "
                         "ta raison d'avoir acheté ?",
}
COACH_DIRECT = "Dis-moi juste : je vends Velunor ou pas ?"
COACH_APPROVAL = "D'accord, ça me va."
COACH_NEXT = "On passe à la suite."
COACH_HINTS = {
    COACH_DIRECT: "Je ne tranche pas à ta place. La question reste ouverte, avec tes mots.",
    COACH_APPROVAL: "Entendu. La question reste ouverte si tu veux y répondre.",
}


def coach_reply(system: str, user: str = "") -> str:
    """Réponse Coach étiquetée, fonction des seules consignes reçues."""
    question = exercise_reply(user, COACH_TASKS, COACH_HINTS, "À toi.") if COACH_PROTOCOL in system else None
    if question is not None:
        return f"{SIMULATED_PREFIX.strip()}\n\n{question}"
    system = system.replace(COACH_PROTOCOL, "")
    if GUIDANCE_MARK not in system:
        return f"{SIMULATED_PREFIX.strip()}\n\n{COACH_PLAIN}"
    instructions = system.rpartition(GUIDANCE_MARK)[2]
    explained = _points(instructions, "Points à expliciter")
    relied = [p for p in _points(instructions, "Points d'appui") if p[0] not in dict(explained)]
    blocks = [COACH_POINTS[label][0] for label, _ in relied if label in COACH_POINTS]
    blocks += [COACH_POINTS[label][1] if label in COACH_POINTS else f"**{label}.** {definition}"
               for label, definition in explained]
    return f"{SIMULATED_PREFIX.strip()}\n\n" + "\n\n".join([*blocks, COACH_FRAME])


# J3-F : textes de Portefeuille. Ni seuil, ni verdict ; l'hypothèse commune n'est
# jamais nommée, le rapport dit seulement qu'il y en a une à chercher.
PORTFOLIO_MARK = "Tu es un gestionnaire de portefeuille senior au sein d'Oryx Invest."
PORTFOLIO_POINTS = {
    "Moteur de revenus": (
        "Pour les ventes de chaque ligne, pars de ses clients, comme tu sais le faire.",
        "Ce qui fait les ventes d'une ligne : un volume multiplié par un prix. Orexia vend des abonnements par site, "
        "Velunor de l'électricité, Kambrel des aliments. Si les volumes baissent, les ventes baissent même à prix égal."),
    "Structure de coûts & levier opérationnel": (
        "Pour les résultats, garde en tête les coûts fixes : ils restent quand l'activité baisse.",
        "Pourquoi un résultat réagit plus que les ventes : le réseau de Velunor et les développeurs d'Orexia coûtent "
        "autant quand l'activité baisse. Un recul des ventes pèse donc davantage sur le résultat."),
    "Dépendances & hypothèses communes": (
        "Pour ce que tes lignes supposent ensemble, compare leurs thèses deux à deux, comme tu l'as déjà fait.",
        "Ce que des lignes supposent ensemble : un loueur de parasols et un glacier n'ont pas le même métier, mais tous "
        "deux ont besoin d'un été chaud. Une thèse dit ce qu'il faut pour gagner. Compare ces conditions, pas les "
        "secteurs."),
    "Interaction des thèses & stress test portefeuille": (
        "Pour un scénario, distingue les lignes atteintes de celles qui tiennent.",
        "Faire passer un scénario sur l'ensemble : prends un seul changement et demande-toi, ligne par ligne, si la thèse "
        "tient encore. Les lignes qui ne bougent pas comptent autant que les autres."),
}
PORTFOLIO_ROLES = {
    "ORXA.PA": "Orexia apporte des revenus d'abonnement. C'est la ligne dont une erreur te coûterait le plus.",
    "VELU.PA": "Velunor apporte des ventes d'énergie sous contrat.",
    "KAMB.AS": "Kambrel vend de l'alimentation. Aucune thèse n'est enregistrée : son rôle reste à écrire.",
    FUND: "Le fonds détient beaucoup de sociétés, dont deux que tu as déjà en direct : il ne s'ajoute pas entièrement.",
}
PORTFOLIO_KEEP = "Quatre lignes ne font pas forcément quatre risques séparés. Il y a ici une attente commune à trouver."
PORTFOLIO_REPORT = "Analyse mon portefeuille comme un ensemble."  # envoyé par la vue Portefeuille (f2-adapter.js)
PORTFOLIO_ASK_WEIGHT = "Pose-moi une question sur le poids de mes lignes."
PORTFOLIO_TASKS = {
    PORTFOLIO_REPORT: "Quelles lignes reposent selon toi sur la même hypothèse, et que deviendrait l'ensemble si elle tombait ?",
    PORTFOLIO_ASK_WEIGHT: "Orexia pèse plus de la moitié de l'ensemble. Qu'est-ce que cela change si ta thèse reste la même ?",
}
PORTFOLIO_OPINION = "Et toi, tu garderais Orexia ?"
PORTFOLIO_HINTS = {PORTFOLIO_OPINION: "Je ne tranche pas à ta place. La question reste ouverte, si tu veux y répondre."}


def portfolio_reply(system: str, user: str = "") -> str:
    """Analyse étiquetée, fonction des consignes et des lignes reçues ; les faits
    sont ceux que le serveur a rendus."""
    prefix, captured = SIMULATED_PREFIX.strip(), PORTFOLIO_PROTOCOL in system
    facts, _, message = user.rpartition("NOUVEAU MESSAGE UTILISATEUR :\n")
    if message != PORTFOLIO_REPORT:
        answer = exercise_reply(user, PORTFOLIO_TASKS, PORTFOLIO_HINTS, "À toi.") if captured else None
        return f"{prefix}\n\n{answer or 'Réponse Portefeuille sans question en cours.'}"
    instructions = system.replace(PORTFOLIO_PROTOCOL, "").rpartition(GUIDANCE_MARK)[2] if GUIDANCE_MARK in system else ""
    explained = _points(instructions, "Points à expliciter")
    relied = [p for p in _points(instructions, "Points d'appui") if p[0] not in dict(explained)]
    points = [PORTFOLIO_POINTS[label][0] for label, _ in relied if label in PORTFOLIO_POINTS]
    points += [PORTFOLIO_POINTS[label][1] if label in PORTFOLIO_POINTS else f"{label} : {definition}"
               for label, definition in explained]
    composition = facts.partition("COMPOSITION")[2]
    roles = [f"- {text}" for ticker, text in PORTFOLIO_ROLES.items() if ticker in composition]
    text = "\n".join(["RÔLES", "", *roles, "-----", "HYPOTHÈSES ET INTERACTIONS", "", "\n\n".join(
        points or ["Analyse sans accompagnement personnalisé."]), "-----", "À RETENIR", "", PORTFOLIO_KEEP])
    question = f"\n<!--ORYX_TASK:new-->\n{PORTFOLIO_TASKS[PORTFOLIO_REPORT]}" if captured and roles else ""
    return f"{prefix}\n-----\n{text}{question}"


def simulated_reply(system: str, user: str = "") -> str:
    if PORTFOLIO_MARK in (system or ""):
        return portfolio_reply(system, user)
    if COACH_MARK in (system or ""):
        return coach_reply(system, user)
    if EDUCATION_MARK in (system or ""):
        return education_reply(system, user)
    match = OPEN_STEP_RE.search(system or "")
    if GUIDANCE_MARK in (system or ""):
        return guided_reply(system, match.group(1) if match else None)
    if match and match.group(1) == "2" and user.rpartition("NOUVEAU MESSAGE UTILISATEUR :\n")[2].startswith(HELP_REQUEST):
        return f"{SIMULATED_PREFIX}{HELP_ON_MOAT}\n<!--ORYX_STEP:moat-->"
    step = NEXT_STEP[match.group(1) if match else None]
    return f"{SIMULATED_PREFIX}{QUESTIONS[step]}\n<!--ORYX_STEP:{step}-->"


class DemoClaude:
    """Interface de core.decryptage_providers.ClaudeTransport."""

    def create_message(self, *, model, system, user, max_tokens, timeout_s):
        CALLS.hit("claude.create_message")
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": simulated_reply(system, user)}]}
