# coding: utf-8

import pytest

from common.url import api_url
from yandex_tracker_client.exceptions import TooManyRequests


def test_accept_language_header(net_mock, connection):
    from yandex_tracker_client import TrackerClient
    client = TrackerClient(token='TEST_TOKEN', org_id='15', language='en')
    net_mock.get(api_url('/myself'), json={'uid': 1})
    client.myself
    assert net_mock.last_request.headers['Accept-Language'] == 'en'


def test_429_retries_with_retry_after(net_mock, connection, monkeypatch):
    sleeps = []
    monkeypatch.setattr('yandex_tracker_client.connection.time.sleep',
                        lambda seconds: sleeps.append(seconds))
    url = api_url('/issues/TEST-1')
    net_mock.get(url, [
        {'status_code': 429, 'headers': {'Retry-After': '2'}, 'json': {}},
        {'status_code': 200, 'json': {'key': 'TEST-1'}},
    ])
    assert connection.get(path='/v3/issues/TEST-1') == {'key': 'TEST-1'}
    assert sleeps == [2]
    assert net_mock.call_count == 2


def test_429_out_of_retries(net_mock, connection, monkeypatch):
    monkeypatch.setattr('yandex_tracker_client.connection.time.sleep',
                        lambda seconds: None)
    connection.retries = 2
    net_mock.get(api_url('/issues/TEST-1'), status_code=429, json={})
    with pytest.raises(TooManyRequests):
        connection.get(path='/v3/issues/TEST-1')
    assert net_mock.call_count == 3


def test_users_get_relative(net_mock, client):
    net_mock.get(api_url('/users/_relative'), json=[{'uid': 1}])
    assert client.users.get_relative(per_page=10, id=5) == [{'uid': 1}]
    assert net_mock.last_request.qs['perpage'] == ['10']
    assert net_mock.last_request.qs['id'] == ['5']


def test_queues_find(net_mock, client):
    net_mock.post(api_url('/queues/_search'), json=[{'key': 'TEST'}])
    assert client.queues.find(params={'perPage': 1}, key=['TEST']) == [{'key': 'TEST'}]
    assert net_mock.last_request.qs['perpage'] == ['1']
    assert net_mock.last_request.json() == {'key': ['TEST']}


def test_boards_create(net_mock, client):
    net_mock.post(api_url('/liveBoards'),
                  json={'id': 10, 'self': api_url('/boards/10'), 'name': 'B'})
    board = client.boards.create(name='B')
    assert board.name == 'B'
    assert net_mock.last_request.path.endswith('/liveboards')


def test_components_permissions(net_mock, client):
    net_mock.get(
        api_url('/components/7'),
        json={'id': 7, 'self': api_url('/components/7')},
    )
    component = client.components[7]
    net_mock.get(
        api_url('/components/7/permissions/users/42'),
        json={'permissions': ['READ']},
    )
    assert component.user_permissions(42) == {'permissions': ['READ']}
    net_mock.get(
        api_url('/components/7/permissions/groups/9'),
        json={'permissions': ['WRITE']},
    )
    assert component.group_permissions(9) == {'permissions': ['WRITE']}


def test_issue_attachments_preview_and_by_name(net_mock, client, fake_issue,
                                               open_mock):
    net_mock.get(
        api_url('/issues/{}'.format(fake_issue.key)),
        json={'key': fake_issue.key, 'self': api_url('/issues/{}'.format(fake_issue.key))},
    )
    issue = client.issues[fake_issue.key]
    net_mock.get(api_url('/issues/{}/attachments/'.format(fake_issue.key)),
                 json=[{'id': 11, 'self': api_url('/issues/{}/attachments/11'.format(fake_issue.key)),
                        'name': 'pic.png', 'content': api_url('/issues/{}/attachments/11/pic.png'.format(fake_issue.key))}])
    attachment = list(issue.attachments)[0]
    net_mock.get(api_url('/issues/{}/thumbnails/11'.format(fake_issue.key)),
                 content=b'thumbnail')
    attachment.get_preview('dummy_dir')
    assert net_mock.last_request.path.endswith('/thumbnails/11')
    assert open_mock.called

    net_mock.get(
        api_url('/issues/{}/attachments/11/pic.png'.format(fake_issue.key)),
        content=b'file-content',
    )
    assert b''.join(attachment.read_by_name()) == b'file-content'


def test_reports(net_mock, client):
    net_mock.post(api_url('/entities/report/'),
                  json={'id': 'r1', 'self': api_url('/entities/report/r1')})
    report = client.reports.create(fields={'summary': 'Report'})
    assert report.id == 'r1'

    net_mock.post(api_url('/entities/report/_search'),
                  json=[{'id': 'r1', 'self': api_url('/entities/report/r1')}])
    assert client.reports.search(page=1, per_page=10, filter={'author': 'u1'})[0].id == 'r1'
    assert net_mock.last_request.qs['page'] == ['1']


def test_entity_metrics(net_mock, client):
    net_mock.get(
        api_url('/entities/goal/123'),
        json={'id': '123', 'self': api_url('/entities/goal/123'), 'version': 2,
              'fields': {'metricItems': [{'text': 'M1', 'url': 'https://example.com'}]}},
    )
    goal = client.goal['123']
    assert goal.metrics == [{'text': 'M1', 'url': 'https://example.com'}]

    net_mock.patch(
        api_url('/entities/goal/123'),
        json={'id': '123', 'self': api_url('/entities/goal/123'), 'version': 3,
              'fields': {'metricItems': [{'text': 'M2', 'url': 'https://example.org'}]}},
    )
    goal.add_metric('M2', 'https://example.org')
    assert net_mock.last_request.qs['fields'] == ['metricitems']
    assert net_mock.last_request.json() == {
        'fields': {'metricItems': {'add': {'text': 'M2', 'url': 'https://example.org'}}}
    }
    assert goal.metrics == [{'text': 'M2', 'url': 'https://example.org'}]


def test_clear_search_scroll(net_mock, client):
    net_mock.post(api_url('/system/search/scroll/_clear'), status_code=200)
    client.clear_search_scroll()
    assert net_mock.last_request.path.endswith('/scroll/_clear')
