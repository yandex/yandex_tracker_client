# coding: utf-8

import abc
import logging
import os
import re
import time
import uuid

from six import iteritems, with_metaclass, string_types
from six.moves import range
from six.moves.urllib.parse import quote

from . import exceptions
from .settings import VERSION_V3
from .uriutils import Matcher

logger = logging.getLogger(__name__)


def injected_property(func):
    func._injected_property = True
    return func


def injected_method(func):
    func._injected_method = True
    return func


def match_collection(path):
    result = CollectionMeta.matcher.match(path)
    if result is not None:
        return result

    logger.warning('Unrecognized collection: %s', path)
    return Unknown


url_slots_re = re.compile(r'\{(\w+)\}')


class CollectionMeta(abc.ABCMeta):
    matcher = Matcher()

    def __new__(mcs, name, bases, members):
        injected_properties = {}
        injected_methods = {}
        for base in bases:
            injected_properties.update(
                getattr(base, '_injected_properties', {})
            )
            injected_methods.update(
                getattr(base, '_injected_methods', {})
            )
        for member, value in iteritems(members):
            if getattr(value, '_injected_property', None):
                injected_properties[member] = value
            elif getattr(value, '_injected_method', None):
                injected_methods[member] = value
        members['_injected_properties'] = injected_properties
        members['_injected_methods'] = injected_methods

        if 'path' in members and isinstance(members['path'], string_types):
            members['url_slots'] = set(url_slots_re.findall(members['path']))

        cls = super(CollectionMeta, mcs).__new__(mcs, name, bases, members)

        if isinstance(cls.path, str):
            mcs.matcher.add(cls.path, cls, cls._priority)
        return cls


class Collection(with_metaclass(CollectionMeta, object)):
    _injected_properties = {}
    _injected_methods = {}
    _priority = 0
    _fields = {}
    _connection = None
    _vars = None
    _header_param_names = {'x_org_id': 'X-ORG-ID'}
    _read_local_field = None
    _updated_local_field = None
    has_local_fields = False

    def __init__(self, connection, **kwargs):
        self._connection = connection
        self._vars = kwargs

    def __getitem__(self, key):
        return self.get(key)

    def __iter__(self):
        return iter(self.get_all())

    def __reduce__(self):
        return (
            self.__class__,
            (self._connection,),
            {'_fields': self._fields, '_vars': self._vars},
        )

    @abc.abstractproperty
    def path(self):
        pass

    @abc.abstractproperty
    def fields(self):
        pass

    @property
    def local_fields(self):
        return {}

    def _execute_request(self, method, path, params=None, data=None, files=None,
                         query_params=None, **kwargs):
        url_params, header_params, params = self._extract_params(params)
        if query_params:
            # Explicit query parameters bypass URL-slot extraction (e.g. an
            # ``id`` cursor on a collection whose path has an ``{id}`` slot).
            params.update(query_params)
        path = path.format(**url_params)
        return method(path=path, params=params, headers=header_params, data=data, files=files, **kwargs)

    def _extract_params(self, params=None):
        params = params or {}
        url_params = {'api_version': getattr(self._connection, 'api_version', VERSION_V3)}
        header_params = {}
        get_params = {}

        for k, v in iteritems(self._vars):
            if k in self.url_slots:
                url_params[k] = v
            else:
                get_params[k] = v

        for k, v in iteritems(params):
            if k in self.url_slots:
                url_params[k] = v
            else:
                header_name = self._header_param_names.get(k)
                if header_name is not None:
                    header_params[header_name] = str(v)
                else:
                    get_params[k] = v

        for k in self.url_slots:
            if k not in url_params:
                url_params[k] = ''

        read = self._read_local_field
        update = self._updated_local_field
        self._read_local_field = None
        self._updated_local_field = None
        if read is not None:
            get_params['_pyClientLocalMapRead'] = read
        if update is not None:
            get_params['_pyClientLocalMapUpdate'] = update

        return url_params, header_params, get_params

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.path,
            params=params,
        )

    def get(self, key, **params):
        params['id'] = key
        return self.get_all(**params)

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=kwargs.pop('_create_path', self.path),
            params=params,
            data=kwargs,
        )

    def _associated(self, collection, **kwargs):
        return collection(self._connection, **kwargs)

    @injected_method
    def update(self, obj, params=None, **kwargs):
        if kwargs:
            kwargs = obj.process_kwargs(kwargs)
            ignore_version_change = kwargs.pop('ignore_version_change', False)
            if ignore_version_change:
                version = None
            else:
                version = obj._version

            result = self._execute_request(
                self._connection.patch,
                path=obj._path,
                params=params,
                data=kwargs,
                version=version,
            )
        else:
            result = self._execute_request(
                self._connection.get,
                path=obj._path,
                params=params,
            )
        obj.__dict__ = result.__dict__
        return obj

    @injected_method
    def delete(self, obj):
        return self._execute_request(
            self._connection.delete,
            path=obj._path,
        )

    @injected_method
    def perform_action(self, obj, action, method, params=None, ignore_empty_body=False, list_data=None, **kwargs):
        ignore_version_change = kwargs.pop('ignore_version_change', False)
        if ignore_version_change:
            version = None
        else:
            version = obj._version

        if not kwargs and ignore_empty_body:
            kwargs = None

        if list_data:
            data = list_data
        else:
            data = kwargs

        return self._execute_request(
            getattr(self._connection, method),
            path=obj._path + '/{}'.format(action),
            version=version,
            data=data,
            params=params,
        )


class ImportCollectionMixin(object):
    @abc.abstractproperty
    def import_path(self):
        pass

    def import_object(self, *args, **kwargs):
        kwargs.setdefault('_create_path', self.import_path)
        return self.create(*args, **kwargs)


class Unknown(Collection):
    path = None
    url_slots = set()
    fields = {}
    _priority = -1


class Users(Collection):
    """Extra get params = expand, localized"""
    path = '/{api_version}/users/{id}'
    relative_path = '/{api_version}/users/_relative'
    fields = {
        'self': None,
        'uid': None,
        'login': None,
        'firstName': None,
        'lastName': None,
        'display': None,
        'email': None,
        'groups': [],
        'office': None,
    }

    def get_relative(self, per_page=None, id=None, expand=None, **params):
        """GET /users/_relative — cursor pagination by user uid."""
        request_params = dict(params)
        if per_page is not None:
            request_params['perPage'] = per_page
        if id is not None:
            request_params['id'] = id
        if expand is not None:
            request_params['expand'] = expand
        return self._execute_request(
            self._connection.get,
            path=self.relative_path,
            query_params=request_params,
        )

    @injected_property
    def settings(self, user):
        return self._execute_request(
            self._connection.get,
            path=user._path + '/settings',
        )


class VersionedCollection(Collection):
    """Collection whose updates send ``version`` as a query parameter."""

    _update_method = 'patch'

    @injected_method
    def update(self, obj, params=None, **kwargs):
        if kwargs:
            kwargs = obj.process_kwargs(kwargs)
            params = dict(params or {})
            if obj._version is not None and 'version' not in params:
                params['version'] = obj._version
            result = self._execute_request(
                getattr(self._connection, self._update_method),
                path=obj._path,
                params=params,
                data=kwargs,
            )
        else:
            result = self._execute_request(
                self._connection.get,
                path=obj._path,
                params=params,
            )
        obj.__dict__ = result.__dict__
        return obj


class AdminCollection(VersionedCollection):
    """Reference entities managed under /{api_version}/<resource>.

    Create and list use the collection URL without an id (see admin/* API docs).
    """

    @property
    def list_path(self):
        return self.path.replace('/{id}', '')

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=self.list_path,
            params=params,
            data=kwargs,
        )


class IssueTypes(AdminCollection):
    """Extra get params = localized"""
    path = '/{api_version}/issuetypes/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'key': None,
        'name': None,
        'description': None,
    }


