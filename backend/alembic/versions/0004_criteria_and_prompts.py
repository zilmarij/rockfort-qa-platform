"""criteria sets, prompt templates and their versions

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _org():
    return sa.Column("org_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)


def _common_version_cols():
    return [
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("change_note", sa.String(500), nullable=True),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    ]


def _parent(name: str, uq: str):
    op.create_table(
        name,
        sa.Column("id", sa.Uuid(), primary_key=True),
        _org(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", "name", name=uq),
    )
    op.create_index(f"ix_{name}_org_id", name, ["org_id"])


def upgrade() -> None:
    _parent("criteria_sets", "uq_criteria_sets_org_name")
    op.create_table(
        "criteria_set_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _org(),
        sa.Column("criteria_set_id", sa.Uuid(), sa.ForeignKey("criteria_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("criteria", sa.JSON(), nullable=False),
        sa.Column("pass_threshold", sa.Float(), nullable=False),
        *_common_version_cols(),
        sa.UniqueConstraint("criteria_set_id", "version", name="uq_criteria_versions_set_version"),
    )
    op.create_index("ix_criteria_set_versions_org_id", "criteria_set_versions", ["org_id"])
    op.create_index("ix_criteria_set_versions_criteria_set_id", "criteria_set_versions", ["criteria_set_id"])

    _parent("prompt_templates", "uq_prompt_templates_org_name")
    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _org(),
        sa.Column("template_id", sa.Uuid(), sa.ForeignKey("prompt_templates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("system_prompt", sa.Text(), nullable=False),
        sa.Column("user_template", sa.Text(), nullable=False),
        *_common_version_cols(),
        sa.UniqueConstraint("template_id", "version", name="uq_prompt_versions_template_version"),
    )
    op.create_index("ix_prompt_versions_org_id", "prompt_versions", ["org_id"])
    op.create_index("ix_prompt_versions_template_id", "prompt_versions", ["template_id"])


def downgrade() -> None:
    op.drop_table("prompt_versions")
    op.drop_table("prompt_templates")
    op.drop_table("criteria_set_versions")
    op.drop_table("criteria_sets")
