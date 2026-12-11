"""
Authentication, RBAC permissions, secure HttpOnly cookies, and double-submit CSRF protection.
"""
import uuid
import logging
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator

from app.config import settings
from app.services.database import DatabaseService
from app.services.security import (
    create_access_token,
    decode_access_token,
    generate_csrf_token,
    get_client_ip,
    hash_password,
    rate_limit,
    sanitize_email,
    sanitize_plain_text,
    verify_csrf_token,
    verify_password,
)

logger = logging.getLogger(__name__)

ACCESS_COOKIE_NAME = "lemma_access_token"
CSRF_COOKIE_NAME = "lemma_csrf_token"
CSRF_HEADER_NAME = "x-csrf-token"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

auth_router = APIRouter(prefix=f"{settings.API_V1_STR}/auth", tags=["Auth"])


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    name: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return sanitize_email(v)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        cleaned = sanitize_plain_text(v, max_length=80)
        if len(cleaned) < 2:
            raise ValueError("Name must be at least 2 characters.")
        return cleaned


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return sanitize_email(v)


def _set_auth_cookies(response: Response, access_token: str, csrf_token: str) -> None:
    secure = settings.should_use_secure_cookies()
    max_age = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=max_age,
        path="/",
    )
    # CSRF cookie must be readable by JS so frontend can echo it in X-CSRF-Token header
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        secure=secure,
        samesite="lax",
        max_age=max_age,
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")


def bootstrap_admin_if_configured() -> None:
    """Creates bootstrap admin user only if LEMMA_ADMIN_BOOTSTRAP_PASSWORD is set in env."""
    DatabaseService.initialize_db()
    pw = settings.ADMIN_BOOTSTRAP_PASSWORD.strip()
    if not pw:
        return
    email = settings.ADMIN_BOOTSTRAP_EMAIL.strip().lower()
    existing = DatabaseService.get_user_by_email(email)
    if existing:
        if existing["role"] != "admin":
            DatabaseService.update_user_admin(existing["id"], role="admin", is_active=True)
        return
    try:
        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        DatabaseService.create_user(
            user_id=user_id,
            email=email,
            name="System Admin",
            password_hash=hash_password(pw),
            role="admin",
        )
        logger.info("Bootstrapped admin account from environment variables.")
    except Exception as e:
        logger.warning(f"Admin bootstrap skipped: {e}")


async def get_current_user(request: Request) -> dict:
    """
    Authenticates requests via Bearer token OR HttpOnly cookie.
    Enforces double-submit CSRF check on mutating cookie-authenticated requests.
    """
    auth_header = request.headers.get("authorization", "")
    cookie_token = request.cookies.get(ACCESS_COOKIE_NAME)

    token: str | None = None
    used_cookie = False

    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    elif cookie_token:
        token = cookie_token
        used_cookie = True

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Double-submit CSRF verification for cookie-based auth on state-changing requests
    if used_cookie and request.method.upper() not in _SAFE_METHODS:
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
        csrf_header = request.headers.get(CSRF_HEADER_NAME)
        if not verify_csrf_token(csrf_cookie, csrf_header):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF validation failed. Missing or invalid X-CSRF-Token header.",
            )

    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = DatabaseService.get_user_by_id(payload["sub"])
    if not user or not user.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive or no longer exists.",
        )
    return user


async def require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    """Enforces admin role RBAC."""
    if current_user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator permissions required.",
        )
    return current_user


@auth_router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth_register", settings.RATE_LIMIT_AUTH_PER_MIN))],
)
async def register(payload: RegisterRequest, request: Request, response: Response):
    DatabaseService.initialize_db()
    if DatabaseService.get_user_by_email(payload.email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user_id = f"usr_{uuid.uuid4().hex[:12]}"
    user = DatabaseService.create_user(
        user_id=user_id,
        email=payload.email,
        name=payload.name,
        password_hash=hash_password(payload.password),
        role="user",
    )
    access_token = create_access_token(user["id"], user["email"], user["role"])
    csrf_token = generate_csrf_token()
    _set_auth_cookies(response, access_token, csrf_token)

    DatabaseService.record_audit_log(
        action="user_register",
        user_id=user["id"],
        resource="/auth/register",
        ip_address=get_client_ip(request),
        status_code=201,
    )
    return {
        "user": user,
        "access_token": access_token,
        "token_type": "bearer",
        "csrf_token": csrf_token,
    }


@auth_router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("auth_login", settings.RATE_LIMIT_AUTH_PER_MIN))],
)
async def login(payload: LoginRequest, request: Request, response: Response):
    DatabaseService.initialize_db()
    user_row = DatabaseService.get_user_by_email(payload.email)
    if not user_row or not verify_password(payload.password, user_row["password_hash"]):
        DatabaseService.record_audit_log(
            action="login_failed",
            resource=payload.email,
            ip_address=get_client_ip(request),
            status_code=401,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if not user_row["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled. Contact an administrator.",
        )

    access_token = create_access_token(user_row["id"], user_row["email"], user_row["role"])
    csrf_token = generate_csrf_token()
    _set_auth_cookies(response, access_token, csrf_token)

    DatabaseService.record_audit_log(
        action="login_success",
        user_id=user_row["id"],
        resource="/auth/login",
        ip_address=get_client_ip(request),
        status_code=200,
    )
    safe_user = {k: v for k, v in user_row.items() if k != "password_hash"}
    safe_user["is_active"] = bool(safe_user["is_active"])
    return {
        "user": safe_user,
        "access_token": access_token,
        "token_type": "bearer",
        "csrf_token": csrf_token,
    }


@auth_router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(request: Request, response: Response):
    # If cookie-authenticated, require CSRF header
    if request.cookies.get(ACCESS_COOKIE_NAME) and not request.headers.get("authorization"):
        if not verify_csrf_token(
            request.cookies.get(CSRF_COOKIE_NAME),
            request.headers.get(CSRF_HEADER_NAME),
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF validation failed.",
            )
    _clear_auth_cookies(response)
    return {"status": "logged_out"}


@auth_router.get("/me", status_code=status.HTTP_200_OK)
async def get_me(request: Request, response: Response, current_user: dict = Depends(get_current_user)):
    csrf_token = request.cookies.get(CSRF_COOKIE_NAME) or generate_csrf_token()
    if request.cookies.get(ACCESS_COOKIE_NAME) and not request.cookies.get(CSRF_COOKIE_NAME):
        response.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=csrf_token,
            httponly=False,
            secure=settings.should_use_secure_cookies(),
            samesite="lax",
            max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            path="/",
        )
    safe_user = dict(current_user)
    safe_user["is_active"] = bool(safe_user["is_active"])
    return {"user": safe_user, "csrf_token": csrf_token}
