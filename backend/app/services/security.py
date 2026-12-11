"""
Security utilities: input sanitization, XSS escaping, PBKDF2 password hashing,
HMAC-SHA256 tokens, CSRF helpers, sliding-window rate limiting, and spend caps.
"""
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
from collections import deque
from pathlib import Path
from fastapi import HTTPException, Request, status

from app.config import settings

# Control characters except \t (0x09), \n (0x0A), \r (0x0D)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def sanitize_plain_text(value: str, max_length: int | None = None) -> str:
    """Strips null bytes and unsafe control characters, and enforces max length."""
    if not isinstance(value, str):
        raise ValueError("Input must be a string.")
    cleaned = _CONTROL_CHAR_RE.sub("", value).strip()
    if max_length is not None and len(cleaned) > max_length:
        raise ValueError(f"Input exceeds maximum allowed length of {max_length} characters.")
    return cleaned


def sanitize_filename(filename: str) -> str:
    """Prevents path traversal and strips unsafe characters from uploaded filenames."""
    base = Path(filename.replace("\\", "/")).name
    base = _CONTROL_CHAR_RE.sub("", base).strip()
    if not base or base in (".", ".."):
        return "document.txt"
    safe = _SAFE_FILENAME_RE.sub("_", base)
    return safe[:120]


def sanitize_email(email: str) -> str:
    cleaned = sanitize_plain_text(email, max_length=254).lower()
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid email address format.")
    return cleaned


def escape_html(value: str) -> str:
    return html.escape(value or "", quote=True)


# ──────────────────────────────────────────────
# Password Hashing (PBKDF2-HMAC-SHA256)
# ──────────────────────────────────────────────

_PBKDF2_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_str, salt_b64, dk_b64 = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = base64.urlsafe_b64decode(salt_b64.encode())
        expected_dk = base64.urlsafe_b64decode(dk_b64.encode())
        actual_dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual_dk, expected_dk)
    except Exception:
        return False


# ──────────────────────────────────────────────
# Signed Tokens (HMAC-SHA256 JWT) & CSRF
# ──────────────────────────────────────────────

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_access_token(user_id: str, email: str, role: str, expires_minutes: int | None = None) -> str:
    exp_minutes = expires_minutes if expires_minutes is not None else settings.ACCESS_TOKEN_EXPIRE_MINUTES
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "iat": now,
        "exp": now + exp_minutes * 60,
        "jti": secrets.token_urlsafe(12),
    }
    signing_input = f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode())}.{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode())}"
    secret = settings.get_signing_secret().encode("utf-8")
    sig = hmac.new(secret, signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict | None:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}"
        secret = settings.get_signing_secret().encode("utf-8")
        expected_sig = hmac.new(secret, signing_input.encode("ascii"), hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def verify_csrf_token(cookie_token: str | None, header_token: str | None) -> bool:
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)


# ──────────────────────────────────────────────
# Sliding-Window Rate Limiter
# ──────────────────────────────────────────────

class SlidingWindowRateLimiter:
    """Thread-safe sliding window rate limiter keyed by (scope, client_id)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}
        self._last_cleanup = time.monotonic()

    def check(self, scope: str, key: str, limit: int, window_seconds: int) -> tuple[bool, int, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket_key = (scope, key)

        with self._lock:
            # Periodic cleanup to bound memory
            if now - self._last_cleanup > 300:
                stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    del self._buckets[k]
                self._last_cleanup = now

            dq = self._buckets.setdefault(bucket_key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
                return False, 0, retry_after

            dq.append(now)
            remaining = max(0, limit - len(dq))
            return True, remaining, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def rate_limit(scope: str, limit: int, window_seconds: int | None = None):
    """FastAPI dependency enforcing per-IP rate limits."""
    win = window_seconds or settings.RATE_LIMIT_WINDOW_SECONDS

    async def _dependency(request: Request):
        client_key = get_client_ip(request)
        allowed, remaining, retry_after = rate_limiter.check(scope, client_key, limit, win)
        request.state.rate_limit_limit = limit
        request.state.rate_limit_remaining = remaining
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for '{scope}'. Retry after {retry_after}s.",
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

    return _dependency


# ──────────────────────────────────────────────
# Spend Cap Service
# ──────────────────────────────────────────────

class SpendCapService:
    """Tracks estimated AI/API usage cost and enforces daily/monthly spend caps."""

    ENDPOINT_UNIT_COSTS = {
        "rewrite": 0.004,
        "detect_ai": 0.002,
        "analyze": 0.005,
        "upload": 0.0005,
    }

    @classmethod
    def estimate_cost(cls, endpoint: str, char_count: int = 0) -> tuple[int, float]:
        units = max(1, (char_count // 250) + 1) if char_count > 0 else 1
        base = cls.ENDPOINT_UNIT_COSTS.get(endpoint, 0.001)
        cost = round(base * min(units, 20), 6)
        return units, cost

    @classmethod
    def check_and_record(cls, user_id: str, endpoint: str, char_count: int = 0) -> dict:
        from app.services.database import DatabaseService

        units, estimated_cost = cls.estimate_cost(endpoint, char_count)
        summary = DatabaseService.get_spend_summary(user_id=user_id)

        if summary["global_daily_usd"] + estimated_cost > settings.DAILY_SPEND_CAP_USD:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Platform daily spend cap reached. Please try again tomorrow.",
            )
        if summary["global_monthly_usd"] + estimated_cost > settings.MONTHLY_SPEND_CAP_USD:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Platform monthly spend cap reached. Contact an administrator.",
            )
        if summary["user_daily_usd"] + estimated_cost > settings.USER_DAILY_SPEND_CAP_USD:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Your daily usage spend cap has been reached.",
            )

        DatabaseService.record_usage(
            user_id=user_id,
            endpoint=endpoint,
            units=units,
            estimated_cost_usd=estimated_cost,
        )
        return {
            "units": units,
            "estimated_cost_usd": estimated_cost,
            "user_daily_usd": round(summary["user_daily_usd"] + estimated_cost, 6),
            "user_daily_cap_usd": settings.USER_DAILY_SPEND_CAP_USD,
        }
