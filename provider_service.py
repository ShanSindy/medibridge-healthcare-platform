"""
Provider persistence.

Everything runs on the shared SQLAlchemy engine with its statement and lock timeouts.
Reads (get_all_providers, get_provider_by_id, search_providers) use
db_engine.read_only_connection(): PostgreSQL read-only transactions. Writes (create,
update, delete) use db_engine.write_transaction(): one read-write transaction per write,
committed when it succeeds and rolled back when it raises. Their database errors
propagate as SQLAlchemy errors with the psycopg error in `.orig`; the providers router
translates the known constraint violations.
"""

from sqlalchemy import bindparam, column, delete, func, insert, or_, select, table, update

from audit import log_audit_event
from db_engine import read_only_connection, write_transaction
from models import ProviderCreate

# The columns the reads select and the writes return, in the order of the returned
# dictionaries. Untyped, so values come back exactly as psycopg returns them, as before.
PROVIDERS = table(
    "providers",
    column("id"),
    column("first_name"),
    column("last_name"),
    column("specialty"),
    column("email"),
    column("phone"),
    column("created_at"),
)


def _fields(provider: ProviderCreate) -> dict:
    """The writable columns, in the order the previous SQL listed them."""
    return {
        "first_name": provider.first_name,
        "last_name": provider.last_name,
        "specialty": provider.specialty,
        "email": provider.email,
        "phone": provider.phone,
    }


def _audit(conn, action: str, provider_id: int, actor_id: int | None) -> None:
    """The success event, on the write's own connection: it commits or rolls back with it."""
    log_audit_event(
        action=action,
        resource_type="provider",
        resource_id=str(provider_id),
        outcome="success",
        user_id=actor_id,
        connection=conn,
    )


def create_provider(provider: ProviderCreate, actor_id: int | None = None) -> dict:
    """
    Create a new healthcare provider in PostgreSQL, with its audit event in the same transaction.
    """
    statement = insert(PROVIDERS).values(**_fields(provider)).returning(*PROVIDERS.c)

    with write_transaction() as conn:
        row = conn.execute(statement).mappings().one()
        _audit(conn, "provider.create", row["id"], actor_id)

    return dict(row)


def get_all_providers() -> list[dict]:
    """
    Retrieve all healthcare providers.
    """
    with read_only_connection() as conn:
        rows = conn.execute(select(PROVIDERS).order_by(PROVIDERS.c.id)).mappings().all()

    return [dict(row) for row in rows]


def get_provider_by_id(provider_id: int) -> dict | None:
    """
    Retrieve a healthcare provider by ID.
    Returns None if the provider does not exist.
    """
    query = select(PROVIDERS).where(PROVIDERS.c.id == bindparam("provider_id"))

    with read_only_connection() as conn:
        row = conn.execute(query, {"provider_id": provider_id}).mappings().one_or_none()

    return dict(row) if row is not None else None


def update_provider(
    provider_id: int,
    provider: ProviderCreate,
    actor_id: int | None = None,
) -> dict | None:
    """
    Update an existing healthcare provider.
    Returns None if the provider does not exist.

    The row is locked and compared first: when every writable column already holds the
    requested value, nothing is written and no audit event is recorded (a no-op).
    """
    locked = select(PROVIDERS).where(PROVIDERS.c.id == provider_id).with_for_update()
    statement = (
        update(PROVIDERS)
        .where(PROVIDERS.c.id == provider_id)
        .values(**_fields(provider))
        .returning(*PROVIDERS.c)
    )

    with write_transaction() as conn:
        current = conn.execute(locked).mappings().one_or_none()

        if current is None:
            return None

        if all(current[name] == value for name, value in _fields(provider).items()):
            return dict(current)

        row = conn.execute(statement).mappings().one()
        _audit(conn, "provider.update", provider_id, actor_id)

    return dict(row)


def delete_provider(provider_id: int, actor_id: int | None = None) -> bool:
    """
    Delete a healthcare provider by ID.

    Returns True if the provider was deleted; its audit event commits with the deletion.
    Returns False if the provider does not exist (no audit event).
    """
    statement = delete(PROVIDERS).where(PROVIDERS.c.id == provider_id).returning(PROVIDERS.c.id)

    with write_transaction() as conn:
        deleted_id = conn.execute(statement).scalar_one_or_none()

        if deleted_id is None:
            return False

        _audit(conn, "provider.delete", deleted_id, actor_id)

    return True


def search_providers(
    family: str | None = None,
    given: str | None = None,
    count: int | None = 10,
    offset: int = 0,
    specialty: str | None = None,
    name: str | None = None,
) -> tuple[list[dict], int]:
    """
    Search providers with filters and database pagination.

    Each given filter is a case-insensitive prefix match (ILIKE), with `%`, `_` and backslash
    in the value matched literally. name matches a provider whose first name or last name
    starts with the value; it does not match a full name. Returns one page ordered by id and
    the total number of matches; count=None returns every match (no LIMIT). Both queries run
    in one read-only READ COMMITTED transaction, as before: each sees the data committed when
    it starts, so a provider created or deleted between them can make the total differ from
    what the page shows.
    """

    def prefix_pattern(value: str) -> str:
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"{escaped}%"

    conditions = []
    params: dict[str, object] = {}

    if family is not None:
        conditions.append(PROVIDERS.c.last_name.ilike(bindparam("family")))
        params["family"] = prefix_pattern(family)

    if given is not None:
        conditions.append(PROVIDERS.c.first_name.ilike(bindparam("given")))
        params["given"] = prefix_pattern(given)

    if specialty is not None:
        conditions.append(PROVIDERS.c.specialty.ilike(bindparam("specialty")))
        params["specialty"] = prefix_pattern(specialty)

    if name is not None:
        conditions.append(
            or_(
                PROVIDERS.c.first_name.ilike(bindparam("name")),
                PROVIDERS.c.last_name.ilike(bindparam("name")),
            )
        )
        params["name"] = prefix_pattern(name)

    page = select(PROVIDERS).where(*conditions).order_by(PROVIDERS.c.id)
    page_params = {**params, "offset": offset}
    if count is not None:
        page = page.limit(bindparam("limit"))
        page_params["limit"] = count
    page = page.offset(bindparam("offset"))
    matches = select(func.count()).select_from(PROVIDERS).where(*conditions)

    with read_only_connection() as conn:
        rows = conn.execute(page, page_params).mappings().all()
        total = conn.execute(matches, params).scalar_one()

    return [dict(row) for row in rows], total
