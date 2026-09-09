# Copyright 2026 Red Hat, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import argparse
import io
import json
import os
import tempfile
from unittest import mock

from oslo_utils import uuidutils

from barbican.cmd import secret_store_migrate as migrate_cmd
from barbican.common import config
from barbican.common import exception as barbican_exc
from barbican.model import models
from barbican.model import repositories as repos
from barbican.tests import database_utils
from barbican.tests import utils


STORE_DEST = 'dc22fcf8-d97f-4c40-a8eb-bc3e3608eb1f'
STORE_SRC = 'aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb'
PROJECT_A = '11111111-1111-1111-1111-111111111111'
PROJECT_B = '22222222-2222-2222-2222-222222222222'
SECRET_A = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
SECRET_B = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'
SECRET_C = 'cccccccc-cccc-cccc-cccc-cccccccccccc'


class FakeResponse(object):
    def __init__(self, status_code, body=None, text='', reason='error'):
        self.status_code = status_code
        self._body = body
        self.text = text
        self.reason = reason

    def json(self):
        if self._body is None:
            raise ValueError('no json')
        return self._body


class FakeApi(object):
    def __init__(self, put_results=None, put_error=None):
        self.put_results = put_results or {}
        self.put_error = put_error
        self.puts = []

    def put(self, path, json_body=None):
        self.puts.append((path, json_body))
        if self.put_error:
            raise self.put_error
        secret_id = path.split('/')[1]
        result = self.put_results.get(secret_id)
        if result is not None:
            return result
        return FakeResponse(204)


class FakeApiFactory(object):
    def __init__(self, api=None, apis=None, error_projects=None):
        self.default_api = api or FakeApi()
        self.apis = apis or {}
        self.error_projects = error_projects or {}
        self.requested = []

    def api_for_project(self, project_id):
        self.requested.append(project_id)
        if project_id in self.error_projects:
            raise RuntimeError(self.error_projects[project_id])
        return self.apis.get(project_id, self.default_api)


class FakeStore(object):
    def __init__(self, store_id):
        self.id = store_id


