from datetime import datetime, timedelta
from unittest import TestCase, mock
from requests.structures import CaseInsensitiveDict
from mailosaur import MailosaurClient
from mailosaur.models import SearchCriteria, MailosaurException
from mailosaur.operations import messages_operations, files_operations

SERVER = 'abcd1234'
MATCH_ID = 'match-id'
IMAGE_BYTES = b'\x89PNG\r\n\x1a\n'
MAX_REQUESTS = 20


class FakeResponse(object):
    def __init__(self, status_code, delay=None, body=None, content=b''):
        self.status_code = status_code
        self.headers = CaseInsensitiveDict()
        if delay is not None:
            self.headers['x-ms-delay'] = delay
        self.body = body
        self.content = content
        self.text = ''

    def json(self):
        return self.body


class FakeSession(object):
    """Returns the scripted responses in order, then keeps returning the last one.
    Fails the test once it receives more than ``MAX_REQUESTS``, so a polling loop
    that never stops fails instead of hanging."""

    def __init__(self, responses):
        self.responses = responses
        self.requests = 0

    def request(self, *args, **kwargs):
        if self.requests >= MAX_REQUESTS:
            raise AssertionError(
                'Received more than %d requests, so the polling loop is not stopping' % MAX_REQUESTS)

        response = self.responses[min(self.requests, len(self.responses) - 1)]
        self.requests += 1
        return response

    get = request
    post = request


