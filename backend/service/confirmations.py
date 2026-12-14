"""Editorial confirmation is attributed and expires when the event facts change."""

from .identity import digest


def fingerprint(entry):
    return digest(entry.model_dump_json(exclude={"checkedAt", "evidence", "status"}))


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
