"""
Protected Admin Routes (RBAC: role == 'admin').
Exposes masked configuration, DB rules/indexes status, spend caps, production audit, and user management.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel

from app.config import settings
from app.services.auth import require_admin
from app.services.database import DatabaseService
from app.services.security import get_client_ip, rate_limit

admin_router = APIRouter(
    prefix=f"{settings.API_V1_STR}/admin",
    tags=["Admin"],
    dependencies=[
        Depends(require_admin),
        Depends(rate_limit("admin", settings.RATE_LIMIT_DEFAULT_PER_MIN)),
    ],
)


class AdminUserUpdate(BaseModel):
    role: str | None = None
    is_active: bool | None = None


@admin_router.get("/stats")
async def get_admin_stats(request: Request, admin_user: dict = Depends(require_admin)):
    DatabaseService.record_audit_log(
        action="admin_view_stats",
        user_id=admin_user["id"],
        resource="/admin/stats",
        ip_address=get_client_ip(request),
        status_code=200,
    )
    return {
        "database": DatabaseService.get_db_rules_status(),
        "config_summary": settings.get_masked_summary(),
        "spend": DatabaseService.get_admin_spend_breakdown(),
    }


@admin_router.get("/spend")
async def get_admin_spend():
    return DatabaseService.get_admin_spend_breakdown()


@admin_router.get("/prod-check")
async def get_prod_check():
    return settings.audit_production_settings()


@admin_router.get("/audit-logs")
async def get_audit_logs(
    cursor: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=20, ge=1, le=50),
):
    return DatabaseService.get_audit_logs_cursor(cursor=cursor, limit=limit)


@admin_router.get("/users")
async def list_users(
    cursor: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=20, ge=1, le=50),
):
    return DatabaseService.get_users_cursor(cursor=cursor, limit=limit)


@admin_router.patch("/users/{user_id}")
async def update_user(
    user_id: str,
    payload: AdminUserUpdate,
    request: Request,
    admin_user: dict = Depends(require_admin),
):
    if payload.role is not None and payload.role not in ("user", "admin"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid role.")
    if user_id == admin_user["id"] and (payload.role == "user" or payload.is_active is False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot demote or disable your own admin account.",
        )

    target = DatabaseService.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    updated = DatabaseService.update_user_admin(user_id, role=payload.role, is_active=payload.is_active)
    DatabaseService.record_audit_log(
        action="admin_update_user",
        user_id=admin_user["id"],
        resource=f"user:{user_id}",
        ip_address=get_client_ip(request),
        status_code=200,
    )
    return {"user": updated}
