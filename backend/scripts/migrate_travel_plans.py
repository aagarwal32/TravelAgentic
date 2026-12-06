"""Run with the backend stopped: python -m scripts.migrate_travel_plans.

Adds the travel_plans table (saved plans, models/travel_plan.py) with its indexes and the
unique (user_id, generation_id) constraint to an existing database. It changes no other table
and can be rerun: an existing travel_plans table is left alone. Fresh databases get the table
at startup (create_tables), like every other table.
"""
import sqlalchemy as sa

import models  # noqa: F401  registers users (the table's foreign key) on Base.metadata
from db.database import engine
from models.travel_plan import TravelPlan


def migrate_database(bind=engine) -> None:
    with bind.begin() as conn:
        # sqlite3 otherwise autocommits each DDL statement: the table and its indexes go together
        if bind.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        if not sa.inspect(conn).has_table("users"):
            return  # A fresh install gets the current schema at startup.
        TravelPlan.__table__.create(conn, checkfirst=True)


if __name__ == "__main__":
    migrate_database()
    print("Travel plans schema is ready.")
