"""SQLite system state: users, requests, actions (with undo), audit log."""
import json
import sqlite3
import time
import os

DB_PATH = os.environ.get("DESK_DB", os.path.join(os.path.dirname(__file__), "..", "desk.db"))

SEED_USERS = [
    # id, name, role, identity_verified
    ("S1001", "Student A", "student", 1),
    ("S1002", "Student B", "student", 0),
    ("S1003", "Student C", "student", 1),
    ("STAFF01", "Desk Officer", "staff", 1),
]


def connect(path=None):
    con = sqlite3.connect(path or DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT, role TEXT, verified INT);
        CREATE TABLE IF NOT EXISTS requests(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, requester TEXT, text TEXT,
            status TEXT, decisions TEXT);
        CREATE TABLE IF NOT EXISTS actions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, request_id INT, kind TEXT,
            payload TEXT, status TEXT, reversible INT);
        CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, request_id INT, actor TEXT,
            event TEXT, detail TEXT);
        """
    )
    if not con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        con.executemany("INSERT INTO users VALUES (?,?,?,?)", SEED_USERS)
    con.commit()
    return con


def audit(con, request_id, actor, event, detail=None):
    con.execute(
        "INSERT INTO audit(ts,request_id,actor,event,detail) VALUES (?,?,?,?,?)",
        (time.time(), request_id, actor, event, json.dumps(detail, default=str)),
    )
    con.commit()


def get_user(con, uid):
    r = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return dict(r) if r else None
