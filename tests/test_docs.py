"""The documentation site names only commands, options and variables that the CLI has.

The pages are prose for people who run the product, so they hold no executable examples.
This test reads them and compares what they name with the argparse tree of `backlog`.
"""

import argparse
import re
from dataclasses import dataclass, field
from pathlib import Path

import argclass
import pytest

from backlog_mcp import cli

DOCS = Path(__file__).parent.parent / "docs"
#: The pages of the site and README.md, which is the entry page on GitHub and PyPI.
PAGES = [*sorted(DOCS.glob("*.md")), DOCS.parent / "README.md"]

#: A fenced block, its language tag and its text.
FENCE = re.compile(r"^```(\w*)[^\n]*\n(.*?)^```", re.MULTILINE | re.DOTALL)
#: An inline code span.
SPAN = re.compile(r"`([^`\n]+)`")
OPTION = re.compile(r"^--[a-z][a-z0-9-]*")
VARIABLE = re.compile(r"BACKLOG_MCP_[A-Z0-9_]+")
SHELLS = {"bash", "sh", "shell", "console", ""}


@dataclass
class Command:
    """One parser of the tree: its options, the options that take a value, its subcommands."""

    options: set[str] = field(default_factory=set)
    valued: set[str] = field(default_factory=set)
    commands: dict[str, Command] = field(default_factory=dict)


def tree(parser: argparse.ArgumentParser) -> Command:
    node = Command()
    for action in parser._actions:
        node.options.update(action.option_strings)
        if action.option_strings and action.nargs != 0:
            node.valued.update(action.option_strings)
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                node.commands[name] = tree(sub)
    return node


def environment(parser: argparse.ArgumentParser) -> set[str]:
    names = set(VARIABLE.findall(parser.format_help()))
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                names |= environment(sub)
    return names


def every_option(node: Command) -> set[str]:
    found = set(node.options)
    for sub in node.commands.values():
        found |= every_option(sub)
    return found


@pytest.fixture(scope="module")
def parser() -> argparse.ArgumentParser:
    # The same settings as `cli.main`, without the configuration files of this computer.
    return cli.CLI(
        config_files=[],
        config_parser_class=argclass.TOMLDefaultsParser,
        config_argument="--config",
        auto_env_var_prefix="BACKLOG_MCP_",
    ).create_parser()


def shell_lines(text: str) -> list[str]:
    """Each `backlog` command line of the shell blocks, with continuation lines joined."""
    lines = []
    for language, block in FENCE.findall(text):
        if language not in SHELLS:
            continue
        joined = re.sub(r"\\\n\s*", " ", block)
        for line in joined.splitlines():
            line = line.split(" #", 1)[0].strip().removeprefix("$ ")
            if line.startswith(("backlog ", "backlog-mcp ")) or line in ("backlog", "backlog-mcp"):
                lines.append(line)
    return lines


def check_line(line: str, root: Command) -> list[str]:
    """Walk one command line down the tree. Give the words that the tree does not know."""
    words = line.split()
    node = root
    if words[0] == "backlog-mcp":
        node = root.commands["mcp"]
    errors = []
    expect_value = False
    for word in words[1:]:
        if expect_value:
            expect_value = False
            continue
        if word.startswith("-"):
            name = word.split("=", 1)[0]
            if name not in node.options and name not in root.options:
                errors.append(f"unknown option {name!r} in {line!r}")
            elif "=" not in word and (name in node.valued or name in root.valued):
                expect_value = True
            continue
        if node.commands:
            if word not in node.commands:
                errors.append(f"unknown command {word!r} in {line!r}")
                break
            node = node.commands[word]
            continue
        # A positional argument of a leaf command.
    return errors


@pytest.mark.parametrize("page", PAGES, ids=[page.name for page in PAGES])
def test_commands_exist(page: Path, parser: argparse.ArgumentParser) -> None:
    root = tree(parser)
    errors = [error for line in shell_lines(page.read_text()) for error in check_line(line, root)]
    assert not errors


@pytest.mark.parametrize("page", PAGES, ids=[page.name for page in PAGES])
def test_options_exist(page: Path, parser: argparse.ArgumentParser) -> None:
    known = every_option(tree(parser))
    named = {
        match.group(0)
        for span in SPAN.findall(page.read_text())
        if (match := OPTION.match(span.strip()))
    }
    assert not named - known


@pytest.mark.parametrize("page", PAGES, ids=[page.name for page in PAGES])
def test_variables_exist(page: Path, parser: argparse.ArgumentParser) -> None:
    named = set(VARIABLE.findall(page.read_text()))
    assert not named - environment(parser)


def test_the_check_sees_the_pages() -> None:
    """An empty glob would pass every check above."""
    assert {"stdio.md", "http.md", "cli.md", "data.md"} <= {page.name for page in PAGES}
    assert shell_lines((DOCS / "cli.md").read_text())


def test_the_check_finds_a_wrong_name(parser: argparse.ArgumentParser) -> None:
    root = tree(parser)
    assert check_line("backlog task list --status todo", root) == []
    assert check_line("backlog --url https://x/mcp task list", root) == []
    assert check_line("backlog list", root) == ["unknown command 'list' in 'backlog list'"]
    assert check_line("backlog task list --nope", root)
    assert "BACKLOG_MCP_NOPE" not in environment(parser)
