"""Cursors of the paged tools. A cursor is the offset of the next page in an opaque string."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from binascii import Error

PREFIX = "offset:"


def page_offset(cursor: str | None) -> int:
    """Return the offset that a cursor holds. No cursor is the first page."""
    if cursor is None:
        return 0
    try:
        text = urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        if not text.startswith(PREFIX) or not text[len(PREFIX) :].isascii():
            raise ValueError
        offset = int(text[len(PREFIX) :])
    except Error, UnicodeDecodeError, ValueError:
        raise ValueError("Invalid cursor") from None
    if offset < 0:
        raise ValueError("Invalid cursor")
    return offset


def page_cursor(offset: int, shown: int, *, more: bool) -> str | None:
    """Return the cursor of the page after `shown` items at `offset`, or None on the last page."""
    if not more or not shown:
        return None
    return urlsafe_b64encode(f"{PREFIX}{offset + shown}".encode()).decode().rstrip("=")
