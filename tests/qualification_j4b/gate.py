"""Verrou du mode réel. Fermé par défaut : sans autorisation du fondateur, aucun client réel n'est construit.

Deux protections indépendantes contre une perte du registre :
1. un marqueur de campagne, commité ET poussé avant le premier appel. Un
   marqueur sans son registre vaut dépense intégrale de son plafond ;
2. la somme des plafonds de TOUS les marqueurs d'une phase ne dépasse
   jamais le plafond de la phase. Ouvrir « une autre campagne » ne rend rien.
   Seule exception : une campagne que le fondateur a nommée d'avance, avec son
   propre plafond (extra_campaigns). Elle ne s'ouvre qu'une fois, après celle
   qu'elle rejoue, et sur les mêmes corpus, attentes et seuils.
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
REHEARSALS = CAMPAIGNS / "repetition"  # marqueurs des répétitions sans clé : jamais lus par le mode réel
REPOSITORY, ENVIRONMENT = "robineaubasile-boop/oryx-api", "j4b2-pilot"
LIVE, AUTHORIZATION, KEY = "ORYX_QUALIF_LIVE", "ORYX_QUALIF_AUTHORIZATION", "ORYX_QUALIF_API_KEY"
FINAL_ENVIRONMENT = "j4b3-finale"  # environnement GitHub des phases 1A et 1B, à créer par le fondateur
TARGETED_ENVIRONMENT = "j4b3-cible"  # environnement GitHub du contrôle ciblé, à créer par le fondateur
PHASE = "J4B_PHASE"  # phase que le workflow lance ; l'autorisation doit nommer la même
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


def final_reasons(config: dict, phase: str) -> list:
    """Contrôle ciblé : son plan. Phases finales : corpus scellé, candidats, plafonds ; et, pour la 1B, moteur utilisable. Vide pour les autres phases."""
    from tests.qualification_j4b.final import lot, phase_1a
    from tests.qualification_j4b.lot_2 import cible
    if phase == cible.PHASE:
        return cible.check(config)
    if phase not in lot.PHASES:
        return []
    found = lot.check() + phase_1a.check(config)
    if phase == lot.PHASE_B:
        from tests.qualification_j4b.final import moteur
        try:
            moteur.Moteur().close()
        except moteur.EngineUnavailable as exc:  # sans moteur, la dépense ne pourrait rien conclure
            found.append(f"moteur longitudinal : {exc}")
    return found


def _prints(phase: str) -> dict:
    """Empreintes de la phase ; corpus altéré ou parcours non scellés : refus."""
    from tests.qualification_j4b.final import lot
    try:
        return corpus.fingerprints(phase)
    except lot.SealError as exc:
        raise Blocked([str(exc)]) from None


def audited(prints: dict) -> str:
    """Empreinte de ce que l'auditeur a validé : le plan pour le contrôle ciblé, le corpus sinon."""
    return prints.get("cible", prints["corpus"])


def previous_reasons(phase: str, known: dict) -> list:
    """Phase 1B : les attentes scellées viennent de l'unique campagne 1A publiée sur GitHub, mêmes corpus, seuils et prompts."""
    from tests.qualification_j4b.final import lot, parcours
    if phase != lot.PHASE_B:
        return []
    try:
        source = parcours.verify()["source"]
    except lot.SealError as exc:
        return [str(exc)]
    marker, now = known.get(source["campagne"]), corpus.fingerprints(lot.PHASE_A)
    if marker is None or (marker["phase"], marker["nonce"], marker["fingerprints"]) != (lot.PHASE_A, source["nonce"], source["empreintes"]):
        return ["les parcours scellés ne viennent pas de la campagne 1A publiée"]
    return [f"{k} modifié depuis la phase 1A" for k in ("corpus", "criteria", "pipeline", "final") if now[k] != source["empreintes"][k]]


REPLAYED = ("corpus", "criteria", "cible", "final")  # cas, attentes, seuils et règle d'arrêt : identiques d'une campagne à l'autre


