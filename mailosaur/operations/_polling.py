import re

_DEFAULT_DELAY_MS = 1000
_WHOLE_NUMBER = re.compile(r'^[0-9]+$')


def _poll_delay(header, poll_count):
    """Returns the wait in milliseconds before the next poll, read from an
    ``x-ms-delay`` header. Poll ``n`` uses the ``n``th entry, and the last
    entry repeats once the list runs out.
    """
    entries = (header or '').split(',')
    entry = entries[min(poll_count, len(entries) - 1)].strip()

    return int(entry) if _WHOLE_NUMBER.match(entry) else _DEFAULT_DELAY_MS
