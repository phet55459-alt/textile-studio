"""Development-only CLI command to verify PostgreSQL connectivity."""

import sys

from app.core.config import get_settings
from app.db.session import check_database_connection


def main() -> int:
    """Run database check and exit 0 only if connected."""
    settings = get_settings()
    if settings.app_env != "development":
        print("Database CLI check is intended for development mode only.")
        return 1

    result = check_database_connection(settings.database_url)
    print(f"Database status: {result.status} — {result.detail}")
    return 0 if result.status == "connected" else 1


if __name__ == "__main__":
    sys.exit(main())
