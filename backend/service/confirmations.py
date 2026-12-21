"""Editorial confirmation is attributed and expires when the event facts change."""

from .identity import digest


def fingerprint(entry):
    excluded = {"checkedAt", "evidence", "status"}
    if not entry.isInternal:
        excluded.add("isInternal")
    return digest(entry.model_dump_json(exclude=excluded))


def confirmed(entry, records):
    mark = records.get(entry.id, {})
    return mark if mark.get("fingerprint") == fingerprint(entry) else None


def annotate(entry, records):
    mark = confirmed(entry, records)
    if not mark:
        return entry
    return entry.model_copy(
        update={
            "evidence": {
                **entry.evidence,
                "manualConfirmedBy": mark["name"],
                "manualConfirmedAt": mark["at"],
            }
        }
    )
