==========================================
Migrating secrets between secret stores
==========================================

Barbican can run with more than one secret store plugin (for example
software crypto, PKCS#11, and KMIP). Changing the global default or a
project preferred store only affects **new** secrets. Existing payloads
stay on the store that created them until an administrator migrates
them.

Use :program:`barbican-secret-migrate` (or the equivalent OSC command)
to move a payload onto another configured store **without** changing the
secret UUID. Consuming services that already hold the UUID do not need
to be updated.

This is not the same as PKCS#11 MKEK rotation.
:command:`barbican-manage hsm rewrap_pkek` rewraps project KEKs after
you rotate keys on the **same** HSM. It does not move a secret to a
different backend.

When to migrate
===============

Migrate when you need the same secret UUID on a different backend, for
example:

* Moving project secrets from a central HSM onto a project-dedicated
  HSM or KMIP server.
* Moving a subset of secrets from software crypto onto PKCS#11.

Recreate (store a new secret and retarget consumers) when you cannot
enable multiple backends, or when the secret has no payload
(metadata-only secrets cannot be migrated).

Prerequisites
=============

* ``enable_multiple_secret_stores = True`` with at least two stores.
  See :doc:`/configuration/plugin_backends`.
* A token that passes policy ``secret:migrate_secretstore``
  (default: project ``admin`` to any store, or project ``member``
  only to the project preferred store).
* The destination store listed by ``GET /v1/secret-stores``.
  See :doc:`/api/reference/store_backends`.

The migrate API does not persist a ``secret_store_id`` on the secret
row. After a successful migrate, the payload is stored only on the
destination plugin. Secret metadata GET (microversion 1.3) always
returns computed ``secret_store_id`` / ``secret_store_ref`` (``null``
when multiple backends are disabled or the secret has no payload).
A live payload that cannot be mapped to exactly one catalogue store
is an error (HTTP 500).

Which tool to use
=================

OSC (one secret)
----------------

Project administrators can migrate a single secret::

  $ openstack secret migrate \
      http://controller:9311/v1/secrets/<secret-uuid> \
      --secret-store <store-uuid>

This requires python-barbicanclient with microversion 1.3
support.

Operator command (one, a list, or a project)
--------------------------------------------

:program:`barbican-secret-migrate` is installed with Barbican. It calls
the same HTTP API, continues after per-secret failures, and never
prints payloads. Use it for bulk work on the controller. CLI flags,
examples, and exit codes are documented alongside the command in a
follow-on change.

API
---

Microversion 1.3::

  PUT /v1/secrets/{secret-id}/secret-store/{secret-store-id}
  OpenStack-API-Version: key-manager 1.3

The request body is empty. Success is ``204 No Content``. See
:doc:`/api/microversion_history`.

Failure handling
================

* A secret that is already on the destination store succeeds (no-op).
* Metadata-only secrets return ``400``. The operator command records
  them as failures and continues.
* If a migrate fails after the destination plugin accepted the payload,
  the API rolls back the Barbican database change and deletes the new
  plugin object. The secret remains on the source store.
* :program:`barbican-secret-migrate` continues with remaining secrets.
  It writes one JSON object per failure to
  ``barbican-secret-migrate-errors.jsonl`` (or ``--error-file``) and
  exits ``1`` if any secret failed.

See also
========

* :doc:`/admin/barbican_manage`
* :doc:`/configuration/plugin_backends`
* :doc:`/api/reference/store_backends`
