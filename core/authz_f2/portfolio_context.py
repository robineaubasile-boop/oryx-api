"""Contexte factuel d'une analyse de portefeuille F2 (J3-F) — module PUR, INACTIF PAR DÉFAUT.

Ce que le serveur SAIT du portefeuille au moment de l'interaction : positions et
thèses lues sous l'autorisation du principal, données de marché de la source
composée. Jamais un résumé envoyé par le navigateur.

- Figé. Le contexte est un texte JSON canonique, enregistré tel quel dans la
  livraison (private_metadata, immuable) puis dans la tâche. Modifier le
  portefeuille ensuite ne le change pas ; aucun calcul n'est refait plus tard.
- Rien n'est inventé. Un cours absent donne une valeur ABSENTE (null), jamais 0.
  Les poids exigent la valeur de toutes les lignes dans une même devise ; sinon
  ils sont absents et la raison est dite. Aucun historique n'existe : aucun
  n'est suggéré.
- Aucun jugement. Ni seuil, ni score, ni regroupement sectoriel, ni
  « diversifié » : un fonds est décrit par ses lignes connues, sans conclusion.
- Bornes : MAX_POSITIONS lignes décrites et extraits de THESIS_MAX_CHARS
  caractères ; toute omission et toute coupe sont dites.

Montants et poids : chaînes décimales (Decimal), jamais des flottants.
"""
import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from core.authz_f2 import commands as c

MAX_POSITIONS = 50
THESIS_MAX_CHARS = 600
NAME_MAX_CHARS = 80
MAX_HOLDINGS = 10
MAX_AMOUNT = Decimal(10) ** 15  # au-delà, donnée tenue pour absente
KINDS = ("share", "fund")
NO_MARKET_DATA = "Aucune donnée de marché disponible"
MISSING_PRICE, SEVERAL_CURRENCIES, NO_POSITION = "missing_price", "several_currencies", "no_position"


def _label(value):
    return value[:NAME_MAX_CHARS] if type(value) is str and value.strip() else None


def _decimal(value):
    """Decimal positif fini d'une chaîne décimale, sinon None (donnée absente)."""
    try:
        number = Decimal(value) if type(value) is str else None
    except InvalidOperation:
        return None
    return number if number is not None and number.is_finite() and 0 < number < MAX_AMOUNT else None


def _text(number: Decimal, step: str) -> str:
    return format(number.quantize(Decimal(step), ROUND_HALF_UP), "f")


def _quote(raw) -> dict:
    """Cours et description d'un titre ; tout champ absent ou hors contrat est None."""
    raw = raw if type(raw) is dict else {}
    price, currency = _decimal(raw.get("price")), _label(raw.get("currency"))
    known = price is not None and currency is not None
    holdings = [{"name": _label(h.get("name")), "weight_percent": h.get("weight_percent")}
                for h in raw.get("holdings") or () if type(h) is dict and _label(h.get("name"))
                and _decimal(h.get("weight_percent")) is not None][:MAX_HOLDINGS]
    return {"name": _label(raw.get("name")), "kind": raw.get("kind") if raw.get("kind") in KINDS else None,
            "sector": _label(raw.get("sector")), "price": format(price, "f") if known else None,
            "currency": currency if known else None, "known_holdings": holdings}


def _latest_theses(theses, tickers) -> list:
    """Dernière thèse enregistrée de chaque titre détenu : le texte de l'utilisateur."""
    latest = {t.ticker: t for t in sorted(theses, key=lambda t: t.thesis_id) if t.ticker in tickers and t.thesis_text.strip()}
    return [{"thesis_id": t.thesis_id, "ticker": ticker, "text": t.thesis_text.strip()[:THESIS_MAX_CHARS],
             "truncated": len(t.thesis_text.strip()) > THESIS_MAX_CHARS} for ticker, t in sorted(latest.items())]


