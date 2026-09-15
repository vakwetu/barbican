#    Copyright 2026 Red Hat, Inc.
#
#    Licensed under the Apache License, Version 2.0 (the "License");
#    you may not use this file except in compliance with the License.
#    You may obtain a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS,
#    WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
#    implied.
#    See the License for the specific language governing permissions and
#    limitations under the License.
from oslo_versionedobjects import base as object_base

from barbican.common import exception
from barbican import i18n as u
from barbican.model import models
from barbican.model import repositories as repos
from barbican.objects import base
from barbican.objects import fields


@object_base.VersionedObjectRegistry.register
class DomainSecretStore(base.BarbicanObject, base.BarbicanPersistentObject,
                        object_base.VersionedObjectDictCompat):
    fields = {
        'secret_store_id': fields.StringField(nullable=True, default=None),
        'domain_id': fields.StringField(nullable=True, default=None),
        'secret_store': fields.ObjectField('SecretStores',
                                           nullable=True, default=None),
        'status': fields.StringField(nullable=True, default=base.States.ACTIVE)
    }

    db_model = models.DomainSecretStore
    db_repo = repos.get_domain_secret_store_repository()
    synthetic_fields = ['secret_store']

    def _validate_fields(self, change_fields):

        msg = u._("Must supply non-None {0} argument for DomainSecretStore "
                  "entry.")

        if not change_fields.get('domain_id'):
            raise exception.MissingArgumentError(msg.format("domain_id"))
        if not change_fields.get('secret_store_id'):
            raise exception.MissingArgumentError(
                msg.format("secret_store_id"))

    @classmethod
    def get_secret_store_for_domain(cls, domain_id,
                                    suppress_exception=False, session=None):
        dss_db = cls.db_repo.get_secret_store_for_domain(
            domain_id,
            suppress_exception,
            session)
        return cls()._from_db_object(dss_db)

    @classmethod
    def create_or_update_for_domain(cls, domain_id, secret_store_id,
                                    session=None):
        dss_db = cls.db_repo.create_or_update_for_domain(
            domain_id, secret_store_id, session)
        return cls()._from_db_object(dss_db)

    @classmethod
    def get_count_by_secret_store(cls, secret_store_id, session=None):
        return cls.db_repo.get_count_by_secret_store(
            secret_store_id, session)
