"""The shared family calendar on iCloud, read over CalDAV for the work calendar holds.

Signs in with an Apple ID app-specific password, never the account password.
Failures raise: a calendar that could not be read must not look like a free one,
because a free calendar is what removes holds.
"""

from __future__ import annotations

from datetime import datetime

import caldav

ICLOUD = "https://caldav.icloud.com"


def read(
    username: str, password: str, name: str, start: datetime, end: datetime, url: str = ICLOUD
) -> list:
    """Every VEVENT in ``start..end``, with recurring events expanded into their occurrences."""
    client = caldav.DAVClient(url=url, username=username, password=password, timeout=60)
    principal = client.principal()
    calendar = principal.calendar(name=name)
    return [
        event
        for found in calendar.search(start=start, end=end, event=True, expand=True)
        for event in found.icalendar_instance.walk("VEVENT")
    ]
