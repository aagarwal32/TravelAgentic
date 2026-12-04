"""Run from backend with python -m scripts.migrate_google_auth before starting an existing deployment."""

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

from db.database import engine


def migrate(connection: sa.Connection) -> None:
    inspector = sa.inspect(connection)
    if not inspector.has_table("users"):
        return  # A fresh install gets the current schema at startup.
    columns = {col["name"]: col for col in inspector.get_columns("users")}
    if "google_sub" in columns and columns["hashed_password"]["nullable"]:
        return
    operations = Operations(MigrationContext.configure(connection))
    with operations.batch_alter_table("users") as batch:
        if "google_sub" not in columns:
            batch.add_column(sa.Column("google_sub", sa.String(255), nullable=True))
            batch.create_unique_constraint("uq_users_google_sub", ["google_sub"])
        batch.alter_column("hashed_password", existing_type=sa.String(255), nullable=True)


def migrate_database(bind=engine) -> None:
    with bind.connect() as conn:
        if bind.dialect.name != "sqlite":
            with conn.begin():
                migrate(conn)
            return
        # SQLite rebuilds users. Disable cascading deletes on this connection only,
        # then check every foreign key before committing the replacement table.
        foreign_keys = conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            migrate(conn)
            if conn.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise RuntimeError("Foreign key check failed; migration rolled back.")
            conn.commit()
        finally:
            conn.rollback()
            conn.exec_driver_sql(f"PRAGMA foreign_keys={int(foreign_keys)}")


if __name__ == "__main__":
    migrate_database()
    print("Authentication schema is ready.")