class Priorities(AdminCollection):
    """Extra get params = localized"""
    path = '/{api_version}/priorities/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'key': None,
        'name': None,
        'description': None,
        'order': None,
    }


class Groups(Collection):
    """Extra get params = localized"""
    path = '/{api_version}/groups/{id}'
    fields = {
        'id': None,
        'self': None,
        'parent': None,
        'type': None,
        'code': None,
        'name': None,
        'url': None,
        'description': None,
    }


class Statuses(AdminCollection):
    """Extra get params = localized"""
    path = '/{api_version}/statuses/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'key': None,
        'name': None,
        'description': None,
        'order': None,
    }


class Resolutions(AdminCollection):
    """Extra get params = localized"""
    path = '/{api_version}/resolutions/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'key': None,
        'name': None,
        'description': None,
        'order': None,
    }


class Versions(Collection):
    """Extra get params = localized"""
    path = '/{api_version}/versions/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'queue': None,
        'name': None,
        'description': None,
        'startDate': None,
        'dueDate': None,
        'releasedAt': None,
        'released': None,
        'archived': None,
        'next': None,
    }


class Components(Collection):
    """Extra get params = localized"""
    path = '/{api_version}/components/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'queue': None,
        'name': None,
        'description': None,
        'lead': None,
        'archived': None,
        'assignAuto': None,
    }

    @injected_property
    def permissions(self, resource):
        return self._execute_request(
            self._connection.get,
            path=resource._path + '/permissions',
        )

    @injected_property
    def access(self, resource):
        return self._execute_request(
            self._connection.get,
            path=resource._path + '/access',
        )

    @injected_method
    def user_permissions(self, component, user_id):
        return self._execute_request(
            self._connection.get,
            path=component._path + '/permissions/users/{}'.format(user_id),
        )

    @injected_method
    def group_permissions(self, component, group_id):
        return self._execute_request(
            self._connection.get,
            path=component._path + '/permissions/groups/{}'.format(group_id),
        )


class Permissions(Collection):
    path = '/{api_version}/{collection}/{id}/permissions'
    fields = {
        'self': None,
        'create': None,
        'read': None,
        'write': None,
        'grant': None,
    }
    _priority = 1


class PermissionsParticipants(Collection):
    path = '/{api_version}/{collection}/{id}/permissions/{type}'
    fields = {
        'self': None,
        'users': [],
        'groups': [],
        'roles': [],
    }
    _priority = 2


class Access(Collection):
    path = '/{api_version}/{collection}/{id}/access'
    fields = {
        'self': None,
        'create': None,
        'read': None,
        'write': None,
        'grant': None,
    }
    _priority = 1


class AccessParticipants(Collection):
    path = '/{api_version}/{collection}/{id}/access/{type}'
    fields = {
        'self': None,
        'users': [],
        'groups': [],
    }
    _priority = 2


def _upload_attachments(current_collection, data):
    attachments = data.pop('attachments', None)
    if attachments:
        collection = current_collection._associated(Attachments)
        data['attachmentIds'] = [
            collection.create(attachment).id
            for attachment in attachments
        ]


class Issues(ImportCollectionMixin, Collection):
    """Extra get params:
        filter*,
        filterId,
        fields,
        query,
        keys,
        queue,
        orderBy,
        orderAsc,
        language,
        expand,
        embed,
        localized,
        perPage,
        notifyAuthor

        Extra search get params:
        perPage,
        page,
        expand,
        fields,
        language,
        embed,
        localized,
        notifyAuthor
    """
    path = '/{api_version}/issues/{id}'
    search_path = '/{api_version}/issues/_search'
    count_search_path = '/{api_version}/issues/_count'
    suggest_path = '/{api_version}/issues/_suggest'
    import_path = '/{api_version}/issues/_import'
    unique_path = '/{api_version}/issues/_findByUnique'
    has_local_fields = True
    date_format = '%Y-%m-%dT%H:%M:%S.%f%z'

    _fields = None

    @staticmethod
    def _parse_order_params(order_by, order_asc, order_list):
        if order_by:
            order_list = [
                '{direction}{field}'.format(
                    direction='+' if order_asc else '-',
                    field=order_by,
                )
            ]
        return order_list or None

    @property
    def fields(self):
        if self._fields is None:
            self._fields = dict(
                (field.id, [] if field.schema['type'] == 'array' else None)
                for field in Fields(self._connection).get_all()
            )
        return self._fields

    def create(self, params=None, **kwargs):
        _upload_attachments(self, kwargs)
        self._add_unique(kwargs)
        try:
            return super(Issues, self).create(params=params, **kwargs)
        except exceptions.Conflict as e:
            # Если st на создание вернул конфликт,
            # значит уже существует тикет с unique указанным в текущем запросе
            # Запрашиваем этот тикет и возвращаем
            unique = kwargs.get('unique')
            if unique is not None:
                try:
                    return self._execute_request(
                        self._connection.post,
                        path=self.unique_path,
                        params={'unique': unique},
                    )
                except exceptions.NotFound:
                    logger.error('Not found the issue by unique "%s"', unique)
            raise e

    def _add_unique(self, kwargs):
        if 'unique' not in kwargs:
            kwargs['unique'] = uuid.uuid4().hex

    @injected_method
    def update(self, obj, params=None, **kwargs):
        _upload_attachments(self, kwargs)
        return super(Issues, self).update(obj, params=params, **kwargs)

    def find(self, query=None, per_page=None, keys=None, filter=None, filter_id=None, order=None,
             count_only=False, one_page=False, page=None, **kwargs):
        """
        Parameters 'orderBy' and 'orderAsc' are deprecated in this method.
        Instead use the parameter 'order' in the form of the fields list
        like in Django: ['field1', '-field2', '+field3'].

        By default the returned SeekablePaginatedList iterates over all pages
        (subject to the API's 10K item limit). Pass ``one_page=True`` to fetch
        only a single page (optionally with ``page`` and ``per_page``), avoiding
        automatic iteration and rate-limit errors (github issue #18).
        """
        data = {
            'filter': filter,
            'filterId': filter_id,
            'query': query,
            'keys': keys,
            'queue': kwargs.pop('queue', None),
            'order': self._parse_order_params(
                kwargs.pop('orderBy', None),
                kwargs.pop('orderAsc', True),
                order or [],
            ),
        }
        path = self.count_search_path if count_only else self.search_path
        params = dict(kwargs, perPage=per_page)
        if page is not None:
            params['page'] = page
        result = self._execute_request(
            self._connection.post,
            path=path,
            params=params,
            data=data,
        )
        if one_page and hasattr(result, '_one_page'):
            result._one_page = True
        return result

    def suggest(self, input, **kwargs):
        params = dict(kwargs)
        params['input'] = input
        return self._execute_request(
            self._connection.get,
            path=self.suggest_path,
            params=params,
        )

    @injected_method
    def link_list(self, issue, page=None, per_page=None, **kwargs):
        """Paginated list of issue links (POST /issues/{id}/links/_list)."""
        params = dict(kwargs)
        if page is not None:
            params['page'] = page
        if per_page is not None:
            params['perPage'] = per_page
        return self._execute_request(
            self._connection.post,
            path=issue._path + '/links/_list',
            params=params,
        )

    @injected_method
    def add_remotelink(self, issue, relation, target_url):
        return self._connection.link(
            path=issue._path,
            target_url=target_url,
            rel=relation,
        )

    @injected_property
    def remote_links(self, issue):
        return self._associated(IssueRemoteLinks, issue=issue.key)

    @injected_method
    def add_link(self, issue, relation, target_issue, params=None):
        return issue.links.create(
            relationship=relation,
            issue=target_issue,
            params=params,
        )

    @injected_method
    def create_subtask(self, issue, inherit=True, params=None, **kwargs):
        _kwargs = {
            'queue': issue.queue,
            'parent': issue
        }
        if inherit:
            # Inherit tags, fixVersions, components from parent issue
            _kwargs['tags'] = issue.tags
            _kwargs['fixVersions'] = issue.fixVersions
            _kwargs['components'] = issue.components
        _kwargs.update(kwargs)
        return self.create(params=params, **_kwargs)

    @injected_method
    def move_to(self, issue, queue):
        return self._execute_request(
            self._connection.post,
            path=issue._path + '/_move',
            params={'queue': queue},
        )

    @injected_method
    def clone_to(self, issue, queues, clone_all_fields=False, link_with_original=False):
        return self._execute_request(
            self._connection.post,
            path=issue._path + '/_clone',
            params={
                'queues': queues,
                'cloneAllFields': clone_all_fields,
                'linkWithOriginal': link_with_original,
            },
        )

    @injected_method
    def link(self, issue, resource, relationship):
        return self._connection.link(issue._path, resource, relationship)

    @injected_method
    def unlink(self, issue, resource, relationship):
        return self._connection.unlink(issue._path, resource, relationship)

    @injected_property
    def comments(self, issue):
        return self._associated(IssueComments, issue=issue.key)

    @injected_property
    def transitions(self, issue):
        return self._associated(IssueTransitions, issue=issue.key)

    @injected_property
    def links(self, issue):
        return self._associated(IssueLinks, issue=issue.key)

    @injected_property
    def attachments(self, issue):
        return self._associated(IssueAttachments, issue=issue.key)

    @injected_property
    def changelog(self, issue):
        return self._associated(IssueChangelog, issue=issue.key)

    @injected_property
    def worklog(self, issue):
        return self._associated(IssueWorklog, issue=issue.key)

    @injected_property
    def permissions(self, issue):
        if 'permissions' in issue._value:
            return issue._value['permissions']
        return self._execute_request(
            self._connection.get,
            path=issue._path + '/permissions',
        )

    @injected_property
    def checklist_items(self, issue):
        return self._associated(checklistItems, issue=issue.key)

    @injected_method
    def add_checklist_item(self, issue, text, checked=False, assignee=None, deadline=None, url=None, item_type=None):
        return issue.checklist_items.create(
            text=text,
            checked=checked,
            assignee=assignee,
            deadline=deadline,
            url=url,
            item_type=item_type
        )


