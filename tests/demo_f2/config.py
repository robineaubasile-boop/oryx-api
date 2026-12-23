"""Configuration de la démonstration isolée F2 (J2-A) : état local, clés de
TEST et environnement F2 complet.

- Répertoire d'état : $ORYX_DEMO_STATE (défaut ~/.oryx-demo-f2), hors du
  dépôt, mode 0700 ; chaque fichier sensible y est en mode 0600.
- Clés : 32 octets aléatoires (secrets.token_bytes) par usage, générées UNE
  fois par `seed` (keys.json) puis relues par le serveur ; jamais affichées,
  jamais journalisées, jamais dérivées d'une valeur réelle.
- Fournisseurs : les variables ORYX_F2_* exigées par le contrat F04-B
  reçoivent des valeurs FICTIVES. Elles ne sont jamais utilisées : le
  serveur de démonstration injecte les simulateurs (simulators.py) par
  resources_factory, et le garde réseau (network_guard.py) refuse toute
  connexion hors boucle locale.
- Origine : https://localhost:8443 (canonique, HTTPS, port explicite) ;
  certificat auto-signé local (tls.py).

Aucune variable n'est lue ni écrite dans os.environ : l'environnement F2 est
un mappage passé explicitement à F2Envelope(environ=...).
"""
import base64
import json
import os
import secrets
import stat
from pathlib import Path

from core.auth_f2.keys import PURPOSES

HOST = "localhost"
PORT = int(os.environ.get("ORYX_DEMO_PORT", "8443"))
ORIGIN = f"https://{HOST}:{PORT}"
MODEL = "oryx-demo-simulated-claude"
# Hôtes fictifs du domaine réservé .invalid (RFC 6761) : jamais résolus.
SUPABASE_URL = "https://supabase.oryx-demo.invalid"
SENDER = "Oryx demo <no-reply@oryx-demo.invalid>"
SIMULATED = "demo-simulated-provider-never-called"


def state_dir() -> Path:
    path = Path(os.environ.get("ORYX_DEMO_STATE") or Path.home() / ".oryx-demo-f2")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def write_private(path: Path, text: str) -> None:
    """Écriture atomique d'un fichier 0600 (jamais lisible par un tiers)."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)


def read_private(path: Path) -> str:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise PermissionError(f"{path.name} : permissions trop larges ({oct(mode)})")
    return path.read_text(encoding="utf-8").strip()


def database_url() -> str:
    """URL de la base jetable (écrite par postgres.sh, ou par le test)."""
    return read_private(state_dir() / "database_url")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate_keys() -> dict:
    """Clés de TEST aléatoires, indépendantes entre trousseaux."""
    return {
        "auth": {"schema": "oryx-f2-auth-keys-v1",
                 "keys": {p: {"v1": _b64(secrets.token_bytes(32))} for p in PURPOSES},
                 "current": {p: "v1" for p in PURPOSES}},
        "csrf": {"schema": "oryx-f2-csrf-keys-v1", "current": "c1", "keys": {"c1": _b64(secrets.token_bytes(32))}},
        "portfolio": {"schema": "oryx-f2-portfolio-keys-v1", "current": "p1",
                      "keys": {"p1": _b64(secrets.token_bytes(32))}},
        "decryptage": {"schema": "oryx-f2-decryptage-keys-v1", "current": "d1",
                       "keys": {"d1": _b64(secrets.token_bytes(32))}},
    }


def save_keys(keys: dict) -> None:
    write_private(state_dir() / "keys.json", json.dumps(keys))


def load_keys() -> dict:
    return json.loads(read_private(state_dir() / "keys.json"))


def secret_strings(keys: dict) -> list:
    """Toutes les valeurs secrètes de l'état (pour vérifier qu'aucun
    livrable ne les contient)."""
    values = [v for purpose in keys["auth"]["keys"].values() for v in purpose.values()]
    for family in ("csrf", "portfolio", "decryptage"):
        values += list(keys[family]["keys"].values())
    return values


def environ(db_url: str, keys: dict) -> dict:
    """Environnement F2 COMPLET (contrat F04-B), sans aucune valeur réelle."""
    return {
        "DATABASE_URL": db_url,
        "ORYX_F2_ALLOWED_ORIGIN": ORIGIN,
        "ORYX_F2_AUTH_KEYS_JSON": json.dumps(keys["auth"]),
        "ORYX_F2_CSRF_KEYS_JSON": json.dumps(keys["csrf"]),
        "ORYX_F2_PORTFOLIO_KEYS_JSON": json.dumps(keys["portfolio"]),
        "ORYX_F2_DECRYPTAGE_KEYS_JSON": json.dumps(keys["decryptage"]),
        "ORYX_F2_SUPABASE_URL": SUPABASE_URL,
        "ORYX_F2_SUPABASE_SERVICE_KEY": SIMULATED,
        "ORYX_F2_SUPABASE_VERIFY_KEY": SIMULATED,
        "ORYX_F2_RESEND_API_KEY": SIMULATED,
        "ORYX_F2_RESEND_SENDER": SENDER,
        "ORYX_F2_EODHD_API_KEY": SIMULATED,
        "ORYX_F2_FMP_API_KEY": SIMULATED,
        "ORYX_F2_ANTHROPIC_API_KEY": SIMULATED,
        "ORYX_F2_DECRYPTAGE_MODEL": MODEL,
    }
