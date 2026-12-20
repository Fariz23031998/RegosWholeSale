"""split dashboard.read into read_own / read_all

Revision ID: 046
Revises: 045
Create Date: 2026-11-23

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "046"
down_revision: Union[str, None] = "045"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_PERMISSIONS = [
    ("dashboard.read_own", "View dashboard analytics for your own sales only"),
    ("dashboard.read_all", "View dashboard analytics for every employee"),
]


def upgrade() -> None:
    conn = op.get_bind()
    permissions = sa.table(
        "permissions",
        sa.column("id", sa.Integer),
        sa.column("code", sa.String),
        sa.column("description", sa.String),
    )
    permission_effect = sa.Enum(
        "allow", "deny", name="permissioneffect", create_type=False
    )
    user_permissions = sa.table(
        "user_permissions",
        sa.column("id", sa.Integer),
        sa.column("user_id", sa.Integer),
        sa.column("permission_id", sa.Integer),
        sa.column("effect", permission_effect),
    )

    existing_codes = {
        row.code: row.id
        for row in conn.execute(sa.select(permissions.c.id, permissions.c.code))
    }

    for code, description in NEW_PERMISSIONS:
        if code not in existing_codes:
            result = conn.execute(
                sa.insert(permissions)
                .values(code=code, description=description)
                .returning(permissions.c.id)
            )
            existing_codes[code] = result.scalar_one()

    legacy_id = existing_codes.get("dashboard.read")
    read_all_id = existing_codes.get("dashboard.read_all")
    if legacy_id is None or read_all_id is None:
        return

    legacy_rows = conn.execute(
        sa.select(
            user_permissions.c.user_id,
            user_permissions.c.effect,
        ).where(user_permissions.c.permission_id == legacy_id)
    ).fetchall()

    for row in legacy_rows:
        existing = conn.execute(
            sa.select(user_permissions.c.id).where(
                user_permissions.c.user_id == row.user_id,
                user_permissions.c.permission_id == read_all_id,
            )
        ).first()
        if existing is None:
            conn.execute(
                sa.insert(user_permissions).values(
                    user_id=row.user_id,
                    permission_id=read_all_id,
                    effect=row.effect,
                )
            )


def downgrade() -> None:
    conn = op.get_bind()
    permissions = sa.table(
        "permissions",
        sa.column("id", sa.Integer),
        sa.column("code", sa.String),
    )
    user_permissions = sa.table(
        "user_permissions",
        sa.column("id", sa.Integer),
        sa.column("permission_id", sa.Integer),
    )

    existing_codes = {
        row.code: row.id
        for row in conn.execute(sa.select(permissions.c.id, permissions.c.code))
    }
    for code in ("dashboard.read_own", "dashboard.read_all"):
        perm_id = existing_codes.get(code)
        if perm_id is None:
            continue
        conn.execute(
            sa.delete(user_permissions).where(user_permissions.c.permission_id == perm_id)
        )
        conn.execute(sa.delete(permissions).where(permissions.c.id == perm_id))
