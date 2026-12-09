import hashlib
from datetime import timezone
from backend.app.catalog import parse_time


def escape(value):
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("\r", "")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def fold(line):
    result, current = [], ""
    for char in line:
        if len((current + char).encode("utf-8")) > 75:
            result.append(current)
            current = " "
        current += char
    result.append(current)
    return "\r\n".join(result)


def utc(value):
    return parse_time(value).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def snapshot(entries):
    values = []
    for entry in entries:
        # Never export personal notes or personal calendar contents.
        fields = {
            k: entry[k]
            for k in (
                "id",
                "title",
                "start",
                "end",
                "allDay",
                "address",
                "sourceUrl",
                "cancelled",
            )
        }
        import json

        fields["revision"] = hashlib.sha256(
            json.dumps(fields, sort_keys=True).encode()
        ).hexdigest()
        values.append(fields)
    return values


def calendar_feed(entries, title="Media Intel"):
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Media Intel//Calendar//RU",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:" + escape(title),
    ]
    for entry in entries:
        modified = max(
            entry.get("checkedAt") or entry["planUpdatedAt"], entry["planUpdatedAt"]
        )
        # SEQUENCE is monotonic for observed revisions, even after a source reverts.
        sequence = entry.get("calendarSequence", int(parse_time(modified).timestamp()))
        lines += [
            "BEGIN:VEVENT",
            f"UID:{escape(entry['id'])}@media-intel",
            f"SEQUENCE:{sequence}",
            f"DTSTAMP:{utc(modified)}",
            f"LAST-MODIFIED:{utc(modified)}",
        ]
        if entry["allDay"]:
            lines += [
                f"DTSTART;VALUE=DATE:{parse_time(entry['start']).strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{parse_time(entry['end']).strftime('%Y%m%d')}",
            ]
        else:
            lines += [f"DTSTART:{utc(entry['start'])}", f"DTEND:{utc(entry['end'])}"]
        lines += [
            f"SUMMARY:{escape(entry['title'])}",
            f"LOCATION:{escape(entry['address'])}",
            f"URL:{escape(entry['sourceUrl'])}",
            "TRANSP:TRANSPARENT" if entry.get("transparent") else "TRANSP:OPAQUE",
            "STATUS:CANCELLED" if entry["cancelled"] else "STATUS:CONFIRMED",
            "END:VEVENT",
        ]
    return "\r\n".join(fold(line) for line in lines + ["END:VCALENDAR"]) + "\r\n"
