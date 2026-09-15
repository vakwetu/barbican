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
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
# implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Helpers for Keystone lookups used by domain preferred stores."""

from keystoneauth1 import adapter as ks_adapter
from keystoneauth1 import loading as ks_loading
from keystoneauth1 import session as ks_session

from barbican.common import config
from barbican.common import utils

LOG = utils.getLogger(__name__)
CONF = config.CONF

_AUTH_GROUP = 'keystone_authtoken'


def fetch_project_domain_id(external_project_id):
    """Return the Keystone domain id for a project, or None on failure.

    Uses ``[keystone_authtoken]`` credentials. Callers must treat None as
    unresolved (fail-closed when domain mappings exist).
    """
    try:
        session = _keystone_session()
        ident = ks_adapter.Adapter(
            session=session,
            service_type='identity',
            interface='internal',
            version='3')
        path = '/projects/%s' % external_project_id
        resp = ident.get(path, raise_exc=False)
        if resp is None or getattr(resp, 'status_code', 500) >= 400:
            ident = ks_adapter.Adapter(
                session=session,
                service_type='identity',
                interface='public',
                version='3')
            resp = ident.get(path, raise_exc=False)
        if resp is None or getattr(resp, 'status_code', 500) >= 400:
            LOG.warning(
                'Keystone GET project %s failed: %s',
                external_project_id,
                getattr(resp, 'status_code', None))
            return None
        body = resp.json()
        return (body or {}).get('project', {}).get('domain_id')
    except Exception as exc:
        LOG.warning(
            'Failed to resolve domain for project %s: %s',
            external_project_id, exc)
        return None


def _keystone_session():
    auth = ks_loading.load_auth_from_conf_options(CONF, _AUTH_GROUP)
    return ks_session.Session(auth=auth)
