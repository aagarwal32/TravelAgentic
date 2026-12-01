"""Run with the backend stopped: python -m scripts.migrate_email_verification."""
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from db.database import engine


def migrate_database(bind=engine) -> None:
    with bind.begin() as conn:
        # sqlite3 otherwise autocommits DDL before the first data change.
        if bind.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        inspector = sa.inspect(conn)
        if not inspector.has_table("users"):
            return
        columns = {column["name"] for column in inspector.get_columns("users")}
        operations = Operations(MigrationContext.configure(conn))
        if "email_verified" not in columns:
            operations.add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
            conn.execute(sa.text("UPDATE users SET email_verified = true"))
        additions = (
            sa.Column("credential_version", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("verification_digest", sa.String(64)), sa.Column("verification_expires", sa.BigInteger()),
            sa.Column("reset_digest", sa.String(64)), sa.Column("reset_expires", sa.BigInteger()),
        )
        for column in additions:
            if column.name not in columns:
                operations.add_column("users", column)


if __name__ == "__main__":
    migrate_database()
    print("Email verification schema is ready.")
