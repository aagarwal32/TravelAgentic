import os
import unittest
from unittest.mock import patch

import sqlalchemy as sa

with patch.dict(os.environ, {"SECRET_KEY": "migration-test-only", "DATABASE_URL": "sqlite://"}):
    from scripts.migrate_google_auth import migrate_database


class MigrationTests(unittest.TestCase):
    def test_existing_user_hash_chats_indexes_and_foreign_keys_survive_rerun(self):
        engine = sa.create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as conn:
            for sql in (
                "PRAGMA foreign_keys=ON",
                "CREATE TABLE users(id INTEGER PRIMARY KEY, username VARCHAR(25) NOT NULL, "
                "email VARCHAR(255) NOT NULL, hashed_password VARCHAR(255) NOT NULL)",
                "CREATE UNIQUE INDEX ix_users_email ON users(email)",
                "CREATE UNIQUE INDEX ix_users_username ON users(username)",
                "CREATE TABLE chats(id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE)",
                "INSERT INTO users VALUES (14, 'existing', 'existing@example.com', 'original-hash')",
                "INSERT INTO chats VALUES (9, 14)",
            ):
                conn.exec_driver_sql(sql)

        migrate_database(engine)
        migrate_database(engine)
        with engine.begin() as conn:
            self.assertEqual(conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one(), 1)
            self.assertEqual(conn.exec_driver_sql(
                "SELECT users.id, hashed_password FROM users JOIN chats ON users.id=chats.user_id"
            ).one(), (14, "original-hash"))
            conn.exec_driver_sql("INSERT INTO users VALUES (15,'test','test@example.com',NULL,'subject')")
            for values in ("16,'another','another@example.com',NULL,'subject'",
                           "17,'existing','another@example.com','hash',NULL",
                           "18,'another','existing@example.com','hash',NULL"):
                with self.assertRaises(sa.exc.IntegrityError):
                    conn.exec_driver_sql(f"INSERT INTO users VALUES ({values})")