class WhenTestingSecretStoreMigrateCommand(utils.BaseTestCase):

    def setUp(self):
        super(WhenTestingSecretStoreMigrateCommand, self).setUp()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()

    def _run(self, argv, factory, targets):
        def discover(_args):
            return targets

        return migrate_cmd.main(
            argv=argv,
            api_factory=factory,
            discover=discover,
            setup_runtime=False,
            stdout=self.stdout,
            stderr=self.stderr)

    def _argv(self, extra):
        return ['--dest-store-id', STORE_DEST] + extra

    def test_secret_id_from_href(self):
        href = 'http://host/key-manager/v1/secrets/' + SECRET_A
        self.assertEqual(
            SECRET_A, migrate_cmd.secret_id_from_value(href))
        self.assertEqual(
            SECRET_A, migrate_cmd.secret_id_from_value(SECRET_A))

    def test_secret_id_rejects_garbage(self):
        self.assertRaises(
            ValueError,
            migrate_cmd.secret_id_from_value,
            'not-a-uuid')

    def test_ids_from_file_skips_comments(self):
        with tempfile.NamedTemporaryFile(
                'w', delete=False, encoding='utf-8') as handle:
            handle.write('# comment\n')
            handle.write('\n')
            handle.write(SECRET_A + '\n')
            handle.write(
                'http://h/v1/secrets/%s\n' % SECRET_B)
            path = handle.name
        try:
            ids = migrate_cmd.ids_from_file(path)
        finally:
            os.unlink(path)
        self.assertEqual([SECRET_A, SECRET_B], ids)

    def test_migrate_one_secret(self):
        api = FakeApi()
        factory = FakeApiFactory(api=api)
        target = migrate_cmd.Target(
            SECRET_A, PROJECT_A, name='one')
        rc = self._run(
            self._argv(['--secret-id', SECRET_A]),
            factory, [target])
        self.assertEqual(0, rc)
        self.assertEqual([PROJECT_A], factory.requested)
        self.assertEqual(
            [('secrets/%s/secret-store/%s' % (SECRET_A, STORE_DEST),
              None)],
            api.puts)
        self.assertIn('Summary: ok=1 failed=0 total=1',
                      self.stdout.getvalue())

    def test_migrate_list_continues_after_error(self):
        api = FakeApi(put_results={
            SECRET_A: FakeResponse(204),
            SECRET_B: FakeResponse(
                409, {'code': 409, 'title': 'Conflict',
                      'description': 'Secret has no stored payload '
                                     'to migrate.'}),
            SECRET_C: FakeResponse(204),
        })
        factory = FakeApiFactory(api=api)
        targets = [
            migrate_cmd.Target(SECRET_A, PROJECT_A),
            migrate_cmd.Target(SECRET_B, PROJECT_A),
            migrate_cmd.Target(SECRET_C, PROJECT_A),
        ]
        with tempfile.NamedTemporaryFile(
                'w', delete=False, encoding='utf-8') as err:
            err_path = err.name
        try:
            rc = self._run(
                self._argv([
                    '--secret-id', SECRET_A,
                    '--secret-id', SECRET_B,
                    '--secret-id', SECRET_C,
                    '--error-file', err_path,
                ]),
                factory, targets)
            self.assertEqual(1, rc)
            self.assertEqual(3, len(api.puts))
            self.assertIn('Summary: ok=2 failed=1 total=3',
                          self.stdout.getvalue())
            self.assertIn('FAIL', self.stderr.getvalue())
            rows = [
                json.loads(line) for line in
                open(err_path, encoding='utf-8') if line.strip()
            ]
        finally:
            os.unlink(err_path)
        self.assertEqual(1, len(rows))
        self.assertEqual(SECRET_B, rows[0]['secret_id'])
        self.assertEqual(PROJECT_A, rows[0]['project_id'])
        self.assertEqual(409, rows[0]['http_status'])
        self.assertIn('no stored payload', rows[0]['error'])
        self.assertNotIn('payload', rows[0])

    def test_dry_run_does_not_put_or_request_token(self):
        factory = FakeApiFactory()
        target = migrate_cmd.Target(SECRET_A, PROJECT_A)
        rc = self._run(
            self._argv(['--secret-id', SECRET_A, '--dry-run']),
            factory, [target])
        self.assertEqual(0, rc)
        self.assertEqual([], factory.requested)
        self.assertEqual([], factory.default_api.puts)
        self.assertIn('would migrate', self.stdout.getvalue())
        self.assertIn(PROJECT_A, self.stdout.getvalue())

    def test_project_mode_requires_yes(self):
        self.assertRaises(
            SystemExit,
            migrate_cmd.parse_args,
            self._argv(['--project-id', PROJECT_A]))

    def test_source_store_requires_yes(self):
        self.assertRaises(
            SystemExit,
            migrate_cmd.parse_args,
            self._argv(['--source-store-id', STORE_SRC]))

    def test_source_and_dest_must_differ(self):
        self.assertRaises(
            SystemExit,
            migrate_cmd.parse_args,
            self._argv([
                '--source-store-id', STORE_DEST,
                '--project-id', PROJECT_A,
                '--yes',
            ]))

    def test_cannot_mix_explicit_ids_with_bulk(self):
        self.assertRaises(
            SystemExit,
            migrate_cmd.parse_args,
            self._argv([
                '--project-id', PROJECT_A,
                '--secret-id', SECRET_A,
                '--yes',
            ]))

    def test_missing_selector_is_usage_error(self):
        self.assertRaises(
            SystemExit,
            migrate_cmd.parse_args,
            ['--dest-store-id', STORE_DEST])

    def test_secret_store_id_alias_sets_dest(self):
        args = migrate_cmd.parse_args(
            ['--secret-store-id', STORE_DEST,
             '--secret-id', SECRET_A])
        self.assertEqual(STORE_DEST, args.dest_store_id)

    def test_put_exception_is_recorded(self):
        api = FakeApi(put_error=RuntimeError('connection reset'))
        factory = FakeApiFactory(api=api)
        with tempfile.NamedTemporaryFile(
                'w', delete=False, encoding='utf-8') as err:
            err_path = err.name
        try:
            rc = self._run(
                self._argv([
                    '--secret-id', SECRET_A,
                    '--error-file', err_path,
                ]),
                factory,
                [migrate_cmd.Target(SECRET_A, PROJECT_A)])
            self.assertEqual(1, rc)
            row = json.loads(open(err_path, encoding='utf-8').read())
        finally:
            os.unlink(err_path)
        self.assertIsNone(row['http_status'])
        self.assertIn('connection reset', row['error'])

    def test_token_failure_applies_to_whole_project(self):
        factory = FakeApiFactory(
            error_projects={PROJECT_A: 'no role on project'})
        targets = [
            migrate_cmd.Target(SECRET_A, PROJECT_A),
            migrate_cmd.Target(SECRET_B, PROJECT_A),
            migrate_cmd.Target(SECRET_C, PROJECT_B),
        ]
        factory.apis[PROJECT_B] = FakeApi()
        with tempfile.NamedTemporaryFile(
                'w', delete=False, encoding='utf-8') as err:
            err_path = err.name
        try:
            rc = self._run(
                self._argv([
                    '--source-store-id', STORE_SRC,
                    '--yes',
                    '--error-file', err_path,
                ]),
                factory, targets)
            self.assertEqual(1, rc)
            rows = [
                json.loads(line) for line in
                open(err_path, encoding='utf-8') if line.strip()
            ]
        finally:
            os.unlink(err_path)
        self.assertEqual(2, len(rows))
        self.assertEqual(1, factory.requested.count(PROJECT_A))
        self.assertEqual(1, factory.requested.count(PROJECT_B))
        self.assertEqual(1, len(factory.apis[PROJECT_B].puts))
        self.assertIn('Summary: ok=1 failed=2 total=3',
                      self.stdout.getvalue())

    def test_discover_error_is_setup_failure(self):
        def boom(_args):
            raise RuntimeError('db down')

        rc = migrate_cmd.main(
            argv=self._argv(['--secret-id', SECRET_A]),
            api_factory=FakeApiFactory(),
            discover=boom,
            setup_runtime=False,
            stdout=self.stdout,
            stderr=self.stderr)
        self.assertEqual(2, rc)
        self.assertIn('db down', self.stderr.getvalue())

    def test_nil_uuid_store_is_accepted_as_uuid(self):
        nil_id = '00000000-0000-0000-0000-000000000000'
        self.assertTrue(uuidutils.is_uuid_like(nil_id))
        args = migrate_cmd.parse_args(
            ['--dest-store-id', nil_id, '--secret-id', SECRET_A])
        self.assertEqual(nil_id, args.dest_store_id)


