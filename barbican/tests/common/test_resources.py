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

from barbican.common import resources as res
from barbican.tests import database_utils
from barbican.tests import utils


class WhenTestingGetOrCreateProject(database_utils.RepositoryTestCase):

    def test_caches_domain_id_from_argument(self):
        external_id = utils.generate_test_valid_uuid()
        domain_id = utils.generate_test_valid_uuid()
        project = res.get_or_create_project(external_id, domain_id=domain_id)
        self.assertEqual(domain_id, project.domain_id)

        again = res.get_or_create_project(external_id)
        self.assertEqual(project.id, again.id)
        self.assertEqual(domain_id, again.domain_id)

    def test_fills_domain_id_from_request_context(self):
        external_id = utils.generate_test_valid_uuid()
        domain_id = utils.generate_test_valid_uuid()
        ctx = mock.MagicMock()
        ctx.project_domain_id = domain_id
        req = mock.MagicMock()
        req.environ = {'barbican.context': ctx}
        with mock.patch('pecan.request', req):
            project = res.get_or_create_project(external_id)
        self.assertEqual(domain_id, project.domain_id)
