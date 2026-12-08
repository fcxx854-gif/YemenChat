import sqlite3
import threading
from backend.config import DB_PATH, SCHEMA_PATH

db_lock = threading.Lock()

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

def init_db():
    with db_lock:
        conn = get_db()
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        # Safe auto-migration for existing databases
        for col_sql in (
            "ALTER TABLE messages ADD COLUMN edited INTEGER DEFAULT 0",
            "ALTER TABLE messages ADD COLUMN forwarded INTEGER DEFAULT 0",
        ):
            try:
                conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass
        conn.commit()
        conn.close()
