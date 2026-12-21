import os
from time import time_ns

from fastapi import APIRouter, Query
from sqlalchemy import select, update

from . import events
from .access import Auth, Page, check, digest, now, one, token
from .domain import COST
from .orgs import Body, Name, Version
from .schema_001 import account
from .schema_003 import activity, link, notice, preferences
from .schema_005 import plan

router = APIRouter(tags=["И3 · Уведомления и лента"])
bot_name = None


class Channels(Body):
    in_app: bool
    telegram: bool


class Prefs(Version):
    channels: dict[str, Channels]


class Read(Body):
    ids: list[Name]


@router.get("/workspaces/{id}/activity")
def feed(
    id: str,
    plan_id: str | None = None,
    actor_id: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    c=Auth,
    page=Page,
):
    w = c.workspace(id)
    rights = c.rights(w)
    budget = "budget:read" in rights
    a = activity.c
    if plan_id:
        p = one(c.db, plan, tenant_id=c.tid, workspace_id=id, id=plan_id)
        check(p, 404)
        check(p.status != "blocked", 423, "План заблокирован")
    q = (
        select(activity)
        .join(
            plan,
            (a.plan_id == plan.c.id)
            & (a.tenant_id == plan.c.tenant_id)
            & (a.workspace_id == plan.c.workspace_id),
        )
        .where(a.tenant_id == c.tid, a.workspace_id == id, plan.c.status != "blocked")
    )
    if not budget:
        q = q.where(a.restricted.is_(False))
    if actor_id:
        check("members:read" in rights)
    for key, val in [
        ("plan_id", plan_id),
        ("actor_id", actor_id),
        ("target_kind", target_kind),
        ("target_id", target_id),
    ]:
        if val:
            q = q.where(a[key] == val)

    def show(r):
        out = {
            k: r[k]
            for k in ("id", "created", "plan_id", "action", "target_kind", "target_id")
        }
        if "members:read" in rights:
            out.update(
                actor_id=r.actor_id,
                author=(
                    one(c.db, account, id=r.actor_id) or {"display_name": "Планировщик"}
                )["display_name"],
            )
        for k in ("before_json", "after_json"):
            out[k] = {f: v for f, v in r[k].items() if budget or f not in COST}
        return out

    return page(c.db, q.order_by(a.created.desc()), show)


def personal(c):
    c.scope()
    check(not c.s.impersonated)


@router.get("/me/notifications")
def prefs(c=Auth):
    personal(c)
    return dict(
        **events.settings(c.db, c.tid, c.uid),
        telegram_linked=bool(c.user.telegram_chat_id),
    )


@router.patch("/me/notifications")
def configure(b: Prefs, c=Auth):
    personal(c)
    check(b.channels and b.channels.keys() <= set(events.EVENTS), 422)
    current = events.settings(c.db, c.tid, c.uid)
    check(
        b.version == current["version"],
        409,
        "Ваша версия устарела",
        dict(current=current, author=c.user.display_name, conflicts=["channels"]),
    )
    values = {**current["channels"], **b.model_dump()["channels"]}
    row = one(c.db, preferences, tenant_id=c.tid, account_id=c.uid)
    if row:
        c.update(preferences, row, b.version, settings=values)
    else:
        c.db.execute(
            preferences.insert().values(
                tenant_id=c.tid,
                account_id=c.uid,
                version=2,
                created=time_ns(),
                settings=values,
            )
        )
    return prefs(c)


def inbox(c, unread=False, ids=None):
    personal(c)
    q = select(notice).filter_by(tenant_id=c.tid, account_id=c.uid, in_app=True)
    if unread:
        q = q.where(notice.c.read_at.is_(None))
    if ids is not None:
        q = q.where(notice.c.id.in_(ids))
    cache = {}
    for n in c.db.execute(q.order_by(notice.c.created.desc())).mappings():
        key = (
            n.workspace_id,
            n.plan_id,
            n.restricted,
            n.event_type,
            n.payload_json.get("session_id"),
        )
        if key not in cache:
            cache[key] = events.visible(c.db, n)
        if cache[key]:
            yield n


@router.get("/notifications")
def center(limit: int = Query(50, ge=1), offset: int = Query(0, ge=0), c=Auth):
    rows = list(inbox(c))
    return dict(
        total=len(rows),
        items=[
            {
                **{
                    k: n[k]
                    for k in (
                        "id",
                        "created",
                        "event_type",
                        "workspace_id",
                        "plan_id",
                        "read_at",
                    )
                },
                **(
                    {"reminder_hours": n.payload_json["reminder_hours"]}
                    if n.event_type == "dilts_assigned"
                    and "reminder_hours" in n.payload_json
                    else {}
                ),
            }
            for n in rows[offset : offset + limit]
        ],
    )


@router.get("/notifications/unread-count")
def count(c=Auth):
    return {"count": sum(1 for _ in inbox(c, True))}


@router.post("/notifications/read")
def read(b: Read, c=Auth):
    ids = {n.id for n in inbox(c, ids=b.ids)}
    check(ids == set(b.ids), 404)
    c.db.execute(
        update(notice)
        .where(
            notice.c.tenant_id == c.tid,
            notice.c.account_id == c.uid,
            notice.c.id.in_(ids),
            notice.c.read_at.is_(None),
        )
        .values(read_at=now(), version=notice.c.version + 1)
    )
    return count(c)


def cancel_links(c):
    c.db.execute(
        link.update()
        .where(link.c.account_id == c.uid, link.c.used.is_(None))
        .values(used=now())
    )


class TelegramLink(Body):
    code: str
    url: str
    bot_username: str
    expires_at: int


@router.post(
    "/me/telegram/link-token",
    response_model=TelegramLink,
    description="Личный чат: код или ссылка на 10 минут, одно общее использование. Для смены чата сначала отключите Telegram. [D39, A6]",
)
def issue(c=Auth):
    personal(c)
    check(not c.user.telegram_chat_id, 409, "Сначала отключите прежний чат Telegram")
    check(bot_name and os.getenv("TELEGRAM_BOT_TOKEN"), 503, "Бот ещё не подключён")
    cancel_links(c)
    raw = token()
    expires = now() + 600
    c.db.execute(
        link.insert().values(
            tenant_id=c.tid,
            account_id=c.uid,
            digest=digest(raw),
            created=time_ns(),
            expires=expires,
        )
    )
    return {
        "url": f"https://t.me/{bot_name}?start={raw}",
        "code": raw,
        "bot_username": bot_name,
        "expires_at": expires,
    }


@router.delete("/me/telegram")
def unlink(c=Auth):
    personal(c)
    cancel_links(c)
    c.db.execute(
        account.update().where(account.c.id == c.uid).values(telegram_chat_id=None)
    )
    c.db.execute(
        notice.update()
        .where(notice.c.account_id == c.uid, notice.c.channel_state == "queued")
        .values(channel_state="cancelled")
    )
    c.log("telegram.unlink", c.uid)
    return {"linked": False}