class Queues(Collection):
    """Extra get params = expand, fields, localized"""
    path = '/{api_version}/queues/{id}'
    search_path = '/{api_version}/queues/_search'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'key': None,
        'name': None,
        'description': None,
        'lead': None,
        'assignAuto': None,
        'allowExternals': None,
        'defaultType': None,
        'defaultPriority': None,
        'teamUsers': [],
        'teamGroups': [],
    }

    def find(self, params=None, **data):
        """POST /queues/_search — filter queues by body criteria."""
        return self._execute_request(
            self._connection.post,
            path=self.search_path,
            params=params,
            data=data or None,
        )

    @injected_property
    def components(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/components',
        )

    @injected_property
    def versions(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/versions',
        )

    @injected_property
    def projects(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/projects',
        )

    @injected_property
    def issuetypes(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/issuetypes',
        )

    @injected_property
    def permissions(self, queue):
        # XXX: Collection
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/permissions',
        )

    @injected_method
    def update_permissions(self, queue, data):
        return self._execute_request(
            self._connection.patch,
            path=queue._path + '/permissions',
            data=data,
        )

    @injected_property
    def access(self, queue):
        # XXX: Collection
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/access',
        )

    @injected_property
    def triggers(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/triggers',
        )

    @injected_property
    def macros(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/macros',
        )

    @injected_property
    def forms(self, queue):
        data = self._execute_request(
            self._connection.get,
            path=queue._path + '/forms',
        )
        if not isinstance(data, list):
            if isinstance(data, dict) and 'forms' in data:
                data = data.get('forms') or []
            else:
                return data
        return data

    @injected_property
    def show_default_creation_form(self, queue):
        """Whether the default issue creation form is available to the current
        user in this queue. False means issues can be created only through a
        queue form (createIssueFormShowType 'never', or 'team' when the user is
        not a member of the queue team). Computed by the server for the
        requesting user and returned alongside the queue forms."""
        data = self._execute_request(
            self._connection.get,
            path=queue._path + '/forms',
        )
        if isinstance(data, dict):
            return bool(data.get('showDefaultCreationForm', True))
        return True

    @injected_property
    def workflows(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/workflows',
        )

    @injected_method
    def check_permissions(self, queue, permission_code):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/checkPermissions/{}'.format(permission_code),
        )

    @injected_method
    def restore(self, queue):
        return self._execute_request(
            self._connection.post,
            path=queue._path + '/_restore',
        )

    @injected_method
    def remove_tag(self, queue, tag):
        return self._execute_request(
            self._connection.post,
            path=queue._path + '/tags/_remove',
            data={'tag': tag},
        )

    @injected_method
    def user_permissions(self, queue, user_id):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/permissions/users/{}'.format(user_id),
        )

    @injected_method
    def group_permissions(self, queue, group_id):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/permissions/groups/{}'.format(group_id),
        )

    @injected_method
    def validate_fetch_mail(self, queue, alias_id=None, **data):
        params = {'aliasId': alias_id} if alias_id is not None else None
        return self._execute_request(
            self._connection.post,
            path=queue._path + '/separator/validateFetchMail',
            params=params,
            data=data or None,
        )

    @injected_method
    def validate_send_mail(self, queue, alias_id=None, **data):
        params = {'aliasId': alias_id} if alias_id is not None else None
        return self._execute_request(
            self._connection.post,
            path=queue._path + '/separator/validateSendMail',
            params=params,
            data=data or None,
        )

    @injected_method
    def autoaction_logs(self, queue, autoaction_id, **params):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/autoactions/{}/logs'.format(autoaction_id),
            params=params,
        )

    @injected_method
    def trigger_logs(self, queue, trigger_id, **params):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/triggers/{}/webhooks/log'.format(trigger_id),
            params=params,
        )

    @injected_property
    def local_fields(self, queue):
        return self._execute_request(
            self._connection.get,
            path=queue._path + '/localFields',
        )

    @injected_property
    def collection(self, queue):
        class CollectionAccessor:
            def __init__(self, parent, queue):
                self._parent = parent
                self._queue = queue

            @property
            def autoactions(self):
                return self._parent._associated(AutoActions, queue=self._queue.key)

            @property
            def triggers(self):
                return self._parent._associated(Triggers, queue=self._queue.key)

            @property
            def macros(self):
                return self._parent._associated(Macros, queue=self._queue.key)

            @property
            def local_fields(self):
                return self._parent._associated(QueueLocalFields, queue=self._queue.key)

            @property
            def mail_aliases(self):
                return self._parent._associated(QueueMailAliases, queue=self._queue.key)

            @property
            def tags(self):
                return self._parent._associated(QueueTags, queue=self._queue.key)

            @property
            def fields(self):
                return self._parent._associated(QueueFields, queue=self._queue.key)

        return CollectionAccessor(self, queue)


class QueueDefaultValues(Collection):
    """Extra get params = localized"""
    path = '/{api_version}/queues/{queue}/defaultValues/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'queue': None,
        'type': None,
        'component': None,
        'values': {},
        'appendFields': [],
        'createdBy': None,
        'createdAt': None,
        'updatedBy': None,
        'updatedAt': None,
    }
    _priority = 1


class QueueLocalFields(Collection):
    path = '/{api_version}/queues/{queue}/localFields/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'description': None,
        'key': None,
        'version': None,
        'schema': None,
        'category': None,
        'readonly': None,
        'options': None,
        'suggest': None,
        'optionsProvider': None,
        'queryProvider': None,
        'order': None,
        'queue': None,
        'type': None
    }

    def update_field(self, key, params=None, **kwargs):
        """Update a local field of the queue, addressing it by its key.

        A local field is served by two handles: the queue-scoped one this
        collection is built on, and a global /{api_version}/localFields/{id}
        one. Only the queue-scoped handle accepts PATCH, and it is addressed
        by the field key ('myField'), not by the long id ('<hex>--myField').

        The inherited `update` cannot be used here: it PATCHes the resource's
        own path, and a fetched field carries the global, GET-only one in its
        `self` link.
        """
        return self._execute_request(
            self._connection.patch,
            path=self.path,
            params=dict(params or {}, id=key),
            data=kwargs,
        )


