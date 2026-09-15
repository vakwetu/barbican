# Copyright (c) 2015 Rackspace, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
# implied.
# See the License for the specific language governing permissions and
# limitations under the License.
from unittest import mock

from webob import exc as webob_exc

from barbican.api.middleware import context
from barbican.tests import utils


class TestUnauthenticatedContextMiddleware(utils.BaseTestCase):

    def setUp(self):
        super(TestUnauthenticatedContextMiddleware, self).setUp()
        self.app = mock.MagicMock()
        self.middleware = context.UnauthenticatedContextMiddleware(self.app)

    def test_role_defaults_to_admin(self):
        request = mock.MagicMock()
        request.headers = {'X-Project-Id': 'trace'}
        request.environ = {}

        with mock.patch('barbican.context.RequestContext') as rc:
            self.middleware.process_request(request)
            rc.assert_called_with(
                project_id='trace',
                is_admin=True,
                user_id=None,
                roles=['admin'],
                request_id=request.request_id,
                project_domain_id=None,
                domain_id=None,
                user_domain_id=None
            )

    def test_role_used_from_header(self):
        request = mock.MagicMock()
        request.headers = {'X-Project-Id': 'trace', 'X-Roles': 'something'}
        request.environ = {}

        with mock.patch('barbican.context.RequestContext') as rc:
            self.middleware.process_request(request)
            rc.assert_called_with(
                project_id='trace',
                is_admin=False,
                user_id=None,
                roles=['something'],
                request_id=request.request_id,
                project_domain_id=None,
                domain_id=None,
                user_domain_id=None
            )


class TestContextMiddleware(utils.BaseTestCase):

    def setUp(self):
        super(TestContextMiddleware, self).setUp()
        self.app = mock.MagicMock()
        self.middleware = context.ContextMiddleware(self.app)

    def _request(self, path, project_id=None, domain_id=None):
        req = mock.MagicMock()
        req.headers = {'X-Identity-Status': 'Confirmed'}
        req.path = path
        req.path_info = path
        req.environ = {}
        ctx = mock.MagicMock()
        ctx.project_id = project_id
        ctx.domain_id = domain_id
        ctx.roles = ['admin']
        return req, ctx

    def test_project_scoped_token_is_allowed(self):
        req, ctx = self._request('/v1/secrets', project_id='proj')
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.middleware.process_request(req)
        self.assertIs(req.context, ctx)

    def test_domain_scoped_token_allowed_on_secret_stores(self):
        req, ctx = self._request(
            '/v1/secret-stores/preferred', domain_id='dom')
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.middleware.process_request(req)
        self.assertIs(req.context, ctx)

    def test_domain_scoped_token_allowed_on_version_root(self):
        req, ctx = self._request('/', domain_id='dom')
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.middleware.process_request(req)
        self.assertIs(req.context, ctx)

    def test_domain_scoped_token_allowed_on_v1_document(self):
        req, ctx = self._request('/v1/', domain_id='dom')
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.middleware.process_request(req)
        self.assertIs(req.context, ctx)

    def test_domain_scoped_token_allowed_on_proxied_v1(self):
        req, ctx = self._request('/key-manager/v1', domain_id='dom')
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.middleware.process_request(req)
        self.assertIs(req.context, ctx)

    def test_domain_scoped_token_allowed_when_path_info_empty(self):
        req, ctx = self._request('/key-manager', domain_id='dom')
        req.path_info = ''
        req.path = '/key-manager'
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.middleware.process_request(req)
        self.assertIs(req.context, ctx)

    def test_domain_scoped_token_rejected_on_secrets(self):
        req, ctx = self._request('/v1/secrets', domain_id='dom')
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.assertRaises(webob_exc.HTTPUnauthorized,
                              self.middleware.process_request, req)

    def test_unscoped_token_is_unauthorized(self):
        req, ctx = self._request('/v1/secret-stores')
        with mock.patch('barbican.context.RequestContext.from_environ',
                        return_value=ctx):
            self.assertRaises(webob_exc.HTTPUnauthorized,
                              self.middleware.process_request, req)