def build_context(positions: tuple, theses: tuple, market, quotes: dict, read_at: datetime) -> str:
    """positions, theses : vues ListPositions et ListTheses du principal ;
    market : (libellé, synthétique) de la source, ou None ; quotes : ticker -> cours."""
    if any(type(p) is not c.PositionView for p in positions) or any(type(t) is not c.ThesisView for t in theses):
        raise TypeError("vues F2 attendues")
    lines, total, currencies = [], Decimal(0), set()
    for p in positions:
        quote = _quote(quotes.get(p.ticker))
        quantity, price = _decimal(p.quantity), _decimal(quote["price"])
        value = quantity * price if quantity is not None and price is not None else None
        value = value if value is not None and value < MAX_AMOUNT else None
        if value is not None:
            total, currencies = total + value, currencies | {quote["currency"]}
        lines.append(({"position_id": p.position_id, "position_revision": p.position_revision, "ticker": p.ticker,
                       "quantity": p.quantity,
                       "target_percent": None if "target_percent_invalid" in p.validation_issues else p.target_percent,
                       "envelope": None if "envelope_invalid" in p.validation_issues else p.envelope, **quote,
                       "value": None if value is None else _text(value, "0.01"), "weight_percent": None}, value))
    missing = [line["ticker"] for line, value in lines if value is None]
    reason = NO_POSITION if not lines else MISSING_PRICE if missing else SEVERAL_CURRENCIES if len(currencies) > 1 else None
    if reason is None:
        for line, value in lines:
            line["weight_percent"] = _text(value * 100 / total, "0.1")
    kept = sorted(lines, key=lambda item: -(item[1] or Decimal(0)))[:MAX_POSITIONS]
    return json.dumps({
        "version": c.PORTFOLIO_CONTEXT_VERSION, "read_at": read_at.isoformat(),
        "market": {"label": market[0], "synthetic": market[1]} if market is not None
        else {"label": NO_MARKET_DATA, "synthetic": False},
        "total": {"value": None if reason else _text(total, "0.01"),
                  "currency": None if reason else next(iter(currencies)), "unavailable_reason": reason},
        "positions": [line for line, _ in kept], "omitted_positions": len(lines) - len(kept),
        "theses": _latest_theses(theses, {line["ticker"] for line, _ in kept}), "history": None,
    }, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# --------------------------------------------------------------------------
# Rendu : MÊMES faits pour tous, sans aucune personnalisation
# --------------------------------------------------------------------------

def _number(text: str) -> str:
    whole, _, cents = text.partition(".")
    return f"{int(whole):,}".replace(",", " ") + (f",{cents}" if cents else "")


def _money(value: str, currency: str) -> str:
    whole, _, cents = value.partition(".")  # 84.2 -> 84,20 ; décimales significatives conservées
    return f"{_number(f'{whole}.{cents:0<2}')} {'€' if currency == 'EUR' else currency}"


def _line(p: dict) -> str:
    quantity = p["quantity"].replace(".", ",")
    parts = [f"{p['name']} ({p['ticker']})" if p["name"] else p["ticker"]]
    parts += ["fonds", *filter(None, [p["sector"]])] if p["kind"] == "fund" else [p["sector"] or "secteur non fourni"]
    if p["value"] is None:
        price = "" if p["price"] is None else f", cours {_money(p['price'], p['currency'])}"
        parts.append(f"{quantity} titres{price}, valeur indisponible")
    else:
        parts.append(f"{quantity} × {_money(p['price'], p['currency'])} = {_money(p['value'], p['currency'])}")
    if p["weight_percent"] is not None:
        parts.append(f"{_number(p['weight_percent'])} % du total")
    if p["target_percent"] is not None:
        parts.append(f"cible {p['target_percent'].replace('.', ',')} %")
    if p["envelope"]:
        parts.append(p["envelope"])
    if p["known_holdings"]:
        parts.append("contient notamment " + ", ".join(
            f"{h['name']} {h['weight_percent'].replace('.', ',')} %" for h in p["known_holdings"]))
    return "- " + " · ".join(parts)


def render_facts(context: str) -> str:
    """Sections SITUATION et COMPOSITION du rapport : écrites par le serveur,
    jamais par le générateur."""
    data = json.loads(context)
    positions, total = data["positions"], data["total"]
    if not positions:
        return "SITUATION\n\nAucune position enregistrée."
    missing = sorted({p["ticker"] for p in positions if p["value"] is None})
    if total["value"] is not None:
        worth = f"Valeur totale : {_money(total['value'], total['currency'])}"
    elif total["unavailable_reason"] == MISSING_PRICE:
        worth = f"Valeur totale et poids indisponibles : valeur inconnue pour {', '.join(missing) or 'une ligne omise'}."
    else:
        worth = "Valeur totale et poids indisponibles : plusieurs devises, aucun taux fourni."
    moment = datetime.fromisoformat(data["read_at"]).strftime("%d/%m/%Y à %H:%M")
    with_thesis = [t["ticker"] for t in data["theses"]]
    without = sorted({p["ticker"] for p in positions} - set(with_thesis))
    thesis_line = ("Thèses que tu as enregistrées : " + ", ".join(with_thesis) if with_thesis
                   else "Aucune thèse enregistrée") + (f" ; aucune pour {', '.join(without)}." if with_thesis and without else ".")
    composition = [_line(p) for p in positions]
    if data["omitted_positions"]:
        composition.append(f"- et {data['omitted_positions']} autre(s) ligne(s), non détaillée(s) ici")
    return "\n".join(["SITUATION", "", worth, f"Source : {data['market']['label']}. Relevé le {moment} (UTC).",
                      "Aucun historique de poids n'est disponible.", "-----", "COMPOSITION", "", *composition, "",
                      thesis_line])
