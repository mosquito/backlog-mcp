"""Text skills: instructions that a client loads, and the files that those instructions cite.

A skill is a directory under `skills/`. `<name>/SKILL.md` holds YAML frontmatter with `name`
and `description`, then the instructions. `<name>/references/` holds the files that the
instructions cite. The server does not execute these files. The client reads the text, and
the tools of this server do the work.

aiohttp-tiny-mcp publishes the directory through the `io.modelcontextprotocol/skills`
extension. The extension reads the files once, when this module is imported.
"""

from __future__ import annotations

from pathlib import Path

from aiohttp_tiny_mcp.extensions.skills import SKILLS_EXTENSION, SKILLS_LIST, Skills

#: The extension that the skills belong to, as the specification names it.
EXTENSION = SKILLS_EXTENSION
#: The resource that lists every skill with the address of its root resource.
LIST_URI = SKILLS_LIST
SCHEME = "skill://"
MANIFEST = "SKILL.md"

ROOT = Path(__file__).parent / "skills"


def load(root: Path = ROOT) -> Skills:
    """Read the skills under `root` into an extension. Changes on disk need a new extension."""
    return Skills.from_directory(root)


def body(text: str) -> str:
    """Give the instructions of a SKILL.md: all text below the frontmatter block."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text.strip()
    for index, line in enumerate(lines[1:], start=2):
        if line.strip() == "---":
            return "\n".join(lines[index:]).strip()
    return ""


extension = load()


__all__ = [
    "EXTENSION",
    "LIST_URI",
    "MANIFEST",
    "ROOT",
    "SCHEME",
    "body",
    "extension",
    "load",
]
