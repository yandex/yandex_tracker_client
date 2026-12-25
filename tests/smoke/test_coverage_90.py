# coding: utf-8

import six
import pytest
import requests

from common.url import api_url
from yandex_tracker_client import TrackerClient
from yandex_tracker_client.connection import decode_response
from yandex_tracker_client.exceptions import (
    InvalidAttachmentName, InvalidJSONResponse, OutOfRetries,
    TrackerRequestError, TrackerServerError, UnencodableValue,
)
from yandex_tracker_client.objects import PaginatedList, Reference, Resource


class PrettyPrinter(object):
    def __init__(self):
        self.out = []

    def text(self, value):
        self.out.append(six.text_type(value))

    def break_(self):
        self.out.append('\n')

    def breakable(self, value=''):
        self.out.append(value)

    def group(self, *args, **kwargs):
        return self

    def pretty(self, obj):
        value = repr(obj)
        if six.PY2 and isinstance(value, bytes):
            value = value.decode('utf-8')
        self.text(value)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_exception_strings():
    assert 'Unable to json-encode' in str(UnencodableValue(object()))
    assert 'not a plain file name' in str(InvalidAttachmentName('../x'))

    class FakeResponse(object):
        status_code = 500
        reason = 'Server Error'
        content = b''

        def json(self):
            raise ValueError('not json')

    response = FakeResponse()
    err = TrackerServerError(response)
    assert '(500) Server Error' in str(err)
    assert 'Out of retries' in str(OutOfRetries(response))
    assert 'Unable to json-decode' in str(InvalidJSONResponse(response))
    assert 'Failed to communicate with server' in str(
        TrackerRequestError(IOError('boom'))
    )

    class ErrorResponse(FakeResponse):
        def json(self):
            return {'errors': {'summary': 'bad'}, 'errorMessages': ['Fix it']}

    server_err = TrackerServerError(ErrorResponse())
    assert '- summary: bad' in str(server_err)
    assert 'Fix it' in str(server_err)


def test_connection_custom_headers_and_link(client, net_mock):
    conn = TrackerClient(
        token='T', org_id='1', headers={'X-Custom': 'value'}
    )._connection
    assert conn.session.headers['X-Custom'] == 'value'

    net_mock.request('LINK', api_url('/issues/TEST-1'), json={})
    conn.link('/v3/issues/TEST-1', 'https://example.com', 'relates')
    assert net_mock.last_request.headers['Link'] == \
        '<https://example.com>; rel="relates"'

    net_mock.request('UNLINK', api_url('/issues/TEST-1'), json={})
    conn.unlink('/v3/issues/TEST-1', 'https://example.com', 'relates')


def test_connection_request_exception_retry_and_backoff(net_mock, connection,
                                                        monkeypatch):
    sleeps = []
    monkeypatch.setattr('yandex_tracker_client.connection.time.sleep',
                        lambda seconds: sleeps.append(seconds))
    connection.retries = 3
    connection.retries_initial_delay = 0.5
    connection.retries_delay_multiplier = 2
    connection.retries_delay_upper_limit = 1

    def fail(**kwargs):
        raise requests.exceptions.ConnectionError('down')

    monkeypatch.setattr(connection.session, 'request', fail)
    with pytest.raises(TrackerRequestError):
        connection.get(path='/v3/issues/TEST-1')
    assert sleeps == [0.5, 1, 1]


def test_retry_after_http_date_and_invalid(net_mock, connection, monkeypatch):
    sleeps = []
    monkeypatch.setattr('yandex_tracker_client.connection.time.sleep',
                        lambda seconds: sleeps.append(seconds))
    url = api_url('/issues/TEST-1')
    future = 'Fri, 31 Dec 9999 00:00:00 GMT'
    net_mock.get(url, response_list=[
        {'status_code': 429, 'headers': {'Retry-After': future}, 'json': {}},
        {'status_code': 429, 'headers': {'Retry-After': 'bad-date'}, 'json': {}},
        {'status_code': 200, 'json': {'key': 'TEST-1'}},
    ])
    connection.retries_delay_upper_limit = 0.5
    assert connection.get(path='/v3/issues/TEST-1') == {'key': 'TEST-1'}
    assert sleeps == [0.5]


