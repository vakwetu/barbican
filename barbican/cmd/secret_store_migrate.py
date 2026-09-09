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

"""Admin command to migrate Barbican secrets onto another store.

Discovers candidate secrets from the Barbican database, then calls
PUT /v1/secrets/{id}/secret-store/{store-id} (microversion 1.3) with a
Keystone token scoped to each secret's owning project. Never fetches
payloads.
"""

import argparse
import json
import sys

from keystoneauth1 import adapter as ks_adapter
from keystoneauth1.identity import v3 as ks_v3
from keystoneauth1 import loading
from oslo_utils import timeutils
from oslo_utils import uuidutils
from sqlalchemy import or_
import sqlalchemy.orm as sa_orm


MICROVERSION = '1.3'
DEFAULT_ERROR_FILE = 'barbican-secret-migrate-errors.jsonl'


class Target(object):
    """One secret the command may migrate."""

    def __init__(self, secret_id, project_id, name='',
                 current_store_id=None, error=None):
        self.secret_id = secret_id
        self.project_id = project_id
        self.name = name or ''
        self.current_store_id = current_store_id
        self.error = error


def secret_id_from_value(value):
    """Return a secret UUID from a UUID or secret href."""
    value = (value or '').strip().rstrip('/')
    if not value:
        raise ValueError('Empty secret id')
    secret_id = value.rsplit('/', 1)[-1]
    if not uuidutils.is_uuid_like(secret_id):
        raise ValueError('Not a UUID or secret href: %s' % value)
    return secret_id


def ids_from_file(path):
    """Load secret ids from a file (one UUID/href per line)."""
    ids = []
    with open(path, 'r', encoding='utf-8') as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            ids.append(secret_id_from_value(line))
    return ids


def error_from_response(resp):
    """Extract a short error string. Never include secret payloads."""
    try:
        body = resp.json()
    except (ValueError, TypeError, AttributeError):
        body = None
    if isinstance(body, dict):
        for key in ('description', 'title', 'faultstring'):
            if body.get(key):
                return str(body[key])
        err = body.get('error')
        if isinstance(err, dict) and err.get('message'):
            return str(err['message'])
        return str(body)[:500]
    text = getattr(resp, 'text', None) or ''
    if text:
        return text[:500]
    reason = getattr(resp, 'reason', None)
    status = getattr(resp, 'status_code', '?')
    return reason or ('HTTP %s' % status)


class BarbicanMigrateApi(object):
    """HTTP helper around a keystoneauth Adapter."""

    def __init__(self, adapter):
        self.adapter = adapter
        self._v1 = None

    def _v1_root(self):
        if self._v1 is None:
            endpoint = self.adapter.get_endpoint()
            if not endpoint:
                raise RuntimeError(
                    'Could not find a key-manager endpoint')
            endpoint = endpoint.rstrip('/')
            if not endpoint.endswith('/v1'):
                endpoint = endpoint + '/v1'
            self._v1 = endpoint
        return self._v1

    def get(self, path, params=None):
        url = self._v1_root() + '/' + path.lstrip('/')
        return self.adapter.get(url, params=params, raise_exc=False)

    def put(self, path, json_body=None):
        url = self._v1_root() + '/' + path.lstrip('/')
        return self.adapter.put(url, json=json_body, raise_exc=False)


