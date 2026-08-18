# Copyright (c) 2026 Red Hat, Inc.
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

import base64
from unittest import mock

from kubernetes.client.rest import ApiException

import barbican.plugin.interface.secret_store as ss
import barbican.plugin.k8s_secret_store as kss
from barbican.tests import utils

TEST_PAYLOAD = b'secret-bytes'
TEST_PAYLOAD_B64 = base64.b64encode(TEST_PAYLOAD)
SECRET_NAME = 'barbican-secret-test'


class WhenTestingK8sSecretStore(utils.BaseTestCase):

    def setUp(self):
        super(WhenTestingK8sSecretStore, self).setUp()
        self.cfg_mock = mock.MagicMock(name='config mock', autospec=True)
        self.cfg_mock.k8s_plugin = mock.MagicMock(
            namespace='barbican-secrets',
            kubeconfig_path='/tmp/kubeconfig',
            in_cluster=False,
            secret_prefix='barbican-secret-',
            data_key='payload',
            plugin_name='K8sSecretStore',
            autospec=True)

        with mock.patch.object(
                kss.k8s_config, 'load_kube_config', autospec=True):
            self.plugin = kss.K8sSecretStore(self.cfg_mock)

        self.api_mock = mock.MagicMock(name='k8s api mock', autospec=True)
        self.plugin._api = self.api_mock

    def test_get_plugin_name(self):
        self.assertEqual('K8sSecretStore', self.plugin.get_plugin_name())

    def test_store_secret(self):
        dto = ss.SecretDTO(
            ss.SecretType.OPAQUE,
            TEST_PAYLOAD_B64,
            ss.KeySpec(),
            None)
        self.api_mock.read_namespace.return_value = mock.Mock()
        meta = self.plugin.store_secret(dto)
        self.assertEqual('barbican-secrets',
                         meta[kss.K8sSecretStore.NAMESPACE])
        self.assertIn('barbican-secret-', meta[kss.K8sSecretStore.SECRET_NAME])
        self.api_mock.create_namespaced_secret.assert_called_once()

    def test_get_secret(self):
        encoded = base64.b64encode(TEST_PAYLOAD).decode('ascii')
        secret_obj = mock.MagicMock(autospec=True)
        secret_obj.data = {'payload': encoded}
        self.api_mock.read_namespaced_secret.return_value = secret_obj
        meta = {
            kss.K8sSecretStore.NAMESPACE: 'barbican-secrets',
            kss.K8sSecretStore.SECRET_NAME: SECRET_NAME,
            kss.K8sSecretStore.DATA_KEY: 'payload',
        }
        dto = self.plugin.get_secret(ss.SecretType.OPAQUE, meta)
        self.assertEqual(TEST_PAYLOAD_B64, dto.secret)

    def test_get_secret_not_found(self):
        self.api_mock.read_namespaced_secret.side_effect = ApiException(
            status=404)
        meta = {
            kss.K8sSecretStore.NAMESPACE: 'barbican-secrets',
            kss.K8sSecretStore.SECRET_NAME: SECRET_NAME,
        }
        self.assertRaises(
            ss.SecretNotFoundException,
            self.plugin.get_secret,
            ss.SecretType.OPAQUE,
            meta)

    def test_delete_secret(self):
        meta = {
            kss.K8sSecretStore.NAMESPACE: 'barbican-secrets',
            kss.K8sSecretStore.SECRET_NAME: SECRET_NAME,
        }
        self.plugin.delete_secret(meta)
        self.api_mock.delete_namespaced_secret.assert_called_once_with(
            SECRET_NAME, 'barbican-secrets')

    def test_generate_symmetric_key(self):
        key_spec = ss.KeySpec(ss.KeyAlgorithm.AES, 128)
        self.api_mock.read_namespace.return_value = mock.Mock()
        meta = self.plugin.generate_symmetric_key(key_spec)
        self.assertIn(kss.K8sSecretStore.SECRET_NAME, meta)
        self.api_mock.create_namespaced_secret.assert_called_once()

    def test_store_secret_supports_opaque(self):
        self.assertTrue(self.plugin.store_secret_supports(ss.KeySpec()))

    def test_generate_supports_aes(self):
        key_spec = ss.KeySpec(ss.KeyAlgorithm.AES, 128)
        self.assertTrue(self.plugin.generate_supports(key_spec))

    def test_generate_supports_rejects_rsa(self):
        key_spec = ss.KeySpec(ss.KeyAlgorithm.RSA, 2048)
        self.assertFalse(self.plugin.generate_supports(key_spec))