def test_local_field_dict_mutations_and_short_alias(net_mock, client,
                                                    fake_issue):
    net_mock.get(api_url('/issues/{}'.format(fake_issue.key)),
                 json=fake_issue.json)
    issue = client.issues[fake_issue.key]
    value = issue._value
    assert len(value) > 0
    assert 'key' in value
    assert value['key'] == fake_issue.key
    value['temporary'] = 1
    assert value['temporary'] == 1
    del value['temporary']

    net_mock.patch(api_url('/issues/{}'.format(fake_issue.key)),
                   json=fake_issue.json)
    issue.update(localTestField='updated')
    assert net_mock.last_request.json() == {
        '6063181a59590573909db929--localTestField': 'updated',
    }


def test_object_repr_dir_and_as_dict(net_mock, client, fake_issue):
    net_mock.get(api_url('/issues/{}'.format(fake_issue.key)),
                 json=fake_issue.json)
    issue = client.issues[fake_issue.key]
    assert '<Resource /v3/issues/{}>'.format(fake_issue.key) == repr(issue)
    assert 'summary' in dir(issue)
    assert isinstance(issue.as_dict(), dict)
    with pytest.raises(KeyError):
        issue['no_such_field']
    with pytest.raises(AttributeError):
        issue.no_such_field

    copied = issue.copy_into(client._connection, Resource)
    assert copied._path == issue._path


def test_resource_and_reference_pretty_print(net_mock, client, fake_issue):
    net_mock.get(api_url('/issues/{}'.format(fake_issue.key)),
                 json=dict(fake_issue.json, description='line1\nline2',
                           comments=['a', 'b']))
    issue = client.issues[fake_issue.key]
    printer = PrettyPrinter()
    issue._repr_pretty_(printer, False)
    assert fake_issue.key in u''.join(printer.out)
    issue._repr_pretty_(printer, True)
    assert u'{...}' in u''.join(printer.out)

    net_mock.get(api_url('/statuses/1'),
                 json={'id': 1, 'self': api_url('/statuses/1')})
    ref = Reference(client._connection, '/v3/statuses/1',
                    {'id': 1, 'display': {'ru': u'Открыт'}})
    assert 'Statuses/1' in repr(ref)
    assert 'id' in dir(ref)  # triggers _dereference
    ref_printer = PrettyPrinter()
    ref._repr_pretty_(ref_printer, False)
    assert u'Открыт' in u''.join(ref_printer.out)
    ref._repr_pretty_(ref_printer, True)
    assert u'[...]' in u''.join(ref_printer.out)


def test_paginated_list_multiple_pages(net_mock, client):
    next_url = api_url('/issues/_search?page=2')
    net_mock.post(
        api_url('/issues/_search'),
        json=[{'key': 'TEST-1', 'self': api_url('/issues/TEST-1')}],
        headers={'Link': '<{}>; rel="next"'.format(next_url)},
    )
    net_mock.post(
        next_url,
        json=[{'key': 'TEST-2', 'self': api_url('/issues/TEST-2')}],
    )
    issues = client.issues.find('Queue: TEST')
    assert isinstance(issues, PaginatedList)
    assert [i._path for i in issues] == [
        '/v3/issues/TEST-1', '/v3/issues/TEST-2'
    ]
    one_page = client.issues.find('Queue: TEST', one_page=True)
    assert [i._path for i in one_page] == ['/v3/issues/TEST-1']


def test_decode_response_reference_list_item(client):
    class ListResponse(object):
        content = b'[{"id": 1, "self": "https://api.tracker.yandex.net/v3/issues/TEST-1/attachments/1"}]'
        links = {}
        request = None

        def json(self, object_hook=None):
            import json
            return json.loads(self.content.decode('utf-8'), object_hook=object_hook)

    items = decode_response(ListResponse(), client._connection)
    assert isinstance(items[0], Resource)
    assert items[0].id == 1
