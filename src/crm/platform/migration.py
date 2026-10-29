"""Helpers every migration uses, so each table gets the same protection (tasks 1.2 and 1.3).

- `tenant_table`: row-level security enabled and forced, one policy with both USING and WITH
  CHECK on the current workspace, and a unique (tenant_id, id) for composite foreign keys.
- `grant_app`: the application role's rights. An append-only table gets SELECT and INSERT
  only; a table that is append-only "apart from" some columns may update just those.
"""

from alembic import op

from ..db import APP_ROLE

CURRENT_TENANT = "crm_current_tenant()"


def grant_app(
    table: str,
    *,
    append_only: bool = False,
    update_columns: tuple[str, ...] = (),
    delete: bool = True,
) -> None:
    if append_only or update_columns:
        op.execute(f"grant select, insert on {table} to {APP_ROLE}")
        if update_columns:
            op.execute(f"grant update ({', '.join(update_columns)}) on {table} to {APP_ROLE}")
        return
    rights = "select, insert, update" + (", delete" if delete else "")
    op.execute(f"grant {rights} on {table} to {APP_ROLE}")


def isolate(table: str, column: str = "tenant_id") -> None:
    op.execute(f"alter table {table} enable row level security")
    op.execute(f"alter table {table} force row level security")
    op.execute(
        f"create policy {table}_isolation on {table}"
        f" using ({column} = {CURRENT_TENANT}) with check ({column} = {CURRENT_TENANT})"
    )


def tenant_table(table: str, **grants) -> None:
    op.create_unique_constraint(f"uq_{table}_tenant_id_id", table, ["tenant_id", "id"])
    isolate(table)
    grant_app(table, **grants)
