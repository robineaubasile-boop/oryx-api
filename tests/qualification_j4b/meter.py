"""Point de passage UNIQUE de tout appel payant du banc.

Il prend la place du client SDK dans les transports de production
(AnthropicEvaluationProvider, ClaudeTransport) : même kwargs qu'en
production, mais aucun appel sans réservation préalable. `send` est la
fonction d'envoi : simulée hors ligne, réelle seulement via gate.py.
"""
import hashlib
import json
import time
from types import SimpleNamespace

from tests.qualification_j4b.ledger import AttemptsSpent, Ledger, LedgerError

FRAMING_TOKENS = 2000  # enveloppe du message ; le texte est borné par ses octets UTF-8 (un token >= un octet)
_REQUIRED = {"model", "max_tokens", "system", "messages"}


class UnexpectedRequest(Exception):
    """Requête hors contrat : refusée avant toute dépense."""


class TooManyFailures(Exception):
    """Échecs consécutifs : on s'arrête au lieu de brûler le plafond."""


def _price(pricing: dict, model: str, prompt_tokens: int) -> dict:
    if model not in pricing["models"]:
        raise UnexpectedRequest(f"modèle hors registre : {model}")
    return next(t for t in pricing["models"][model]["tiers"]
                if t["up_to_input_tokens"] is None or prompt_tokens <= t["up_to_input_tokens"])


def cost(pricing: dict, model: str, tokens_in: int, tokens_out: int, *, regional: bool) -> int:
    tier = _price(pricing, model, tokens_in)
    base = tokens_in * tier["input"] + tokens_out * tier["output"]
    return -(-base * pricing["regional_multiplier_percent"] // 100) if regional else base


def ceiling(pricing: dict, model: str, system: str, user: str, max_tokens: int) -> int:
    """Coût maximal d'une requête, supplément régional compris."""
    return cost(pricing, model, len(system.encode()) + len(user.encode()) + FRAMING_TOKENS, max_tokens, regional=True)


def request_digest(body: dict) -> str:
    """Empreinte de ce que le modèle reçoit, sans l'étiquette du cas : deux demandes identiques ont la même."""
    return hashlib.sha256(json.dumps({k: body[k] for k in sorted(_REQUIRED)}, sort_keys=True).encode()).hexdigest()


class ReplayEnded(LedgerError):
    """Relecture hors ligne : cet appel n'a jamais abouti."""


class MeteredClient:
    def __init__(self, ledger: Ledger, *, pricing: dict, limits: dict, max_failures: int, send, clock=time.monotonic):
        self._ledger, self._pricing, self._limits = ledger, pricing, limits
        self._send, self._clock, self._max_failures, self._failures = send, clock, max_failures, 0
        self._label, self._kind = None, None
        self.stopped = None  # motif d'arrêt de la campagne : certains appelants masquent les exceptions
        self.trace = []  # (étape, texte brut, secondes) du travail en cours

    @property
    def messages(self):
        return self

    def with_options(self, *, max_retries: int):
        if max_retries != 0:
            raise UnexpectedRequest("aucun nouvel essai implicite")
        return self

    def at(self, label: str, kind: str):
        """label : cas/étape/passage, fait partie de l'identité de l'appel ; kind : famille de limites."""
        self._label, self._kind = label, kind
        return self

    def create(self, **kw):
        if self._label is None or not _REQUIRED <= set(kw) <= _REQUIRED | {"timeout"}:
            raise UnexpectedRequest(f"paramètres inattendus : {sorted(kw)}")
        model, limit = kw["model"], self._limits[self._kind]
        if kw["max_tokens"] != limit["max_tokens"]:
            raise UnexpectedRequest("max_tokens différent de celui de la configuration")
        [message] = kw["messages"]
        if type(kw["system"]) is not str or set(message) != {"role", "content"} or type(message["content"]) is not str:
            raise UnexpectedRequest("messages hors contrat")
        body = {k: kw[k] for k in sorted(_REQUIRED)}
        key = hashlib.sha256(json.dumps([self._label, body], sort_keys=True).encode()).hexdigest()
        stored = self._ledger.settled_response(key)
        if stored is None:
            try:
                stored = self._pay(key, kw, message["content"])
            except AttemptsSpent:
                raise
            except (LedgerError, TooManyFailures) as exc:
                self.stopped = f"{type(exc).__name__} : {exc}"
                raise
        self.trace.append((self._label, "".join(stored["texts"]), stored["seconds"]))
        return SimpleNamespace(stop_reason=stored["stop_reason"], model=stored["model"],
                               content=[SimpleNamespace(type="text", text=t) for t in stored["texts"]])

    def _pay(self, key: str, kw: dict, user: str) -> dict:
        if self._send is None:  # relecture : ni envoi, ni réservation
            details = self._ledger.lost(key)
            if not details or details[-1] == "interrompu":
                raise ReplayEnded("fin des appels enregistrés")
            raise ConnectionError(details[-1])
        if self._failures >= self._max_failures:
            raise TooManyFailures(f"{self._failures} échecs consécutifs")
        model = kw["model"]
        call = self._ledger.reserve(key=key, label=self._label, model=model,
                                    amount=ceiling(self._pricing, model, kw["system"], user, kw["max_tokens"]))
        begun = self._clock()
        try:
            reply = self._send(**kw)
            usage = reply.usage
            cached = (getattr(usage, "cache_creation_input_tokens", 0) or 0) + (
                getattr(usage, "cache_read_input_tokens", 0) or 0)
            tokens_in, tokens_out = usage.input_tokens, usage.output_tokens
            if type(tokens_in) is not int or type(tokens_out) is not int or min(tokens_in, tokens_out) < 0:
                raise ValueError("usage illisible")
            regional = getattr(usage, "inference_geo", None) not in (None, "global", "not_available")
            actual = cost(self._pricing, model, tokens_in, tokens_out, regional=regional)
            response = {"stop_reason": reply.stop_reason, "model": reply.model, "request": request_digest(kw),
                        "texts": [b.text for b in reply.content if getattr(b, "type", None) == "text"],
                        "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out, "regional": regional}}
        except BaseException as exc:
            self._failures += 1
            self._ledger.lose(call, detail=type(exc).__name__, seconds=self._clock() - begun)
            raise
        seconds = self._clock() - begun
        if cached or reply.model != model:  # facturation ou modèle non prévus : coût inconnu, compté au maximum
            self._ledger.lose(call, detail="réponse hors contrat", seconds=seconds,
                              halt="cache facturé ou modèle servi différent")
        self._ledger.settle(call, actual=actual, response=response, seconds=seconds)
        self._failures = 0
        return {**response, "seconds": seconds}
