import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from api.db.migrations import is_migrated
from api.db.session import SessionLocal, engine

BACKEND = Path(__file__).parents[1]
SCRIPT = ScriptDirectory.from_config(Config(BACKEND / "alembic.ini"))
HEAD = SCRIPT.get_current_head()


def _set_revision(db, revision):
    db.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": revision})


def test_database_at_head_is_migrated():
    with SessionLocal() as db:
        assert is_migrated(db.connection(), SCRIPT)


def test_database_behind_head_is_not_migrated():
    with SessionLocal() as db:
        _set_revision(db, SCRIPT.get_revision(HEAD).down_revision)
        assert not is_migrated(db.connection(), SCRIPT)


def test_empty_database_is_not_migrated():
    with SessionLocal() as db:
        db.execute(text("DROP TABLE alembic_version"))
        assert not is_migrated(db.connection(), SCRIPT)


def test_database_migrated_by_a_newer_version_is_migrated():
    with SessionLocal() as db:
        _set_revision(db, "ffffffffffff")
        assert is_migrated(db.connection(), SCRIPT)


@pytest.mark.commits
def test_wait_for_db_returns_on_a_migrated_database():
    result = subprocess.run(
        [sys.executable, "scripts/wait_for_db.py", "--migrated"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == "Database ready\n"


@pytest.mark.commits
def test_alembic_waits_for_a_running_migration():
    waiting_for_lock = text(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
        " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    )
    with engine.connect() as running, engine.connect() as observer:
        running.execute(text("SELECT pg_advisory_xact_lock(7305210)"))
        process = subprocess.Popen(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 30
            while not observer.execute(waiting_for_lock).scalar():
                assert process.poll() is None, process.stderr.read()
                assert time.monotonic() < deadline
                time.sleep(0.1)
        finally:
            running.rollback()
        _, stderr = process.communicate(timeout=30)

    assert process.returncode == 0, stderr


def test_alembic_accepts_a_percent_encoded_database_url():
    url = engine.url.render_as_string(hide_password=False)
    encoded_url = url.replace("team_manager:", "team%5Fmanager:", 1)
    assert encoded_url != url

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "current", "--check-heads"],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL": encoded_url},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
