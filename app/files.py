import warnings
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from time import time_ns
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from .access import Auth, Context, check, now, one, transaction
from .db import data
from .discussion import authors, event, file_info, load, moderator
from .orgs import Version
from .schema_001 import account, uid
from .schema_003 import attachment

router = APIRouter(tags=["И3 · Файлы"])
MAX = 10_000_000


def sniff(raw):
    try:
        if raw.startswith(b"%PDF-"):
            pdf = PdfReader(BytesIO(raw), strict=True)
            if (
                not pdf.is_encrypted
                and pdf.trailer["/Root"]["/Type"] == "/Catalog"
                and b"%%EOF" in raw[-1024:]
            ):
                return "application/pdf"
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as image:
                    fmt = image.format
                    image.verify()
                with Image.open(BytesIO(raw), formats=[fmt]) as image:
                    image.load()
                return Image.MIME[fmt]
    except Exception:
        pass
    check(False, 415, "Ожидается корректное изображение JPEG, PNG, WebP или PDF")


def store(request, id, filename, raw=None):
    path = None
    try:
        with contextmanager(transaction)() as db:
            c = Context(request, db)
            p, r = load(c, id, True)
            check(authors(p, r))
            if raw is None:
                return
            content, mime = raw
            used = (
                db.scalar(
                    select(func.sum(attachment.c.size)).where(
                        attachment.c.tenant_id == c.tid
                    )
                )
                or 0
            )
            check(
                used + len(content) <= c.company.quota_disk,
                409,
                "Исчерпана квота диска",
            )
            key = uid()
            rel = Path("uploads") / c.tid / p.w.id / key
            full = data / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            with full.open("xb") as f:
                path = full
                f.write(content)
            db.execute(
                attachment.insert().values(
                    id=key,
                    tenant_id=c.tid,
                    workspace_id=p.w.id,
                    created=time_ns(),
                    comment_id=id,
                    path=str(rel),
                    mime=mime,
                    filename=filename,
                    size=len(content),
                )
            )
            event(p, r, "attachment.upload")
            c.log("file.upload", key, size=len(content))
            return file_info(one(db, attachment, tenant_id=c.tid, id=key))
    except BaseException:
        if path:
            path.unlink(missing_ok=True)
        raise


@router.post(
    "/comments/{id}/attachments",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            },
        }
    },
)
async def upload(id: str, request: Request, filename: str = "file"):
    await run_in_threadpool(store, request, id, filename)
    check(
        0 < len(filename) <= 255
        and not any(ord(x) < 32 or x in "/\\" for x in filename),
        422,
    )
    raw = bytearray()
    async for chunk in request.stream():
        check(len(raw) + len(chunk) <= MAX, 413, "Размер файла превышает 10 МБ")
        raw.extend(chunk)
    mime = await run_in_threadpool(sniff, raw)
    return await run_in_threadpool(store, request, id, filename, (raw, mime))


def lookup(c, id, write=False):
    c.scope()
    f = one(c.db, attachment, tenant_id=c.tid, id=id, deleted_at=None)
    check(f, 404)
    p, r = load(c, f.comment_id, write)
    check(p.w.id == f.workspace_id, 404)
    return p, r, f


@router.get("/attachments/{id}")
def download(id: str, preview: bool = False, c=Auth):
    p, r, f = lookup(c, id)
    mode = "inline" if preview and f.mime.startswith("image/") else "attachment"
    path = data / f.path
    check(path.is_file(), 404)
    return FileResponse(
        path,
        media_type=f.mime,
        headers={
            "Content-Disposition": mode
            + "; filename*=UTF-8''"
            + quote(f.filename, safe="")
        },
    )


@router.delete("/attachments/{id}")
def remove(id: str, b: Version, c=Auth):
    p, r, f = lookup(c, id, True)
    check(authors(p, r) or moderator(p))
    check(
        f.version == b.version,
        409,
        "Ваша версия устарела",
        dict(
            current=file_info(f),
            conflicts=["deleted_at"],
            author=one(c.db, account, id=r.author_id).display_name,
        ),
    )
    c.update(attachment, f, b.version, deleted_at=now(), deleted_by=c.uid)
    event(p, r, "attachment.delete")
    c.log("file.delete", id)
    return {"removed": True}
