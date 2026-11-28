import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from merge import encode, export, initial_state, merge, parse_backup

DATABASE = Path(os.environ.get("DATABASE", "data/musicfree.db"))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def initialize():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS blobs(
            hash TEXT PRIMARY KEY, body BLOB NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS versions(
            id INTEGER PRIMARY KEY, state BLOB NOT NULL, snapshot TEXT NOT NULL REFERENCES blobs(hash),
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reason TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, version INTEGER REFERENCES versions(id), actor TEXT NOT NULL,
            source TEXT REFERENCES blobs(hash), conflicts BLOB NOT NULL,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("""CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY, value INTEGER NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO settings VALUES ('paused', 0)")


@contextmanager
def transaction(write=True):
    db = sqlite3.connect(DATABASE, timeout=15, isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def add_blob(db, raw):
    key = digest(raw)
    db.execute("INSERT OR IGNORE INTO blobs VALUES (?, ?)", (key, raw))
    return key


def current(db):
    row = db.execute("""SELECT versions.id, versions.state, snapshot, body, created
                        FROM versions JOIN blobs ON snapshot=hash
                        ORDER BY versions.id DESC LIMIT 1""").fetchone()
    return row or (None, encode(initial_state()), None, None, None)


def publish(db, state, reason):
    snapshot = add_blob(db, encode(export(state)))
    return db.execute("INSERT INTO versions(state,snapshot,reason) VALUES (?,?,?)",
                      (encode(state), snapshot, reason)).lastrowid


class Paused(Exception):
    pass


def upload(raw, actor):
    items = parse_backup(raw)
    with transaction() as db:
        if db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()[0]:
            raise Paused()
        version, before, *_ = current(db)
        first = version is None
        state = json.loads(before)
        conflicts = merge(state, items)
        source = add_blob(db, raw)
        if first or encode(state) != before:
            version = publish(db, state, "upload")
        db.execute("INSERT INTO events(version,actor,source,conflicts) VALUES (?,?,?,?)",
                   (version, actor, source, encode(conflicts)))
        return first


def main():
    parser = argparse.ArgumentParser(description="管理 MusicFree 备份")
    parser.add_argument("action", choices=["history", "verify", "export", "raw", "rollback", "resume", "prune"])
    parser.add_argument("value", nargs="?")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    initialize()
    with transaction() as db:
        if args.action == "history":
            for row in db.execute("SELECT id,created,reason,snapshot FROM versions ORDER BY id DESC"):
                print(*row)
            for row in db.execute("SELECT id,created,version,actor,source,conflicts FROM events ORDER BY id DESC LIMIT 50"):
                print("event", *row[:-1], row[-1].decode())
        elif args.action == "verify":
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise SystemExit("SQLite integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise SystemExit("SQLite foreign key check failed")
            for key, raw in db.execute("SELECT hash,body FROM blobs"):
                if digest(raw) != key:
                    raise SystemExit(f"SHA-256 mismatch: {key}")
            for version, state, snapshot in db.execute("SELECT id,state,snapshot FROM versions"):
                if digest(encode(export(json.loads(state)))) != snapshot:
                    raise SystemExit(f"Snapshot mismatch: {version}")
            print("OK")
        elif args.action == "resume":
            db.execute("UPDATE settings SET value=0 WHERE key='paused'")
        elif args.action == "prune":
            keep = int(args.value)
            if keep < 1:
                raise SystemExit("至少保留一个发布版本")
            db.execute("DELETE FROM events WHERE version NOT IN (SELECT id FROM versions ORDER BY id DESC LIMIT ?)", (keep,))
            db.execute("DELETE FROM versions WHERE id NOT IN (SELECT id FROM versions ORDER BY id DESC LIMIT ?)", (keep,))
            db.execute("DELETE FROM blobs WHERE hash NOT IN (SELECT snapshot FROM versions UNION SELECT source FROM events WHERE source IS NOT NULL)")
        elif args.action == "raw":
            row = db.execute("SELECT body FROM blobs WHERE hash=?", (args.value,)).fetchone()
            if not row or not args.output:
                parser.error("需要有效哈希和 --output")
            with args.output.open("xb") as output:
                output.write(row[0])
        else:
            row = db.execute("""SELECT state, body FROM versions JOIN blobs ON snapshot=hash
                                WHERE versions.id=?""", (args.value,)).fetchone()
            if not row:
                parser.error("需要有效的发布版本号")
            if args.action == "export":
                if not args.output:
                    parser.error("需要 --output")
                with args.output.open("xb") as output:
                    output.write(row[1])
            else:
                state = json.loads(row[0])
                if encode(export(state)) != row[1]:
                    raise SystemExit("快照校验失败")
                db.execute("UPDATE settings SET value=1 WHERE key='paused'")
                print(publish(db, state, f"rollback:{args.value}"))


if __name__ == "__main__":
    main()
