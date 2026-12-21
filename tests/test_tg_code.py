"""§6.2 D39, A5–A7: account binding with one shared single-use secret."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select
from test_i2 import ok
from test_i3 import post, setup

from app import inbox, telegram
from app.access import now, one
from app.db import engine
from app.schema_001 import account, audit, org
from app.schema_003 import link, notice

URL = "me/telegram/link-token"


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setattr(inbox, "bot_name", "test_bot")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fixture")


def msg(text, cid=704):
    return {
        "text": text,
        "from": {"id": cid, "is_bot": False},
        "chat": {"type": "private", "id": cid},
    }


@pytest.mark.api
@pytest.mark.parametrize("manual", [True, False])
def test_one_secret_per_account(client, bot, manual):
    a = client("a")
    before = now()
    res = a.post(URL)
    assert "no-store" in res.headers["cache-control"]
    t = ok(res)
    code = t["code"]
    assert (
        t["bot_username"] == "test_bot"
        and before + 600 <= t["expires_at"] <= now() + 600
    )
    assert parse_qs(urlsplit(t["url"]).query)["start"] == [code]
    values = ["  " + code + "\n", "/start " + code]
    if not manual:
        values.reverse()
    assert telegram.bind(msg(values[0]))
    assert not telegram.bind(msg(values[1], 705))
    assert a.post(URL).status_code == 409
    assert ok(a.get("me/notifications"))["telegram_linked"]
    assert not ok(client("b").get("me/notifications"))["telegram_linked"]
    with engine.connect() as db:
        assert one(db, account, id="a").telegram_chat_id == "704"
        assert not one(db, account, id="b").telegram_chat_id
        for table in (link, audit, notice):
            assert code not in str(db.execute(select(table)).all())
    ok(a.delete("me/telegram"))
    assert not telegram.bind(msg(code))
    assert telegram.bind(msg(ok(a.post(URL))["code"], 705))


@pytest.mark.sec
@pytest.mark.parametrize(
    "patch",
    [
        {"chat": {"id": 704, "type": "group"}},
        {"from": {"id": 999, "is_bot": False}},
        {"from": {"id": 704, "is_bot": True}},
        {"from": None},
        {"forward_origin": {"type": "user"}},
        {"sender_chat": {"id": 704}},
        {"business_connection_id": "id"},
        {"text": "/start"},
    ],
)
def test_invalid_sender(client, bot, patch):
    raw = ok(client("a").post(URL))["code"]
    assert not telegram.bind({**msg(raw), **patch})
    assert telegram.bind(msg(raw))


@pytest.mark.iso
def test_chat_exclusive(client, bot):
    a, b = client("a"), client("b")
    first = ok(a.post(URL))["code"]
    second = ok(b.post(URL))["code"]
    assert telegram.bind(msg(first))
    assert not telegram.bind(msg(second))
    assert telegram.bind(msg(second, 706))
    with engine.connect() as db:
        assert one(db, account, id="a").telegram_chat_id == "704"
        assert one(db, account, id="b").telegram_chat_id == "706"


@pytest.mark.sec
def test_superseded_expired_revoked(client, bot):
    a = client("a")
    old = ok(a.post(URL))["code"]
    new = ok(a.post(URL))["code"]
    assert not telegram.bind(msg(old))
    with engine.begin() as db:
        db.execute(link.update().values(expires=now()))
    assert not telegram.bind(msg(new))
    raw = ok(a.post(URL))["code"]
    ok(a.delete("me/telegram"))
    assert not telegram.bind(msg(raw))
    raw = ok(a.post(URL))["code"]
    with engine.begin() as db:
        db.execute(org.update().where(org.c.account_id == "a").values(status="pending"))
    assert not telegram.bind(msg(raw))


@pytest.mark.sec
def test_concurrent_bind(client, bot):
    raw = ok(client("a").post(URL))["code"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert (
            sum(pool.map(telegram.bind, [msg(raw, 77), msg("/start " + raw, 78)])) == 1
        )


@pytest.mark.api
def test_reply_and_correct_recipient(client, bot):
    a, u, p, b = setup(client)
    raw = ok(u.post(URL))["code"]
    sent = []

    async def call(method, body):
        assert method == "sendMessage"
        assert raw not in body["text"] and "private-body" not in body["text"]
        sent.append(body)
        return {"ok": True}

    asyncio.run(telegram.handle_message(msg("/start"), call))
    asyncio.run(telegram.handle_message(msg(raw), call))
    assert "подключён" in sent[-1]["text"]
    asyncio.run(telegram.handle_message(msg(raw, 705), call))
    assert "не выполнена" in sent[-1]["text"]
    ok(
        u.patch(
            "me/notifications",
            json={
                "version": 1,
                "channels": {"mentioned": {"telegram": True, "in_app": True}},
            },
        )
    )
    post(a, b, mentions=["u"], body="private-body")
    assert asyncio.run(telegram.deliver(call, {}))
    assert sent[-1]["chat_id"] == "704" and "Упоминание" in sent[-1]["text"]
    post(a, b, mentions=["u"], body="private-body")
    ok(u.delete("me/telegram"))
    assert not asyncio.run(telegram.deliver(call, {}))


@pytest.mark.iso
def test_chat_claim_race(client, bot):
    keys = [ok(client(x).post(URL))["code"] for x in "ab"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert (
            sum(pool.map(telegram.bind, [msg(key, 12345678901) for key in keys])) == 1
        )
    with engine.connect() as db:
        assert (
            len(
                db.execute(
                    select(account).where(account.c.telegram_chat_id == "12345678901")
                ).all()
            )
            == 1
        )


@pytest.mark.api
def test_long_polling_and_start(client, bot, monkeypatch):
    """Drive the worker through a local transport double, no network/token."""
    a = client("a")
    key = ok(a.post(URL))["code"]
    monkeypatch.setattr(inbox, "bot_name", None)

    async def verify():
        got = asyncio.Event()

        class Answer:
            def __init__(self, result):
                self.result = result

            def json(self):
                return {"ok": True, "result": self.result}

        class Transport:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def post(self, url, json):
                if url.endswith("/getMe"):
                    return Answer({"username": "test_bot"})
                if url.endswith("/getUpdates"):
                    if json["offset"] == 0:
                        return Answer([{"update_id": 7, "message": msg(key, 825)}])
                    assert json["offset"] == 8
                    got.set()
                    await asyncio.sleep(10)
                assert url.endswith("/sendMessage") and json["chat_id"] == 825
                assert "подключён" in json["text"] and key not in json["text"]
                return Answer({})

        monkeypatch.setattr(telegram.httpx, "AsyncClient", Transport)
        job = asyncio.create_task(telegram.worker("fixture"))
        try:
            await asyncio.wait_for(got.wait(), timeout=3)
        finally:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)

    asyncio.run(verify())
    assert ok(a.get("me/notifications"))["telegram_linked"]
