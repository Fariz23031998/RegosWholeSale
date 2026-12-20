from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Permission, User, UserPermission, UserRole
from app.models.permission import PermissionEffect

PERMISSION_CODES = [
    ("pos.access", "Access POS terminal"),
    ("pos.change_warehouse", "Change selected warehouse on sell screen"),
    ("pos.change_price_type", "Change selected price type on sell screen"),
    ("pos.change_partner", "Change selected customer or partner on sell screen"),
    ("pos.change_currency", "Change selected currency on sell screen"),
    ("pos.apply_discount", "Apply discounts on sales"),
    ("pos.modify_price", "Modify product prices on sales"),
    ("pos.toggle_zero_quantity", "Toggle showing zero quantity products in catalog"),
    ("pos.toggle_zero_price", "Toggle showing zero price products in catalog"),
    ("sales.read", "View sales history"),
    ("sales.write", "Create and modify sales"),
    ("sales.postpone", "Postpone sales"),
    ("sales.continue", "Continue postponed sales"),
    ("payments.read", "View payments"),
    ("payments.create", "Create payments"),
    ("payments.edit", "Edit payments"),
    ("payments.delete", "Delete payments"),
    ("returns.manage", "Process returns"),
    ("documents.print", "Print receipts, invoices, and documents"),
    ("labels.print", "Print product labels"),
    ("labels.manage_own_print_settings", "Change own label print settings"),
    ("labels.manage_print_settings", "Change label print settings for every user"),
    ("shifts.manage", "Manage all employees' cash shifts and operations"),
    ("shifts.manage_own", "Manage own cash shifts and operations"),
    ("dashboard.read_own", "View dashboard analytics for your own sales only"),
    ("dashboard.read_all", "View dashboard analytics for every employee"),
    ("settings.manage", "Manage company and user settings"),
    ("users.manage", "Manage users, permissions, and schedules"),
    ("stock.item_info", "View item passport, balances, and history"),
    ("stock.item_create", "Create products and product groups"),
    ("stock.item_edit", "Edit products and product groups"),
    ("prices.read", "View price documents"),
    ("prices.write", "Change product prices"),
    ("purchase.read", "View purchase documents"),
    ("purchase.write", "Create and modify purchase documents"),
    ("purchase.perform", "Perform purchase documents"),
    ("purchase.perform_cancel", "Cancel perform on purchase documents"),
    ("purchase.lock", "Lock purchase documents"),
    ("purchase.unlock", "Unlock purchase documents"),
    ("movement.read", "View stock movement documents"),
    ("movement.write", "Create and modify stock movement documents"),
    ("movement.perform", "Perform stock movement documents"),
    ("movement.perform_cancel", "Cancel perform on stock movement documents"),
    ("movement.lock", "Lock stock movement documents"),
    ("movement.unlock", "Unlock stock movement documents"),
    ("inventory.read", "View inventory documents"),
    ("inventory.write", "Count and modify inventory documents"),
    ("inventory.perform", "Close inventory documents"),
    ("inventory.perform_cancel", "Reopen inventory documents"),
    ("inventory.lock", "Lock inventory documents"),
    ("inventory.unlock", "Unlock inventory documents"),
    ("inout.read", "View stock receipt and write-off documents"),
    ("inout.write", "Create and modify stock receipt and write-off documents"),
    ("inout.perform", "Perform stock receipt and write-off documents"),
    ("inout.perform_cancel", "Cancel perform on stock receipt and write-off documents"),
    ("inout.lock", "Lock stock receipt and write-off documents"),
    ("inout.unlock", "Unlock stock receipt and write-off documents"),
    ("return_to_partner.read", "View returns to partner documents"),
    ("return_to_partner.write", "Create and modify returns to partner documents"),
    ("return_to_partner.perform", "Perform returns to partner documents"),
    ("return_to_partner.perform_cancel", "Cancel perform on returns to partner documents"),
    ("return_to_partner.lock", "Lock returns to partner documents"),
    ("return_to_partner.unlock", "Unlock returns to partner documents"),
    # Legacy — seeded for migration compatibility; not in ROLE_DEFAULTS
    ("dashboard.read", "View dashboard analytics"),
    ("pos.override_regos", "Override warehouse, price type, and partner on sell screen"),
]

