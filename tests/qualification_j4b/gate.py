"""Verrou du mode réel. Fermé par défaut : sans autorisation du fondateur, aucun client réel n'est construit.

Deux protections indépendantes contre une perte du registre :
1. un marqueur de campagne, commité ET poussé avant le premier appel. Un
   marqueur sans son registre vaut dépense intégrale de son plafond ;
2. la somme des plafonds de TOUS les marqueurs d'une phase ne dépasse
   jamais le plafond de la phase. Ouvrir « une autre campagne » ne rend rien.
Troisième protection, hors du code : la limite de dépense posée par le
fondateur dans la Console Anthropic (console_limit_usd).

Ce verrou empêche l'accident, pas la fraude : qui peut modifier ces fichiers
peut le contourner. D'où la limite côté fournisseur.
"""
import json
import subprocess
import uuid
from datetime import date
from pathlib import Path

from tests.qualification_j4b import corpus, ledger

CAMPAIGNS = corpus.HERE / "campaigns"
LIVE, AUTHORIZATION, KEY = "ORYX_QUALIF_LIVE", "ORYX_QUALIF_AUTHORIZATION", "ORYX_QUALIF_API_KEY"
FORBIDDEN_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "DATABASE_URL")
AUTHORIZATION_KEYS = {"schema", "campaign_id", "phase", "cap_usd", "authorized_by", "authorized_on", "expires_on",
                      "console_limit_usd", "ledger_path", "branch", "fingerprints", "audit"}
AUDIT_KEYS = {"reviewer", "date", "verdict", "corpus"}


class Blocked(Exception):
    def __init__(self, reasons: list):
        super().__init__("mode réel fermé : " + " ; ".join(reasons))
        self.reasons = reasons


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=corpus.REPO, check=True, capture_output=True, text=True, timeout=60).stdout


class Remote:
    """État réellement poussé sur GitHub, relu à chaque fois."""

    def __init__(self, branch: str):
        self._branch = branch
        self._ref = f"refs/remotes/origin/{branch}"
        _git("fetch", "--quiet", "origin", f"+refs/heads/{branch}:{self._ref}")

    def markers(self) -> dict:
        folder = CAMPAIGNS.relative_to(corpus.REPO).as_posix()
        names = _git("ls-tree", "--name-only", self._ref, f"{folder}/").split()
        return {Path(n).stem: json.loads(_git("show", f"{self._ref}:{n}")) for n in names if n.endswith(".json")}


def local_markers() -> dict:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(CAMPAIGNS.glob("*.json"))}


def nano(usd) -> int:
    return round(usd * ledger.NANO)


def _positive(value) -> bool:
    return type(value) in (int, float) and 0 < value < 10**6


