"""Pure rules from §5. Edges point from predecessor to successor."""

from collections import defaultdict, deque
from functools import lru_cache

PARENT = {
    "subgoal": None,
    "task": "subgoal",
    "activity": "task",
    "milestone": "activity",
}
SCORES = {"done": 100, "in_progress": 50, "blocked": 0, "not_started": 0}
COST = {
    "purchases",
    "cost_plan",
    "cost_fact",
    "cost_type",
    "recurrence_period",
    "recurrence_count",
}
DATES = {"start", "end", "fact_start", "fact_end"}


@lru_cache(maxsize=128)
def progress(tenant_id, plan_id, revision, tree):
    children = defaultdict(list)
    score = {}
    for key, parent, status in tree:
        children[parent].append(key)
        score[key] = SCORES[status]

    def visit(key):
        if children[key]:
            score[key] = sum(visit(child) for child in children[key]) / len(
                children[key]
            )
        return score.get(key, 0)

    return visit(None), {k: v for k, v in score.items() if k is not None}


def graph(nodes, edges):
    children = defaultdict(set)
    degree = dict.fromkeys(nodes, 0)
    for src, dst in edges:
        if dst not in children[src]:
            children[src].add(dst)
            degree[dst] += 1
    queue = deque(k for k, v in degree.items() if v == 0)
    visited = 0
    while queue:
        visited += 1
        for child in children[queue.popleft()]:
            degree[child] -= 1
            if degree[child] == 0:
                queue.append(child)
    if visited != len(degree):
        raise ValueError("Цикл зависимостей")
    return children


def followers(start, children):
    result = set()
    queue = [start]
    while queue:
        for child in children.get(queue.pop(), ()):
            if child not in result:
                result.add(child)
                queue.append(child)
    return result


def health(nodes, edges, issues, links):
    conflicts = []
    outside = []
    blocked = []
    ancestors = {}
    for k, x in nodes.items():
        if x["status"] == "blocked":
            blocked.append(k)
        parent = nodes.get(x["parent_id"])
        if parent and any(
            parent[f]
            and x[d]
            and (x[d] < parent[f] if f == "start" else x[d] > parent[f])
            for f in ("start", "end")
            for d in ("start", "end")
        ):
            outside.append(k)
        ancestors[k] = set()
        while parent:
            ancestors[k].add(parent["id"])
            parent = nodes.get(parent["parent_id"])
    for src, dst in edges:
        if src in ancestors[dst] or dst in ancestors[src]:
            continue
        finish = nodes[src]["end"] or nodes[src]["start"]
        start = nodes[dst]["start"]
        if finish and start and start < finish:
            conflicts.append({"predecessor": src, "successor": dst})
    covered = {x["issue_id"] for x in links}
    return dict(
        conflicts=conflicts,
        outside=outside,
        blocked=blocked,
        uncovered=[
            x["id"] for x in issues if x["status"] == "open" and x["id"] not in covered
        ],
    )


def amount(x, key):
    return x[key] * (x["recurrence_count"] if x["cost_type"] == "recurring" else 1)


def activity_budget(rows):
    """Authoritative roll-ups; only activities contribute, once per ancestor."""
    nodes = {x["id"]: x for x in rows}
    totals = {k: {"planned": 0, "actual": 0} for k in nodes}
    legacy = []
    for x in nodes.values():
        if x["kind"] != "activity":
            if x.get("cost_plan") or x.get("cost_fact") or x.get("purchases"):
                legacy.append(x)
            continue
        planned = amount(x, "cost_plan")
        actual = amount(x, "cost_fact")
        cursor = x["id"]
        seen = set()
        while cursor in nodes and cursor not in seen:
            seen.add(cursor)
            totals[cursor]["planned"] += planned
            totals[cursor]["actual"] += actual
            cursor = nodes[cursor]["parent_id"]
    return {
        "items": totals,
        "planned": sum(
            amount(x, "cost_plan") for x in nodes.values() if x["kind"] == "activity"
        ),
        "actual": sum(
            amount(x, "cost_fact") for x in nodes.values() if x["kind"] == "activity"
        ),
        "legacy": legacy,
    }
