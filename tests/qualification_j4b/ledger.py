"""Registre durable des dépenses : le plafond vit ICI, pas en mémoire.

Règle : réserver le coût MAXIMAL et le valider sur disque AVANT d'appeler ;
régler au coût réel après une réponse complète. Toute autre fin (erreur,
délai, processus tué) laisse la réservation entière comptée comme dépensée.
Une dépense inconnue n'est donc jamais supposée nulle, et un nouvel essai
réserve à nouveau. Montants entiers, en nano-dollars.

La réponse est écrite dans la même transaction que son règlement : une
reprise la relit sans la repayer. Un seul processus à la fois (verrou de
fichier) ; plafond, nombre d'appels et d'essais figés à la création.
"""
import fcntl
import json
import os
import sqlite3
import time
from pathlib import Path

RESERVED, SETTLED, LOST = "reserved", "settled", "lost"
NANO = 10**9

_SCHEMA = """
CREATE TABLE meta (one INTEGER PRIMARY KEY CHECK (one = 1), campaign TEXT NOT NULL, nonce TEXT NOT NULL,
  cap INTEGER NOT NULL CHECK (cap > 0), max_calls INTEGER NOT NULL, max_attempts INTEGER NOT NULL,
  fingerprints TEXT NOT NULL);
CREATE TABLE halts (id INTEGER PRIMARY KEY, reason TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE calls (id INTEGER PRIMARY KEY, key TEXT NOT NULL, attempt INTEGER NOT NULL, label TEXT NOT NULL,
  model TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('reserved','settled','lost')),
  reserved INTEGER NOT NULL CHECK (reserved > 0), actual INTEGER CHECK (actual >= 0), started REAL NOT NULL,
  seconds REAL, detail TEXT, response TEXT, UNIQUE (key, attempt),
  CHECK ((status = 'settled') = (actual IS NOT NULL)));
CREATE TRIGGER meta_fixed BEFORE UPDATE ON meta BEGIN SELECT RAISE(ABORT, 'plafond immuable'); END;
CREATE TRIGGER meta_kept BEFORE DELETE ON meta BEGIN SELECT RAISE(ABORT, 'plafond immuable'); END;
CREATE TRIGGER calls_kept BEFORE DELETE ON calls BEGIN SELECT RAISE(ABORT, 'appel ineffaçable'); END;
CREATE TRIGGER halts_kept BEFORE DELETE ON halts BEGIN SELECT RAISE(ABORT, 'arrêt ineffaçable'); END;
CREATE TRIGGER calls_final BEFORE UPDATE ON calls WHEN OLD.status <> 'reserved' OR NEW.reserved <> OLD.reserved
  OR NEW.key <> OLD.key OR NEW.attempt <> OLD.attempt
  BEGIN SELECT RAISE(ABORT, 'appel déjà clos'); END;
"""
_COMMITTED = "SELECT COALESCE(SUM(CASE status WHEN 'settled' THEN actual ELSE reserved END), 0) FROM calls"


class LedgerError(Exception):
    pass


class CapReached(LedgerError):
    """La réservation dépasserait le plafond : aucun appel n'est fait."""


class CallRefused(LedgerError):
    """Nombre d'appels ou d'essais épuisé."""


class AttemptsSpent(CallRefused):
    """Essais épuisés pour CET appel : les autres peuvent continuer."""


class Halted(LedgerError):
    """Anomalie de facturation : campagne arrêtée définitivement."""


def _connect(path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    db.execute("PRAGMA synchronous=FULL")
    return db


def create(path, *, campaign: str, nonce: str, cap: int, max_calls: int, max_attempts: int, fingerprints: dict) -> None:
    path = Path(path)
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))  # jamais par-dessus un registre existant
    db = _connect(path)
    try:
        db.executescript(f"BEGIN IMMEDIATE;{_SCHEMA}")
        db.execute("INSERT INTO meta VALUES (1,?,?,?,?,?,?)",
                   (campaign, nonce, cap, max_calls, max_attempts, json.dumps(fingerprints, sort_keys=True)))
        db.execute("COMMIT")
    finally:
        db.close()
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def identity(path) -> dict:
    """Identité inscrite dans un registre, pour le relire (jamais pour rouvrir une campagne)."""
    db = _connect(path)
    try:
        campaign, nonce, cap, prints = db.execute("SELECT campaign, nonce, cap, fingerprints FROM meta").fetchone()
        return {"campaign": campaign, "nonce": nonce, "cap": cap, "fingerprints": json.loads(prints)}
    finally:
        db.close()


def copy(source, target) -> None:
    """Copie cohérente, même après un arrêt brutal ; refuse d'écraser."""
    os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    left, right = _connect(source), _connect(target)
    try:
        left.backup(right)
    finally:
        left.close()
        right.close()


