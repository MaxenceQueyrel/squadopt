from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection


def is_migrated(connection: Connection, script: ScriptDirectory) -> bool:
    """Tells whether the database has every migration this version ships.

    A revision this version doesn't know was applied by a newer one, so the
    database counts as migrated: after a failed upgrade or a rollback, the older
    pods must still be able to start.

    Args:
        connection: Connection to the database to check.
        script: The migrations shipped with this version.

    Returns:
        True if no shipped migration is pending.
    """
    current = set(MigrationContext.configure(connection).get_current_heads())
    if not current:
        return False
    known = {revision.revision for revision in script.walk_revisions()}
    return current == set(script.get_heads()) or not current <= known