LEGACY_OVERRIDE_REGOS = "pos.override_regos"
LEGACY_DASHBOARD_READ = "dashboard.read"
LEGACY_PERMISSION_CODES = {LEGACY_OVERRIDE_REGOS, LEGACY_DASHBOARD_READ}
SPLIT_OVERRIDE_PERMISSIONS = (
    "pos.change_warehouse",
    "pos.change_price_type",
    "pos.change_partner",
    "pos.change_currency",
)
POS_CONTEXT_CHANGE_PERMISSIONS = SPLIT_OVERRIDE_PERMISSIONS
CATALOG_FILTER_PERMISSIONS = {
    "zero_quantity": "pos.toggle_zero_quantity",
    "zero_price": "pos.toggle_zero_price",
}
DASHBOARD_READ_PERMISSIONS = ("dashboard.read_own", "dashboard.read_all")

ALL_PERMISSION_CODES = {code for code, _ in PERMISSION_CODES}

ROLE_DEFAULTS: dict[UserRole, set[str]] = {
    UserRole.owner: {code for code, _ in PERMISSION_CODES if code not in LEGACY_PERMISSION_CODES},
    UserRole.admin: {code for code, _ in PERMISSION_CODES if code not in LEGACY_PERMISSION_CODES},
    UserRole.employee: {
        "pos.access",
        "sales.read",
        "sales.write",
        "payments.read",
        "payments.create",
        "payments.edit",
        "payments.delete",
        "shifts.manage_own",
        "stock.item_info",
        "stock.item_create",
        "stock.item_edit",
        "prices.read",
        "prices.write",
        "purchase.read",
        "purchase.write",
        "purchase.perform",
        "purchase.perform_cancel",
        "purchase.lock",
        "purchase.unlock",
        "movement.read",
        "movement.write",
        "movement.perform",
        "movement.perform_cancel",
        "movement.lock",
        "movement.unlock",
        "inventory.read",
        "inventory.write",
        "inventory.perform",
        "inventory.perform_cancel",
        "inventory.lock",
        "inventory.unlock",
        "inout.read",
        "inout.write",
        "inout.perform",
        "inout.perform_cancel",
        "inout.lock",
        "inout.unlock",
        "return_to_partner.read",
        "return_to_partner.write",
        "return_to_partner.perform",
        "return_to_partner.perform_cancel",
        "return_to_partner.lock",
        "return_to_partner.unlock",
    },
}


async def seed_permissions(session: AsyncSession) -> None:
    result = await session.execute(select(Permission))
    existing = {p.code for p in result.scalars().all()}
    for code, description in PERMISSION_CODES:
        if code not in existing:
            session.add(Permission(code=code, description=description))
    await session.flush()


async def get_all_permissions(session: AsyncSession) -> list[Permission]:
    result = await session.execute(select(Permission).order_by(Permission.code))
    return list(result.scalars().all())


async def get_user_with_permissions(session: AsyncSession, user_id: int) -> User | None:
    result = await session.execute(
        select(User)
        .where(User.id == user_id)
        .options(
            selectinload(User.company),
            selectinload(User.extra_permissions).selectinload(UserPermission.permission),
            selectinload(User.login_schedules),
        )
    )
    return result.scalar_one_or_none()


def _expand_legacy_override(stored_codes: set[str]) -> set[str]:
    if LEGACY_OVERRIDE_REGOS not in stored_codes:
        return stored_codes
    expanded = stored_codes - {LEGACY_OVERRIDE_REGOS}
    expanded.update(SPLIT_OVERRIDE_PERMISSIONS)
    return expanded


