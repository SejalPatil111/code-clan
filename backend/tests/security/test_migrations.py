"""Alembic migration chain: fresh upgrade, full downgrade, re-upgrade, and data preservation (SQLite)."""

import os
import subprocess
import sys
import tempfile

import pytest
import sqlalchemy as sa

from .conftest import BACKEND_DIR


def _alembic(url, *args):
    env = dict(os.environ, DATABASE_URL=url, SQL_ECHO="false")
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=180
    )


@pytest.fixture()
def db_url():
    d = tempfile.mkdtemp(prefix="codeclan-mig-")
    return f"sqlite:///{os.path.join(d, 'm.db').replace(os.sep, '/')}"


def _tables(url):
    return set(sa.inspect(sa.create_engine(url)).get_table_names())


def test_upgrade_head_creates_schema_without_competitions(db_url):
    r = _alembic(db_url, "upgrade", "head")
    assert r.returncode == 0, r.stderr
    t = _tables(db_url)
    assert {"users", "problems", "submissions", "alembic_version"} <= t
    assert not {"competitions", "competition_problems", "competition_participants"} & t
    cols = {c["name"] for c in sa.inspect(sa.create_engine(db_url)).get_columns("submissions")}
    assert "competition_id" not in cols


def test_downgrade_to_baseline_and_back(db_url):
    assert _alembic(db_url, "upgrade", "head").returncode == 0
    r = _alembic(db_url, "downgrade", "0001")
    assert r.returncode == 0, r.stderr
    assert "competitions" in _tables(db_url)
    r = _alembic(db_url, "upgrade", "head")
    assert r.returncode == 0, r.stderr
    assert "competitions" not in _tables(db_url)


def test_competition_drop_refuses_when_data_exists(db_url):
    assert _alembic(db_url, "upgrade", "0002").returncode == 0
    eng = sa.create_engine(db_url)
    with eng.begin() as c:
        c.execute(sa.text("INSERT INTO users (id,name,email,role,token_version) VALUES (1,'T','t@x.edu','teacher',0)"))
        c.execute(sa.text("INSERT INTO competitions (id,title,created_by,type) VALUES (1,'Old',1,'contest')"))
    r = _alembic(db_url, "upgrade", "head")
    assert r.returncode != 0 and "Refusing to drop competition tables" in (r.stderr + r.stdout)
    assert "competitions" in _tables(db_url)  # nothing was dropped