class QueueMailAliases(Collection):
    path = '/{api_version}/queues/{queue}/separator/aliases/{id}'
    list_path = '/{api_version}/queues/{queue}/separator/aliases'
    fields = {
        'id': None,
        'self': None,
        'address': None,
        'allowExternal': None,
        'directMailServers': None,
    }
    _priority = 1

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=kwargs.pop('_create_path', self.list_path),
            params=params,
            data=kwargs,
        )


class QueueTags(Collection):
    path = '/{api_version}/queues/{queue}/tags'
    fields = {}
    _priority = 1

    def remove(self, tag):
        return self._execute_request(
            self._connection.post,
            path=self.path + '/_remove',
            data={'tag': tag},
        )


class QueueFields(Collection):
    path = '/{api_version}/queues/{queue}/fields'
    fields = {}
    _priority = 1


class AutoActions(Collection):
    path = '/{api_version}/queues/{queue}/autoactions/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'queue': None,
        'name': None,
        'filter': None,
        'query': None,
        'actions': [],
        'active': None,
        'enableNotifications': None,
        'intervalMillis': None,
        'calendar': None,
    }
    _priority = 1


class Triggers(Collection):
    path = '/{api_version}/queues/{queue}/triggers/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'queue': None,
        'name': None,
        'actions': [],
        'conditions': [],
        'active': None,
    }
    _priority = 1


class Macros(Collection):
    path = '/{api_version}/queues/{queue}/macros/{id}'
    fields = {
        'id': None,
        'self': None,
        'queue': None,
        'name': None,
        'body': None,
        'fieldChanges': None,
    }
    _priority = 1


class IssueTransitions(Collection):
    """Extra get params = localized"""
    path = '/{api_version}/issues/{issue}/transitions/{id}'
    fields = {
        'id': None,
        'self': None,
        'to': None,
        'screen': None,
    }
    _priority = 1

    @injected_method
    def execute(self, transition, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=transition._path + '/_execute',
            data=kwargs,
        )


class IssueComments(ImportCollectionMixin, Collection):
    """Extra get params = expand, localized, notifyAuthor"""
    path = '/{api_version}/issues/{issue}/comments/{id}'
    import_path = '/{api_version}/issues/{issue}/comments/_import'
    fields = {
        'id': None,
        'self': None,
        'text': None,
        'textHtml': None,
        'attachments': [],
        'createdBy': None,
        'createdAt': None,
        'updatedBy': None,
        'updatedAt': None,
        'summonees': [],
        'email': None,
        'reactionsCount': None,
    }
    _priority = 1

    def create(self, params=None, **kwargs):
        _upload_attachments(self, kwargs)
        return super(IssueComments, self).create(params=params, **kwargs)

    @injected_method
    def update(self, obj, **kwargs):
        _upload_attachments(self, kwargs)
        return super(IssueComments, self).update(obj, **kwargs)

    @injected_method
    def add_reaction(self, comment, reaction):
        return self._execute_request(
            self._connection.post,
            path=comment._path + '/reactions/{}'.format(reaction),
        )

    @injected_method
    def remove_reaction(self, comment, reaction):
        return self._execute_request(
            self._connection.delete,
            path=comment._path + '/reactions/{}'.format(reaction),
        )


class Links(Collection):
    path = '/{api_version}/links/{id}'
    fields = {
        'id': None,
        'self': None,
        'type': None,
        'direction': None,
        'object': None,
        'createdBy': None,
        'createdAt': None,
        'updatedBy': None,
        'updatedAt': None,
    }
    _noindex = True


class IssueLinks(ImportCollectionMixin, Collection):
    path = '/{api_version}/issues/{issue}/links/{id}'
    import_path = '/{api_version}/issues/{issue}/links/_import'
    fields = Links.fields
    _priority = 1

    def create(self, relationship, issue, params=None, **kwargs):
        assert 'issue' in self._vars
        return super(IssueLinks, self).create(
            relationship=relationship,
            issue=issue,
            params=params,
            **kwargs
        )


class IssueRemoteLinks(Collection):
    """External (application) links of an issue.

    Unlike the legacy LINK request used by ``Issues.add_remotelink``, this
    collection addresses ``POST/GET/DELETE /v3/issues/{issue}/remotelinks``.
    """
    path = '/{api_version}/issues/{issue}/remotelinks/{id}'
    list_path = '/{api_version}/issues/{issue}/remotelinks'
    fields = Links.fields
    _priority = 1

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=kwargs.pop('_create_path', self.list_path),
            params=params,
            data=kwargs,
        )


class Applications(Collection):
    path = '/{api_version}/applications/{id}'
    list_path = '/{api_version}/applications'
    fields = {
        'id': None,
        'self': None,
        'type': None,
        'name': None,
    }

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )


class Attachments(Collection):
    path = '/{api_version}/attachments/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'content': None,
        'thumbnail': None,
        'createdBy': None,
        'createdAt': None,
        'mimetype': None,
        'size': None,
        'metadata': {},
    }
    _priority = 1

    def create(self, file, params=None, **kwargs):
        """
        @type file: basestring | file
        """
        if isinstance(file, string_types):
            with open(file, 'rb') as file_to_upload:
                return self._create_from_file(file_to_upload, params, **kwargs)
        else:
            return self._create_from_file(file, params, **kwargs)

    def _create_from_file(self, file, params=None, **kwargs):
        params = params or {}
        params['filename'] = params.get('filename', self._get_filename(file))
        return self._execute_request(
            self._connection.post,
            path=kwargs.pop('_create_path', self.path),
            params=params,
            files={'file': ('file', file)},
            **kwargs
        )

    @staticmethod
    def _get_filename(file):
        DEFAULT_FILENAME = 'file'

        if isinstance(file, string_types):
            filename = file
        else:
            filename = getattr(file, 'name', None)

        if not filename:
            return DEFAULT_FILENAME

        try:
            filename.encode('utf-8')
        except UnicodeEncodeError:
            return DEFAULT_FILENAME

        return filename.rsplit('/', 1)[-1]

    @injected_method
    def read(self, attachment):
        return self._connection.stream(path=attachment.content)

    @staticmethod
    def _get_download_path(directory, name):
        if name in ('', os.curdir, os.pardir) or os.path.basename(name) != name:
            raise exceptions.InvalidAttachmentName(name)

        return os.path.join(directory, name)

    @injected_method
    def download_to(self, attachment, directory):
        assert attachment.content is not None
        path = self._get_download_path(directory, attachment.name)
        with open(path, 'wb') as dest:
            for chunk in self._connection.stream(path=attachment.content):
                dest.write(chunk)

    @injected_method
    def download_thumbnail_to(self, attachment, directory):
        assert attachment.thumbnail is not None
        path = self._get_download_path(directory, attachment.name)
        with open(path, 'wb') as dest:
            for chunk in self._connection.stream(path=attachment.thumbnail):
                dest.write(chunk)


