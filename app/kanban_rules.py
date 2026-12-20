"""Pure D73–D74, D79–D83 rules. No I/O."""

from datetime import date, datetime, timedelta

STAGES = ("planned", "initiation", "implementation", "reporting", "acceptance", "done")
STATUS = dict(
    zip(
        STAGES,
        (
            "not_started",
            "not_started",
            "in_progress",
            "in_progress",
            "in_progress",
            "done",
        ),
    )
)


def next_tick(local: datetime) -> date:
    """Most recent logical daily 00:05 tick (including catch-up)."""
    return (
        local.date()
        if (local.hour, local.minute) >= (0, 5)
        else local.date() - timedelta(days=1)
    )


def stage_values(row, stage, today):
    values = {"kanban_stage": stage, "status": STATUS[stage], "reason": None}
    if stage == "implementation" and not row["fact_start"]:
        values["fact_start"] = today.isoformat()
    if stage == "done" and not row["fact_end"]:
        values["fact_end"] = today.isoformat()
    return values


def automatic(row, today):
    """Emit every reached transition in order, never rewind the machine."""
    current = dict(row)
    result = []
    if not current["start"] or not current["end"]:
        return result
    start, end = (date.fromisoformat(current[f]) for f in ("start", "end"))
    for source, target, threshold in (
        (
            "planned",
            "initiation",
            start - timedelta(days=1) if start > date.min else start,
        ),
        ("initiation", "implementation", start),
        (
            "implementation",
            "reporting",
            end - timedelta(days=1) if end > date.min else end,
        ),
    ):
        if current["kanban_stage"] == source and today >= threshold:
            values = stage_values(current, target, today)
            current.update(values)
            result.append(("card_stage_changed", values))
    if (
        current["kanban_stage"] == "reporting"
        and today > end
        and not current["overdue"]
    ):
        result.append(("card_overdue", {"overdue": True}))
    return result


def shift_dates(row, days):
    if row["status"] == "done":
        return {}
    return {
        f: (date.fromisoformat(row[f]) + timedelta(days=days)).isoformat()
        for f in ("start", "end")
        if row[f]
    }
