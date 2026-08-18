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

"""Barbican secret store plugin backed by Kubernetes Secrets."""

import base64
import os
import uuid

from kubernetes import client as k8s_client
from kubernetes.client.rest import ApiException
from kubernetes import config as k8s_config
from oslo_config import cfg
from oslo_log import log

from barbican.common import config
from barbican import i18n as u
from barbican.plugin.interface import secret_store as ss

LOG = log.getLogger(__name__)

CONF = config.new_config()

DEFAULT_NAMESPACE = 'barbican-secrets'
DEFAULT_SECRET_PREFIX = 'barbican-secret-'
DEFAULT_DATA_KEY = 'payload'
MANAGED_LABEL_KEY = 'barbican.openstack.org/managed'
MANAGED_LABEL_VALUE = 'true'
METADATA_VERSION = 1

k8s_opt_group = cfg.OptGroup(name='k8s_plugin', title='Kubernetes Plugin')
k8s_opts = [
    cfg.StrOpt('namespace',
               default=DEFAULT_NAMESPACE,
               help=u._('Kubernetes namespace for Barbican secrets')),
    cfg.StrOpt('kubeconfig_path',
               help=u._('Path to kubeconfig file. When unset and '
                        'in_cluster is False, the default kubeconfig '
                        'search path is used.')),
    cfg.BoolOpt('in_cluster',
                default=False,
                help=u._('Load in-cluster Kubernetes credentials')),
    cfg.StrOpt('secret_prefix',
               default=DEFAULT_SECRET_PREFIX,
               help=u._('Prefix for generated Kubernetes Secret names')),
    cfg.StrOpt('data_key',
               default=DEFAULT_DATA_KEY,
               help=u._('Key name inside the Kubernetes Secret data map')),
    cfg.StrOpt('plugin_name',
               default='K8sSecretStore',
               help=u._('User friendly plugin name')),
]
CONF.register_group(k8s_opt_group)
CONF.register_opts(k8s_opts, group=k8s_opt_group)
config.parse_args(CONF)


def list_opts():
    yield k8s_opt_group, k8s_opts


class K8sSecretStore(ss.SecretStoreBase):

    NAMESPACE = 'namespace'
    SECRET_NAME = 'secret_name'
    DATA_KEY = 'data_key'
    METADATA_VERSION = 'version'

    def __init__(self, conf=CONF):
        super(K8sSecretStore, self).__init__()
        self.namespace = conf.k8s_plugin.namespace
        self.secret_prefix = conf.k8s_plugin.secret_prefix
        self.data_key = conf.k8s_plugin.data_key
        self.plugin_name = conf.k8s_plugin.plugin_name
        self._api = self._build_api_client(conf)

    def _build_api_client(self, conf):
        if conf.k8s_plugin.in_cluster:
            k8s_config.load_incluster_config()
        elif conf.k8s_plugin.kubeconfig_path:
            k8s_config.load_kube_config(
                config_file=conf.k8s_plugin.kubeconfig_path)
        else:
            k8s_config.load_kube_config()
        return k8s_client.CoreV1Api()

    def get_plugin_name(self):
        return self.plugin_name

    def _meta_dict(self, secret_name):
        return {
            self.NAMESPACE: self.namespace,
            self.SECRET_NAME: secret_name,
            self.DATA_KEY: self.data_key,
            self.METADATA_VERSION: METADATA_VERSION,
        }

    def _secret_name(self):
        return '{prefix}{uuid}'.format(
            prefix=self.secret_prefix,
            uuid=uuid.uuid4())

    def _ensure_namespace(self):
        try:
            self._api.read_namespace(self.namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise
            body = k8s_client.V1Namespace(
                metadata=k8s_client.V1ObjectMeta(name=self.namespace))
            self._api.create_namespace(body)

    def _read_payload(self, secret_metadata):
        namespace = secret_metadata[self.NAMESPACE]
        name = secret_metadata[self.SECRET_NAME]
        data_key = secret_metadata.get(self.DATA_KEY, self.data_key)
        try:
            secret = self._api.read_namespaced_secret(name, namespace)
        except ApiException as exc:
            if exc.status == 404:
                raise ss.SecretNotFoundException()
            raise ss.SecretGeneralException(exc)
        encoded = secret.data.get(data_key)
        if encoded is None:
            raise ss.SecretNotFoundException()
        return base64.b64decode(encoded)

    def generate_symmetric_key(self, key_spec):
        if not self.generate_supports(key_spec):
            raise ss.SecretAlgorithmNotSupportedException(key_spec.alg)
        byte_length = int(key_spec.bit_length / 8)
        raw_key = os.urandom(byte_length)
        encoded = base64.b64encode(raw_key)
        dto = ss.SecretDTO(
            ss.SecretType.SYMMETRIC,
            encoded,
            key_spec,
            None)
        return self.store_secret(dto)

    def generate_asymmetric_key(self, key_spec):
        raise ss.SecretAlgorithmNotSupportedException(key_spec.alg)

    def store_secret(self, secret_dto):
        if not self.store_secret_supports(secret_dto.key_spec):
            raise ss.SecretAlgorithmNotSupportedException(
                secret_dto.key_spec.alg)
        plaintext = base64.b64decode(secret_dto.secret)
        secret_name = self._secret_name()
        body = k8s_client.V1Secret(
            metadata=k8s_client.V1ObjectMeta(
                name=secret_name,
                namespace=self.namespace,
                labels={MANAGED_LABEL_KEY: MANAGED_LABEL_VALUE}),
            type='Opaque',
            data={self.data_key: base64.b64encode(plaintext).decode('ascii')})
        try:
            self._ensure_namespace()
            self._api.create_namespaced_secret(self.namespace, body)
        except ApiException as exc:
            LOG.exception('Error storing secret in Kubernetes')
            raise ss.SecretGeneralException(exc)
        return self._meta_dict(secret_name)

    def get_secret(self, secret_type, secret_metadata):
        try:
            plaintext = self._read_payload(secret_metadata)
            encoded = base64.b64encode(plaintext)
            return ss.SecretDTO(secret_type, encoded, ss.KeySpec(), None)
        except ss.SecretNotFoundException:
            raise
        except Exception as exc:
            LOG.exception('Error retrieving secret from Kubernetes')
            raise ss.SecretGeneralException(exc)

    def delete_secret(self, secret_metadata):
        namespace = secret_metadata[self.NAMESPACE]
        name = secret_metadata[self.SECRET_NAME]
        try:
            self._api.delete_namespaced_secret(name, namespace)
        except ApiException as exc:
            if exc.status == 404:
                LOG.warning(
                    'Kubernetes secret %s/%s not found during delete',
                    namespace, name)
                return
            LOG.exception('Error deleting secret from Kubernetes')
            raise ss.SecretGeneralException(exc)

    def generate_supports(self, key_spec):
        if key_spec is None or key_spec.alg is None:
            return False
        return key_spec.alg.lower() in ss.KeyAlgorithm.SYMMETRIC_ALGORITHMS

    def store_secret_supports(self, key_spec):
        if key_spec is None or key_spec.alg is None:
            return True
        alg = key_spec.alg.lower()
        if alg in ss.KeyAlgorithm.SYMMETRIC_ALGORITHMS:
            return key_spec.bit_length in (128, 192, 256)
        if alg in ss.KeyAlgorithm.ASYMMETRIC_ALGORITHMS:
            return False
        return True