def _expand_legacy_dashboard_read(stored_codes: set[str]) -> set[str]:
    if LEGACY_DASHBOARD_READ not in stored_codes:
        return stored_codes
    expanded = stored_codes - {LEGACY_DASHBOARD_READ}
    expanded.add("dashboard.read_all")
    return expanded


def _expand_legacy_permissions(stored_codes: set[str]) -> set[str]:
    return _expand_legacy_dashboard_read(_expand_legacy_override(stored_codes))


def get_user_permission_rules(user: User) -> list[dict[str, str]]:
    if user.role in (UserRole.owner, UserRole.admin):
        return []
    return [
        {"code": link.permission.code, "effect": link.effect.value}
        for link in user.extra_permissions
        if link.permission.code not in LEGACY_PERMISSION_CODES
    ]


def effective_permission_codes(user: User) -> set[str]:
    if user.role in (UserRole.owner, UserRole.admin):
        return set(ROLE_DEFAULTS[user.role])

    codes = set(ROLE_DEFAULTS.get(user.role, set()))
    allows: set[str] = set()
    denies: set[str] = set()
    for link in user.extra_permissions:
        code = link.permission.code
        if link.effect == PermissionEffect.allow:
            allows.add(code)
        else:
            denies.add(code)

    allows = _expand_legacy_permissions(allows)
    denies = _expand_legacy_permissions(denies)
    codes |= allows
    codes -= denies
    return codes


def has_permission(permissions: set[str] | list[str], code: str) -> bool:
    return code in permissions


async def set_user_permission_rules(
    session: AsyncSession,
    user: User,
    rules: list[dict[str, Any]],
) -> set[str]:
    if user.role in (UserRole.owner, UserRole.admin):
        if not rules:
            return set(ROLE_DEFAULTS[user.role])
        from app.core.exceptions import bad_request

        raise bad_request(
            "Cannot set permission rules for owner or admin accounts",
            "INVALID_OPERATION",
        )

    all_perms = await get_all_permissions(session)
    by_code = {p.code: p for p in all_perms}

    normalized: dict[str, Literal["allow", "deny"]] = {}
    for rule in rules:
        code = rule["code"]
        effect = rule["effect"]
        if code in LEGACY_PERMISSION_CODES:
            continue
        if code not in by_code:
            from app.core.exceptions import bad_request

            raise bad_request(f"Unknown permission: {code}", "UNKNOWN_PERMISSION")
        if effect not in ("allow", "deny"):
            from app.core.exceptions import bad_request

            raise bad_request(f"Invalid permission effect: {effect}", "INVALID_PERMISSION_EFFECT")
        normalized[code] = effect

    await session.execute(delete(UserPermission).where(UserPermission.user_id == user.id))
    for code, effect in normalized.items():
        session.add(
            UserPermission(
                user_id=user.id,
                permission_id=by_code[code].id,
                effect=PermissionEffect.allow if effect == "allow" else PermissionEffect.deny,
            )
        )
    await session.flush()
    # Bulk delete/insert bypasses the identity map; expire so responses reload rules.
    session.expire(user, ["extra_permissions"])
    if user.role in (UserRole.owner, UserRole.admin):
        return set(ROLE_DEFAULTS[user.role])
    codes = set(ROLE_DEFAULTS.get(user.role, set()))
    allows = _expand_legacy_permissions({code for code, effect in normalized.items() if effect == "allow"})
    denies = _expand_legacy_permissions({code for code, effect in normalized.items() if effect == "deny"})
    codes |= allows
    codes -= denies
    return codes


async def set_user_permissions(session: AsyncSession, user: User, permission_codes: list[str]) -> set[str]:
    """Backward-compatible allow-only assignment."""
    rules = [{"code": code, "effect": "allow"} for code in permission_codes]
    return await set_user_permission_rules(session, user, rules)