class WhenTestingProjectScopedApiFactory(utils.BaseTestCase):

    def test_rescopes_token_per_project_and_caches(self):
        args = argparse.Namespace(
            os_auth_url='http://identity/v3',
            os_service_type=None,
            os_interface=None,
            os_region_name=None,
            os_endpoint_override='http://barbican/v1')
        tokens = []
        adapters = []

        class TokenPlugin(object):
            def __init__(self, auth_url, token, project_id):
                self.auth_url = auth_url
                self.token = token
                self.project_id = project_id
                tokens.append(self)

        class Adapter(object):
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                adapters.append(self)

            def get_endpoint(self):
                return 'http://barbican/v1'

        class Loading(object):
            def load_auth_from_argparse_arguments(self, _args):
                auth = mock.Mock()
                auth.auth_url = 'http://identity/v3'
                return auth

            def load_session_from_argparse_arguments(self, _args, auth=None):
                session = mock.Mock()
                session.get_token.return_value = 'base-token'
                session.auth = auth
                return session

        factory = migrate_cmd.ProjectScopedApiFactory(
            args,
            token_plugin_class=TokenPlugin,
            adapter_class=Adapter,
            loading_mod=Loading())
        api1 = factory.api_for_project(PROJECT_A)
        api2 = factory.api_for_project(PROJECT_A)
        api3 = factory.api_for_project(PROJECT_B)
        self.assertIs(api1, api2)
        self.assertIsNot(api1, api3)
        self.assertEqual(2, len(tokens))
        self.assertEqual(PROJECT_A, tokens[0].project_id)
        self.assertEqual(PROJECT_B, tokens[1].project_id)
        self.assertEqual('base-token', tokens[0].token)
        self.assertEqual(
            '1.3', adapters[0].kwargs['default_microversion'])