class IssueAttachments(ImportCollectionMixin, Attachments):
    path = '/{api_version}/issues/{issue}/attachments/{id}'
    import_path = '/{api_version}/issues/{issue}/attachments/_import'
    thumbnails_path = '/{api_version}/issues/{issue}/thumbnails/{id}'
    download_path = '/{api_version}/issues/{issue}/attachments/{id}/{name}'
    fields = Attachments.fields

    def _format_issue_path(self, path, attachment, name=None):
        # A Resource's _collection is created from its `self` URL without the
        # parent accessor's _vars, so derive the issue key from the path.
        parts = attachment._path.strip('/').split('/')
        idx = parts.index('issues')
        issue = self._vars.get('issue') or parts[idx + 1]
        attachment_id = attachment.id or parts[idx + 3]
        kwargs = {
            'api_version': self._connection.api_version,
            'issue': issue,
            'id': attachment_id,
        }
        if name is not None:
            kwargs['name'] = quote(str(name).encode('utf-8'))
        return path.format(**kwargs)

    @injected_method
    def get_preview(self, attachment, directory):
        """Download an attachment thumbnail via /issues/{issue}/thumbnails/{id}."""
        dest_path = self._get_download_path(directory, attachment.name)
        path = self._format_issue_path(self.thumbnails_path, attachment)
        with open(dest_path, 'wb') as dest:
            for chunk in self._connection.stream(path=path):
                dest.write(chunk)

    @injected_method
    def read_by_name(self, attachment):
        """Stream attachment content by explicit name (/attachments/{id}/{name})."""
        assert attachment.name is not None
        path = self._format_issue_path(
            self.download_path, attachment, attachment.name
        )
        return self._connection.stream(path=path)


class Screens(Collection):
    path = '/{api_version}/screens/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'type': None,
        'elements': [],
    }


class ScreenElements(Collection):
    path = '/{api_version}/screens/{screen}/elements/{id}'
    fields = {
        'self': None,
        'field': None,
        'required': None,
        'defaultValue': None,
    }
    _priority = 1


class IssueScreens(Collection):
    path = '/{api_version}/issues/{issue}/screens/{id}'
    fields = Screens.fields
    _priority = 1


class IssueChangelog(Collection):
    """Extra get params = sort, field*, type*"""
    path = '/{api_version}/issues/{issue}/changelog/{id}'
    fields = {
        'id': None,
        'self': None,
        'issue': None,
        'updatedAt': None,
        'updatedBy': None,
        'type': None,
        'transport': None,
        'fields': [],
        'attachments': None,
        'comments': None,
        'worklog': [],
        'messages': [],
        'links': [],
        'ranks': []
    }
    _priority = 1


class Worklog(Collection):
    path = '/{api_version}/worklog/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'issue': None,
        'comment': None,
        'createdBy': None,
        'createdAt': None,
        'updatedBy': None,
        'updatedAt': None,
        'start': None,
        'duration': None,
    }

    def find(self, params=None, **kwargs):
        params = params or {}
        params.update(kwargs)
        return self._execute_request(
            self._connection.get,
            path=self.path,
            params=params,
        )

    search_path = '/{api_version}/worklog/_search'

    def search(self, created_by=None, created_at=None, start=None,
               page=None, per_page=None, **kwargs):
        # POST /v2/worklog/_search — unlike the GET find(), this accepts a
        # login for createdBy and native {from, to} datetime ranges, and
        # paginates via the page/perPage query params (page * perPage <= 10000).
        data = dict(kwargs)
        if created_by is not None:
            data['createdBy'] = created_by
        if created_at is not None:
            data['createdAt'] = created_at
        if start is not None:
            data['start'] = start
        params = {}
        if page is not None:
            params['page'] = page
        if per_page is not None:
            params['perPage'] = per_page
        return self._execute_request(
            self._connection.post,
            path=self.search_path,
            params=params,
            data=data,
        )


class IssueWorklog(Collection, ImportCollectionMixin):
    path = '/{api_version}/issues/{issue}/worklog/{id}'
    import_path = '/{api_version}/issues/{issue}/worklogs/_import'
    fields = Worklog.fields
    _priority = 1


class LinkTypes(Collection):
    path = '/{api_version}/linktypes/{id}'
    fields = {
        'id': None,
        'self': None,
        'inward': None,
        'outward': None,
    }


class Fields(Collection):
    path = '/{api_version}/fields/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'description': None,
        'schema': None,
        'readonly': None,
        'options': None,
        'suggest': None,
        'optionsProvider': None,
    }


class FieldCategories(Collection):
    path = '/{api_version}/fields/categories/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'name': None,
    }


class Sprints(Collection):
    path = '/{api_version}/sprints/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'name': None,
        'board': None,
        'status': None,
        'archived': None,
        'createdBy': None,
        'createdAt': None,
        'startDate': None,
        'endDate': None,
        'startDateTime': None,
        'endDateTime': None,
    }

    @injected_method
    def archive(self, sprint):
        return self._execute_request(
            self._connection.post,
            path=sprint._path + '/_archive',
        )

    @injected_method
    def start(self, sprint):
        return self._execute_request(
            self._connection.post,
            path=sprint._path + '/_start',
        )


class BoardSprints(Sprints):
    path = '/{api_version}/boards/{board}/sprints/'


class Roles(Collection):
    path = '/{api_version}/roles/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
    }


class Countries(Collection):
    path = '/{api_version}/countries/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
    }


class Workflows(Collection):
    path = '/{api_version}/workflows/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'xml': None,
        'name': None,
        'steps': [],
        'initialAction': None,
    }

    @injected_method
    def copy(self, workflow, queue, params=None):
        request_params = dict(params or {})
        request_params['queue'] = queue
        return self._execute_request(
            self._connection.post,
            path=workflow._path + '/_copy',
            params=request_params,
        )

    @injected_method
    def create_action(self, workflow, status, version=None, **data):
        params = {'version': version} if version is not None else None
        return self._execute_request(
            self._connection.post,
            path=workflow._path + '/steps/{}/actions'.format(status),
            params=params,
            data=data,
        )

    @injected_method
    def update_action(self, workflow, status, action_id, version=None, **data):
        params = {'version': version} if version is not None else None
        return self._execute_request(
            self._connection.patch,
            path=workflow._path + '/steps/{}/actions/{}'.format(status, action_id),
            params=params,
            data=data,
        )


class Projects(VersionedCollection):
    """Extra get params = expand, localized"""
    path = '/{api_version}/projects/{id}'
    _update_method = 'put'
    fields = {
        'id': None,
        'self': None,
        'key': None,
        'name': None,
        'description': None,
        'lead': None,
        'teamUsers': [],
        'teamGroups': [],
        'status': None,
        'startDate': None,
        'endDate': None,
        'queues': [],
    }

    @injected_property
    def permissions(self, project):
        # XXX: Collection
        return self._execute_request(
            self._connection.get,
            path=project._path + '/permissions',
        )

    @injected_property
    def access(self, project):
        # XXX: Collection
        return self._execute_request(
            self._connection.get,
            path=project._path + '/access',
        )

    @injected_property
    def queues(self, project):
        return self._execute_request(
            self._connection.get,
            path=project._path + '/queues',
        )


class MailLists(Collection):
    path = '/{api_version}/maillists/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'email': None,
        'open': None,
        'info': None,
    }


class Boards(Collection):
    """Extra get params = localized"""
    path = '/{api_version}/boards/{id}'
    create_path = '/{api_version}/liveBoards'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'name': None,
        'columns': [],
        'filter': {},
        'orderBy': None,
        'orderAsc': None,
        'query': None,
        'selected': None,
        'useRanking': None,
        'country': None,
    }

    suggest_path = '/{api_version}/boards/_suggest'
    paginate_path = '/{api_version}/boards/_paginate'

    def get_all_paginate(self, **params):
        """Get boards with cursor pagination (GET /boards/_paginate)."""
        return self._execute_request(
            self._connection.get,
            path=self.paginate_path,
            params=params,
        )

    def create(self, params=None, **kwargs):
        """Create a board (POST /liveBoards)."""
        return self._execute_request(
            self._connection.post,
            path=self.create_path,
            params=params,
            data=kwargs,
        )

    @injected_property
    def columns(self, board):
        return self._associated(BoardColumns, board=board.id)

    @injected_property
    def sprints(self, board):
        return self._associated(BoardSprints, board=board.id)

    @injected_property
    def notes(self, board):
        return self._associated(BoardNotes, board=board.id)

    @injected_property
    def quick_filters(self, board):
        return self._associated(BoardQuickFilters, board=board.id)

    def suggest(self, input, **kwargs):
        params = dict(kwargs)
        params['input'] = input
        return self._execute_request(
            self._connection.get,
            path=self.suggest_path,
            params=params,
        )


