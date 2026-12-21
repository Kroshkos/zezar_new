import json
import shutil
from collections import deque
from math import ceil
from pathlib import Path
from threading import Lock

from fastapi import APIRouter
from fastapi.responses import FileResponse
from sqlalchemy import func, select

from . import backup
from .access import Auth, Page, check, digest, one, record
from .db import data
from .orgs import Version
from .schema_001 import account, audit, org, session
from .schema_003 import link, notice
from .schema_004 import maintenance

router = APIRouter(tags=["И4 · Эксплуатация"])
metrics = deque(maxlen=20000)
mutex = Lock()


def observe(method, status, ms):
    with mutex:
        metrics.append((method, status, ms))


def stat():
    with mutex:
        rows = list(metrics)

    def p95(values):
        return (
            round(sorted(values)[ceil(len(values) * 0.95) - 1], 1) if values else None
        )

    return dict(
        samples=len(rows),
        errors=sum(x[1] >= 500 for x in rows),
        read_p95=p95([x[2] for x in rows if x[0] == "GET"]),
        write_p95=p95([x[2] for x in rows if x[0] not in ("GET", "HEAD", "OPTIONS")]),
    )


@router.get("/orgs/current/audit")
def company(c=Auth, page=Page):
    c.scope(True)
    return page(
        c.db,
        select(audit).where(audit.c.tenant_id == c.tid).order_by(audit.c.at.desc()),
    )


@router.get("/operator/audit")
def global_audit(c=Auth, page=Page):
    c.platform()
    return page(c.db, select(audit).order_by(audit.c.at.desc()))


def backup_auth(c):
    c.platform()


@router.get("/operator/backups")
def list_backups(c=Auth):
    backup_auth(c)
    return {"items": backup.listing()}


# Backup creation must not use a request transaction while reserving SQLite's writer.
from contextlib import contextmanager

from fastapi import Request

from .access import Context, transaction


def standalone(request):
    with contextmanager(transaction)() as db:
        c = Context(request, db)
        c.platform()
        return c.uid, c.tid


@router.post("/operator/backups")
def new_backup(request: Request):
    standalone(request)
    return backup.create()


@router.get("/operator/backups/{id}/download")
def download(id: str, c=Auth):
    backup_auth(c)
    p = backup.lookup(id)
    check(p, 404)
    c.log("backup.download", id)
    return FileResponse(p, media_type="application/zip", filename=p.name)


@router.post("/operator/backups/{id}/restore-test")
def restore(id: str, request: Request):
    standalone(request)
    check(backup.lookup(id), 404)
    return backup.test_restore(id)


@router.get("/operator/panel")
def panel(c=Auth):
    c.platform()
    db = backup.dbpath()
    disk = shutil.disk_usage(data)
    p = backup.root / "last-restore.json"
    return dict(
        **stat(),
        queue=c.db.scalar(
            select(func.count())
            .select_from(notice)
            .where(notice.c.channel_state == "queued")
        ),
        db_bytes=db.stat().st_size,
        volume_total=disk.total,
        volume_free=disk.free,
        backups=backup.listing()[:1],
        restore=json.loads(p.read_text()) if p.is_file() else None,
        maintenance=banner(c.db),
    )


def banner(db):
    r = one(db, maintenance, id="platform")
    return (
        dict(enabled=r.enabled, message=r.message, version=r.version)
        if r
        else dict(enabled=False, message="", version=1)
    )


class Banner(Version):
    enabled: bool
    message: str = ""


@router.post("/operator/maintenance")
def set_banner(b: Banner, c=Auth):
    c.platform()
    r = banner(c.db)
    check(
        r["version"] == b.version,
        409,
        details={
            "current": r,
            "conflicts": ["enabled", "message"],
            "author": c.user.display_name,
        },
    )
    values = dict(enabled=b.enabled, message=b.message, version=b.version + 1)
    if one(c.db, maintenance, id="platform"):
        c.db.execute(
            maintenance.update().where(maintenance.c.id == "platform").values(**values)
        )
    else:
        c.db.execute(
            maintenance.insert().values(id="platform", tenant_id=None, **values)
        )
    c.log("maintenance", "platform")
    return values


@router.delete("/me")
def anonymize(c=Auth):
    check(
        not c.op and not c.s.impersonated,
        409,
        "Для оператора требуется передача полномочий",
    )
    orgs = c.db.execute(
        select(org).where(
            org.c.account_id == c.uid,
            org.c.status == "active",
            org.c.org_role == "org_admin",
        )
    ).mappings()
    for m in orgs:
        check(
            c.db.scalar(
                select(func.count())
                .select_from(org)
                .where(
                    org.c.tenant_id == m.tenant_id,
                    org.c.status == "active",
                    org.c.org_role == "org_admin",
                )
            )
            > 1,
            409,
            "Назначьте другого администратора",
        )
    from .schema_007 import credential

    c.db.execute(credential.delete().where(credential.c.id == c.uid))
    # Preserve all content and IDs. PII removed from current profile; historical free text is retained.
    c.db.execute(
        account.update()
        .where(account.c.id == c.uid)
        .values(
            yandex_sub="anon:" + digest(c.user.yandex_sub),
            email="",
            display_name="Удалённый пользователь",
            avatar_path=None,
            telegram_chat_id=None,
            status="anonymized",
        )
    )
    if c.user.avatar_path:
        f = Path(c.user.avatar_path)
        if f.resolve().is_relative_to(data.resolve()):
            f.unlink(missing_ok=True)
    c.db.execute(
        session.update()
        .where(session.c.account_id == c.uid)
        .values(
            revoked_at=__import__("time").time_ns() // 10**9, ip=None, user_agent=None
        )
    )
    c.db.execute(link.update().where(link.c.account_id == c.uid).values(used=1))
    c.db.execute(
        notice.update()
        .where(notice.c.account_id == c.uid, notice.c.channel_state == "queued")
        .values(channel_state="cancelled")
    )
    record(c.db, c.tid, c.uid, "account.anonymize", c.uid)
    return {"anonymized": True}