class WhenTestingDiscoverTargets(database_utils.RepositoryTestCase):

    def setUp(self):
        super(WhenTestingDiscoverTargets, self).setUp()
        ss_conf = config.get_module_config('secretstore')
        ss_conf.set_override(
            'enable_multiple_secret_stores', True,
            group='secretstore')
        self.dest = self._create_store('dest')
        self.src = self._create_store('src')
        self.proj_a = database_utils.create_project(external_id=PROJECT_A)
        self.proj_b = database_utils.create_project(external_id=PROJECT_B)
        self.secret_a = database_utils.create_secret(project=self.proj_a)
        self.secret_b = database_utils.create_secret(project=self.proj_a)
        self.secret_c = database_utils.create_secret(project=self.proj_b)
        self.stores = {
            self.secret_a.id: FakeStore(self.src.id),
            self.secret_b.id: FakeStore(self.dest.id),
            self.secret_c.id: FakeStore(self.src.id),
        }

    def _create_store(self, name):
        store = models.SecretStores(
            name=name + '-' + uuidutils.generate_uuid(),
            store_plugin='plugin-' + name)
        return repos.get_secret_stores_repository().create_from(store)

    def _resolve(self, secret):
        store = self.stores.get(secret.id)
        if store is False:
            raise barbican_exc.SecretStoreNotResolved(
                secret_id=secret.id)
        return store

    def _args(self, **kwargs):
        ns = argparse.Namespace(
            dest_store_id=self.dest.id,
            source_store_id=None,
            project_id=None,
            secret_id=[],
            secret_ids_file=None)
        for key, value in kwargs.items():
            setattr(ns, key, value)
        return ns

    def test_project_filter(self):
        targets = migrate_cmd.discover_targets(
            self._args(project_id=PROJECT_A),
            resolve_store=self._resolve)
        ids = sorted(t.secret_id for t in targets)
        self.assertEqual(
            sorted([self.secret_a.id, self.secret_b.id]), ids)
        self.assertTrue(all(t.project_id == PROJECT_A for t in targets))

    def test_source_store_filter_across_projects(self):
        targets = migrate_cmd.discover_targets(
            self._args(source_store_id=self.src.id),
            resolve_store=self._resolve)
        ids = sorted(t.secret_id for t in targets)
        self.assertEqual(
            sorted([self.secret_a.id, self.secret_c.id]), ids)
        projects = {t.project_id for t in targets}
        self.assertEqual({PROJECT_A, PROJECT_B}, projects)

    def test_project_and_source_store_combined(self):
        targets = migrate_cmd.discover_targets(
            self._args(project_id=PROJECT_A,
                       source_store_id=self.src.id),
            resolve_store=self._resolve)
        self.assertEqual(1, len(targets))
        self.assertEqual(self.secret_a.id, targets[0].secret_id)

    def test_skips_secrets_without_payload(self):
        self.stores[self.secret_a.id] = None
        targets = migrate_cmd.discover_targets(
            self._args(project_id=PROJECT_A),
            resolve_store=self._resolve)
        ids = [t.secret_id for t in targets]
        self.assertNotIn(self.secret_a.id, ids)
        self.assertIn(self.secret_b.id, ids)

    def test_explicit_id_without_payload_is_error_target(self):
        self.stores[self.secret_a.id] = None
        targets = migrate_cmd.discover_targets(
            self._args(secret_id=[self.secret_a.id],
                       dest_store_id=self.dest.id),
            resolve_store=self._resolve)
        self.assertEqual(1, len(targets))
        self.assertIn('no payload', targets[0].error)

    def test_unresolved_store_is_error_target(self):
        self.stores[self.secret_a.id] = False
        targets = migrate_cmd.discover_targets(
            self._args(project_id=PROJECT_A),
            resolve_store=self._resolve)
        errors = [t for t in targets if t.error]
        self.assertEqual(1, len(errors))
        self.assertEqual(self.secret_a.id, errors[0].secret_id)

    def test_unknown_dest_store_raises(self):
        self.assertRaises(
            RuntimeError,
            migrate_cmd.discover_targets,
            self._args(project_id=PROJECT_A,
                       dest_store_id=uuidutils.generate_uuid()),
            resolve_store=self._resolve)

    def test_unknown_project_raises(self):
        self.assertRaises(
            RuntimeError,
            migrate_cmd.discover_targets,
            self._args(project_id=uuidutils.generate_uuid()),
            resolve_store=self._resolve)

    def test_missing_explicit_secret_is_error_target(self):
        missing = uuidutils.generate_uuid()
        targets = migrate_cmd.discover_targets(
            self._args(secret_id=[missing]),
            resolve_store=self._resolve)
        self.assertEqual(1, len(targets))
        self.assertIn('not found', targets[0].error)