class BoardColumns(Collection):
    path = '/{api_version}/boards/{board}/columns/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'limit': None,
        'statuses': [],
    }
    _priority = 1


class BoardNotes(Collection):
    """Notes attached to board columns.

    The resource id in the path is the column id: a board has at most one
    note per column, so create/update/delete all address /notes/{columnId}.
    The response carries no ``self``/``id`` (only ``columnId``, ``version``,
    ``text``, ``textHtml``), so a note is not a self-describing resource.
    """
    path = '/{api_version}/boards/{board}/notes/{id}'
    list_path = '/{api_version}/boards/{board}/notes'
    fields = {
        'columnId': None,
        'version': None,
        'text': None,
        'textHtml': None,
    }
    _priority = 1

    def get_all(self, **params):
        # The list endpoint is /notes (no trailing columnId slot); avoid the
        # base implementation which would append a trailing slash.
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )

    def create_for_column(self, column_id, text):
        return self._execute_request(
            self._connection.post,
            path=self.path,
            params={'id': column_id},
            data={'text': text},
        )

    def update_for_column(self, column_id, text):
        return self._execute_request(
            self._connection.patch,
            path=self.path,
            params={'id': column_id},
            data={'text': text},
        )

    def delete_for_column(self, column_id):
        return self._execute_request(
            self._connection.delete,
            path=self.path,
            params={'id': column_id},
        )


class BoardQuickFilters(Collection):
    """Quick filters of an Agile board.

    The filter query is sent inside ``searchRequest`` (a plain TQL string in
    ``searchRequest.query``), as required by the Tracker API — there is no
    top-level ``query`` field. Note also the delete endpoint path is singular
    (/quick-filter/{id}) while add and update use the plural (/quick-filters).
    """
    path = '/{api_version}/boards/{board}/quick-filters/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'description': None,
        'shared': None,
    }
    _priority = 1

    add_path = '/{api_version}/boards/{board}/quick-filters'
    delete_path = '/{api_version}/boards/{board}/quick-filter/{id}'

    def add(self, name, query=None, **kwargs):
        data = dict(kwargs)
        data['name'] = name
        if query is not None:
            data['searchRequest'] = {'query': query}
        return self._execute_request(
            self._connection.post,
            path=self.add_path,
            data=data,
        )

    def update_filter(self, quick_filter_id, name=None, query=None, **kwargs):
        data = dict(kwargs)
        if name is not None:
            data['name'] = name
        if query is not None:
            data['searchRequest'] = {'query': query}
        return self._execute_request(
            self._connection.patch,
            path=self.path,
            params={'id': quick_filter_id},
            data=data,
        )

    def delete_filter(self, quick_filter_id):
        return self._execute_request(
            self._connection.delete,
            path=self.delete_path,
            params={'id': quick_filter_id},
        )


class BulkChange(Collection):
    path = '/{api_version}/bulkchange/{id}'
    fields = {
        'id': None,
        'self': None,
        'createdAt': None,
        'status': None,
        'statusText': None,
        'executionChunkPercent': None,
        'executionIssuePercent': None,
    }

    def update(self, issues, **values):
        params = values.pop('params', None)
        return self._execute_request(
            self._connection.post,
            path=self.path + '_update',
            data={'issues': issues, 'values': values},
            params=params,
        )

    def transition(self, issues, transition, **values):
        return self._execute_request(
            self._connection.post,
            path=self.path + '_transition',
            data={'transition': transition, 'issues': issues, 'values': values},
        )

    def move(self, issues, queue, move_all_fields=False, move_to_initial_status=False, **values):
        return self._execute_request(
            self._connection.post,
            path=self.path + '_move',
            data={
                'queue': queue,
                'issues': issues,
                'values': values,
                'moveAllFields': move_all_fields,
                'initialStatus': move_to_initial_status,
            },
        )

    @injected_method
    def wait(self, bulkchange, interval=1.0, timeout=None):
        """Poll a bulk change until its status is COMPLETE or FAILED.

        ``timeout`` optionally bounds the polling time in seconds.
        """
        deadline = None if timeout is None else time.time() + timeout
        for _ in range(10):
            try:
                bulkchange = self[bulkchange.id]
                break
            except exceptions.NotFound:
                logger.warning(
                    'Not found bulkchange with id: "{}", retrying'.format(bulkchange.id)
                )
                time.sleep(interval)
        while bulkchange.status not in ('COMPLETE', 'FAILED'):
            if deadline is not None and time.time() >= deadline:
                raise exceptions.TrackerError(
                    'Timed out waiting for bulkchange "{}"'.format(bulkchange.id)
                )
            time.sleep(interval)
            bulkchange = self[bulkchange.id]
        return bulkchange


class Translations(Collection):
    path = '/{api_version}/translations/{id}'
    fields = {
        'id': None,
        'key': None,
        'self': None,
        'version': None,
        'value': None,
        'createdBy': None,
        'createdAt': None,
        'updatedBy': None,
        'updatedAt': None,
    }


class Departments(Collection):
    path = '/{api_version}/departments/{id}'
    fields = {
        'id': None,
        'key': None,
        'self': None,
        'name': None,
    }


class IssueTemplates(Collection):
    path = '/{api_version}/issueTemplates/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'name': None,
        'fieldTemplates': {},
        'queue': None,
    }


class CommentTemplates(Collection):
    path = '/{api_version}/commentTemplates/{id}'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'name': None,
        'description': None,
        'template': None,
        'summonees': [],
        'maillistSummonees': [],
        'queue': None,
    }


class Filters(Collection):
    path = '/{api_version}/filters/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'sorts': [],
        'filter': {},
        'query': None,
        'groupBy': None,
    }

    @injected_method
    def favorite(self, flt):
        return self._execute_request(
            self._connection.post,
            path=flt._path + '/_favorite',
        )

    @injected_method
    def unfavorite(self, flt):
        return self._execute_request(
            self._connection.post,
            path=flt._path + '/_unfavorite',
        )

    def get_favorites(self):
        return self._execute_request(
            self._connection.get,
            path='/{api_version}/myself/favorites/filters',
        )


class checklistItems(Collection):
    path = '/{api_version}/issues/{issue}/checklistItems/{id}'
    fields = {
        'id': None,
        'self': None,
        'text': None,
        'checked': False,
        'assignee': None,
        'deadline': None,
        'url': None,
        'checklistItemType': None
    }

    def create(self, text, checked=False, assignee=None, deadline=None, url=None, item_type=None):
        assert 'issue' in self._vars
        super(checklistItems, self).create(
            text=text,
            checked=checked,
            assignee=assignee,
            deadline=deadline,
            url=url,
            checklistItemType=item_type
        )


class LocalFields(Collection):
    path = '/{api_version}/localFields/{id}'
    fields = {
        'id': None,
        'self': None,
        'name': None,
        'key': None,
        'version': None,
        'schema': None,
        'category': None,
        'readonly': None,
        'options': None,
        'suggest': None,
        'queue': None
    }


class EntityComments(Collection):
    path = '/{api_version}/entities/{entity}/{idx}/comments/{id}'
    list_path = '/{api_version}/entities/{entity}/{idx}/comments'
    fields = IssueComments.fields

    _priority = 1

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )

    def create(self, params=None, **kwargs):
        _upload_attachments(self, kwargs)
        return self._execute_request(
            self._connection.post,
            path=kwargs.pop('_create_path', self.list_path),
            params=params,
            data=kwargs,
        )

    @injected_method
    def update(self, obj, **kwargs):
        _upload_attachments(self, kwargs)
        return super(EntityComments, self).update(obj, **kwargs)


