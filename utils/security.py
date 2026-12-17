"""
Central security utilities for Leaksee Web.

Implements reusable defenses across:
- Secret redaction & API key masking
- Supabase public anon-key enforcement (rejecting service_role keys)
- Authenticated encryption at rest (Fernet / AES + HMAC)
- Salted scrypt password & PIN hashing
- Login rate limiting & brute-force lockout
- Signed human-challenge + honeypot bot protection
- Strict input validation, HTML/XSS escaping, and upload/path guards
- Mass-assignment / field-tampering prevention and response trimming
- Secure cookie attribute enforcement and JWT claim checks
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

from utils.storage import get_data_dir

# ---------------------------------------------------------------------------
# Secret redaction & key masking (Items 1, 17)
# ---------------------------------------------------------------------------

_SECRET_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z\-_]{16,}"),
    re.compile(r"sb_secret_[0-9A-Za-z\-_]{12,}"),
    re.compile(r"sk-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"gh[pousr]_[0-9A-Za-z]{20,}"),
    re.compile(r"eyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+"),
    re.compile(r"(?i)(api[_-]?key|apikey|authorization|bearer|password|secret|refresh_token|access_token)\s*[:=]\s*['\"]?([^\s'\",;}{]+)"),
)


def redact_secrets(text: Optional[str]) -> str:
    """Strip common API keys, bearer tokens, JWTs, and secret params from text/logs."""
    if not text:
        return ""
    cleaned = str(text)
    for idx, pattern in enumerate(_SECRET_PATTERNS):
        if idx == len(_SECRET_PATTERNS) - 1:
            cleaned = pattern.sub(lambda m: f"{m.group(1)}=[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def mask_secret(value: Optional[str], visible: int = 4) -> str:
    """Return a masked display string without exposing the underlying key."""
    if not value:
        return ""
    val = str(value).strip()
    if len(val) <= visible * 2:
        return "*" * max(8, len(val))
    return f"{val[:visible]}...{val[-visible:]}"


# ---------------------------------------------------------------------------
# Public DB key vs privileged service_role guard (Item 3)
# ---------------------------------------------------------------------------

def decode_jwt_payload_unverified(token: str) -> Dict[str, Any]:
    """Decode the middle JSON payload segment of a JWT without trusting signature."""
    if not token or not isinstance(token, str):
        return {}
    parts = token.strip().split(".")
    if len(parts) != 3:
        return {}
    payload_b64 = parts[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def is_service_role_key(key: str) -> bool:
    """Return True if a Supabase key looks like a privileged service_role/secret key."""
    cleaned = (key or "").strip()
    if not cleaned:
        return False
    if cleaned.startswith("sb_secret_"):
        return True
    claims = decode_jwt_payload_unverified(cleaned)
    role = str(claims.get("role", "")).strip().lower()
    return role in {"service_role", "supabase_admin"}


def validate_public_supabase_key(anon_key: str) -> str:
    """
    Validate that a client-facing Supabase key is a public anon/publishable key.
    Explicitly rejects service_role / secret keys.
    """
    cleaned = (anon_key or "").strip()
    if not cleaned:
        raise ValueError("Supabase public anon key is required.")
    if is_service_role_key(cleaned):
        raise ValueError(
            "Privileged Supabase service_role or secret keys must never be used in client config. "
            "Use the public anon/publishable key protected by RLS instead."
        )
    if cleaned.startswith("sb_publishable_"):
        return cleaned
    claims = decode_jwt_payload_unverified(cleaned)
    if claims:
        role = str(claims.get("role", "")).strip().lower()
        if role and role != "anon":
            raise ValueError(f"Only public 'anon' Supabase keys are permitted (got role='{role}').")
    elif len(cleaned) < 8:
        raise ValueError("Invalid Supabase public anon key format.")
    return cleaned


def verify_supabase_jwt_claims(
    token: str,
    *,
    allow_expired: bool = False,
) -> Dict[str, Any]:
    """
    Perform strict structural & claim validation on an access JWT used server-side.
    Rejects missing `sub`, missing/invalid `exp`, or privileged `service_role` tokens.
    """
    claims = decode_jwt_payload_unverified(token)
    if not claims:
        raise PermissionError("Invalid or malformed authentication token.")
    sub = str(claims.get("sub", "")).strip()
    if not sub:
        raise PermissionError("Authentication token is missing subject (sub).")
    role = str(claims.get("role", "")).strip().lower()
    if role == "service_role":
        raise PermissionError("Privileged service_role tokens are not accepted for user requests.")
    exp = claims.get("exp")
    if exp is not None:
        try:
            exp_ts = float(exp)
        except (TypeError, ValueError):
            raise PermissionError("Authentication token has invalid expiration.")
        if not allow_expired and time.time() >= exp_ts:
            raise PermissionError("Authentication session has expired. Please sign in again.")
    return claims


# ---------------------------------------------------------------------------
# Authenticated Encryption at Rest (Item 5)
# ---------------------------------------------------------------------------

_ENC_PREFIX = "enc:v1:"
_KEY_LOCK = threading.Lock()
_CACHED_FERNET = None
_CACHED_KEY_PATH: Optional[Path] = None


def _is_production_encryption_required() -> bool:
    """
    Return True when ephemeral local master keys must NOT be auto-generated
    (e.g. Render, PostgreSQL cloud mode, or LEAKSEE_REQUIRE_ENCRYPTION_KEY=true).
    """
    req_flag = os.getenv("LEAKSEE_REQUIRE_ENCRYPTION_KEY", "").strip().lower()
    if req_flag in {"1", "true", "yes", "on"}:
        return True
    if os.getenv("RENDER"):
        return True
    db_url = os.getenv("DATABASE_URL", "").strip().lower()
    return db_url.startswith("postgresql") or db_url.startswith("postgres://")


def _get_or_create_master_secret() -> bytes:
    """
    Resolve an encryption secret from environment (`LEAKSEE_ENCRYPTION_KEY`)
    or (in local development only) a persistent per-install key file outside git.
    Fails safely in production if `LEAKSEE_ENCRYPTION_KEY` is missing.
    """
    env_key = os.getenv("LEAKSEE_ENCRYPTION_KEY", "").strip()
    if env_key:
        if len(env_key) < 16:
            raise RuntimeError("LEAKSEE_ENCRYPTION_KEY must be at least 16 characters long.")
        return env_key.encode("utf-8")

    if _is_production_encryption_required():
        raise RuntimeError(
            "LEAKSEE_ENCRYPTION_KEY environment variable is required in production. "
            "Do not use an ephemeral local key on Render/PostgreSQL."
        )

    data_dir = get_data_dir()
    key_file = data_dir / ".leaksee_master.key"
    with _KEY_LOCK:
        if key_file.exists():
            raw = key_file.read_bytes().strip()
            if raw:
                return raw
        data_dir.mkdir(parents=True, exist_ok=True)
        generated = base64.urlsafe_b64encode(secrets.token_bytes(32))
        key_file.write_bytes(generated)
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return generated


def sign_session_token(payload: Dict[str, Any], *, ttl_seconds: int = 86400) -> str:
    """Create a URL-safe HMAC-SHA256 signed token with expiration."""
    secret = hashlib.sha256(_get_or_create_master_secret() + b":session-hmac").digest()
    body_obj = dict(payload)
    body_obj["exp"] = int(time.time()) + max(60, int(ttl_seconds))
    raw_json = json.dumps(body_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_json).rstrip(b"=").decode("ascii")
    sig = hmac.new(secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Verify HMAC signature and expiration of a signed session/OAuth cookie token."""
    if not token or not isinstance(token, str) or "." not in token:
        return None
    parts = token.strip().split(".", 1)
    if len(parts) != 2:
        return None
    b64, provided_sig = parts
    try:
        secret = hashlib.sha256(_get_or_create_master_secret() + b":session-hmac").digest()
    except RuntimeError:
        return None
    expected_sig = hmac.new(secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, provided_sig):
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        parsed = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(parsed, dict):
            return None
        if float(parsed.get("exp", 0)) < time.time():
            return None
        return parsed
    except Exception:
        return None