def extra_reasons(auth: dict, extra: dict, published: dict) -> list:
    """Campagne nommée d'avance : son plafond à elle, après la campagne publiée qu'elle rejoue, à cas et seuils identiques."""
    before, found = published.get(extra["after"]), []
    if nano(auth["cap_usd"]) > nano(extra["ceiling_usd"]):
        found.append("plafond propre à la campagne dépassé")
    if before is None or before["phase"] != auth["phase"]:
        return [*found, f"campagne {extra['after']} absente de GitHub : rien à comparer"]
    return found + [f"{k} modifié depuis {extra['after']}" for k in REPLAYED if before["fingerprints"][k] != auth["fingerprints"][k]]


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


def console_limit(phase: dict, campaign, default):
    """Limite Console admise. La Console n'accepte que des dollars entiers : une campagne nommée d'avance peut porter la sienne (extra_campaigns),
    qui ne relève jamais le plafond du registre. Pour toute autre campagne, default."""
    named = phase.get("extra_campaigns", {}).get(campaign) if type(campaign) is str else None
    return default if named is None else named["console_limit_usd"]


def _positive(value) -> bool:
    return type(value) in (int, float) and 0 < value < 10**6


def runner_reasons(env: dict, auth: dict) -> list:
    """Sur GitHub Actions : déclenchement manuel, bonne branche, première tentative. Vide ailleurs."""
    if env.get("GITHUB_ACTIONS") != "true":
        return []
    temporary = env.get("RUNNER_TEMP")
    checks = {
        "déclenchement non manuel": env.get("GITHUB_EVENT_NAME") == "workflow_dispatch",
        "dépôt inattendu": env.get("GITHUB_REPOSITORY") == REPOSITORY,
        "branche différente de l'autorisation": env.get("GITHUB_REF") == f"refs/heads/{auth['branch']}",
        "relance d'une exécution : interdite": env.get("GITHUB_RUN_ATTEMPT") == "1",
        "registre hors du dossier temporaire du runner": bool(temporary)
        and Path(auth["ledger_path"]).is_relative_to(temporary),
        "phase différente de celle du workflow": env.get(PHASE) == auth["phase"]}
    return [message for message, ok in checks.items() if not ok]


def environment_reasons(settings: dict, policies: dict, branch: str, name: str = ENVIRONMENT) -> list:
    """Réglages lus dans l'API GitHub AVANT tout job qui demande l'environnement du pilote."""
    kinds = {r.get("type") for r in settings.get("protection_rules", ())}
    names = [(p.get("name"), p.get("type", "branch")) for p in policies.get("branch_policies", ())]
    checks = {
        "environnement inattendu": settings.get("name") == name,
        "approbation manuelle absente": "required_reviewers" in kinds,
        "restriction de branche absente": (settings.get("deployment_branch_policy") or {}).get("custom_branch_policies") is True,
        f"seule la branche {branch} doit être permise": names == [(branch, "branch")]}
    return [message for message, ok in checks.items() if not ok]


def template(branch: str, *, campaign: str, ledger_path: str, phase: str = "pilot", cap_usd: float = 12,
             console_limit_usd: float | None = None) -> dict:
    """Autorisation à compléter par le fondateur : les champs vides la rendent invalide."""
    current = _prints(phase)
    return {"schema": "j4b-authorization-1", "campaign_id": campaign, "phase": phase, "cap_usd": cap_usd, "authorized_by": "",
            "authorized_on": "", "expires_on": "", "console_limit_usd": cap_usd if console_limit_usd is None else console_limit_usd, "ledger_path": ledger_path, "branch": branch,
            "fingerprints": current,
            "audit": {"reviewer": "", "date": "", "verdict": "", "corpus": audited(current)}}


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
    try:
        current = _prints(auth["phase"])
    except Blocked as exc:
        raise Blocked([*reasons, *exc.reasons]) from None
    # Phases finales : un seul espace Console pour les deux, limité au plafond global et non à celui de la phase.
    console = config["final_ceiling_usd"] if phase.get("final") else console_limit(phase, auth["campaign_id"], auth["cap_usd"])
    checks = {
        f"{LIVE} doit nommer la campagne": env.get(LIVE) == auth["campaign_id"],
        "identifiant de campagne": type(auth["campaign_id"]) is str and auth["campaign_id"].replace("-", "").isalnum(),
        "plafond hors limite de phase": _positive(auth["cap_usd"]) and auth["cap_usd"] <= phase["ceiling_usd"],
        "limite Console absente ou supérieure au plafond": _positive(auth["console_limit_usd"])
        and _positive(auth["cap_usd"]) and auth["console_limit_usd"] <= console,
        "autorisation expirée": today <= expires,
        "auteur de l'autorisation": bool(auth["authorized_by"]),
        "corpus, critères, banc ou pipeline modifiés depuis l'autorisation": auth["fingerprints"] == current,
        "audit indépendant du corpus non validé": bool(auth["audit"]["reviewer"]) and auth["audit"]["verdict"] == "valide"
        and auth["audit"]["corpus"] == audited(current),
        "registre à placer hors du dépôt (chemin absolu)": ledger_path.is_absolute()
        and not ledger_path.resolve().is_relative_to(corpus.REPO),
    }
    reasons += [message for message, ok in checks.items() if not ok]
    if not reasons:
        reasons = runner_reasons(env, auth)
    if reasons:
        raise Blocked(reasons)
    return auth


