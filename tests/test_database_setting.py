"""The database setting selects the engine; a PostgreSQL URL never reaches the logs whole."""

import sys
from pathlib import Path

import pytest

from backlog_mcp.db import connect, normalize


def test_a_postgres_url_selects_postgres_and_hides_the_password() -> None:
    database = connect("postgresql://alice:secret@db.example:5433/backlog?sslmode=require")
    assert type(database).__name__ == "PostgresDatabase"
    assert database.location == "postgresql://alice@db.example:5433/backlog"
    assert "secret" not in database.location


def test_any_other_setting_is_a_sqlite_file(tmp_path: Path) -> None:
    database = connect(tmp_path / "backlog.sqlite3")
    assert type(database).__name__ == "SqliteDatabase"
    assert database.location == str(tmp_path / "backlog.sqlite3")


def test_without_psycopg_a_postgres_url_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [
        name for name in sys.modules if name.startswith(("psycopg", "backlog_mcp.db.postgres"))
    ]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "psycopg", None)
    with pytest.raises(RuntimeError, match=r"backlog-tiny-mcp\[postgres\]"):
        connect("postgres://localhost/backlog")


def test_normalize_resolves_a_path_and_keeps_a_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert normalize("data/backlog.sqlite3") == str(tmp_path.resolve() / "data/backlog.sqlite3")
    url = "postgresql://alice:secret@db.example/backlog"
    assert normalize(url) == url
