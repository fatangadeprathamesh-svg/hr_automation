"""006_close_runs_and_playbooks

Revision ID: 006_close_runs_and_playbooks
Revises: 005_employee_nullable_email
Create Date: 2026-12-03 09:35:00.000000

Add close_runs, close_run_steps, auto_resolutions, chase_notifications,
close_decisions, and payroll_gate_packs tables.
"""
from typing import Sequence, Union
from alembic import op
from app.database import Base
import app.models

revision: str = "006_close_runs_and_playbooks"
down_revision: Union[str, None] = "005_employee_nullable_email"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    for tbl in (
        "payroll_gate_packs",
        "close_decisions",
        "chase_notifications",
        "auto_resolutions",
        "close_run_steps",
        "close_runs",
    ):
        op.drop_table(tbl)
