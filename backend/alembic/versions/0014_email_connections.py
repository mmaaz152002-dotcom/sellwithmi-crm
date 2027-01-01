"""Email connections: global email_connections / email_identities /
email_identity_assignments + shadow links on sending_accounts, mailboxes,
email_campaigns, email_sends. Backfills existing SendingAccount/Mailbox
rows idempotently (deterministic uuid5 ids + unique legacy_source_id);
encrypted passwords are copied as-is (still Fernet). Legacy assignments:
campaign+transactional business-wide for accounts, inbox business-wide
(is_legacy, user_id null) for mailboxes so current inbox members keep
access until an admin saves dedicated per-user assignments."""
import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

NS = uuid.UUID("8f3a2c1e-5b4d-4e6f-9a0b-1c2d3e4f5a6b")


def _id(kind, source_id):
    return str(uuid.uuid5(NS, f"{kind}:{source_id}"))


def upgrade():
    op.create_table(
        "email_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("provider", sa.String(30), server_default="smtp", nullable=False),
        sa.Column("host", sa.String(240), server_default="localhost", nullable=False),
        sa.Column("port", sa.Integer(), server_default="587", nullable=False),
        sa.Column("username", sa.String(240), nullable=True),
        sa.Column("password_encrypted", sa.Text(), nullable=True),
        sa.Column("use_tls", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("use_ssl", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("region", sa.String(40), nullable=True),
        sa.Column("configuration_set", sa.String(120), nullable=True),
        sa.Column("access_key_encrypted", sa.Text(), nullable=True),
        sa.Column("secret_key_encrypted", sa.Text(), nullable=True),
        sa.Column("imap_host", sa.String(240), nullable=True),
        sa.Column("imap_port", sa.Integer(), server_default="993", nullable=False),
        sa.Column("imap_username", sa.String(240), nullable=True),
        sa.Column("imap_password_encrypted", sa.Text(), nullable=True),
        sa.Column("imap_use_ssl", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("imap_folder", sa.String(120), server_default="INBOX", nullable=False),
        sa.Column("health_status", sa.String(20), server_default="unknown", nullable=False),
        sa.Column("health_message", sa.String(500), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("legacy_source_id", sa.String(120), nullable=True),
        sa.Column("source", sa.String(60), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("legacy_source_id", name="uq_email_connection_legacy"),
    )
    op.create_index("ix_email_connections_provider", "email_connections", ["provider"])
    op.create_index("ix_email_connections_health_status", "email_connections", ["health_status"])
    op.create_index("ix_email_connections_is_active", "email_connections", ["is_active"])
    op.create_index("ix_email_connections_legacy_source_id", "email_connections", ["legacy_source_id"])
    op.create_index("ix_email_connections_source", "email_connections", ["source"])

    op.create_table(
        "email_identities",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("connection_id", sa.String(36),
                  sa.ForeignKey("email_connections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("from_name", sa.String(160), server_default="", nullable=False),
        sa.Column("from_email", sa.String(320), nullable=False),
        sa.Column("reply_to", sa.String(320), nullable=True),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column("daily_limit", sa.Integer(), server_default="50", nullable=False),
        sa.Column("warmup_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("warmup_start_cap", sa.Integer(), server_default="10", nullable=False),
        sa.Column("warmup_daily_increment", sa.Integer(), server_default="5", nullable=False),
        sa.Column("warmup_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("is_system", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("health_status", sa.String(20), server_default="unknown", nullable=False),
        sa.Column("legacy_source_id", sa.String(120), nullable=True),
        sa.Column("source", sa.String(60), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("legacy_source_id", name="uq_email_identity_legacy"),
    )
    op.create_index("ix_email_identities_connection_id", "email_identities", ["connection_id"])
    op.create_index("ix_email_identities_from_email", "email_identities", ["from_email"])
    op.create_index("ix_email_identities_is_active", "email_identities", ["is_active"])
    op.create_index("ix_email_identities_is_system", "email_identities", ["is_system"])
    op.create_index("ix_email_identities_health_status", "email_identities", ["health_status"])
    op.create_index("ix_email_identities_legacy_source_id", "email_identities", ["legacy_source_id"])
    op.create_index("ix_email_identities_source", "email_identities", ["source"])

    op.create_table(
        "email_identity_assignments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36),
                  sa.ForeignKey("email_identities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("can_campaign", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("can_inbox", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("can_transactional", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_default_campaign", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_default_inbox", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_default_transactional", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_legacy", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("identity_id", "business_id", "user_id",
                            name="uq_email_assignment_identity_business_user"),
    )
    op.create_index("ix_email_identity_assignments_identity_id",
                    "email_identity_assignments", ["identity_id"])
    op.create_index("ix_email_identity_assignments_business_id",
                    "email_identity_assignments", ["business_id"])
    op.create_index("ix_email_identity_assignments_user_id",
                    "email_identity_assignments", ["user_id"])

    for table, columns in (
        ("sending_accounts", [
            sa.Column("email_connection_id", sa.String(36),
                      sa.ForeignKey("email_connections.id", ondelete="SET NULL", name="fk_email_connection"), nullable=True),
            sa.Column("email_identity_id", sa.String(36),
                      sa.ForeignKey("email_identities.id", ondelete="SET NULL", name="fk_email_identity"), nullable=True),
            sa.Column("signature", sa.Text(), nullable=True),
            sa.Column("region", sa.String(40), nullable=True),
            sa.Column("configuration_set", sa.String(120), nullable=True),
            sa.Column("ses_access_key_encrypted", sa.Text(), nullable=True),
            sa.Column("ses_secret_key_encrypted", sa.Text(), nullable=True),
        ]),
        ("mailboxes", [
            sa.Column("email_connection_id", sa.String(36),
                      sa.ForeignKey("email_connections.id", ondelete="SET NULL", name="fk_email_connection"), nullable=True),
            sa.Column("email_identity_id", sa.String(36),
                      sa.ForeignKey("email_identities.id", ondelete="SET NULL", name="fk_email_identity"), nullable=True),
            sa.Column("assignment_user_id", sa.String(36), nullable=True),
        ]),
        ("email_campaigns", [
            sa.Column("email_identity_id", sa.String(36),
                      sa.ForeignKey("email_identities.id", ondelete="SET NULL", name="fk_email_identity"), nullable=True),
        ]),
        ("email_sends", [
            sa.Column("email_identity_id", sa.String(36),
                      sa.ForeignKey("email_identities.id", ondelete="SET NULL", name="fk_email_identity"), nullable=True),
        ]),
    ):
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.add_column(column)
        for column in columns:
            if column.name in {"email_connection_id", "email_identity_id",
                               "assignment_user_id"}:
                op.create_index(f"ix_{table}_{column.name}", table, [column.name])

    _backfill()


def _backfill():
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    connections = sa.table("email_connections", sa.column("id"), sa.column("legacy_source_id"))
    identities = sa.table("email_identities", sa.column("id"), sa.column("legacy_source_id"))

    def existing(table, legacy_id):
        row = bind.execute(sa.select(table.c.id).where(
            table.c.legacy_source_id == legacy_id)).first()
        return row[0] if row else None

    def insert(table_name, values):
        cols = ", ".join(values)
        params = ", ".join(f":{k}" for k in values)
        bind.execute(sa.text(f"INSERT INTO {table_name} ({cols}) VALUES ({params})"), values)

    def ensure_assignment(identity_id, business_id, can_campaign, can_inbox,
                          can_transactional):
        row = bind.execute(sa.text(
            "SELECT id, can_inbox FROM email_identity_assignments "
            "WHERE identity_id=:i AND business_id=:b AND user_id IS NULL"),
            {"i": identity_id, "b": business_id}).first()
        if row:
            if can_inbox and not row[1]:
                bind.execute(sa.text(
                    "UPDATE email_identity_assignments SET can_inbox=:t WHERE id=:id"),
                    {"t": True, "id": row[0]})
            return
        insert("email_identity_assignments", {
            "id": _id("assignment", f"{identity_id}:{business_id}"),
            "identity_id": identity_id, "business_id": business_id, "user_id": None,
            "can_campaign": can_campaign, "can_inbox": can_inbox,
            "can_transactional": can_transactional,
            "is_default_campaign": False, "is_default_inbox": False,
            "is_default_transactional": False, "is_legacy": True,
            "created_at": now, "updated_at": now})

    accounts = bind.execute(sa.text(
        "SELECT id, business_id, name, provider, host, port, username, "
        "password_encrypted, use_tls, use_ssl, from_name, from_email, reply_to, "
        "daily_limit, warmup_enabled, warmup_start_cap, warmup_daily_increment, "
        "warmup_started_at, health_status, health_message, last_checked_at, "
        "is_active, email_identity_id FROM sending_accounts")).mappings().all()
    account_identity = {}
    for acc in accounts:
        if acc["email_identity_id"]:
            account_identity[acc["id"]] = acc["email_identity_id"]
            continue
        legacy_id = f"sending_account:{acc['id']}"
        conn_id = existing(connections, legacy_id) or _id("connection", legacy_id)
        if not existing(connections, legacy_id):
            insert("email_connections", {
                "id": conn_id, "name": acc["name"],
                "provider": acc["provider"] if acc["provider"] in
                            ("smtp", "ses_smtp", "ses_api") else "smtp",
                "host": acc["host"], "port": acc["port"], "username": acc["username"],
                "password_encrypted": acc["password_encrypted"],
                "use_tls": bool(acc["use_tls"]), "use_ssl": bool(acc["use_ssl"]),
                "region": None, "configuration_set": None,
                "access_key_encrypted": None, "secret_key_encrypted": None,
                "imap_host": None, "imap_port": 993, "imap_username": None,
                "imap_password_encrypted": None, "imap_use_ssl": True,
                "imap_folder": "INBOX", "health_status": acc["health_status"],
                "health_message": acc["health_message"],
                "last_checked_at": acc["last_checked_at"],
                "is_active": bool(acc["is_active"]), "legacy_source_id": legacy_id,
                "source": "legacy_migration", "created_at": now, "updated_at": now,
                "deleted_at": None})
        ident_id = existing(identities, legacy_id) or _id("identity", legacy_id)
        if not existing(identities, legacy_id):
            insert("email_identities", {
                "id": ident_id, "connection_id": conn_id, "name": acc["name"],
                "from_name": acc["from_name"] or "", "from_email": acc["from_email"],
                "reply_to": acc["reply_to"], "signature": None,
                "daily_limit": acc["daily_limit"],
                "warmup_enabled": bool(acc["warmup_enabled"]),
                "warmup_start_cap": acc["warmup_start_cap"],
                "warmup_daily_increment": acc["warmup_daily_increment"],
                "warmup_started_at": acc["warmup_started_at"],
                "is_active": bool(acc["is_active"]), "is_system": False,
                "health_status": acc["health_status"], "legacy_source_id": legacy_id,
                "source": "legacy_migration", "created_at": now, "updated_at": now,
                "deleted_at": None})
        bind.execute(sa.text(
            "UPDATE sending_accounts SET email_connection_id=:c, "
            "email_identity_id=:i WHERE id=:id"),
            {"c": conn_id, "i": ident_id, "id": acc["id"]})
        ensure_assignment(ident_id, acc["business_id"], True, False, True)
        account_identity[acc["id"]] = ident_id

    mailboxes = bind.execute(sa.text(
        "SELECT id, business_id, name, email_address, imap_host, imap_port, "
        "imap_username, password_encrypted, use_ssl, folder, sending_account_id, "
        "is_active, email_identity_id FROM mailboxes")).mappings().all()
    for box in mailboxes:
        if box["email_identity_id"]:
            continue
        ident_id = None
        conn_id = None
        if box["sending_account_id"] in account_identity:
            # Merge into the linked sending account's identity/connection,
            # unless another mailbox already claimed its IMAP settings.
            candidate = account_identity[box["sending_account_id"]]
            row = bind.execute(sa.text(
                "SELECT connection_id FROM email_identities WHERE id=:i"),
                {"i": candidate}).first()
            if row:
                imap = bind.execute(sa.text(
                    "SELECT imap_host FROM email_connections WHERE id=:c"),
                    {"c": row[0]}).first()
                if imap and not imap[0]:
                    ident_id, conn_id = candidate, row[0]
        if ident_id is None:
            legacy_id = f"mailbox:{box['id']}"
            conn_id = existing(connections, legacy_id) or _id("connection", legacy_id)
            if not existing(connections, legacy_id):
                insert("email_connections", {
                    "id": conn_id, "name": box["name"], "provider": "smtp",
                    "host": "localhost", "port": 1025, "username": None,
                    "password_encrypted": None, "use_tls": False, "use_ssl": False,
                    "region": None, "configuration_set": None,
                    "access_key_encrypted": None, "secret_key_encrypted": None,
                    "imap_host": None, "imap_port": 993, "imap_username": None,
                    "imap_password_encrypted": None, "imap_use_ssl": True,
                    "imap_folder": "INBOX", "health_status": "unknown",
                    "health_message": None, "last_checked_at": None,
                    "is_active": bool(box["is_active"]),
                    "legacy_source_id": legacy_id, "source": "legacy_migration",
                    "created_at": now, "updated_at": now, "deleted_at": None})
            ident_id = existing(identities, legacy_id) or _id("identity", legacy_id)
            if not existing(identities, legacy_id):
                insert("email_identities", {
                    "id": ident_id, "connection_id": conn_id, "name": box["name"],
                    "from_name": "", "from_email": box["email_address"],
                    "reply_to": None, "signature": None, "daily_limit": 50,
                    "warmup_enabled": False, "warmup_start_cap": 10,
                    "warmup_daily_increment": 5, "warmup_started_at": None,
                    "is_active": bool(box["is_active"]), "is_system": False,
                    "health_status": "unknown", "legacy_source_id": legacy_id,
                    "source": "legacy_migration", "created_at": now,
                    "updated_at": now, "deleted_at": None})
        bind.execute(sa.text(
            "UPDATE email_connections SET imap_host=:h, imap_port=:p, "
            "imap_username=:u, imap_password_encrypted=:pw, imap_use_ssl=:ssl, "
            "imap_folder=:f WHERE id=:id AND imap_host IS NULL"),
            {"h": box["imap_host"], "p": box["imap_port"], "u": box["imap_username"],
             "pw": box["password_encrypted"], "ssl": bool(box["use_ssl"]),
             "f": box["folder"], "id": conn_id})
        bind.execute(sa.text(
            "UPDATE mailboxes SET email_connection_id=:c, email_identity_id=:i "
            "WHERE id=:id"), {"c": conn_id, "i": ident_id, "id": box["id"]})
        ensure_assignment(ident_id, box["business_id"], False, True, False)


def downgrade():
    for table, columns in (
        ("email_sends", ["email_identity_id"]),
        ("email_campaigns", ["email_identity_id"]),
        ("mailboxes", ["assignment_user_id", "email_identity_id", "email_connection_id"]),
        ("sending_accounts", ["ses_secret_key_encrypted", "ses_access_key_encrypted",
                              "configuration_set", "region", "signature",
                              "email_identity_id", "email_connection_id"]),
    ):
        for column in columns:
            if column in {"email_connection_id", "email_identity_id",
                          "assignment_user_id"}:
                op.drop_index(f"ix_{table}_{column}", table_name=table)
            with op.batch_alter_table(table) as batch:
                batch.drop_column(column)
    op.drop_table("email_identity_assignments")
    op.drop_table("email_identities")
    op.drop_table("email_connections")