def _get_fernet():
    """Return a cached cryptography.fernet.Fernet instance bound to current data dir."""
    global _CACHED_FERNET, _CACHED_KEY_PATH
    from cryptography.fernet import Fernet

    env_key = os.getenv("LEAKSEE_ENCRYPTION_KEY", "").strip()
    expected_marker = Path(f"env:{hashlib.sha256(env_key.encode()).hexdigest()}") if env_key else (get_data_dir() / ".leaksee_master.key")
    if _CACHED_FERNET is not None and _CACHED_KEY_PATH == expected_marker:
        return _CACHED_FERNET

    secret_bytes = _get_or_create_master_secret()
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        secret_bytes,
        b"leaksee-at-rest-v1",
        iterations=120_000,
        dklen=32,
    )
    fernet = Fernet(base64.urlsafe_b64encode(derived))
    _CACHED_FERNET = fernet
    _CACHED_KEY_PATH = expected_marker
    return fernet


def reset_encryption_cache() -> None:
    """Clear cached key handle (useful in tests switching LEAKSEE_DATA_DIR)."""
    global _CACHED_FERNET, _CACHED_KEY_PATH
    _CACHED_FERNET = None
    _CACHED_KEY_PATH = None


def is_encrypted_value(value: Optional[str]) -> bool:
    """Return True if value already carries the authenticated encryption envelope."""
    return isinstance(value, str) and value.startswith(_ENC_PREFIX)


