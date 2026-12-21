"""Queue schedule changes for participants as part of the catalog transaction."""

from backend.app.catalog import parse_time

from .event_decision import decide_event
from .overview import display_date
from .participant_notifications import queue_participant_changes
from .team_attendance import KEY as TEAM_ATTENDANCE
from .team_talks import KEY as TEAM_TALKS


def schedule(event):
    if not event.start or not event.end:
        return None
    return (parse_time(event.start), parse_time(event.end), event.allDay, event.eventZone)


def queue_event_change(db, conn, old, updated, version, at, *, skip_recipients=()):
    if old is None or old.isDemo or updated.isDemo:
        return
    cancelled = updated.status == "cancelled" and old.status != "cancelled"
    if cancelled:
        if not (updated.isInternal or updated.sourceOfficial):
            return
        text = f"Мероприятие отменено\n{updated.title[:300]}"
        if schedule(old):
            text += "\nПрежняя дата: " + display_date(old)
    elif (
        schedule(old)
        and schedule(old) != schedule(updated)
        and decide_event(updated, at)["calendar"] == "sync"
    ):
        text = (
            f"Мероприятие перенесено\n{updated.title[:300]}"
            f"\nБыло: {display_date(old)}\nСтало: {display_date(updated)}"
        )
    else:
        return

    participants = {
        row[0] for row in conn.execute(
            "SELECT user_id FROM plans WHERE event_id=? AND decision='going'",
            (updated.id,),
        )
    }
    team = db.get_setting(TEAM_ATTENDANCE, {}).get(updated.id, {})
    if team.get("status") == "attending":
        participants.update(team.get("participantIds", ()))
    talks = db.get_setting(TEAM_TALKS, {}).get(updated.id, {})
    participants.update(
        talk["employeeId"] for talk in talks.get("talks", [])
        if talk["status"] == "confirmed" and talk["employeeId"]
    )
    queue_participant_changes(
        db, conn, f"{updated.id}:{version}", dict.fromkeys(participants.difference(skip_recipients), text),
    )
