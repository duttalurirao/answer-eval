"""Database admin tasks run as the table owner.

Usage:
    uv run python -m common.db.admin ensure-app-role

`ensure-app-role` creates (or updates the password of) the login role the API
and pipeline connect as. It is idempotent, so `make migrate` runs it every time.
The role is deliberately NOT a superuser and does not own the tables, so
row-level security always applies to it.
"""

import re
import sys

from sqlalchemy import create_engine, text

from common.settings import Settings, get_settings

_ROLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def ensure_app_role(settings: Settings, database_url: str | None = None) -> None:
    role = settings.app_db_user
    if not _ROLE_NAME.match(role):
        raise ValueError(f"Unsafe role name: {role!r}")
    password = settings.app_db_password.get_secret_value()

    engine = create_engine(database_url or settings.migration_database_url)
    with engine.begin() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}
        ).scalar()
        # Role names and passwords cannot be bind parameters in CREATE/ALTER ROLE.
        # The name is validated above and the password is quoted as a literal.
        verb = "ALTER" if exists else "CREATE"
        conn.execute(
            text(
                f"{verb} ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS "
                f"PASSWORD {_quote_literal(password)}"
            )
        )
        db = conn.execute(text("SELECT current_database()")).scalar_one()
        conn.execute(text(f'GRANT CONNECT ON DATABASE "{db}" TO {role}'))
        conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
    engine.dispose()


def _quote_literal(value: str) -> str:
    """Quote a string as a SQL literal (standard_conforming_strings is on by default)."""
    return "'" + value.replace("'", "''") + "'"


def main(argv: list[str]) -> int:
    if argv[1:] == ["ensure-app-role"]:
        settings = get_settings()
        ensure_app_role(settings)
        print(f"App role '{settings.app_db_user}' is ready.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