class Ledger:
    def __init__(self, path, *, campaign: str, nonce: str, cap: int, fingerprints: dict):
        path = Path(path)
        if not path.is_file():
            raise LedgerError("registre absent : dépense passée inconnue, aucune reprise possible")
        self._lock = open(f"{path}.lock", "w")  # noqa: SIM115 — tenu jusqu'à close()
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lock.close()
            raise LedgerError("registre déjà utilisé par un autre processus") from None
        self._db = _connect(path)
        try:
            row = self._db.execute("SELECT campaign, nonce, cap, fingerprints, max_calls, max_attempts FROM meta").fetchone()
            if row is None or row[:3] != (campaign, nonce, cap) or json.loads(row[3]) != fingerprints:
                raise LedgerError("registre d'une autre campagne, d'un autre plafond ou d'un autre corpus")
            self.cap, self.max_calls, self.max_attempts = cap, row[4], row[5]
            self.identity = {"campaign": campaign, "nonce": nonce, "fingerprints": fingerprints}
            # Verrou tenu : une réservation encore ouverte vient d'un processus mort. Comptée au maximum.
            self._db.execute("UPDATE calls SET status='lost', detail='interrompu' WHERE status='reserved'")
        except BaseException as exc:
            self.close()
            if isinstance(exc, sqlite3.Error):
                raise LedgerError("registre illisible") from exc
            raise

    def close(self) -> None:
        self._db.close()
        self._lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def committed(self) -> int:
        """Dépense retenue : réel si réglé, maximum réservé sinon."""
        return self._db.execute(_COMMITTED).fetchone()[0]

    def settled_response(self, key: str) -> dict | None:
        row = self._db.execute("SELECT response, seconds FROM calls WHERE key=? AND status='settled'", (key,)).fetchone()
        return None if row is None else {**json.loads(row[0]), "seconds": row[1]}

    def lost(self, key: str) -> list:
        """Motifs des essais perdus de cet appel, dans l'ordre."""
        return [d for d, in self._db.execute("SELECT detail FROM calls WHERE key=? AND status='lost' ORDER BY id", (key,))]

    def halted(self) -> str | None:
        """Motif d'arrêt définitif, s'il y en a un."""
        row = self._db.execute("SELECT reason FROM halts ORDER BY id LIMIT 1").fetchone()
        return None if row is None else row[0]

    def unanswered(self) -> int:
        """Appels perdus qu'aucun essai suivant n'a réglés."""
        return self._db.execute("SELECT COUNT(DISTINCT key) FROM calls WHERE key NOT IN (SELECT key FROM calls WHERE status='settled')").fetchone()[0]

    def reserve(self, *, key: str, label: str, model: str, amount: int) -> int:
        if type(amount) is not int or amount <= 0:
            raise LedgerError("réservation entière et positive attendue")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            halted = self._db.execute("SELECT reason FROM halts LIMIT 1").fetchone()
            if halted:
                raise Halted(halted[0])
            total = self._db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
            attempts, done = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(status='settled'),0) FROM calls WHERE key=?", (key,)).fetchone()
            if done or attempts >= self.max_attempts:
                raise AttemptsSpent("déjà réglé" if done else "essais épuisés pour cet appel")
            if total >= self.max_calls:
                raise CallRefused("nombre total d'appels épuisé")
            if self._db.execute(_COMMITTED).fetchone()[0] + amount > self.cap:
                raise CapReached("la réservation dépasserait le plafond")
            call = self._db.execute(
                "INSERT INTO calls (key, attempt, label, model, status, reserved, started) VALUES (?,?,?,?,?,?,?)",
                (key, attempts + 1, label, model, RESERVED, amount, time.time())).lastrowid
            self._db.execute("COMMIT")
            return call
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def settle(self, call: int, *, actual: int, response: dict, seconds: float, halt: str | None = None) -> None:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            reserved, = self._db.execute("SELECT reserved FROM calls WHERE id=?", (call,)).fetchone()
            self._db.execute("UPDATE calls SET status='settled', actual=?, response=?, seconds=? WHERE id=?",
                             (actual, json.dumps(response, ensure_ascii=False), seconds, call))
            if actual > reserved:
                halt = "coût réel supérieur à la réservation"
            if halt:
                self._db.execute("INSERT INTO halts (reason, at) VALUES (?,?)", (halt, time.time()))
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        if halt:
            raise Halted(halt)

    def lose(self, call: int, *, detail: str, seconds: float, halt: str | None = None) -> None:
        """Échec après réservation : coût inconnu, donc maximal."""
        self._db.execute("BEGIN IMMEDIATE")
        self._db.execute("UPDATE calls SET status='lost', detail=?, seconds=? WHERE id=?", (detail, seconds, call))
        if halt:
            self._db.execute("INSERT INTO halts (reason, at) VALUES (?,?)", (halt, time.time()))
        self._db.execute("COMMIT")
        if halt:
            raise Halted(halt)

    def export(self) -> list:
        columns = "id key attempt label model status reserved actual seconds detail response".split()
        return [dict(zip(columns, row)) for row in self._db.execute(f"SELECT {','.join(columns)} FROM calls ORDER BY id")]