class EntityChecklistItems(Collection):
    path = '/{api_version}/entities/{entity}/{idx}/checklistItems'
    fields = checklistItems.fields

    def create(self, text, checked=False, assignee=None, deadline=None):
        return super(EntityChecklistItems, self).create(
            text=text,
            checked=checked,
            assignee=assignee,
            deadline=deadline,
        )

    def update(self, data):
        return self._execute_request(
            self._connection.patch,
            path=self.path,
            data=data
        )

    def delete(self):
        return self._execute_request(
            self._connection.delete,
            path=self.path
        )

    def update_item(self, item_id, data):
        return self._execute_request(
            self._connection.patch,
            path=self.path + "/{}".format(item_id),
            data=data
        )

    def move_item(self, item_id, before):
        return self._execute_request(
            self._connection.post,
            path=self.path + "/{}/_move".format(item_id),
            data={'before': before}
        )

    def delete_item(self, item_id):
        return self._execute_request(
            self._connection.delete,
            path=self.path + "/{}".format(item_id)
        )


class EntityAttachments(Collection):
    path = '/{api_version}/entities/{entity}/{idx}/attachments'
    fields = Attachments.fields

    def attach(self, file_id, notify=None, notify_author=None, fields=None, expand=None):
        params = {
            'notify': notify,
            'notifyAuthor': notify_author,
            'fields': fields,
            'expand': expand,
        }
        return self._execute_request(
            self._connection.post,
            path=self.path + "/{}".format(file_id),
            params=params
        )

    def delete(self, file_id):
        return self._execute_request(
            self._connection.delete,
            path=self.path + "/{}".format(file_id),
        )

    def create(self):
        raise NotImplementedError

    def update(self):
        raise NotImplementedError


class EntityLink(Collection):
    """Individual entity link URL (used for injected delete on link resources)."""
    path = '/{api_version}/entities/{entity}/{idx}/links/{id}'
    fields = Links.fields
    _priority = 2


class EntityLinks(Collection):
    path = '/{api_version}/entities/{entity}/{idx}/links'
    fields = Links.fields
    _priority = 1

    def create(self, relationship, entity, params=None, **kwargs):
        assert 'entity' in self._vars
        return super(EntityLinks, self).create(
            relationship=relationship,
            entity=entity,
            params=params,
            **kwargs
        )

    def delete(self, right):
        return self._execute_request(
            self._connection.delete,
            path=self.path,
            params=dict(right=right),
        )


class Entity(ImportCollectionMixin, Collection):
    """Extra get params:
        fields,
        expand,
        perPage,
        from,
        selected,
        newEventsOnTop,
        direction,
    """
    path = 'pass'

    fields = {
        'id': None,
        'self': None,
        'version': None,
        'shortId': None,
        'entityType': None,
        'createdBy': None,
        'createdAt': None,
        'updatedAt': None,
        'attachments': [],
    }

    @staticmethod
    def _get_path_by_entity(entity):
        return '/{{api_version}}/entities/{entity}/{{id}}'.format(entity=entity)

    @staticmethod
    def _get_import_path_by_entity(entity):
        return '/{{api_version}}/entities/{entity}/_import'.format(entity=entity)

    def find(self, search_string=None, filter=None, order_by=None, order_asc=None, root_only=None, per_page=None,
             page=None, fields=None, **kwargs):
        data = {
            'input': search_string,
            'filter': filter,
            'orderBy': order_by,
            'orderAsc': order_asc,
            'rootOnly': root_only,
        }
        return self._execute_request(
            self._connection.post,
            path=self.path + '_search',
            params=dict(kwargs, perPage=per_page, page=page, fields=fields),
            data=data,
        )

    def bulk_update(self, meta_entities, values):
        data = {'metaEntities': meta_entities, 'values': values}
        return self._execute_request(
            self._connection.post,
            path=self.path + 'bulkchange/_update',
            data=data,
        )

    @injected_method
    def get_event_history(self, entity, per_page=None, event_from=None, selected=None, new_events_on_top=None,
                          direction=None):
        params = {
            "perPage": per_page,
            "from": event_from,
            "selected": selected,
            "newEventsOnTop": new_events_on_top,
            "direction": direction
        }
        return self._execute_request(
            self._connection.get,
            path=self.path + '{idx}/events/_relative'.format(idx=entity.id),
            params=params
        )

    @injected_property
    def comments(self, entity):
        return self._associated(EntityComments, entity=self.entity, idx=entity.id)

    @injected_property
    def checklist_items(self, entity):
        return self._associated(EntityChecklistItems, entity=self.entity, idx=entity.id)

    @injected_property
    def attachments(self, entity):
        return self._associated(EntityAttachments, entity=self.entity, idx=entity.id)

    @injected_property
    def links(self, entity):
        return self._associated(EntityLinks, entity=self.entity, idx=entity.id)

    @injected_property
    def extended_permissions(self, entity):
        return self._execute_request(
            self._connection.get,
            path=self.path + '{idx}/extendedPermissions'.format(idx=entity.id),
        )

    @injected_method
    def update_extended_permissions(self, entity, data):
        return self._execute_request(
            self._connection.patch,
            path=self.path + '{idx}/extendedPermissions'.format(idx=entity.id),
            data=data,
        )

    @staticmethod
    def _extract_field_items(value, field_name):
        # Non-default entity attributes are returned nested under "fields".
        fields = value.get('fields')
        if isinstance(fields, dict) and field_name in fields:
            return fields[field_name] or []
        if field_name in value:
            return value[field_name] or []
        return None

    def _update_entity_field(self, entity, field_name, value, params=None):
        # The entities API expects field mutations wrapped in a "fields" object
        # (unlike the top-level body used by the generic entity update).
        params = dict(params or {})
        params.setdefault('fields', field_name)
        result = self._execute_request(
            self._connection.patch,
            path=entity._path,
            params=params,
            data={'fields': {field_name: value}},
            version=entity._version,
        )
        entity.__dict__ = result.__dict__
        return entity

    @injected_property
    def metrics(self, entity):
        """Entity metrics (``metricItems``) as a list of dicts, fetched on demand."""
        items = self._extract_field_items(entity._value, 'metricItems')
        if items is not None:
            return items
        refreshed = self._execute_request(
            self._connection.get,
            path=entity._path,
            params={'fields': 'metricItems'},
        )
        return self._extract_field_items(refreshed._value, 'metricItems') or []

    @injected_method
    def add_metric(self, entity, text, url, params=None):
        """Add a metric {'text', 'url'} via the ``add`` operator."""
        return self._update_entity_field(
            entity, 'metricItems', {'add': {'text': text, 'url': url}}, params
        )

    @injected_method
    def set_metrics(self, entity, items, params=None):
        """Replace the whole metric list with ``items``."""
        return self._update_entity_field(entity, 'metricItems', items, params)

    @injected_method
    def clear_metrics(self, entity, params=None):
        """Delete all metrics of the entity (``metricItems = null``)."""
        return self._update_entity_field(entity, 'metricItems', None, params)


class Project(Entity):
    entity = 'project'
    path = Entity._get_path_by_entity(entity)
    import_path = Entity._get_import_path_by_entity(entity)


class Portfolio(Entity):
    entity = 'portfolio'
    path = Entity._get_path_by_entity(entity)
    import_path = Entity._get_import_path_by_entity(entity)


