"""Small builders shared by the calendar tests (no tests here)."""

from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def event(uid="u1", start="20270110", end="20270114", summary="Reserved", extra=(), date=True):
    """One VEVENT. `start`/`end` are DATE values unless date=False; None leaves the line out."""
    kind = ";VALUE=DATE" if date else ""
    lines = ["BEGIN:VEVENT"]
    if uid is not None:
        lines.append(f"UID:{uid}")
    if start is not None:
        lines.append(f"DTSTART{kind}:{start}")
    if end is not None:
        lines.append(f"DTEND{kind}:{end}")
    if summary is not None:
        lines.append(f"SUMMARY:{summary}")
    lines.extend(extra)
    lines.append("END:VEVENT")
    return "\r\n".join(lines)


def ics(*events: str) -> bytes:
    body = "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", *events])
    return (body + "\r\nEND:VCALENDAR\r\n").encode()


def make_property(db, name="Demo flat") -> int:
    with db:
        db.execute("INSERT INTO hosts (name, tax_mode) VALUES ('Demo host', 'individual')")
        cursor = db.execute(
            "INSERT INTO properties (host_id, name) VALUES (last_insert_rowid(), ?)", (name,)
        )
    return cursor.lastrowid