def open_campaign(auth: dict, config: dict, remote) -> Path:
    """Crée registre puis marqueur. À commiter et pousser AVANT run."""
    phase, known = config["phases"][auth["phase"]], {**remote.markers(), **local_markers()}
    if auth["campaign_id"] in known:
        raise Blocked(["campagne déjà ouverte : elle ne se rouvre pas"])
    if phase.get("final"):
        if any(m["phase"] == auth["phase"] for m in known.values()):
            raise Blocked([f"campagne unique : la phase {auth['phase']} a déjà été engagée"])
        spent = sum(nano(m["cap_usd"]) for m in known.values() if config["phases"].get(m["phase"], {}).get("final"))
        if spent + nano(auth["cap_usd"]) > nano(config["final_ceiling_usd"]):
            raise Blocked(["plafond global des phases finales dépassé"])
        if reasons := previous_reasons(auth["phase"], remote.markers()):
            raise Blocked(reasons)
    extras = phase.get("extra_campaigns", {})
    if auth["campaign_id"] in extras:  # budget distinct : n'emprunte rien à la phase, et ne lui rend rien
        engaged, reasons = 0, extra_reasons(auth, extras[auth["campaign_id"]], remote.markers())
        if reasons:
            raise Blocked(reasons)
    else:
        engaged = sum(nano(m["cap_usd"]) for n, m in known.items() if m["phase"] == auth["phase"] and n not in extras)
    if engaged + nano(auth["cap_usd"]) > nano(phase["ceiling_usd"]):
        raise Blocked(["plafond de phase déjà engagé par une campagne antérieure"])
    marker = {"schema": "j4b-campaign-1", "campaign_id": auth["campaign_id"], "phase": auth["phase"],
              "cap_usd": auth["cap_usd"], "nonce": uuid.uuid4().hex, "fingerprints": auth["fingerprints"]}
    # Marqueur d'abord : un arrêt entre les deux bloque au lieu d'ouvrir un registre inconnu.
    path = CAMPAIGNS / f"{auth['campaign_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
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
    if reasons := previous_reasons(auth["phase"], remote.markers()):
        raise Blocked(reasons)
    try:
        return ledger.Ledger(auth["ledger_path"], campaign=auth["campaign_id"], nonce=marker["nonce"],
                             cap=nano(auth["cap_usd"]), fingerprints=auth["fingerprints"])
    except ledger.LedgerError as exc:
        raise Blocked([str(exc)]) from exc


def _real_client(env: dict):
    """SEUL endroit du banc où un client réel est construit."""
    import anthropic
    return anthropic.Anthropic(api_key=env[KEY], max_retries=0)


def real_sender(env: dict):
    return _real_client(env).messages.create


def preflight(env: dict, config: dict, *, phase: str = "pilot", client=None) -> list:
    """Clé et accès aux modèles, par des lectures sans génération ni tokens, AVANT d'engager la campagne :
    une clé mal copiée ne doit pas consommer l'unique budget."""
    client = client or _real_client(env)
    phase = config["phases"][phase]
    models = sorted({*phase["evaluators"], *phase["classifiers"], *phase["generators"]})
    for model in models:
        try:
            found = client.models.retrieve(model, timeout=30).id
        except Exception as exc:  # jamais son texte : il pourrait citer la requête
            raise Blocked([f"clé ou modèle {model} refusé par le fournisseur ({type(exc).__name__})"]) from None
        if found != model:
            raise Blocked([f"modèle {model} résolu autrement par le fournisseur"])
    return models
