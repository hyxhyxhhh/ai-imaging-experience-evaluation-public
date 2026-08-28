"""Session construction for the isolated formal MySQL runtime profile."""

from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def create_mysql_runtime_engine(url: str, *, company_test_approved: bool = False) -> AsyncEngine:
    """Build a guarded engine with the runtime's required session settings.

    Remote MySQL is rejected by default.  The sole exception is an explicitly
    approved company-test profile whose target was already matched by the
    application configuration layer.
    """
    parsed = urlsplit(url)
    if (
        parsed.scheme != "mysql+aiomysql"
        or (parsed.hostname != "127.0.0.1" and not company_test_approved)
        or not parsed.path.strip("/")
    ):
        raise ValueError("formal MySQL runtime requires an approved mysql+aiomysql target")
    return create_async_engine(
        url,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        hide_parameters=True,
        connect_args={"init_command": "SET time_zone = '+00:00'"},
    )
