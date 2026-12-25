from secrets import randbits

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.engine import make_url

from app.config import get_settings

DB_STATEMENT_TIMEOUT_MS = 5000


class Base(DeclarativeBase):
    pass


settings = get_settings()
PG_CONNECTION_TIMEOUTS = {
    "connect_timeout": 5, "keepalives": 1, "keepalives_idle": 5,
    "keepalives_interval": 2, "keepalives_count": 2, "tcp_user_timeout": 10000,
}
_is_postgres = make_url(settings.database_url).get_backend_name() == "postgresql"
engine = create_engine(settings.database_url, pool_pre_ping=True,
                       pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow,
                       pool_timeout=5, connect_args=PG_CONNECTION_TIMEOUTS if _is_postgres else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def create_direct_engine():
    """Use an explicitly configured direct PostgreSQL endpoint for session locks."""
    url = get_settings().simulator_database_url
    if not url or not url.get_secret_value():
        raise RuntimeError("SIMULATOR_DATABASE_URL must name a direct PostgreSQL endpoint")
    try:
        parsed = make_url(url.get_secret_value())
    except Exception:
        raise RuntimeError("Invalid direct PostgreSQL URL") from None
    host = (parsed.host or "").lower()
    if (parsed.get_backend_name() != "postgresql" or not host
            or "pooler" in host or "pgbouncer" in host
            or set(parsed.query) & {"host", "hostaddr", "port", "service", "servicefile", "dbname"}):
        raise RuntimeError("A direct PostgreSQL endpoint is required")
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+psycopg")
    if parsed.drivername != "postgresql+psycopg":
        raise RuntimeError("The direct endpoint requires the psycopg PostgreSQL driver")
    # Hostname screening is only a guardrail. The session probe below checks
    # behavior, and operators must still select a genuine direct endpoint.
    return create_engine(parsed, poolclass=NullPool, connect_args=PG_CONNECTION_TIMEOUTS)


def bound_transaction(conn):
    conn.execute(text(f"SET LOCAL statement_timeout = '{DB_STATEMENT_TIMEOUT_MS}ms'"))
    conn.execute(text(f"SET LOCAL lock_timeout = '{DB_STATEMENT_TIMEOUT_MS}ms'"))


def verify_lock_owner(conn, key, pid):
    """Fence each transaction to the backend session that owns the lock."""
    owned = conn.scalar(text(
        "SELECT pg_backend_pid() = :pid AND EXISTS ("
        "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
        "AND pid = pg_backend_pid() AND objsubid = 1 "
        "AND classid::bigint = :hi AND objid::bigint = :lo)"
    ), {"pid": pid, "hi": key >> 32, "lo": key & 0xffffffff})
    if not owned:
        raise RuntimeError("PostgreSQL advisory-lock ownership was lost")


def verify_same_database(direct, application):
    """A transaction lock proves both endpoints address the same database."""
    key = randbits(63)
    with application.connect() as app_conn, app_conn.begin():
        bound_transaction(app_conn)
        schema = app_conn.scalar(text("SELECT current_schema()"))
        app_conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
        with direct.connect() as direct_conn, direct_conn.begin():
            bound_transaction(direct_conn)
            if direct_conn.scalar(text("SELECT current_schema()")) != schema:
                raise RuntimeError("Direct endpoint uses a different database schema")
            acquired = direct_conn.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key})
            if acquired:
                raise RuntimeError("Direct endpoint does not address the application database")


def verify_session_locks(direct):
    """Probe session persistence and exclusivity on two simultaneous connections.

    This detects common transaction poolers, but cannot prove that an arbitrary
    proxy will always preserve sessions. Use a provider's direct endpoint.
    """
    key = randbits(63)
    with direct.connect() as owner, direct.connect() as peer:
        original = None
        acquired = False
        try:
            bound_transaction(owner)
            original = owner.scalar(text("SELECT pg_backend_pid()"))
            acquired = bool(owner.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}))
            if not acquired:
                raise RuntimeError("Could not acquire diagnostic session lock")
            owner.commit()
            bound_transaction(peer)
            peer_pid = peer.scalar(text("SELECT pg_backend_pid()"))
            bound_transaction(owner)
            owner_pid = owner.scalar(text("SELECT pg_backend_pid()"))
            if peer_pid == original or owner_pid != original:
                raise RuntimeError("Direct endpoint does not preserve PostgreSQL sessions")
            if peer.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}):
                raise RuntimeError("Session advisory lock is not exclusive")
        finally:
            # Release only on the original PostgreSQL backend. A misconfigured
            # pooler may have returned it to its pool between transactions.
            released = False
            for conn in (owner, peer) if acquired else ():
                try:
                    if conn.invalidated:
                        continue
                    bound_transaction(conn)
                    if original is not None and conn.scalar(text("SELECT pg_backend_pid()")) == original:
                        released = bool(conn.scalar(text("SELECT pg_advisory_unlock(:key)"), {"key": key}))
                    conn.commit()
                    if released:
                        break
                except Exception:
                    conn.invalidate()
            if acquired and not released:
                raise RuntimeError("Diagnostic lock cleanup uncertain; verify direct endpoint and pool health")


def get_db():
    with SessionLocal() as session:
        yield session