class ProjectScopedApiFactory(object):
    """Build a migrate API client scoped to a Keystone project.

    Authenticates once with the operator credentials, then rescopes
    that token to each secret-owner project. The operator user must
    have a role (typically inherited domain admin) on each target
    project. Application credentials cannot be rescoped.
    """

    def __init__(self, args, token_plugin_class=None, adapter_class=None,
                 loading_mod=None):
        self.args = args
        self._cache = {}
        self._base_token = None
        self._auth_url = getattr(args, 'os_auth_url', None)
        self._token_plugin_class = token_plugin_class or ks_v3.Token
        self._adapter_class = adapter_class or ks_adapter.Adapter
        self._loading = loading_mod or loading

    def _ensure_base_token(self):
        if self._base_token is not None:
            return
        auth = self._loading.load_auth_from_argparse_arguments(
            self.args)
        session = self._loading.load_session_from_argparse_arguments(
            self.args, auth=auth)
        self._base_token = session.get_token()
        if not self._auth_url:
            self._auth_url = getattr(auth, 'auth_url', None)
        if not self._auth_url:
            raise RuntimeError(
                'Could not determine Keystone auth URL. '
                'Pass --os-auth-url.')

    def api_for_project(self, project_id):
        if project_id in self._cache:
            return self._cache[project_id]
        if not project_id:
            raise RuntimeError(
                'Secret is missing a Keystone project id')
        self._ensure_base_token()
        auth = self._token_plugin_class(
            auth_url=self._auth_url,
            token=self._base_token,
            project_id=project_id)
        session = self._loading.load_session_from_argparse_arguments(
            self.args, auth=auth)
        adapter = self._adapter_class(
            session=session,
            auth=auth,
            service_type=getattr(self.args, 'os_service_type', None) or
            'key-manager',
            interface=getattr(self.args, 'os_interface', None) or
            'public',
            region_name=getattr(self.args, 'os_region_name', None),
            endpoint_override=getattr(
                self.args, 'os_endpoint_override', None),
            default_microversion=MICROVERSION)
        api = BarbicanMigrateApi(adapter)
        self._cache[project_id] = api
        return api


def initialize_runtime():
    """Open the Barbican DB using barbican.conf."""
    from barbican.model import repositories
    repositories.setup_database_engine_and_factory()


def _require_store(store_id, label):
    from barbican.model import repositories as repos
    store_repo = repos.get_secret_stores_repository()
    store = store_repo.get(entity_id=store_id, suppress_exception=True)
    if not store:
        raise RuntimeError(
            '%s secret store %s was not found in the '
            'secret_stores table' % (label, store_id))
    return store


def _require_project(external_id):
    from barbican.model import repositories as repos
    project_repo = repos.get_project_repository()
    project = project_repo.find_by_external_project_id(
        external_id, suppress_exception=True)
    if not project:
        raise RuntimeError(
            'Project %s was not found in the Barbican database' %
            external_id)
    return project


def _query_secrets(session, project_id=None, secret_ids=None):
    from barbican.model import models
    query = session.query(models.Secret)
    query = query.filter_by(deleted=False)
    now = timeutils.utcnow()
    query = query.filter(or_(
        models.Secret.expiration.is_(None),
        models.Secret.expiration > now))
    if project_id:
        query = query.join(models.Secret.project)
        query = query.options(
            sa_orm.contains_eager(models.Secret.project))
        query = query.filter(models.Project.external_id == project_id)
    else:
        query = query.options(
            sa_orm.joinedload(models.Secret.project))
    if secret_ids:
        query = query.filter(models.Secret.id.in_(list(secret_ids)))
    return query.order_by(models.Secret.created_at.asc()).all()


def discover_targets(args, session=None, resolve_store=None):
    """Return Target list from the Barbican database."""
    from barbican.common import exception as barbican_exc
    from barbican.common import utils as barbican_utils
    from barbican.model import repositories as repos
    from barbican.plugin import resources as plugin

    if not barbican_utils.is_multiple_backends_enabled():
        raise RuntimeError(
            'Multiple secret store backends are not enabled')

    _require_store(args.dest_store_id, 'Destination')
    if args.source_store_id:
        _require_store(args.source_store_id, 'Source')
    if args.project_id:
        _require_project(args.project_id)

    if resolve_store is None:
        resolve_store = plugin.resolve_secret_store_for_secret

    secret_ids = None
    if args.secret_id or args.secret_ids_file:
        values = list(args.secret_id or [])
        if args.secret_ids_file:
            values.extend(ids_from_file(args.secret_ids_file))
        seen = []
        seen_set = set()
        for value in values:
            sid = secret_id_from_value(value)
            if sid not in seen_set:
                seen.append(sid)
                seen_set.add(sid)
        secret_ids = seen

    session = session or repos.get_session()
    secrets = _query_secrets(
        session,
        project_id=args.project_id,
        secret_ids=secret_ids)

    if secret_ids:
        found = {secret.id for secret in secrets}
        missing = [sid for sid in secret_ids if sid not in found]
    else:
        missing = []

    targets = []
    for sid in missing:
        targets.append(Target(
            secret_id=sid,
            project_id=args.project_id or '',
            error='Secret not found in Barbican database'))

    for secret in secrets:
        project = secret.project
        external_id = project.external_id if project else ''
        try:
            store = resolve_store(secret)
        except barbican_exc.SecretStoreNotResolved as exc:
            targets.append(Target(
                secret_id=secret.id,
                project_id=external_id,
                name=secret.name or '',
                error=str(exc)))
            continue
        if store is None:
            if secret_ids:
                targets.append(Target(
                    secret_id=secret.id,
                    project_id=external_id,
                    name=secret.name or '',
                    error='Secret has no payload to migrate'))
            continue
        if (args.source_store_id and
                store.id != args.source_store_id):
            continue
        targets.append(Target(
            secret_id=secret.id,
            project_id=external_id,
            name=secret.name or '',
            current_store_id=store.id))
    return targets