class FakeClock(object):
    """Stands in for both ``time`` and ``datetime`` in the polling loops, so the
    clock moves only when ``sleep`` is called."""

    def __init__(self):
        self.now = datetime(2026, 1, 1)
        self.waits = []

    def today(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(int(round(seconds * 1000)))
        self.now += timedelta(seconds=seconds)


def empty(delay=None):
    return FakeResponse(200, delay, body={'items': []})


def match(delay=None):
    return FakeResponse(200, delay, body={'items': [{'id': MATCH_ID, 'received': '2026-01-01T00:00:00Z'}]})


def pending(delay=None):
    return FakeResponse(202, delay)


def ready(delay=None):
    return FakeResponse(200, delay, content=IMAGE_BYTES)


class PollingTest(TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.client = MailosaurClient('placeholder-api-key')

        for module in (messages_operations, files_operations):
            for name in ('time', 'datetime'):
                patcher = mock.patch.object(module, name, self.clock)
                patcher.start()
                self.addCleanup(patcher.stop)

    def search(self, responses, timeout=60000, error_on_timeout=True):
        self.session = FakeSession(responses)
        self.client.messages.session = self.session
        criteria = SearchCriteria()
        criteria.sent_to = 'someone@%s.mailosaur.net' % SERVER
        return self.client.messages.search(SERVER, criteria, timeout=timeout, error_on_timeout=error_on_timeout)

    def preview(self, responses):
        self.session = FakeSession(responses)
        self.client.files.session = self.session
        return self.client.files.get_preview('preview-id')

    def test_search_waits_1000_ms_when_there_is_no_delay_header(self):
        result = self.search([empty(), match()])
        self.assertEqual([1000], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual([MATCH_ID], [item.id for item in result.items])

    def test_search_waits_a_sub_second_delay_as_given(self):
        result = self.search([empty('500'), match('500')])
        self.assertEqual([500], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual([MATCH_ID], [item.id for item in result.items])

    def test_search_waits_a_delay_over_one_second_as_given(self):
        result = self.search([empty('1500'), match('1500')])
        self.assertEqual([1500], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual([MATCH_ID], [item.id for item in result.items])

    def test_search_uses_each_listed_delay_in_turn_then_repeats_the_last(self):
        result = self.search([empty('1000,2000,3000')] * 4 + [match('1000,2000,3000')])
        self.assertEqual([1000, 2000, 3000, 3000], self.clock.waits)
        self.assertEqual(5, self.session.requests)
        self.assertEqual([MATCH_ID], [item.id for item in result.items])

    def test_search_stops_before_a_wait_that_would_pass_the_timeout(self):
        result = self.search([empty('1000,2000,3000')], timeout=5000, error_on_timeout=False)
        self.assertEqual([1000, 2000], self.clock.waits)
        self.assertEqual(3, self.session.requests)
        self.assertEqual([], result.items)

    def test_search_throws_a_timeout_error_when_nothing_matches_in_time(self):
        with self.assertRaises(MailosaurException) as context:
            self.search([empty('1000,2000,3000')], timeout=5000)
        self.assertEqual([1000, 2000], self.clock.waits)
        self.assertEqual(3, self.session.requests)
        self.assertEqual('search_timeout', context.exception.error_type)

    def test_search_treats_a_delay_that_is_not_a_number_as_1000_ms(self):
        result = self.search([empty('abc,,+500,-500,1500')] * 5 + [match('abc,,+500,-500,1500')])
        self.assertEqual([1000, 1000, 1000, 1000, 1500], self.clock.waits)
        self.assertEqual(6, self.session.requests)
        self.assertEqual([MATCH_ID], [item.id for item in result.items])

    def test_search_still_waits_when_the_wait_ends_exactly_at_the_timeout(self):
        result = self.search([empty('1000,2000,3000')], timeout=6000, error_on_timeout=False)
        self.assertEqual([1000, 2000, 3000], self.clock.waits)
        self.assertEqual(4, self.session.requests)
        self.assertEqual([], result.items)

    def test_search_measures_elapsed_time_in_milliseconds(self):
        result = self.search([empty('700,1500')], timeout=2000, error_on_timeout=False)
        self.assertEqual([700], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual([], result.items)

    def test_search_reads_the_delay_from_the_latest_response(self):
        result = self.search([empty('500'), empty('1500'), match()])
        self.assertEqual([500, 1500], self.clock.waits)
        self.assertEqual(3, self.session.requests)
        self.assertEqual([MATCH_ID], [item.id for item in result.items])

    def test_preview_waits_1000_ms_when_there_is_no_delay_header(self):
        response = self.preview([pending(), ready()])
        self.assertEqual([1000], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual(IMAGE_BYTES, response.content)

    def test_preview_waits_a_sub_second_delay_as_given(self):
        response = self.preview([pending('500'), ready('500')])
        self.assertEqual([500], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual(IMAGE_BYTES, response.content)

    def test_preview_waits_a_delay_over_one_second_as_given(self):
        response = self.preview([pending('1500'), ready('1500')])
        self.assertEqual([1500], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual(IMAGE_BYTES, response.content)

    def test_preview_uses_each_listed_delay_in_turn_then_repeats_the_last(self):
        response = self.preview([pending('1000,2000,3000')] * 4 + [ready('1000,2000,3000')])
        self.assertEqual([1000, 2000, 3000, 3000], self.clock.waits)
        self.assertEqual(5, self.session.requests)
        self.assertEqual(IMAGE_BYTES, response.content)

    def test_preview_treats_a_delay_that_is_not_a_number_as_1000_ms(self):
        response = self.preview([pending('abc,,+500,-500,1500')] * 5 + [ready('abc,,+500,-500,1500')])
        self.assertEqual([1000, 1000, 1000, 1000, 1500], self.clock.waits)
        self.assertEqual(6, self.session.requests)
        self.assertEqual(IMAGE_BYTES, response.content)

    def test_preview_throws_a_timeout_error_when_the_preview_is_not_ready_in_time(self):
        with self.assertRaises(MailosaurException) as context:
            self.preview([pending('60000')])
        self.assertEqual([60000, 60000], self.clock.waits)
        self.assertEqual(3, self.session.requests)
        self.assertEqual('preview_timeout', context.exception.error_type)

    def test_preview_measures_elapsed_time_in_milliseconds(self):
        with self.assertRaises(MailosaurException) as context:
            self.preview([pending('60700,59500')])
        self.assertEqual([60700], self.clock.waits)
        self.assertEqual(2, self.session.requests)
        self.assertEqual('preview_timeout', context.exception.error_type)

    def test_preview_reads_the_delay_from_the_latest_response(self):
        response = self.preview([pending('500'), pending('1500'), ready()])
        self.assertEqual([500, 1500], self.clock.waits)
        self.assertEqual(3, self.session.requests)
        self.assertEqual(IMAGE_BYTES, response.content)
