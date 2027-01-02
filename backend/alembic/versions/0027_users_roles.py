"""Users + User Roles module.

- user_roles table seeded with system roles (owner/admin/manager/cfo/
  sales/team/finance/viewer) and their default permission matrix.
- users.role_key (one global role), business_access_all, must_change_password,
  last_login_at. Derived from legacy per-business memberships: global role =
  highest membership role (owner -> admin), business access = existing
  memberships (access_all only when member of every business AND admin/owner,
  so nobody gains access they did not have; memberships then synced).
- action_tokens.data JSON invite payload; role columns widened to 50.
"""
import json
import uuid

from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "user_roles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("key", sa.String(50), nullable=False, unique=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("permissions", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="99"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_user_roles_key", "user_roles", ["key"])
    op.add_column("users", sa.Column("role_key", sa.String(50),
                                     nullable=False, server_default="viewer"))
    op.add_column("users", sa.Column("business_access_all", sa.Boolean(),
                                     nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("must_change_password", sa.Boolean(),
                                     nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("last_login_at",
                                     sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_users_role_key", "users", ["role_key"])
    op.add_column("action_tokens", sa.Column("data", sa.Text(), nullable=True))
    with op.batch_alter_table("memberships") as batch:
        batch.alter_column("role", type_=sa.String(50))
    with op.batch_alter_table("action_tokens") as batch:
        batch.alter_column("role", type_=sa.String(50))

    from app.permissions import ALL_PERMISSIONS, PERMISSIONS, ROLE_META, ROLE_RANK
    conn = op.get_bind()
    roles = sa.table("user_roles", sa.column("id"), sa.column("key"),
                     sa.column("name"), sa.column("description"),
                     sa.column("permissions"), sa.column("is_system"),
                     sa.column("sort_order"))
    for key, (name, desc, sort) in ROLE_META.items():
        perms = ALL_PERMISSIONS if "*" in PERMISSIONS[key] else sorted(PERMISSIONS[key])
        conn.execute(roles.insert().values(
            id=str(uuid.uuid4()), key=key, name=name, description=desc,
            permissions=json.dumps(perms), is_system=True, sort_order=sort))

    users = conn.execute(sa.text("SELECT id FROM users")).fetchall()
    total_businesses = conn.execute(sa.text(
        "SELECT COUNT(*) FROM businesses WHERE deleted_at IS NULL")).scalar() or 0
    for (user_id,) in users:
        rows = conn.execute(sa.text(
            "SELECT business_id, role FROM memberships WHERE user_id = :u"),
            {"u": user_id}).fetchall()
        if rows:
            best = max((r[1] for r in rows), key=lambda r: ROLE_RANK.get(r, 0))
            global_role = "admin" if best == "owner" else best
        else:
            global_role = "viewer"
        access_all = bool(rows) and total_businesses > 0 \
            and len({r[0] for r in rows}) >= total_businesses \
            and global_role == "admin"
        conn.execute(sa.text(
            "UPDATE users SET role_key = :r, business_access_all = :a WHERE id = :u"),
            {"r": global_role, "a": access_all, "u": user_id})
        conn.execute(sa.text(
            "UPDATE memberships SET role = :r WHERE user_id = :u"),
            {"r": global_role, "u": user_id})


def downgrade():
    op.drop_column("action_tokens", "data")
    op.drop_index("ix_users_role_key", table_name="users")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "must_change_password")
    op.drop_column("users", "business_access_all")
    op.drop_column("users", "role_key")
    op.drop_index("ix_user_roles_key", table_name="user_roles")
    op.drop_table("user_roles")