def authorize(env: dict, config: dict, *, today: date) -> dict:
    """Autorisation vérifiée, ou Blocked avec tous les motifs."""
    reasons = [f"variable interdite {n}" for n in sorted(env) if n in FORBIDDEN_ENV or n.startswith("RAILWAY_")]
    if not env.get(KEY):
        reasons.append(f"{KEY} absente (clé dédiée à la qualification)")
    path = env.get(AUTHORIZATION)
    if not path or not Path(path).is_file():
        raise Blocked([*reasons, "aucune autorisation du fondateur"])
    if Path(path).resolve().is_relative_to(corpus.REPO):
        reasons.append("autorisation rangée dans le dépôt")
    try:
        auth = json.loads(Path(path).read_text(encoding="utf-8"))
        if set(auth) != AUTHORIZATION_KEYS or auth["schema"] != "j4b-authorization-1" or set(auth["audit"]) != AUDIT_KEYS:
            raise ValueError("clés")
        expires, ledger_path = date.fromisoformat(auth["expires_on"]), Path(auth["ledger_path"])
    except (ValueError, TypeError, KeyError):
        raise Blocked([*reasons, "autorisation illisible"]) from None
    phase = config["phases"].get(auth["phase"]) if type(auth["phase"]) is str else None
    if phase is None:
        raise Blocked([*reasons, "phase non ouverte dans la configuration"])
    current = corpus.fingerprints()
    checks = {
        f"{LIVE} doit nommer la campagne": env.get(LIVE) == auth["campaign_id"],
        "identifiant de campagne": type(auth["campaign_id"]) is str and auth["campaign_id"].replace("-", "").isalnum(),
        "plafond hors limite de phase": _positive(auth["cap_usd"]) and auth["cap_usd"] <= phase["ceiling_usd"],
        "limite Console absente ou supérieure au plafond": _positive(auth["console_limit_usd"])
        and _positive(auth["cap_usd"]) and auth["console_limit_usd"] <= auth["cap_usd"],
        "autorisation expirée": today <= expires,
        "auteur de l'autorisation": bool(auth["authorized_by"]),
        "corpus, critères, banc ou pipeline modifiés depuis l'autorisation": auth["fingerprints"] == current,
        "audit indépendant du corpus non validé": bool(auth["audit"]["reviewer"]) and auth["audit"]["verdict"] == "valide"
        and auth["audit"]["corpus"] == current["corpus"],
        "registre à placer hors du dépôt (chemin absolu)": ledger_path.is_absolute()
        and not ledger_path.resolve().is_relative_to(corpus.REPO),
    }
    reasons += [message for message, ok in checks.items() if not ok]
    if reasons:
        raise Blocked(reasons)
    return auth


def open_campaign(auth: dict, config: dict, remote) -> Path:
    """Crée registre puis marqueur. À commiter et pousser AVANT run."""
    phase, known = config["phases"][auth["phase"]], {**remote.markers(), **local_markers()}
    if auth["campaign_id"] in known:
        raise Blocked(["campagne déjà ouverte : elle ne se rouvre pas"])
    engaged = sum(nano(m["cap_usd"]) for m in known.values() if m["phase"] == auth["phase"])
    if engaged + nano(auth["cap_usd"]) > nano(phase["ceiling_usd"]):
        raise Blocked(["plafond de phase déjà engagé par une campagne antérieure"])
    marker = {"schema": "j4b-campaign-1", "campaign_id": auth["campaign_id"], "phase": auth["phase"],
              "cap_usd": auth["cap_usd"], "nonce": uuid.uuid4().hex, "fingerprints": auth["fingerprints"]}
    # Marqueur d'abord : un arrêt entre les deux bloque au lieu d'ouvrir un registre inconnu.
    path = CAMPAIGNS / f"{auth['campaign_id']}.json"
    with open(path, "x", encoding="utf-8") as f:
        f.write(json.dumps(marker, ensure_ascii=False, indent=1) + "\n")
    ledger.create(auth["ledger_path"], campaign=auth["campaign_id"], nonce=marker["nonce"], cap=nano(auth["cap_usd"]),
                  max_calls=phase["max_calls"], max_attempts=phase["max_attempts_per_call"],
                  fingerprints=auth["fingerprints"])
    return path


def resume(auth: dict, remote) -> ledger.Ledger:
    """Registre de la campagne, seulement si son marqueur est bien sur GitHub."""
    marker = local_markers().get(auth["campaign_id"])
    if marker is None or remote.markers().get(auth["campaign_id"]) != marker:
        raise Blocked(["marqueur de campagne absent de GitHub : le commiter et le pousser avant tout appel"])
    if (marker["cap_usd"], marker["fingerprints"]) != (auth["cap_usd"], auth["fingerprints"]):
        raise Blocked(["autorisation différente du marqueur"])
    try:
        return ledger.Ledger(auth["ledger_path"], campaign=auth["campaign_id"], nonce=marker["nonce"],
                             cap=nano(auth["cap_usd"]), fingerprints=auth["fingerprints"])
    except ledger.LedgerError as exc:
        raise Blocked([str(exc)]) from exc


def real_sender(env: dict):
    """SEUL endroit du banc où un client réel est construit."""
    import anthropic
    return anthropic.Anthropic(api_key=env[KEY], max_retries=0).messages.create
