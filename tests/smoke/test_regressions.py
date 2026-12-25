# coding: utf-8

import inspect
import pickle

import pytest

from common.url import api_url
from yandex_tracker_client import collections
from yandex_tracker_client.exceptions import TrackerError


def test_issue_matcher_resolves_nested_collections():
    """Every registered collection path must resolve back to its own class."""
    mismatches = []
    for name, obj in sorted(vars(collections).items()):
        if (inspect.isclass(obj)
                and issubclass(obj, collections.Collection)
                and isinstance(getattr(obj, 'path', None), str)
                and '{api_version}' in obj.path):
            sample = obj.path.replace('{api_version}', 'v3')
            for slot in obj.url_slots:
                sample = sample.replace('{' + slot + '}',
                                        'goal' if slot == 'entity' else '1')
            got = collections.match_collection(sample)
            if got is not obj:
                mismatches.append((name, sample, got.__name__))
    assert mismatches == []


def test_resource_pickle_with_local_fields(net_mock, client, fake_issue):
    """github issue #19: pickling a Resource with local fields must keep _obj."""
    net_mock.get(api_url('/issues/{}'.format(fake_issue.key)),
                 json=fake_issue.json)
    issue = client.issues[fake_issue.key]
    restored = pickle.loads(pickle.dumps(issue))
    assert restored.as_dict() == issue.as_dict()
    assert restored._local_fields_map == issue._local_fields_map
    full_key = '6063181a59590573909db929--localTestField'
    assert restored[full_key] == fake_issue.json[full_key]


def test_issues_find_one_page(net_mock, client):
    """github issue #18: one_page=True must not auto-iterate over pages."""
    net_mock.post(api_url('/issues/_search'), json=[
        {'key': 'TEST-1', 'self': api_url('/issues/TEST-1')},
    ], headers={'Link': '<{}>; rel="next"'.format(
        api_url('/issues/_search?page=2'))})
    issues = client.issues.find('Queue: TEST', page=1, per_page=10, one_page=True)
    assert len(list(issues)) == 1
    assert net_mock.call_count == 1
    assert net_mock.last_request.qs['page'] == ['1']
    assert net_mock.last_request.qs['perpage'] == ['10']


def test_bulkchange_wait_no_extra_polls(net_mock, client, fake_bulkchange,
                                        monkeypatch):
    done = fake_bulkchange.set_status('COMPLETE')
    net_mock.get(api_url('/bulkchange/' + fake_bulkchange.key),
                 response_list=[{'json': fake_bulkchange.json},
                                {'json': done.json}])
    monkeypatch.setattr('yandex_tracker_client.collections.time.sleep',
                        lambda s: None)
    result = client.bulkchange[fake_bulkchange.key].wait()
    assert result.status == 'COMPLETE'
    assert net_mock.call_count == 2


def test_bulkchange_wait_timeout(net_mock, client, fake_bulkchange, monkeypatch):
    net_mock.get(api_url('/bulkchange/' + fake_bulkchange.key),
                 json=fake_bulkchange.json)
    monkeypatch.setattr('yandex_tracker_client.collections.time.sleep',
                        lambda s: None)
    with pytest.raises(TrackerError):
        client.bulkchange[fake_bulkchange.key].wait(timeout=0)
