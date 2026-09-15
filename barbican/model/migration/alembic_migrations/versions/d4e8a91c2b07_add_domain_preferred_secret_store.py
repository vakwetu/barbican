# Copyright 2026 Red Hat, Inc.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.
#

"""Add domain preferred secret store

Revision ID: d4e8a91c2b07
Revises: 8c74e2d7f1ff
Create Date: 2026-09-15 12:00:00.000000

"""

# revision identifiers, used by Alembic.
revision = 'd4e8a91c2b07'
down_revision = '8c74e2d7f1ff'

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        'projects',
        sa.Column('domain_id', sa.String(length=64), nullable=True))
    op.create_index(
        op.f('ix_projects_domain_id'),
        'projects',
        ['domain_id'],
        unique=False)

    op.create_table(
        'domain_secret_store',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted', sa.Boolean(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('secret_store_id', sa.String(length=36), nullable=False),
        sa.Column('domain_id', sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(['secret_store_id'], ['secret_stores.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('domain_id',
                            name='_domain_secret_store_domain_uc')
    )
    op.create_index(
        op.f('ix_domain_secret_store_domain_id'),
        'domain_secret_store', ['domain_id'], unique=False)
    op.create_index(
        op.f('ix_domain_secret_store_secret_store_id'),
        'domain_secret_store', ['secret_store_id'], unique=False)
