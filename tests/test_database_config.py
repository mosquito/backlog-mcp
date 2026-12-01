"""Database connection files work through configuration and local CLI forwarding."""

import tomllib
from pathlib import Path

import argclass
import pytest

from backlog_mcp import cli
from backlog_mcp.client import local_command

URL = "postgresql://user:secret-marker@localhost:5432/backlog?sslmode=require"
KEYWORDS = (
    "host=localhost port=5432 sslmode=verify-full "
    "dbname=backlog user=user password='secret-marker#'"
)


@pytest.mark.parametrize("scheme", ["postgresql", "postgres"])
def test_connection_file_reads_one_url_and_trims_whitespace(tmp_path: Path, scheme: str) -> None:
    source = tmp_path / "database-url"
    url = URL.replace("postgresql://", f"{scheme}://")
    source.write_text(f" \r\n{url}\r\n ", encoding="utf-8")
    parser = cli.CLI(config_files=[])
    parser.parse_args(["--db-connection-string-file", str(source), "mcp"])
    backlog = cli.build(parser)
    assert backlog.database.postgres
    assert backlog.database.path == url
    assert backlog.database.connection is None


@pytest.mark.parametrize("connection", [KEYWORDS, KEYWORDS.replace(" ", "\n")])
def test_connection_file_accepts_libpq_keyword_strings(tmp_path: Path, connection: str) -> None:
    source = tmp_path / "database-connection"
    source.write_text(connection + "\n", encoding="utf-8")
    parser = cli.CLI(config_files=[])
    parser.parse_args(["--db-connection-string-file", str(source), "mcp"])
    backlog = cli.build(parser)
    assert backlog.database.postgres
    assert backlog.database.path == connection
    assert "secret-marker" not in " ".join(local_command(parser, "here"))


def test_direct_keyword_string_is_not_changed_to_a_file_path() -> None:
    parser = cli.CLI(config_files=[])
    parser.parse_args(["--database", KEYWORDS, "mcp"])
    assert cli.build(parser).database.path == KEYWORDS
    command = local_command(parser, "here")
    assert command[command.index("--database") + 1] == KEYWORDS


def test_connection_file_uses_config_environment_and_flag_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = [tmp_path / name for name in ("config-url", "env-url", "flag-url")]
    for index, path in enumerate(files):
        path.write_text(f"postgresql://localhost/database{index}\n", encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text(f'db_connection_string_file = "{files[0]}"\n', encoding="utf-8")
    parser = cli.CLI(
        config_files=[config],
        config_parser_class=argclass.TOMLDefaultsParser,
        auto_env_var_prefix="BACKLOG_MCP_",
    )
    parser.parse_args(["mcp"])
    assert cli.build(parser).database.path == "postgresql://localhost/database0"
    monkeypatch.setenv("BACKLOG_MCP_DB_CONNECTION_STRING_FILE", str(files[1]))
    parser.parse_args(["mcp"])
    assert cli.build(parser).database.path == "postgresql://localhost/database1"
    parser.parse_args(["--db-connection-string-file", str(files[2]), "mcp"])
    assert cli.build(parser).database.path == "postgresql://localhost/database2"


def test_local_command_forwards_file_path_without_reading_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    parser = cli.CLI(config_files=[])
    parser.parse_args(["--db-connection-string-file", "not-mounted-here", "mcp"])
    command = local_command(parser, "here")
    index = command.index("--db-connection-string-file")
    assert command[index + 1] == str(tmp_path / "not-mounted-here")
    assert "--database" not in command
    assert not (tmp_path / "not-mounted-here").exists()


def test_generated_config_keeps_only_the_connection_file_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "database-url"
    source.write_text(URL, encoding="utf-8")
    parser = cli.CLI(config_files=[])
    with pytest.raises(SystemExit) as raised:
        parser.parse_args(["--db-connection-string-file", str(source), "--generate-config", "-"])
    assert raised.value.code == 0
    text = capsys.readouterr().out
    loaded = tomllib.loads(text)
    assert loaded["db_connection_string_file"] == str(source)
    assert "database" not in loaded
    assert "secret-marker" not in text


@pytest.mark.parametrize("entrypoint", ["build", "local_command"])
def test_connection_file_and_direct_database_cannot_be_combined(
    tmp_path: Path, entrypoint: str
) -> None:
    parser = cli.CLI(config_files=[])
    parser.parse_args(
        [
            "--database",
            "unused.sqlite3",
            "--db-connection-string-file",
            str(tmp_path / "url"),
            "mcp",
        ]
    )
    with pytest.raises(ValueError, match="cannot be used together"):
        if entrypoint == "build":
            cli.build(parser)
        else:
            local_command(parser, "here")


@pytest.mark.parametrize(
    "contents",
    ["", " \n", "not-a-url", "backlog.sqlite3", f"{URL}\n{URL}", f"{URL}\0"],
)
def test_invalid_connection_file_does_not_expose_contents(tmp_path: Path, contents: str) -> None:
    source = tmp_path / "database-url"
    source.write_text(contents, encoding="utf-8")
    parser = cli.CLI(config_files=[])
    parser.parse_args(["--db-connection-string-file", str(source), "mcp"])
    with pytest.raises(ValueError, match="must contain a PostgreSQL connection string") as raised:
        cli.build(parser)
    assert "secret-marker" not in str(raised.value)


def test_missing_connection_file_does_not_fall_back_to_sqlite(tmp_path: Path) -> None:
    parser = cli.CLI(config_files=[])
    source = tmp_path / "missing"
    parser.parse_args(["--db-connection-string-file", str(source), "mcp"])
    with pytest.raises(FileNotFoundError):
        cli.build(parser)
    assert not source.exists()
