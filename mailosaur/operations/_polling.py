import re

_DEFAULT_DELAY_MS = 1000
# Python ints have no fixed size, so anything past a signed 64-bit integer counts as too big.
_MAX_DELAY_MS = 2 ** 63 - 1
_WHOLE_NUMBER = re.compile(r'[0-9]+')


def _poll_delay(header, poll_count):
    """Returns the wait in milliseconds before the next poll, read from an
    ``x-ms-delay`` header. Poll ``n`` uses the ``n``th entry, and the last
    entry repeats once the list runs out.
    """
    entries = (header or '').split(',')
    entry = entries[min(poll_count, len(entries) - 1)].strip()

    if not _WHOLE_NUMBER.fullmatch(entry):
        return _DEFAULT_DELAY_MS

    try:
        delay = int(entry)
    except ValueError:
        return _DEFAULT_DELAY_MS

    return delay if delay <= _MAX_DELAY_MS else _DEFAULT_DELAY_MS
