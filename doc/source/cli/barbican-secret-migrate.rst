=======================
barbican-secret-migrate
=======================

Synopsis
========

::

  barbican-secret-migrate --dest-store-id <store-uuid>
                          (--project-id <keystone-project-uuid>
                           [--source-store-id <store-uuid>] |
                           --source-store-id <store-uuid> |
                           --secret-id <secret-uuid-or-href> ... |
                           --secret-ids-file <path>)
                          [--yes] [--dry-run] [--error-file <path>]
                          [<keystoneauth options>]

Description
===========

:program:`barbican-secret-migrate` is an **operator** command that runs
on a Barbican API node. It discovers secrets from the Barbican
database, then moves each payload onto another configured secret store
by calling microversion 1.3
``PUT /v1/secrets/{id}/secret-store/{store-id}``.

It never fetches or prints payloads. The secret UUID, ACLs, consumers,
and container membership are unchanged. A secret that is already on
the destination store succeeds as a no-op.

This is not a replacement for
:program:`barbican-manage hsm rewrap_pkek`, which rewraps project KEKs
after rotating keys on the same PKCS#11 HSM.

Project members migrating a single secret should use
``openstack secret migrate`` instead. See
:doc:`/admin/secret_store_migrate`.

Prerequisites
=============

* Run the command where ``barbican.conf`` is available (typically
  inside the barbican-api container). The command reads the database
  connection and plugin configuration from that file.
* ``enable_multiple_secret_stores = True`` with at least two stores.
  See :doc:`/configuration/plugin_backends`.
* The destination store UUID must exist in the ``secret_stores`` table
  (``GET /v1/secret-stores``).
* Keystone credentials for a user who can obtain a **project-scoped**
  token with ``role:admin`` on every project being migrated. Domain-level
  inherited ``admin`` is the usual pattern. The Barbican service user
  in ``[keystone_authtoken]`` typically cannot be rescoped onto tenant
  projects. Application credentials cannot be rescoped.

Modes
=====

Migrate one Keystone project
----------------------------

Every non-deleted, non-expired secret with a payload in that project::

  $ barbican-secret-migrate \
      --dest-store-id 93869b0f-60eb-4830-adb9-e2f7154a080b \
      --project-id 2a0f1c3e-9b44-4c6a-8d1e-0b7a9c4d5e6f \
      --yes

Optional ``--source-store-id`` limits the set to secrets whose
**current** backend is that store.

Drain one backend (all projects)
--------------------------------

Every payload secret whose computed current store is the source UUID::

  $ barbican-secret-migrate \
      --source-store-id 11111111-1111-1111-1111-111111111111 \
      --dest-store-id 93869b0f-60eb-4830-adb9-e2f7154a080b \
      --yes

Preview first with ``--dry-run`` (no Keystone calls, no PUT).

Explicit retry list
-------------------

Owning project is still looked up in the database. The command
rescopes a token for each distinct owner::

  $ barbican-secret-migrate \
      --dest-store-id 93869b0f-60eb-4830-adb9-e2f7154a080b \
      --secret-ids-file /tmp/secret-ids.txt

Authentication
==============

Supply ``OS_*`` or the equivalent keystoneauth flags
(``--os-auth-url``, ``--os-username``, ``--os-password``,
``--os-project-id`` / ``--os-project-name``, and so on). The default
auth plugin is ``password``. ``--os-project-id`` is the project used
to obtain the **initial** token (typically the operator ``admin``
project). ``--project-id`` is the tenant whose secrets are migrated
and is a different flag.

For each owner project the command rescopes that initial token with
``project_id=<owner>``. Barbican requires a project-scoped token
(``X-Project-Id``). Policy ``secret:migrate_secretstore`` then allows
``role:admin`` to target any configured store.

Use ``--os-endpoint-override`` when calling a local barbican-api
listener that is not in the catalog.

Options
=======

``--dest-store-id <uuid>`` (alias ``--secret-store-id``)
  Destination secret store UUID. Required.

``--source-store-id <uuid>``
  Only secrets whose current backend is this store. Required unless
  ``--project-id`` or an explicit secret id list is given. Cannot be
  the same UUID as ``--dest-store-id``.

``--project-id <uuid>``
  Keystone project id (Barbican ``projects.external_id``). Migrates
  secrets in that project only.

``--secret-id <uuid-or-href>``
  Secret UUID or secret href. Repeatable. Cannot be combined with
  ``--project-id`` or ``--source-store-id``.

``--secret-ids-file <path>``
  File of secret UUIDs or hrefs, one per line. Blank lines and lines
  that start with ``#`` are ignored.

``--yes``
  Confirm a bulk migrate (``--project-id`` or ``--source-store-id``).
  Not required for an explicit secret id list.

``--dry-run``
  Print the secrets that would be migrated. Do not call Keystone or
  PUT.

``--error-file <path>``
  JSONL file written when any secret fails. Defaults to
  ``barbican-secret-migrate-errors.jsonl`` in the current directory.

Return codes
============

.. list-table::
   :widths: 20 80
   :header-rows: 1

   * - Return code
     - Description
   * - 0
     - Every requested secret succeeded (or there was nothing to
       migrate).
   * - 1
     - At least one secret failed. Remaining secrets were still
       attempted. Failure records were written to the error file.
   * - 2
     - Setup failed (bad arguments, missing store/project, Barbican
       runtime, or database error). No migrate calls were made.

Error file
==========

Each failed secret is one JSON object per line::

  {"error": "...", "http_status": 409, "name": "",
   "project_id": "...", "secret_id": "...",
   "source_store_id": "...", "target_store": "..."}

Typical API statuses include:

* ``204`` — success (not written to the error file)
* ``400`` — malformed store id, or multiple backends are not enabled
* ``403`` — policy ``secret:migrate_secretstore`` denied
* ``404`` — unknown secret or unknown store UUID
* ``409`` — metadata-only secret (no payload to migrate)

If Keystone refuses to rescope onto an owner project, ``http_status``
is ``null`` and ``error`` explains the token failure. Every remaining
secret in that project is recorded the same way without retrying
Keystone.

The ``error`` field is a short message. Payloads are never included.

See also
========

* :doc:`/admin/secret_store_migrate`
* :doc:`/admin/barbican_manage`
* :doc:`/api/microversion_history`
* :doc:`/api/reference/store_backends`
