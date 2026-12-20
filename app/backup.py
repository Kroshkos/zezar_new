"""SQLite .backup plus WAL archival and isolated restore checks [D50,D63,A16]."""

import asyncio
import hashlib
import json
import os
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from .db import data, engine

root = data / "backups"
lock = Lock()


def dbpath():
    p = engine.url.database
    if engine.dialect.name != "sqlite" or not p or p == ":memory:":
        raise RuntimeError("SQLite file required")
    return Path(p)


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def create(kind="manual"):
    with lock:
        root.mkdir(parents=True, exist_ok=True)
        key = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + "-" + kind
        final = root / (key + ".zip")
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            temp = Path(tmp)
            snap = temp / "db.sqlite3"
            # The writer reservation makes attachment references and WAL copy consistent.
            live = dbpath()
            with closing(sqlite3.connect(live, timeout=10)) as guard:
                guard.execute("BEGIN IMMEDIATE")
                with (
                    closing(sqlite3.connect(live, timeout=10)) as source,
                    closing(sqlite3.connect(snap)) as dst,
                ):
                    source.backup(dst)
                    if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                        raise RuntimeError("backup corruption")
                    if dst.execute("PRAGMA foreign_key_check").fetchone():
                        raise RuntimeError("foreign key corruption")
                    tables = {
                        x[0]
                        for x in dst.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }
                    paths = (
                        [r[0] for r in dst.execute("SELECT path FROM attachment")]
                        if "attachment" in tables
                        else []
                    )
                    avatars = [
                        r[0]
                        for r in dst.execute(
                            "SELECT avatar_path FROM account WHERE avatar_path IS NOT NULL"
                        )
                    ]
                wal = Path(str(live) + "-wal")
                files = {"db.sqlite3": snap}
                if wal.exists():
                    files["wal-archive.sqlite-wal"] = wal
                for value in paths:
                    f = data / value
                    if (
                        not f.resolve().is_relative_to(data.resolve())
                        or not f.is_file()
                    ):
                        raise RuntimeError("missing attachment")
                    files[str(f.relative_to(data))] = f
                for value in avatars:
                    f = Path(value)
                    if not f.is_absolute():
                        f = data / f
                    if f.resolve().is_relative_to(data.resolve()) and f.is_file():
                        files[str(f.relative_to(data))] = f
                for f in (data / "offboarding").glob("*/*.json"):
                    files[str(f.relative_to(data))] = f
                manifest = {
                    "created": time.time(),
                    "kind": kind,
                    "sha256": {k: checksum(f) for k, f in files.items()},
                }
                tempzip = temp / "bundle.zip"
                with zipfile.ZipFile(tempzip, "w", zipfile.ZIP_DEFLATED) as z:
                    for k, f in files.items():
                        z.write(f, k)
                    z.writestr("manifest.json", json.dumps(manifest))
                tempzip.replace(final)
            return info(final)


def info(p):
    return dict(
        id=p.stem,
        bytes=p.stat().st_size,
        created=p.stat().st_mtime,
        kind=p.stem.rsplit("-", 1)[-1],
    )


def listing():
    return [info(p) for p in sorted(root.glob("*.zip"), reverse=True)]


def lookup(key):
    if not key or any(c not in "0123456789T-abcdefghijklmnopqrstuvwxyz" for c in key):
        return None
    p = root / (key + ".zip")
    return p if p.is_file() else None


def test_restore(key):
    path = lookup(key)
    if path is None:
        raise FileNotFoundError
    start = time.monotonic()
    with tempfile.TemporaryDirectory(dir=root) as tmp, zipfile.ZipFile(path) as z:
        target = Path(tmp)
        manifest = json.loads(z.read("manifest.json"))
        for k, expected in manifest["sha256"].items():
            h = hashlib.sha256()
            dest = target / "db.sqlite3" if k == "db.sqlite3" else None
            with z.open(k) as src:
                with dest.open("wb") if dest else open(os.devnull, "wb") as out:
                    while chunk := src.read(1024 * 1024):
                        h.update(chunk)
                        out.write(chunk)
            if h.hexdigest() != expected:
                raise RuntimeError("checksum mismatch")
        with closing(sqlite3.connect(target / "db.sqlite3")) as restored:
            if (
                restored.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                or restored.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise RuntimeError("restore check failed")
            counts = {
                name: restored.execute(
                    'SELECT COUNT(*) FROM "' + name.replace('"', '""') + '"'
                ).fetchone()[0]
                for (name,) in restored.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
    result = dict(
        id=key,
        ok=True,
        seconds=time.monotonic() - start,
        checked_at=time.time(),
        counts=counts,
    )
    (root / "last-restore.json").write_text(json.dumps(result))
    return result


def scheduled():
    rows = listing()
    now = datetime.now(timezone.utc)
    bykind = {
        kind: [r for r in rows if r["kind"] == kind]
        for kind in ("quarter", "daily", "weekly")
    }

    def expired(kind, age):
        return not bykind[kind] or time.time() - bykind[kind][0]["created"] >= age

    if expired("quarter", 900):
        create("quarter")
    if expired("daily", 86400) and (now.hour < 5 or not bykind["daily"]):
        create("daily")
    if expired("weekly", 604800):
        create("weekly")
    for kind, keep in [("quarter", 96), ("daily", 14), ("weekly", 8)]:
        for row in [r for r in listing() if r["kind"] == kind][keep:]:
            path = lookup(row["id"])
            if path:
                path.unlink()
    last = root / "last-restore.json"
    if not last.exists() or time.time() - last.stat().st_mtime >= 30 * 86400:
        rows = listing()
        if rows:
            test_restore(rows[0]["id"])


async def worker():
    while True:
        try:
            await asyncio.to_thread(scheduled)
        except Exception:
            import logging

            logging.getLogger("uvicorn.error").exception("backup worker failed")
        await asyncio.sleep(30)
