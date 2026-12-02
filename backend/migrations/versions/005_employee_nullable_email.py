"""005_employee_nullable_email

Revision ID: 005_employee_nullable_email
Revises: 004_master_import_extensions
Create Date: 2026-12-02 18:40:00.000000

Make employees.email nullable and replace the full UNIQUE constraint
with a partial unique index on non-null emails only.
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision: str = "005_employee_nullable_email"
down_revision: Union[str, None] = "004_master_import_extensions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)

    if not inspector.has_table("employees"):
        return

    if dialect == "sqlite":
        # Check whether email is currently NOT NULL or has a non-partial unique constraint/index
        cols = bind.execute(text("PRAGMA table_info(employees)")).fetchall()
        email_notnull = any(c[1] == "email" and c[3] == 1 for c in cols)
        idx_rows = bind.execute(text("PRAGMA index_list(employees)")).fetchall()
        has_legacy_unique_email = False
        for idx in idx_rows:
            idx_name = idx[1]
            is_unique = bool(idx[2])
            if is_unique and idx_name != "ix_employees_email_unique_notnull":
                idx_cols = [ic[2] for ic in bind.execute(text(f'PRAGMA index_info("{idx_name}")')).fetchall()]
                if idx_cols == ["email"]:
                    has_legacy_unique_email = True
                    break

        if email_notnull or has_legacy_unique_email:
            col_names = [c[1] for c in cols]
            cols_csv = ", ".join(f'"{c}"' for c in col_names)
            has_mgr_col = "manager" in col_names
            mgr_col_sql = ', "manager" VARCHAR(255)' if has_mgr_col else ""

            bind.execute(text("PRAGMA foreign_keys=OFF"))
            bind.execute(text(f"""
                CREATE TABLE employees__new (
                    employee_id VARCHAR(64) NOT NULL PRIMARY KEY,
                    organization_id VARCHAR(64) NOT NULL,
                    email VARCHAR(255),
                    full_name VARCHAR(255) NOT NULL,
                    manager_id VARCHAR(64),
                    timezone VARCHAR(64) NOT NULL,
                    hire_date DATE NOT NULL,
                    termination_date DATE,
                    is_active BOOLEAN NOT NULL,
                    created_at DATETIME NOT NULL
                    {mgr_col_sql},
                    FOREIGN KEY(manager_id) REFERENCES employees (employee_id)
                )
            """))
            bind.execute(text(f"INSERT INTO employees__new ({cols_csv}) SELECT {cols_csv} FROM employees"))
            bind.execute(text("DROP TABLE employees"))
            bind.execute(text("ALTER TABLE employees__new RENAME TO employees"))
            bind.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_organization_id ON employees (organization_id)"))
            bind.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_email ON employees (email)"))
            bind.execute(text("PRAGMA foreign_keys=ON"))

        bind.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_employees_email_unique_notnull "
            "ON employees (email) WHERE email IS NOT NULL"
        ))
    else:
        for uc in inspector.get_unique_constraints("employees"):
            if uc.get("column_names") == ["email"] and uc.get("name"):
                op.drop_constraint(uc["name"], "employees", type_="unique")
        for idx in inspector.get_indexes("employees"):
            if idx.get("unique") and idx.get("column_names") == ["email"] and idx.get("name") != "ix_employees_email_unique_notnull":
                op.drop_index(idx["name"], table_name="employees")
        op.alter_column("employees", "email", existing_type=sa.String(length=255), nullable=True)
        bind.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_employees_email_unique_notnull "
            "ON employees (email) WHERE email IS NOT NULL"
        ))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("DROP INDEX IF EXISTS ix_employees_email_unique_notnull"))
