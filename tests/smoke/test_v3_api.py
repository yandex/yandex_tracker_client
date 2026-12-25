# coding: utf-8

import pytest

from common.url import api_url
from yandex_tracker_client.exceptions import Locked, Unauthorized
from yandex_tracker_client.settings import VERSION_V3


def test_default_api_version(connection, net_mock):
    assert connection.api_version == VERSION_V3
    net_mock.get(api_url('/myself'), json={'uid': 1})
    assert connection.get(path='/v3/myself') == {'uid': 1}


@pytest.mark.parametrize('status,exc', [(401, Unauthorized), (423, Locked)])
def test_new_error_codes(net_mock, connection, status, exc):
    net_mock.get(api_url('/issues/TEST-1'), status_code=status, json={'errorMessages': []})
    with pytest.raises(exc):
        connection.get(path='/v3/issues/TEST-1')


def test_admin_issue_type_create_and_update(net_mock, client):
    net_mock.post(
        api_url('/issuetypes'),
        json={'id': 23, 'self': api_url('/issuetypes/23'), 'version': 1, 'name': 'Bug'},
    )
    created = client.issue_types.create(name='Bug')
    assert created.name == 'Bug'
    assert net_mock.last_request.path == '/v3/issuetypes'
    assert net_mock.last_request.json() == {'name': 'Bug'}

    net_mock.patch(
        api_url('/issuetypes/23'),
        json={'id': 23, 'self': api_url('/issuetypes/23'), 'version': 2, 'name': 'Task'},
    )
    created.update(name='Task')
    assert created.version == 2
    assert net_mock.last_request.qs['version'] == ['1']


def test_project_update_uses_put(net_mock, client):
    net_mock.get(
        api_url('/projects/1'),
        json={'id': 1, 'self': api_url('/projects/1'), 'version': 5, 'name': 'Old'},
    )
    project = client.projects[1]
    net_mock.put(
        api_url('/projects/1'),
        json={'id': 1, 'self': api_url('/projects/1'), 'version': 6, 'name': 'New'},
    )
    project.update(name='New')
    assert net_mock.last_request.method == 'PUT'
    assert net_mock.last_request.qs['version'] == ['5']
    assert project.name == 'New'


def test_dashboards_and_widgets(net_mock, client):
    net_mock.post(
        api_url('/dashboards'),
        json={'id': 7, 'self': api_url('/dashboards/7'), 'version': 1, 'name': 'Plans'},
    )
    dashboard = client.dashboards.create(name='Plans')
    assert dashboard.name == 'Plans'

    net_mock.post(
        api_url('/dashboards/_search'),
        json=[{'id': 7, 'self': api_url('/dashboards/7'), 'version': 1}],
    )
    assert client.dashboards.search(per_page=20, cursor='5')[0].id == 7
    assert net_mock.last_request.qs['perpage'] == ['20']
    assert net_mock.last_request.qs['id'] == ['5']

    net_mock.post(
        api_url('/dashboards/7/_copy'),
        json={'id': 8, 'self': api_url('/dashboards/7'), 'version': 1},
    )
    dashboard.copy(name='Copy')
    assert net_mock.last_request.path == '/v3/dashboards/7/_copy'

    net_mock.get(api_url('/dashboards/7/permissions'), json={'users': []})
    assert dashboard.permissions == {'users': []}

    net_mock.post(
        api_url('/dashboards/7/widgets'),
        json={'id': 42, 'self': api_url('/widgets/42'), 'version': 1, 'type': 'filter'},
    )
    widget = dashboard.collection.widgets.create(type='filter')
    assert widget.type == 'filter'

    net_mock.patch(
        api_url('/widgets/42'),
        json={'id': 42, 'self': api_url('/widgets/42'), 'version': 2, 'type': 'filter'},
    )
    widget.update(description='new')
    assert net_mock.last_request.qs['version'] == ['1']


def test_gaps(net_mock, client):
    net_mock.post(api_url('/gaps'), json={'gaps': [{'id': 'g1'}]})
    assert client.gaps.create(gaps=[{'id': 'g1'}]) == {'gaps': [{'id': 'g1'}]}

    net_mock.post(api_url('/gaps/_search'), json={'userGaps': []})
    assert client.gaps.search(page=1, per_page=20) == {'userGaps': []}
    assert net_mock.last_request.qs['page'] == ['1']

    net_mock.delete(api_url('/gaps'), status_code=204)
    client.gaps.delete(['g1', 'g2'])
    assert 'g1,g2' in net_mock.last_request.qs['gapids']


def test_issue_extras(net_mock, client):
    net_mock.get(api_url('/issues/_suggest'), json=['TEST-1'])
    assert client.issues.suggest('TEST') == ['TEST-1']

    net_mock.get(
        api_url('/issues/TEST-1'),
        json={'key': 'TEST-1', 'self': api_url('/issues/TEST-1')},
    )
    issue = client.issues['TEST-1']
    net_mock.post(api_url('/issues/TEST-1/links/_list'), json=[])
    assert issue.link_list(page=1, per_page=10) == []
    assert net_mock.last_request.qs['perpage'] == ['10']

    net_mock.post(
        api_url('/issues/TEST-1/remotelinks'),
        json={'id': 1, 'self': api_url('/issues/TEST-1/remotelinks/1')},
    )
    assert issue.remote_links.create(relationship='relates', issue='OTHER-1').id == 1


def test_queue_extras(net_mock, client):
    net_mock.get(api_url('/queues/TEST'), json={'key': 'TEST', 'self': api_url('/queues/TEST')})
    queue = client.queues['TEST']

    net_mock.post(api_url('/queues/TEST/_restore'), json={'key': 'TEST'})
    queue.restore()
    assert net_mock.last_request.path.lower() == '/v3/queues/test/_restore'

    net_mock.post(api_url('/queues/TEST/tags/_remove'), status_code=204)
    queue.remove_tag('old')
    assert net_mock.last_request.json() == {'tag': 'old'}

    net_mock.get(api_url('/queues/TEST/separator/aliases'), json=[])
    assert queue.collection.mail_aliases.get_all() == []

    net_mock.post(api_url('/queues/TEST/separator/validateFetchMail'), json={'valid': True})
    assert queue.validate_fetch_mail(server='imap.example.com') == {'valid': True}


def test_boards_sprints_and_workflows(net_mock, client):
    net_mock.get(api_url('/boards/_paginate'), json=[])
    assert client.boards.get_all_paginate(per_page=20) == []

    net_mock.get(api_url('/sprints/5'), json={'id': 5, 'self': api_url('/sprints/5')})
    sprint = client.sprints[5]
    net_mock.post(api_url('/sprints/5/_start'), json={'id': 5})
    sprint.start()
    assert net_mock.last_request.path == '/v3/sprints/5/_start'

    net_mock.get(api_url('/workflows/W21'), json={'id': 'W21', 'self': api_url('/workflows/W21')})
    workflow = client.workflows['W21']
    net_mock.post(api_url('/workflows/W21/_copy'), json={'id': 'W22'})
    workflow.copy('DESIGN')
    assert net_mock.last_request.qs['queue'] == ['design']