def migrate_one(api, secret_id, store_id, dry_run=False):
    """PUT the migrate API. Returns (ok, http_status, error_text)."""
    if dry_run:
        return True, None, None
    path = 'secrets/%s/secret-store/%s' % (secret_id, store_id)
    try:
        resp = api.put(path)
    except Exception as exc:
        return False, None, '%s: %s' % (type(exc).__name__, exc)
    status = getattr(resp, 'status_code', None)
    if status == 204:
        return True, status, None
    return False, status, error_from_response(resp)


def write_error_file(path, failures):
    with open(path, 'w', encoding='utf-8') as handle:
        for row in failures:
            handle.write(json.dumps(row, sort_keys=True) + '\n')


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description=(
            'Admin command: migrate Barbican secrets onto another '
            'secret store. Discovers secrets from the Barbican '
            'database, then calls PUT /v1/secrets/{id}/secret-store/'
            '{store-id} (microversion 1.3) with a token scoped to '
            'each secret owner project. Continues after per-secret '
            'failures. Never prints payloads.'))
    parser.add_argument(
        '--dest-store-id', '--secret-store-id',
        dest='dest_store_id',
        required=True,
        help='Destination secret store UUID')
    parser.add_argument(
        '--source-store-id',
        help='Only secrets whose current backend is this store UUID')
    parser.add_argument(
        '--project-id',
        help='Keystone project id whose secrets should be migrated')
    parser.add_argument(
        '--secret-id',
        action='append',
        default=[],
        dest='secret_id',
        help='Secret UUID or href (repeatable). Owning project is '
             'looked up in the database.')
    parser.add_argument(
        '--secret-ids-file',
        help='File of secret UUIDs/hrefs, one per line')
    parser.add_argument(
        '--yes',
        action='store_true',
        help='Required for --project-id / --source-store-id unless '
             '--dry-run is set')
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='List secrets that would be migrated; do not call '
             'Keystone or PUT')
    parser.add_argument(
        '--error-file',
        help='JSONL file for failures (default: %s)' %
        DEFAULT_ERROR_FILE)
    loading.register_auth_argparse_arguments(
        parser, argv or [], default='password')
    loading.register_session_argparse_arguments(parser)
    loading.register_adapter_argparse_arguments(
        parser, service_type='key-manager')
    args = parser.parse_args(argv)
    if not uuidutils.is_uuid_like(args.dest_store_id):
        parser.error('--dest-store-id must be a UUID')
    if (args.source_store_id and
            not uuidutils.is_uuid_like(args.source_store_id)):
        parser.error('--source-store-id must be a UUID')
    if args.project_id and not uuidutils.is_uuid_like(args.project_id):
        parser.error('--project-id must be a UUID')
    bulk = bool(args.project_id or args.source_store_id)
    explicit = bool(args.secret_id or args.secret_ids_file)
    if not bulk and not explicit:
        parser.error(
            'Provide --project-id, --source-store-id, --secret-id, '
            'or --secret-ids-file')
    if bulk and explicit:
        parser.error(
            '--secret-id / --secret-ids-file cannot be combined with '
            '--project-id or --source-store-id')
    if (args.source_store_id and
            args.source_store_id == args.dest_store_id):
        parser.error(
            '--source-store-id and --dest-store-id must differ')
    if bulk and not args.dry_run and not args.yes:
        parser.error(
            '--project-id and --source-store-id require --yes '
            '(or use --dry-run)')
    return args


