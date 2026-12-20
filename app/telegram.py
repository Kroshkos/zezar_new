"""One long-polling bot per deployment. Never persist the deep link or log bot URLs."""

import asyncio
import os
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from . import events, inbox
from .access import digest, now, one, record, transaction
from .schema_001 import account
from .schema_003 import link, notice
from .schema_005 import plan

NAMES = dict(
    zip(
        events.EVENTS,
        [
            "Назначение",
            "Сдвиг срока",
            "Конфликт правок",
            "Упоминание",
            "Изменение статуса или прогресса",
            "Изменение роли",
            "Архивация",
            "Смена стадии",
            "Просрочка",
            "Сдан отчёт",
            "На приёмке",
            "Принято",
            "Доработка",
            "Блокировка",
            "Разблокировка",
            "Назначен опрос",
            "Опрос пройден",
            "Срок пропущен",
            "Повтор опроса",
        ],
        strict=True,
    )
)


def bind(message):
    chat = message.get("chat", {})
    text = message.get("text", "")
    if (
        chat.get("type") != "private"
        or not text.startswith("/start ")
        or not chat.get("id")
    ):
        return False
    with contextmanager(transaction)() as db:
        row = one(db, link, digest=digest(text[7:]))
        if (
            not row
            or row.used
            or row.expires <= now()
            or not events.rights(db, row.tenant_id, row.account_id, None)
        ):
            return False
        chat_id = str(chat["id"])
        owner = one(db, account, telegram_chat_id=chat_id)
        if owner and owner.id != row.account_id:
            return False
        current = one(db, account, id=row.account_id)
        if current.telegram_chat_id and current.telegram_chat_id != chat_id:
            db.execute(
                notice.update()
                .where(
                    notice.c.account_id == row.account_id,
                    notice.c.channel_state == "queued",
                )
                .values(channel_state="cancelled")
            )
        db.execute(
            link.update()
            .where(link.c.id == row.id, link.c.tenant_id == row.tenant_id)
            .values(used=now())
        )
        db.execute(
            account.update()
            .where(account.c.id == row.account_id)
            .values(telegram_chat_id=chat_id)
        )
        record(db, row.tenant_id, row.account_id, "telegram.link", row.account_id)
        return True


def prepare(wait):
    with contextmanager(transaction)() as db:
        q = (
            select(notice)
            .where(notice.c.channel_state == "queued", notice.c.due <= now())
            .order_by(notice.c.created)
        )
        for n in db.execute(q).mappings():
            aid = n.account_id
            chat = one(db, account, id=aid).telegram_chat_id
            if (
                not chat
                or not events.visible(db, n)
                or not events.settings(db, n.tenant_id, aid)["channels"][n.event_type][
                    "telegram"
                ]
            ):
                db.execute(
                    notice.update()
                    .where(notice.c.tenant_id == n.tenant_id, notice.c.id == n.id)
                    .values(channel_state="cancelled")
                )
                continue
            if wait.get(chat, 0) > time.monotonic():
                continue
            title = (
                one(db, plan, tenant_id=n.tenant_id, id=n.plan_id).name
                if n.plan_id
                and n.event_type != "plan_blocked"
                and not n.event_type.startswith("dilts_")
                else ""
            )
            url = urlsplit(os.environ["YANDEX_REDIRECT_URI"])
            route = f"https://{url.netloc}/?org={n.tenant_id}"
            if n.plan_id:
                route += f"&workspace={n.workspace_id}&plan={n.plan_id}"
            return n, dict(
                chat_id=chat,
                text="\n".join(
                    filter(
                        None,
                        [
                            f"Напоминание о Дилтсе ({n.payload_json['reminder_hours']} ч)"
                            if n.event_type == "dilts_assigned"
                            and "reminder_hours" in n.payload_json
                            else NAMES[n.event_type],
                            title[:512],
                            route,
                        ],
                    )
                ),
                link_preview_options={"is_disabled": True},
            )


def finish(n, success, delay):
    with contextmanager(transaction)() as db:
        values = dict(
            attempts=n.attempts + 1,
            due=now() + max(delay, min(3600, 2 ** min(12, n.attempts + 1))),
        )
        if success:
            values.update(channel_state="sent", sent_at=now())
        db.execute(
            notice.update()
            .where(
                notice.c.tenant_id == n.tenant_id,
                notice.c.id == n.id,
                notice.c.channel_state == "queued",
            )
            .values(**values)
        )


async def deliver(call, wait):
    job = await asyncio.to_thread(prepare, wait)
    if not job:
        return False
    n, payload = job
    try:
        result = await call("sendMessage", payload)
    except (httpx.HTTPError, ValueError):
        result = {}
    wait[payload["chat_id"]] = time.monotonic() + 1
    await asyncio.to_thread(
        finish,
        n,
        bool(result.get("ok")),
        result.get("parameters", {}).get("retry_after", 0),
    )
    return True


async def worker(token):
    async with httpx.AsyncClient(timeout=35) as client:

        async def call(method, params):
            res = await client.post(
                "https://api.telegram.org/bot" + token + "/" + method, json=params
            )
            return res.json()

        async def receive():
            offset = 0
            while True:
                try:
                    if not inbox.bot_name:
                        inbox.bot_name = (await call("getMe", {}))["result"]["username"]
                    batch = await call(
                        "getUpdates",
                        dict(offset=offset, timeout=20, allowed_updates=["message"]),
                    )
                    for update in batch["result"]:
                        await asyncio.to_thread(bind, update.get("message", {}))
                        offset = update["update_id"] + 1
                except Exception:
                    await asyncio.sleep(5)

        async def queue():
            wait = {}
            while True:
                try:
                    if not await deliver(call, wait):
                        await asyncio.sleep(0.5)
                except Exception:
                    await asyncio.sleep(5)

        await asyncio.gather(receive(), queue())
