"""§2.1–2.3. Grants on one already scoped workspace."""

from functools import lru_cache

SECTIONS = {"goal", "subgoals", "structure", "issues", "gantt"}
READ = {s + ":read" for s in SECTIONS} | {"plan:read", "board:read"}
WRITE = {s + ":write" for s in SECTIONS}
MANAGE = WRITE | {
    "budget:write",
    "budget:read",
    "comment",
    "members:write",
    "export",
    "baseline",
    "transfer",
    "report",
    "dilts:completion",
}


def calculator():
    @lru_cache(None)
    def effective(org, role, kind, archived, budget, sections, export):
        if org == "org_admin":
            role = None
        if role == "ws_guest" and (kind != "sandbox" or archived):
            return frozenset()
        rights = set()
        if org == "org_manager" and not role:
            return frozenset()
        if org == "operator":
            rights = READ | {"members:read", "budget:read", "export"}
            if not archived:
                rights |= MANAGE - {"dilts:completion"}
        if org in ("org_admin", "org_manager") and role != "ws_guest":
            rights |= READ | {"export", "budget:read", "members:read", "assignable"}
        if org == "org_admin":
            rights |= MANAGE | {"accept", "shift", "dilts:admin", "dilts:anonymous"}
        if role:
            rights |= READ
            if role != "ws_guest":
                rights |= {"members:read", "assignable"}
            if role in ("ws_commenter", "ws_guest", "ws_editor"):
                rights.add("comment")
            if role == "ws_manager":
                rights |= MANAGE
            if role == "ws_editor":
                rights |= {s + ":write" for s in SECTIONS.intersection(sections)} | {
                    "report:own",
                    "dilts:own",
                }
                if budget:
                    rights |= {"budget:read", "budget:write"}
            if export and role in ("ws_editor", "ws_viewer"):
                rights.add("export")
        if kind == "sandbox" and "members:write" in rights:
            rights.add("invite:guest")
        if archived:
            rights &= READ | {
                "budget:read",
                "members:read",
                "export",
                "dilts:anonymous",
                "dilts:completion",
                "dilts:own",
            }
        return frozenset(rights)

    def permissions(account, tenant, workspace):
        if (
            tenant["tenant_id"] != workspace["tenant_id"]
            or account["id"] != tenant["account_id"]
            or tenant["status"] != "active"
        ):
            return frozenset()
        grant = workspace.get("grant") or {}
        if grant and (
            grant["account_id"] != account["id"]
            or grant["tenant_id"] != tenant["tenant_id"]
            or grant["workspace_id"] != workspace["id"]
        ):
            return frozenset()
        return effective(
            tenant["org_role"],
            grant.get("ws_role"),
            workspace["type"],
            workspace["status"] == "archived",
            grant.get("can_edit_budget"),
            tuple(grant.get("sections", [])),
            grant.get("export"),
        )

    return permissions