class Goal(Entity):
    entity = 'goal'
    path = Entity._get_path_by_entity(entity)
    import_path = Entity._get_import_path_by_entity(entity)

    fields = dict(Entity.fields, keyResultItems=[])

    @staticmethod
    def _build_key_result_item(text, kind='binary', assignee=None, deadline=None,
                               progress=None, achieved=None):
        item = {'type': kind, 'text': text}
        if assignee is not None:
            item['assignee'] = assignee
        if deadline is not None:
            if isinstance(deadline, string_types):
                deadline = {'date': deadline, 'deadlineType': 'date'}
            item['deadline'] = deadline
        if progress is not None:
            item['progress'] = progress
        if achieved is not None:
            item['achieved'] = achieved
        return item

    @staticmethod
    def _normalize_key_result(item):
        """Convert a key result item (as returned by GET, possibly with nested
        Reference objects and read-only fields) into a writable payload dict.

        NB: update the field list below if the key result schema gains new
        writable fields, otherwise they are silently dropped.
        """
        def plain(value):
            if hasattr(value, 'as_dict'):
                value = value.as_dict()
            if isinstance(value, dict):
                return {k: plain(v) for k, v in iteritems(value)}
            if isinstance(value, (list, tuple)):
                return [plain(v) for v in value]
            return value

        item = plain(item)
        out = {}
        for key in ('type', 'text', 'progress', 'achieved'):
            if key in item:
                out[key] = item[key]
        assignee = item.get('assignee')
        if assignee is not None:
            # assignee comes back as a user object; the API accepts a login/id
            out['assignee'] = assignee.get('id') if isinstance(assignee, dict) else assignee
        deadline = item.get('deadline')
        if isinstance(deadline, dict) and deadline.get('date'):
            out['deadline'] = {
                'date': str(deadline['date'])[:10],
                'deadlineType': deadline.get('deadlineType', 'date'),
            }
        return out

    def _update_key_results(self, goal, value, params=None):
        return self._update_entity_field(goal, 'keyResultItems', value, params)

    @staticmethod
    def _extract_key_results(value):
        return Entity._extract_field_items(value, 'keyResultItems')

    @injected_property
    def key_results(self, goal):
        """Goal's key results (``keyResultItems``) as a list of dicts.

        Each item has 'id', 'type' ('binary'/'value'), 'text', 'assignee',
        'deadline', 'progress' and/or 'achieved'. Fetched on demand.
        """
        items = self._extract_key_results(goal._value)
        if items is not None:
            return items
        refreshed = self._execute_request(
            self._connection.get,
            path=goal._path,
            params={'fields': 'keyResultItems'},
        )
        return self._extract_key_results(refreshed._value) or []

    @injected_method
    def add_key_result(self, goal, text, kind='binary', assignee=None,
                       deadline=None, progress=None, achieved=None, params=None):
        """Append a single key result to the goal (the ``add`` operator).

        Unlike :meth:`set_key_results` this keeps the ids of existing items.

        :param kind: 'binary' (completion-based) or 'value' (measured by metric)
        :param deadline: 'YYYY-MM-DD' string or a ready
            ``{'date': ..., 'deadlineType': 'date'}`` dict
        :param progress: dict with 'start', 'end' and optional 'current'
            (required for ``kind='value'``)
        :param achieved: completion flag (for ``kind='binary'``)
        """
        item = self._build_key_result_item(
            text, kind=kind, assignee=assignee, deadline=deadline,
            progress=progress, achieved=achieved,
        )
        return self._update_key_results(goal, {'add': item}, params)

    @injected_method
    def set_key_results(self, goal, items, params=None):
        """Replace the whole key result list with ``items`` (list of dicts).

        Items may be freshly built dicts or items read back from
        :attr:`key_results` (read-only fields and nested user objects are
        stripped). To delete a single key result, pass the list without it.
        Note: the API regenerates item ids on every replace.
        """
        payload = [self._normalize_key_result(item) for item in items]
        return self._update_key_results(goal, payload, params)

    @injected_method
    def clear_key_results(self, goal, params=None):
        """Delete all key results of the goal (``keyResultItems = null``)."""
        return self._update_key_results(goal, None, params)


class Dashboards(VersionedCollection):
    """Dashboards (``/v3/dashboards``)."""
    path = '/{api_version}/dashboards/{id}'
    list_path = '/{api_version}/dashboards'
    search_path = '/{api_version}/dashboards/_search'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'name': None,
        'layout': None,
        'widgets': [],
    }

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=self.list_path,
            params=params,
            data=kwargs,
        )

    def search(self, params=None, per_page=None, cursor=None, **data):
        """POST /dashboards/_search; cursor pagination uses ``id``/``perPage``."""
        request_params = dict(params or {})
        if per_page is not None:
            request_params['perPage'] = per_page
        if cursor is not None:
            request_params['id'] = cursor
        return self._execute_request(
            self._connection.post,
            path=self.search_path,
            query_params=request_params,
            data=data or None,
        )

    @injected_method
    def copy(self, dashboard, params=None, **data):
        return self._execute_request(
            self._connection.post,
            path=dashboard._path + '/_copy',
            params=params,
            data=data or None,
        )

    @injected_property
    def permissions(self, dashboard):
        return self._execute_request(
            self._connection.get,
            path=dashboard._path + '/permissions',
        )

    @injected_method
    def update_permissions(self, dashboard, data, version=None, params=None):
        request_params = dict(params or {})
        if version is not None:
            request_params['version'] = version
        return self._execute_request(
            self._connection.patch,
            path=dashboard._path + '/permissions',
            params=request_params,
            data=data,
        )

    @injected_property
    def collection(self, dashboard):
        class DashboardAccessor(object):
            def __init__(self, parent, dashboard):
                self._parent = parent
                self._dashboard = dashboard

            @property
            def widgets(self):
                return self._parent._associated(
                    DashboardWidgets, dashboard=self._dashboard.id
                )

        return DashboardAccessor(self, dashboard)


class DashboardWidgets(ImportCollectionMixin, VersionedCollection):
    """Widgets belonging to a dashboard (``/v3/dashboards/{dashboard}/widgets``)."""
    path = '/{api_version}/dashboards/{dashboard}/widgets/{id}'
    list_path = '/{api_version}/dashboards/{dashboard}/widgets'
    import_path = '/{api_version}/dashboards/{dashboard}/widgets/_import'
    fields = {
        'id': None,
        'self': None,
        'version': None,
        'type': None,
        'dashboard': None,
        'coords': None,
        'description': None,
    }
    _priority = 1

    def get_all(self, **params):
        return self._execute_request(
            self._connection.get,
            path=self.list_path,
            params=params,
        )

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=kwargs.pop('_create_path', self.list_path),
            params=params,
            data=kwargs,
        )


class Widgets(VersionedCollection):
    """Individual widgets (``/v3/widgets/{id}``)."""
    path = '/{api_version}/widgets/{id}'
    fields = DashboardWidgets.fields


class Gaps(Collection):
    """Employee absences (``/v3/gaps``)."""
    path = '/{api_version}/gaps'
    search_path = '/{api_version}/gaps/_search'
    fields = {
        'id': None,
        'user': None,
        'workflow': None,
        'from': None,
        'to': None,
    }

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=self.path,
            params=params,
            data=kwargs,
        )

    def search(self, params=None, page=None, per_page=None, **data):
        request_params = dict(params or {})
        if page is not None:
            request_params['page'] = page
        if per_page is not None:
            request_params['perPage'] = per_page
        return self._execute_request(
            self._connection.post,
            path=self.search_path,
            params=request_params,
            data=data or None,
        )

    def delete(self, gap_ids, params=None):
        request_params = dict(params or {})
        if isinstance(gap_ids, (list, tuple, set)):
            gap_ids = ','.join(str(gap_id) for gap_id in gap_ids)
        request_params['gapIds'] = gap_ids
        return self._execute_request(
            self._connection.delete,
            path=self.path,
            params=request_params,
        )


class Reports(Collection):
    """Issue export reports (``/v3/entities/report``)."""
    path = '/{api_version}/entities/report/{id}'
    list_path = '/{api_version}/entities/report/'
    search_path = '/{api_version}/entities/report/_search'
    fields = {
        'id': None,
        'self': None,
        'createdBy': None,
        'createdAt': None,
        'status': None,
        'file': None,
        'parameters': None,
    }
    _priority = 1

    def create(self, params=None, **kwargs):
        return self._execute_request(
            self._connection.post,
            path=self.list_path,
            params=params,
            data=kwargs,
        )

    def search(self, params=None, page=None, per_page=None, **data):
        request_params = dict(params or {})
        if page is not None:
            request_params['page'] = page
        if per_page is not None:
            request_params['perPage'] = per_page
        return self._execute_request(
            self._connection.post,
            path=self.search_path,
            params=request_params,
            data=data or None,
        )
