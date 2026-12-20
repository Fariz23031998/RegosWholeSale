"""add pos.toggle_zero_quantity / pos.toggle_zero_price permissions

Employees explicitly allowed users.manage keep access to the catalog toggles.

Revision ID: 048
Revises: 047
Create Date: 2026-12-20

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "048"
down_revision: Union[str, None] = "047"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_PERMISSIONS = [
    ("pos.toggle_zero_quantity", "Toggle showing zero quantity products in catalog"),
    ("pos.toggle_zero_price", "Toggle showing zero price products in catalog"),
]
SOURCE_PERMISSION = "users.manage"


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

    source_id = existing_codes.get(SOURCE_PERMISSION)
    if source_id is None:
        return

    allowed_user_ids = [
        row.user_id
        for row in conn.execute(
            sa.select(user_permissions.c.user_id).where(
                user_permissions.c.permission_id == source_id,
                user_permissions.c.effect == "allow",
            )
        )
    ]

    for code, _ in NEW_PERMISSIONS:
        perm_id = existing_codes[code]
        for user_id in allowed_user_ids:
            existing = conn.execute(
                sa.select(user_permissions.c.id).where(
                    user_permissions.c.user_id == user_id,
                    user_permissions.c.permission_id == perm_id,
                )
            ).first()
            if existing is None:
                conn.execute(
                    sa.insert(user_permissions).values(
                        user_id=user_id,
                        permission_id=perm_id,
                        effect="allow",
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
    for code, _ in NEW_PERMISSIONS:
        perm_id = existing_codes.get(code)
        if perm_id is None:
            continue
        conn.execute(
            sa.delete(user_permissions).where(user_permissions.c.permission_id == perm_id)
        )
        conn.execute(sa.delete(permissions).where(permissions.c.id == perm_id))
