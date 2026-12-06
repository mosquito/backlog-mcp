"""Migration files shared by the engines: names, numbers and SHA-256 hashes."""

import re
from hashlib import sha256
from pathlib import Path


def candidates(directory: Path) -> dict[Path, str]:
    """Collect migration paths and SHA-256 hashes."""
    files: dict[Path, str] = {}
    versions: set[int] = set()
    for path in directory.glob("*.sql"):
        match = re.fullmatch(r"(\d{4})-[a-z0-9-]+\.sql", path.name)
        if match is None:
            raise ValueError(f"invalid migration filename: {path.name}")
        version = int(match[1])
        if version in versions:
            raise ValueError(f"duplicate migration number: {version:04d}")
        versions.add(version)
        files[path] = sha256(path.read_bytes()).hexdigest()
    return files
