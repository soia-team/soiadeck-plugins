"""The gateway's own token: one private file, compared in constant time and never logged."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import stat
import threading
from pathlib import Path

from .write_gate import WriteGate

_LOG = logging.getLogger("local_llm.gateway.credential")

FILE_NAME = "router-inference.token"
_MAX_BYTES = 512
_MIN_CHARS = 32
_SHOWN_CHARS = 4


class CredentialUnavailableError(RuntimeError):
    """There is no token file, or it is not private enough to rely on."""


class GatewayCredential:
    """Reads the file on every use, so a replaced token stops working at once."""

    def __init__(self, data_dir: Path, gate: WriteGate | None = None, *, earlier: Path | None = None):
        """*earlier* is where a previous release kept the token; it is only ever read."""
        self._root = data_dir
        self._earlier = earlier
        self._path = data_dir / FILE_NAME
        self._gate = gate
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def read(self) -> str:
        return self._read()[0]

    def _read(self, path: Path | None = None) -> tuple[str, int]:
        try:
            fd = os.open(path or self._path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as exc:
            raise CredentialUnavailableError("missing" if isinstance(exc, FileNotFoundError) else "unreadable") from exc
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise CredentialUnavailableError("not_private")
            raw = handle.read(_MAX_BYTES + 1)
        try:
            token = raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise CredentialUnavailableError("malformed") from exc
        if len(raw) > _MAX_BYTES or len(token) < _MIN_CHARS or any(char.isspace() for char in token):
            raise CredentialUnavailableError("malformed")
        return token, int(info.st_mtime)

    def matches(self, presented: str) -> bool:
        """Raises when there is nothing to compare with, so a missing file never admits anyone."""
        return hmac.compare_digest(presented.encode("utf-8", "surrogateescape"), self.read().encode("ascii"))

    def ensure(self) -> None:
        """Keep a sound token, carry over an earlier release's, or create one.

        An earlier token is only taken while there is no file here at all, so one that was
        rotated away or exposed does not come back.
        """
        with self._lock:
            try:
                self._read()
                return
            except CredentialUnavailableError as exc:
                reason = str(exc)
            if reason == "missing" and self._earlier is not None:
                try:
                    token = self._read(self._earlier)[0]
                except CredentialUnavailableError as exc:
                    reason = f"earlier_{exc}"
                else:
                    self._replace(token)
                    _LOG.info("gateway token carried over from an earlier release")
                    return
            _LOG.warning("gateway token is created anew: reason=%s", reason)
            self._replace(secrets.token_urlsafe(32))

    def rotate(self) -> int:
        """Replace the token and return when that happened; the old one stops working at once."""
        with self._lock:
            self._replace(secrets.token_urlsafe(32))
            return self._read()[1]

    def _replace(self, token: str) -> None:
        if self._gate is None:
            raise CredentialUnavailableError("read_only")
        staged = self._path.with_name(f".{FILE_NAME}.{secrets.token_hex(8)}")
        with self._gate.writing():
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            try:
                with os.fdopen(fd, "wb") as handle:
                    os.fchmod(fd, 0o600)
                    handle.write(token.encode("ascii"))
                    handle.flush()
                    os.fsync(fd)
                os.replace(staged, self._path)
            except BaseException:
                staged.unlink(missing_ok=True)
                raise

    def describe(self) -> dict:
        """What a page may show without the token itself."""
        token, updated_at = self._read()
        return {"masked": f"••••••••{token[-_SHOWN_CHARS:]}", "updated_at": updated_at}

    def fingerprints(self) -> dict[str, str]:
        """Identify the token and this data directory to a sibling process without revealing either."""
        key = self.read().encode("ascii")
        root = os.fsencode(os.path.realpath(self._root))
        return {
            "instance": hmac.new(key, b"local-models-gateway", hashlib.sha256).hexdigest()[:24],
            "data_root_fingerprint": hmac.new(key, root, hashlib.sha256).hexdigest()[:24],
        }

    def is_ours(self, health: object) -> bool:
        """Both fingerprints have to match; a missing one never does."""
        if not isinstance(health, dict):
            return False
        try:
            expected = self.fingerprints()
        except CredentialUnavailableError:
            return False
        given = [str(health.get(name) or "").encode() for name in expected]
        same = [hmac.compare_digest(value, want.encode()) for value, want in zip(given, expected.values(), strict=True)]
        return all(same)