def _label(target):
    secret_id = target.secret_id
    name = target.name or ''
    if name:
        return '%s (%s)' % (secret_id, name)
    return secret_id


def _failure_row(target, dest_store_id, status, err):
    return {
        'secret_id': target.secret_id,
        'name': target.name or '',
        'project_id': target.project_id,
        'source_store_id': target.current_store_id,
        'target_store': dest_store_id,
        'http_status': status,
        'error': err,
    }


def run(args, api_factory=None, discover=None, stdout=None, stderr=None):
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    discover = discover or discover_targets
    try:
        targets = discover(args)
    except (ValueError, RuntimeError, OSError) as exc:
        stderr.write('ERROR: %s\n' % exc)
        return 2

    mode = 'dry-run' if args.dry_run else 'migrate'
    stdout.write(
        'barbican-secret-migrate: %s %s secret(s) to store %s\n' % (
            mode, len(targets), args.dest_store_id))
    if not targets:
        stdout.write('Nothing to migrate.\n')
        return 0

    succeeded = 0
    failures = []
    project_auth_errors = {}

    for target in targets:
        label = _label(target)
        if target.error:
            failures.append(_failure_row(
                target, args.dest_store_id, None, target.error))
            stderr.write('FAIL %s %s\n' % (label, target.error))
            continue
        if args.dry_run:
            succeeded += 1
            extra = ''
            if target.project_id:
                extra = ' project=%s' % target.project_id
            stdout.write(
                'OK would migrate %s%s\n' % (label, extra))
            continue

        project_id = target.project_id
        if project_id in project_auth_errors:
            err = project_auth_errors[project_id]
            failures.append(_failure_row(
                target, args.dest_store_id, None, err))
            stderr.write('FAIL %s %s\n' % (label, err))
            continue
        try:
            api = api_factory.api_for_project(project_id)
        except Exception as exc:
            err = 'Failed to get token for project %s: %s: %s' % (
                project_id, type(exc).__name__, exc)
            project_auth_errors[project_id] = err
            failures.append(_failure_row(
                target, args.dest_store_id, None, err))
            stderr.write('FAIL %s %s\n' % (label, err))
            continue

        ok, status, err = migrate_one(
            api, target.secret_id, args.dest_store_id)
        if ok:
            succeeded += 1
            stdout.write('OK migrated %s\n' % label)
            continue
        failures.append(_failure_row(
            target, args.dest_store_id, status, err))
        stderr.write(
            'FAIL %s HTTP %s %s\n' % (
                label, status if status is not None else '-', err))

    stdout.write(
        'Summary: ok=%s failed=%s total=%s\n' % (
            succeeded, len(failures), len(targets)))
    if failures:
        error_path = args.error_file or DEFAULT_ERROR_FILE
        write_error_file(error_path, failures)
        stderr.write(
            'Wrote %s failure record(s) to %s\n' % (
                len(failures), error_path))
        return 1
    return 0


def main(argv=None, api_factory=None, discover=None,
         setup_runtime=True, stdout=None, stderr=None):
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    if setup_runtime and discover is None:
        try:
            initialize_runtime()
        except Exception as exc:
            stream = stderr or sys.stderr
            stream.write('ERROR: failed to initialize Barbican '
                         'runtime: %s\n' % exc)
            return 2
    if api_factory is None and not args.dry_run:
        api_factory = ProjectScopedApiFactory(args)
    return run(
        args,
        api_factory=api_factory,
        discover=discover,
        stdout=stdout,
        stderr=stderr)


if __name__ == '__main__':
    sys.exit(main())