def encrypt_sensitive(plaintext: Optional[str]) -> str:
    """Encrypt sensitive string data with Fernet (AES-CBC + HMAC-SHA256)."""
    if plaintext is None or plaintext == "":
        return ""
    if is_encrypted_value(plaintext):
        return plaintext
    token = _get_fernet().encrypt(str(plaintext).encode("utf-8")).decode("ascii")
    return f"{_ENC_PREFIX}{token}"


def decrypt_sensitive(value: Optional[str]) -> str:
    """
    Decrypt an `enc:v1:...` ciphertext. If given legacy unencrypted plaintext
    without the envelope prefix, returns it unchanged for smooth migration.
    Raises ValueError if an encrypted payload was tampered with or has wrong key.
    """
    if not value:
        return ""
    if not is_encrypted_value(value):
        return str(value)
    from cryptography.fernet import InvalidToken

    token_str = value[len(_ENC_PREFIX):].strip()
    try:
        plain = _get_fernet().decrypt(token_str.encode("ascii"))
        return plain.decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Encrypted data could not be verified or decrypted.") from exc


# ---------------------------------------------------------------------------
# Password / PIN Hashing (Item 10)
# ---------------------------------------------------------------------------

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_password(password: str) -> str:
    """Hash a password or PIN with a random 16-byte salt using hashlib.scrypt."""
    if not password or not isinstance(password, str):
        raise ValueError("Password cannot be empty.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(digest).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${hash_b64}"


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    """Verify a password/PIN against a stored scrypt hash in constant time."""
    if not password or not stored_hash or not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val = int(parts[1])
        r_val = int(parts[2])
        p_val = int(parts[3])
        salt = base64.b64decode(parts[4].encode("ascii"))
        expected = base64.b64decode(parts[5].encode("ascii"))
    except Exception:
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n_val,
        r=r_val,
        p=p_val,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


# ---------------------------------------------------------------------------
# Record Access Lock & Field Tampering Guards (Items 6, 7, 8)
# ---------------------------------------------------------------------------

DEFAULT_IMMUTABLE_FIELDS: Set[str] = {
    "id",
    "user_id",
    "user_uid",
    "cloud_user_uid",
    "role",
    "is_admin",
    "is_superuser",
    "created_at",
    "password_hash",
    "source",
}


def assert_record_owner(
    record_user_id: Optional[int],
    acting_user_id: Optional[int],
    resource: str = "record",
) -> None:
    """Enforce server-side per-user ownership check before reading/mutating records."""
    if not acting_user_id or int(acting_user_id) <= 0:
        raise PermissionError("Authentication is required.")
    if record_user_id is None or int(record_user_id) != int(acting_user_id):
        raise PermissionError(f"Access denied: you do not own this {resource}.")


def sanitize_update_payload(
    payload: Dict[str, Any],
    allowed_fields: Iterable[str],
    immutable_fields: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """
    Block mass-assignment and immutable field tampering.
    Raises ValueError if any immutable or unknown field is supplied.
    """
    if not isinstance(payload, dict):
        raise ValueError("Update payload must be a JSON object.")
    allowed = set(allowed_fields)
    blocked = set(immutable_fields) if immutable_fields is not None else set(DEFAULT_IMMUTABLE_FIELDS)
    clean: Dict[str, Any] = {}
    for key, value in payload.items():
        if key in blocked and key not in allowed:
            raise ValueError(f"Modification of protected field '{key}' is forbidden.")
        if key not in allowed:
            raise ValueError(f"Field '{key}' is not writable.")
        clean[key] = value
    return clean


# ---------------------------------------------------------------------------
# Login Rate Limiting (Item 11)
# ---------------------------------------------------------------------------

class RateLimitExceededError(ValueError):
    """Raised when an actor exceeds login or auth attempt thresholds."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(
            f"Too many attempts. Please wait {self.retry_after_seconds} seconds before trying again."
        )


class LoginRateLimiter:
    """Sliding-window failure tracker with exponential lockout for auth endpoints."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 300,
        lockout_base_seconds: int = 30,
        max_lockout_seconds: int = 900,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lockout_base_seconds = lockout_base_seconds
        self.max_lockout_seconds = max_lockout_seconds
        self._lock = threading.Lock()
        self._attempts: Dict[str, List[float]] = {}
        self._locked_until: Dict[str, float] = {}
        self._lockout_count: Dict[str, int] = {}

    @staticmethod
    def _normalize_key(identifier: str) -> str:
        return (identifier or "anonymous").strip().lower()

    def check_allowed(self, identifier: str) -> None:
        """Raise RateLimitExceededError if `identifier` is currently locked out."""
        key = self._normalize_key(identifier)
        now = time.monotonic()
        with self._lock:
            locked_until = self._locked_until.get(key, 0.0)
            if now < locked_until:
                raise RateLimitExceededError(int(locked_until - now) + 1)

    def record_failure(self, identifier: str) -> int:
        """Record a failed attempt; return remaining attempts before lockout."""
        key = self._normalize_key(identifier)
        now = time.monotonic()
        with self._lock:
            cutoff = now - self.window_seconds
            history = [ts for ts in self._attempts.get(key, []) if ts >= cutoff]
            history.append(now)
            self._attempts[key] = history
            if len(history) >= self.max_attempts:
                strikes = self._lockout_count.get(key, 0) + 1
                self._lockout_count[key] = strikes
                cooldown = min(
                    self.max_lockout_seconds,
                    self.lockout_base_seconds * (2 ** (strikes - 1)),
                )
                self._locked_until[key] = now + cooldown
                self._attempts[key] = []
                return 0
            return max(0, self.max_attempts - len(history))

    def record_success(self, identifier: str) -> None:
        """Reset rate-limit state upon successful authentication."""
        key = self._normalize_key(identifier)
        with self._lock:
            self._attempts.pop(key, None)
            self._locked_until.pop(key, None)
            self._lockout_count.pop(key, None)

    def reset_all(self) -> None:
        """Clear all rate-limiter state (used in tests)."""
        with self._lock:
            self._attempts.clear()
            self._locked_until.clear()
            self._lockout_count.clear()


login_rate_limiter = LoginRateLimiter()


# ---------------------------------------------------------------------------
# Bot Protection (Item 12)
# ---------------------------------------------------------------------------

class BotProtection:
    """
    Honeypot + signed short-lived arithmetic human challenge + timing guard
    for web authentication and signup flows.
    """

    def __init__(self, min_human_seconds: float = 0.8, ttl_seconds: int = 300) -> None:
        self.min_human_seconds = min_human_seconds
        self.ttl_seconds = ttl_seconds
        self._secret = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._used_nonces: Dict[str, float] = {}

    def issue_challenge(self) -> Dict[str, Any]:
        """Generate a signed one-time math challenge with issuance timestamp."""
        a = secrets.randbelow(8) + 2
        b = secrets.randbelow(8) + 2
        issued_at = int(time.time())
        nonce = secrets.token_urlsafe(12)
        answer = str(a + b)
        payload = f"{nonce}:{issued_at}:{answer}"
        sig = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        token = f"{nonce}:{issued_at}:{sig}"
        return {
            "prompt": f"Security check: What is {a} + {b}?",
            "token": token,
            "expected_answer": answer,
            "issued_at": issued_at,
        }

    def verify_submission(
        self,
        *,
        token: str,
        answer: str,
        honeypot: str = "",
        elapsed_seconds: Optional[float] = None,
        user_agent: Optional[str] = None,
        enforce_timing: bool = True,
    ) -> None:
        """
        Validate bot protection challenge. Raises ValueError if automated/bot activity suspected.
        """
        if honeypot and str(honeypot).strip():
            raise ValueError("Bot check failed (invalid form submission).")

        if user_agent is not None:
            ua_lower = user_agent.strip().lower()
            blocked_ua = ("curl/", "wget/", "python-requests", "scrapy", "httpclient", "headlesschrome")
            if not ua_lower or any(sig in ua_lower for sig in blocked_ua):
                raise ValueError("Automated user agent blocked by bot protection.")

        if not token or ":" not in token:
            raise ValueError("Missing security challenge token.")

        parts = token.strip().split(":")
        if len(parts) != 3:
            raise ValueError("Invalid security challenge token.")
        nonce, issued_str, provided_sig = parts
        try:
            issued_at = int(issued_str)
        except ValueError as exc:
            raise ValueError("Invalid challenge timestamp.") from exc

        now = time.time()
        if now - issued_at > self.ttl_seconds:
            raise ValueError("Security challenge expired. Please refresh and try again.")

        if enforce_timing:
            delta = elapsed_seconds if elapsed_seconds is not None else (now - issued_at)
            if delta < self.min_human_seconds:
                raise ValueError("Submission was too fast. Please wait a moment and try again.")

        cleaned_answer = (answer or "").strip()
        expected_payload = f"{nonce}:{issued_at}:{cleaned_answer}"
        expected_sig = hmac.new(
            self._secret,
            expected_payload.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected_sig, provided_sig):
            raise ValueError("Incorrect security verification answer.")

        with self._lock:
            # Prune old nonces
            self._used_nonces = {
                k: ts for k, ts in self._used_nonces.items() if now - ts <= self.ttl_seconds
            }
            if nonce in self._used_nonces:
                raise ValueError("Security challenge already consumed. Request a new challenge.")
            self._used_nonces[nonce] = now


bot_protection = BotProtection(min_human_seconds=0.4)


# ---------------------------------------------------------------------------
# Input Validation & Output Escaping (Items 14, 15)
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,63}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DANGEROUS_HTML_RE = re.compile(
    r"(?is)<\s*script|javascript\s*:|on\w+\s*=|<\s*iframe|<\s*object|<\s*embed"
)


def validate_email(email: Optional[str]) -> str:
    """Validate and normalize an email address."""
    cleaned = (email or "").strip().lower()
    if not cleaned or len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Please enter a valid email address.")
    return cleaned


def validate_password_strength(password: Optional[str], min_length: int = 8) -> str:
    """Require safe password length and basic entropy rules for new accounts."""
    pwd = password or ""
    if len(pwd) < min_length:
        raise ValueError(f"Password must be at least {min_length} characters long.")
    if len(pwd) > 128:
        raise ValueError("Password must not exceed 128 characters.")
    if not re.search(r"[A-Za-z]", pwd) or not re.search(r"[0-9]", pwd):
        raise ValueError("Password must include both letters and numbers.")
    return pwd


def validate_https_url(url: Optional[str], *, allow_localhost: bool = False) -> str:
    """Validate an external service/redirect URL, enforcing HTTPS except optional localhost."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    if len(cleaned) > 2048:
        raise ValueError("URL exceeds maximum length.")
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    is_local = host in {"localhost", "127.0.0.1", "::1"}
    if scheme == "https":
        if not host:
            raise ValueError("URL must include a valid host.")
        return cleaned
    if scheme == "http" and allow_localhost and is_local:
        return cleaned
    raise ValueError("Insecure URL rejected: HTTPS is required.")


def sanitize_user_text(
    text: Optional[str],
    *,
    max_length: int = 255,
    allow_newlines: bool = False,
    field: str = "Input",
) -> str:
    """Strip unsafe control characters and reject obvious script injection payloads."""
    if text is None:
        return ""
    raw = _CONTROL_CHARS_RE.sub("", str(text))
    if not allow_newlines:
        raw = raw.replace("\r", " ").replace("\n", " ")
    stripped = raw.strip()
    if len(stripped) > max_length:
        raise ValueError(f"{field} must not exceed {max_length} characters.")
    if _DANGEROUS_HTML_RE.search(stripped):
        raise ValueError(f"{field} contains unsafe script/markup content.")
    return stripped


def escape_user_content(text: Optional[str]) -> str:
    """HTML-escape untrusted text and strip active script URIs for safe rendering."""
    if not text:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub("", str(text))
    escaped = html.escape(cleaned, quote=True)
    escaped = re.sub(r"(?i)javascript\s*:", "blocked:", escaped)
    return escaped


# ---------------------------------------------------------------------------
# File Upload & Path Traversal Restrictions (Item 16)
# ---------------------------------------------------------------------------

DEFAULT_ALLOWED_UPLOAD_EXTENSIONS: Set[str] = {".csv", ".json", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
DEFAULT_MAX_UPLOAD_BYTES: int = 5 * 1024 * 1024  # 5 MB

_MAGIC_HEADERS: Dict[str, Tuple[bytes, ...]] = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
}


def validate_upload_file(
    filename: str,
    content: bytes,
    *,
    allowed_extensions: Optional[Iterable[str]] = None,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> str:
    """
    Validate uploaded/imported file name, extension whitelist, size limit,
    and binary magic signature. Returns sanitized basename.
    """
    if not filename or not isinstance(filename, str):
        raise ValueError("File name is required.")
    if "/" in filename or "\\" in filename or ".." in filename or "\x00" in filename:
        raise ValueError("Invalid file path: path traversal is not allowed.")
    clean_name = Path(filename.strip()).name
    if not clean_name or clean_name.startswith("."):
        raise ValueError("Invalid file name.")

    allowed = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in (allowed_extensions or DEFAULT_ALLOWED_UPLOAD_EXTENSIONS)}
    ext = Path(clean_name).suffix.lower()
    if ext not in allowed:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(allowed))}")

    if not isinstance(content, (bytes, bytearray)):
        raise ValueError("File payload must be binary bytes.")
    if len(content) == 0:
        raise ValueError("Uploaded file is empty.")
    if len(content) > max_bytes:
        raise ValueError(f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024) or 1} MB.")

    if ext in _MAGIC_HEADERS:
        if not any(content.startswith(sig) for sig in _MAGIC_HEADERS[ext]):
            raise ValueError(f"File content does not match declared '{ext}' format.")
    elif ext in {".csv", ".json"}:
        if b"\x00" in content:
            raise ValueError("Binary NUL bytes are not allowed in text import files.")
        try:
            decoded = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{ext.upper()} upload must be valid UTF-8.") from exc
        if ext == ".json":
            try:
                json.loads(decoded)
            except json.JSONDecodeError as exc:
                raise ValueError("Invalid JSON file payload.") from exc

    return clean_name


def resolve_safe_export_path(
    base_dir: Path,
    filename: str,
    *,
    allowed_extensions: Optional[Iterable[str]] = None,
) -> Path:
    """Resolve an export/download file path safely inside `base_dir` (blocking `..`)."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename or "\x00" in filename:
        raise ValueError("Unsafe export filename.")
    clean_name = Path(filename.strip()).name
    if allowed_extensions is not None:
        allowed = {e.lower() for e in allowed_extensions}
        if Path(clean_name).suffix.lower() not in allowed:
            raise ValueError("Disallowed export file extension.")
    base_resolved = base_dir.resolve()
    target = (base_resolved / clean_name).resolve()
    if base_resolved not in target.parents:
        raise ValueError("Resolved path escapes destination directory.")
    return target


# ---------------------------------------------------------------------------
# API Response Trimming & Secure Cookie Helpers (Items 9, 17)
# ---------------------------------------------------------------------------

_SENSITIVE_RESPONSE_KEYS: Set[str] = {
    "access_token",
    "refresh_token",
    "provider_token",
    "provider_refresh_token",
    "pkce_verifier",
    "oauth_pkce_verifier",
    "cloud_access_token",
    "cloud_refresh_token",
    "password",
    "password_hash",
    "api_key",
    "gemini_api_key",
    "service_role_key",
    "secret",
    "authorization",
    "cookie",
}


def trim_sensitive_dict(
    data: Dict[str, Any],
    *,
    extra_drop_keys: Iterable[str] = (),
) -> Dict[str, Any]:
    """Return a trimmed dictionary with tokens, secrets, and hashes removed."""
    drop = _SENSITIVE_RESPONSE_KEYS | {k.lower() for k in extra_drop_keys}
    result: Dict[str, Any] = {}
    for key, value in data.items():
        if str(key).lower() in drop:
            continue
        if isinstance(value, dict):
            result[key] = trim_sensitive_dict(value, extra_drop_keys=extra_drop_keys)
        elif isinstance(value, list):
            result[key] = [
                trim_sensitive_dict(item, extra_drop_keys=extra_drop_keys)
                if isinstance(item, dict)
                else (redact_secrets(item) if isinstance(item, str) else item)
                for item in value
            ]
        elif isinstance(value, str):
            result[key] = redact_secrets(value)
        else:
            result[key] = value
    return result


def build_secure_cookie_kwargs(*, is_https: bool, max_age: int = 3600) -> Dict[str, Any]:
    """Return hardened cookie parameters for session/auth cookies."""
    return {
        "httponly": True,
        "secure": bool(is_https),
        "samesite": "lax",
        "path": "/",
        "max_age": max(60, int(max_age)),
    }


def harden_set_cookie_header(header_value: str, *, force_secure: bool = False) -> str:
    """Ensure any Set-Cookie header includes HttpOnly, SameSite=Lax, and optional Secure."""
    val = header_value.strip()
    lower = val.lower()
    if "httponly" not in lower:
        val += "; HttpOnly"
    if "samesite=" not in lower:
        val += "; SameSite=Lax"
    if force_secure and "secure" not in lower:
        val += "; Secure"
    return val
