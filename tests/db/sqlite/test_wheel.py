"""The wheel carries the engine data files, and a database opens from the unpacked wheel."""

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.engine("sqlite")

ROOT = Path(__file__).resolve().parents[3]

OPEN = """
import asyncio, sys
from pathlib import Path

import backlog_mcp
from backlog_mcp.db import QUERIES, connect

assert Path(backlog_mcp.__file__).is_relative_to(Path(sys.argv[1])), backlog_mcp.__file__


async def main() -> None:
    database = connect(Path(sys.argv[2]))
    connection = await database.open("alice")
    try:
        assert await QUERIES.principal(connection, identity="alice")
    finally:
        await database.close()


asyncio.run(main())
"""


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(out), str(ROOT)],
        check=True,
        capture_output=True,
    )
    (found,) = out.glob("*.whl")
    return found


def test_wheel_has_engine_data(wheel: Path) -> None:
    names = set(zipfile.ZipFile(wheel).namelist())
    files = []
    for engine in ("sqlite", "postgres"):
        migrations = sorted((ROOT / f"src/backlog_mcp/db/{engine}/migrations").glob("*.sql"))
        assert migrations
        files += [*migrations, ROOT / f"src/backlog_mcp/db/{engine}/queries.sql"]
    for path in files:
        assert path.relative_to(ROOT / "src").as_posix() in names


def test_database_opens_from_wheel(wheel: Path, tmp_path: Path) -> None:
    unpacked = tmp_path / "site"
    zipfile.ZipFile(wheel).extractall(unpacked)
    subprocess.run(
        [sys.executable, "-P", "-c", OPEN, str(unpacked), str(tmp_path / "data.sqlite3")],
        check=True,
        env={"PYTHONPATH": str(unpacked)},
    )
