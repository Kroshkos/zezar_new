"""Frozen schema for I1. Keep unchanged after release."""

from uuid import uuid4

from sqlalchemy import JSON, BigInteger, Boolean, Index, MetaData, Table
from sqlalchemy import Column as C
from sqlalchemy import ForeignKey as FK
from sqlalchemy import ForeignKeyConstraint as FKC
from sqlalchemy import Integer as I
from sqlalchemy import String as S
from sqlalchemy import UniqueConstraint as U

meta = MetaData()


def uid():
    return uuid4().hex


def table(name, *cols, key="id", global_scope=False):
    t = Table(
        name,
        meta,
        C("id", S, primary_key=True, default=uid),
        C(
            "tenant_id",
            S,
            *([] if name == "tenant" else [FK("tenant.id")]),
            nullable=global_scope,
        ),
        C("version", I, nullable=False, default=1),
        *cols,
    )
    Index("ix_" + name + "_scope", t.c.tenant_id, t.c[key])
    return t


def required(name, typ=S):
    return C(name, typ, nullable=False)


def user():
    return C("account_id", S, FK("account.id"), nullable=False)


tenant = table(
    "tenant",
    required("name"),
    C("timezone", S, default="Europe/Moscow"),
    C("quota_workspaces", I, default=20),
    C("quota_members", I, default=100),
    C("quota_disk", BigInteger, default=5_000_000_000),
    C("status", S, default="active"),
    key="status",
)
account = table(
    "account",
    C("yandex_sub", S, unique=True, nullable=False),
    required("email"),
    required("display_name"),
    C("avatar_path", S),
    C("telegram_chat_id", S),
    C("status", S, default="pending"),
    C("operator", Boolean, default=False),
    global_scope=True,
    key="email",
)
session = table(
    "session",
    user(),
    C("digest", S, unique=True, nullable=False),
    required("csrf_token"),
    required("expires_at", BigInteger),
    C("revoked_at", BigInteger),
    C("ip", S),
    C("user_agent", S),
    C("impersonated", S, FK("account.id")),
    global_scope=True,
    key="account_id",
)
org = table(
    "org_membership",
    user(),
    required("status"),
    C("org_role", S),
    C("approved_by", S),
    C("approved_at", BigInteger),
    U("tenant_id", "account_id"),
    key="status",
)
ws = table(
    "workspace",
    required("name"),
    required("type"),
    C("status", S, default="active"),
    C("ttl_at", S),
    required("created_by"),
    U("tenant_id", "id"),
    key="status",
)


def workspace_fk():
    return FKC(["tenant_id", "workspace_id"], ["workspace.tenant_id", "workspace.id"])


member = table(
    "ws_membership",
    user(),
    required("workspace_id"),
    required("ws_role"),
    workspace_fk(),
    C("can_edit_budget", Boolean, default=False),
    C("sections", JSON, default=list),
    C("export", Boolean, default=False),
    FKC(
        ["tenant_id", "account_id"],
        ["org_membership.tenant_id", "org_membership.account_id"],
    ),
    U("tenant_id", "workspace_id", "account_id"),
    key="account_id",
)
invite = table(
    "invite",
    C("token_hash", S, unique=True, nullable=False),
    C("workspace_id", S),
    workspace_fk(),
    C("org_role", S),
    C("ws_role", S),
    required("expires_at", BigInteger),
    C("max_uses", I, default=1),
    C("used_by", S),
    C("used_at", BigInteger),
    C("revoked_at", BigInteger),
    key="workspace_id",
)
audit = table(
    "audit",
    required("actor_id"),
    required("action"),
    C("target", S),
    C("meta_json", JSON, default=dict),
    C("impersonated_by", S),
    required("at", BigInteger),
    global_scope=True,
    key="at",
)
