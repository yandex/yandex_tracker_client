# coding: utf-8

import pytest

from common.url import api_url
from yandex_tracker_client import TrackerClient
from yandex_tracker_client.connection import decode_response, encode_resource
from yandex_tracker_client.exceptions import (
    Conflict, TrackerClientError, UnencodableValue,
)
from yandex_tracker_client.objects import Resource
from yandex_tracker_client.settings import VERSION_V2


def test_reference_dereference(net_mock, client):
    net_mock.get(
        api_url('/issues/TEST-1'),
        json={'key': 'TEST-1', 'self': api_url('/issues/TEST-1'),
              'queue': {'self': api_url('/queues/TEST'), 'id': 'TEST'}},
    )
    issue = client.issues['TEST-1']
    assert 'TEST' in repr(issue.queue)
    net_mock.get(api_url('/queues/TEST'),
                 json={'key': 'TEST', 'self': api_url('/queues/TEST')})
    assert issue.queue.key == 'TEST'
    assert net_mock.call_count == 3


def test_seekable_paginated_list_get_page(net_mock, client):
    link = (
        '<{url}?perPage=1&page=1>; rel="next", '
        '<{url}?perPage=1{{&page}}>; rel="seek"'
    ).format(url=api_url('/issues/_search'))
    net_mock.post(
        api_url('/issues/_search'),
        json=[{'key': 'TEST-1', 'self': api_url('/issues/TEST-1')}],
        headers={'Link': link, 'X-Total-Count': '4', 'X-Total-Pages': '4'},
    )
    issues = client.issues.find('Queue: TEST', per_page=1)
    assert len(issues) == 4
    assert issues.pages_count == 4

    page_url = api_url('/issues/_search?perPage=1&page=2')
    net_mock.post(
        page_url,
        json=[{'key': 'TEST-2', 'self': api_url('/issues/TEST-2')}],
        headers={'X-Total-Count': '1', 'X-Total-Pages': '1'},
    )
    second = issues.get_page(2)
    assert any(req.url.endswith('page=2') for req in net_mock.request_history)
    assert second[0].key == 'TEST-2'


def test_encode_resource_and_unencodable_value(client):
    resource = Resource(client._connection, '/v3/queues/TEST', {'key': 'TEST'})
    assert encode_resource(resource) == {'key': 'TEST'}
    with pytest.raises(UnencodableValue):
        encode_resource(object())


def test_decode_response_empty(client):
    class EmptyResponse(object):
        content = b''

    assert decode_response(EmptyResponse(), client._connection) is None


def test_connection_auth_validation():
    with pytest.raises(TrackerClientError):
        TrackerClient(token='T', org_id='1', cloud_org_id='c')
    with pytest.raises(TrackerClientError):
        TrackerClient(token='T', iam_token='I', cloud_org_id='c')
    with pytest.raises(TrackerClientError):
        TrackerClient(iam_token='I', org_id='1')


def test_connection_headers_timeout_and_verify(client):
    conn = TrackerClient(
        token='T', org_id='15', language='en', timeout=3, verify=False
    )._connection
    assert conn.timeout == 3
    assert conn.session.verify is False
    assert conn.session.headers['Authorization'] == 'OAuth T'
    assert conn.session.headers['X-Org-Id'] == '15'
    assert conn.session.headers['Accept-Language'] == 'en'
    assert conn.session.headers['Content-Type'] == 'application/json'

    cloud = TrackerClient(iam_token='I', cloud_org_id='cloud-1')._connection
    assert cloud.session.headers['Authorization'] == 'Bearer I'
    assert cloud.session.headers['X-Cloud-Org-Id'] == 'cloud-1'


@pytest.mark.parametrize('delay,expected_retries', [(0, 1), (0.01, 2)])
def test_409_retry_behaviour(net_mock, client, delay, expected_retries, monkeypatch):
    monkeypatch.setattr('yandex_tracker_client.connection.time.sleep',
                        lambda seconds: None)
    client._connection.retries_initial_delay = delay
    url = api_url('/issues/TEST-1')
    net_mock.get(url, json={'key': 'TEST-1', 'self': url})
    responses = [{'status_code': 409, 'json': {}},
                 {'status_code': 200, 'json': {'key': 'TEST-1', 'self': url}}]
    net_mock.patch(url, response_list=responses)
    if delay == 0:
        with pytest.raises(Conflict):
            client.issues['TEST-1'].update(summary='new')
    else:
        result = client.issues['TEST-1'].update(summary='new')
        assert result.key == 'TEST-1'
    patches = [req for req in net_mock.request_history if req.method == 'PATCH']
    assert len(patches) == expected_retries


def test_explicit_v2_api_version(net_mock):
    client = TrackerClient(token='T', org_id='15', api_version=VERSION_V2)
    def v2_url(path):
        return 'https://api.tracker.yandex.net/v2' + path
    net_mock.get(v2_url('/myself'), json={'uid': 1})
    assert client.myself == {'uid': 1}
    assert net_mock.last_request.path == '/v2/myself'

    net_mock.post(v2_url('/dashboards'), json={'id': 1})
    net_mock.post(v2_url('/entities/report/'), json={'id': 'r1'})
    net_mock.post(v2_url('/entities/report/_search'), json=[])
    net_mock.post(v2_url('/queues/_search'), json=[])
    net_mock.get(v2_url('/users/_relative'), json=[])
    net_mock.post(v2_url('/system/search/scroll/_clear'), status_code=200)

    client.dashboards.create(name='B')
    assert net_mock.last_request.path == '/v2/dashboards'
    client.reports.search()
    assert net_mock.last_request.path == '/v2/entities/report/_search'
    client.queues.find(key=['TEST'])
    assert net_mock.last_request.path == '/v2/queues/_search'
    client.users.get_relative(per_page=5)
    assert net_mock.last_request.path == '/v2/users/_relative'
    client.clear_search_scroll()
    assert net_mock.last_request.path == '/v2/system/search/scroll/_clear'
