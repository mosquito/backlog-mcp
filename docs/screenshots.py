"""Reproduce the screenshots of the "Browser interface" page.

The script creates a new SQLite database in a temporary directory and starts a local
HTTP server on it. Then it fills the database with fictional sample data, takes the
screenshots with Playwright and stops the server. It never reads the default database
or the user configuration files.

Run it from the repository root:

    uv run --with playwright --with pillow python docs/screenshots.py

Install the browser once if Playwright cannot find it:

    uv run --with playwright playwright install chromium
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.sync_api import Page, sync_playwright

OUTPUT = Path(__file__).parent / "_static" / "screenshots"
USER = "demo"
PASSWORD = "demo"
COMPUTER = "workstation"
VIEWPORT = {"width": 1280, "height": 800}


def free_port() -> int:
    """Return a TCP port that is free on the loopback interface now."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.contextmanager
def server(workdir: Path, port: int) -> Iterator[str]:
    """Start `backlog mcp` over HTTP on a new database and stop it on exit.

    XDG directories and the working directory point into `workdir`, so the server does
    not apply the configuration files of the current user.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("BACKLOG_MCP_")}
    env["XDG_CONFIG_HOME"] = str(workdir / "config")
    env["XDG_DATA_HOME"] = str(workdir / "data")
    command = [
        sys.executable,
        "-m",
        "backlog_mcp",
        "--database",
        str(workdir / "demo.sqlite3"),
        "--computer",
        COMPUTER,
        "mcp",
        "--protocol=http",
        "--http-listen=127.0.0.1",
        f"--http-port={port}",
        f"--auth-basic={USER}:{PASSWORD}",
    ]
    log = (workdir / "server.log").open("w")
    process = subprocess.Popen(command, cwd=workdir, env=env, stdout=log, stderr=log)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while True:
            if process.poll() is not None:
                raise RuntimeError(f"server exited, see {workdir / 'server.log'}")
            try:
                urllib.request.urlopen(base + "/ui/static/app.css", timeout=1).close()
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.3)
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()


class MCP:
    """Minimal Streamable HTTP client with Basic authentication."""

    def __init__(self, url: str) -> None:
        self.url = url
        token = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        self.headers = {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self.counter = 0
        self.send(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "screenshots", "version": "1"},
            },
        )
        self.send("notifications/initialized", notification=True)

    def send(
        self, method: str, params: dict[str, Any] | None = None, notification: bool = False
    ) -> Any:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            self.counter += 1
            message["id"] = self.counter
        request = urllib.request.Request(
            self.url, data=json.dumps(message).encode(), headers=self.headers, method="POST"
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            session = response.headers.get("Mcp-Session-Id")
            if session:
                self.headers["Mcp-Session-Id"] = session
            body = response.read().decode()
            kind = response.headers.get("Content-Type", "")
        if notification:
            return None
        if "text/event-stream" in kind:
            frames = [
                json.loads(line[5:])
                for line in body.splitlines()
                if line.startswith("data:") and line[5:].strip()
            ]
            frame = next(item for item in frames if item.get("id") == message["id"])
        else:
            frame = json.loads(body)
        if "error" in frame:
            raise RuntimeError(f"{method}: {frame['error']}")
        return frame["result"]

    def call(self, tool: str, /, **arguments: Any) -> Any:
        """Call a tool and return its structured result."""
        result = self.send("tools/call", {"name": tool, "arguments": arguments})
        if result.get("isError"):
            raise RuntimeError(f"{tool}: {result['content']}")
        return result.get("structuredContent", result)


# Fictional sample data: title, priority, status, tags, body.
TASKS = [
    (
        "Epic: Redesign the checkout",
        "high",
        "doing",
        ["epic", "checkout"],
        "Make checkout one page and cut the drop-off rate.\n\n"
        "## Acceptance criteria\n- One page from cart to payment.\n- Saved cards.\n"
        "- Receipt by email.",
    ),
    (
        "Save payment cards for returning customers",
        "high",
        "doing",
        ["checkout", "payments"],
        "Store a token from the payment provider, never the card number.\n\n"
        "## Acceptance criteria\n- The customer can save, choose and remove a card.\n"
        "- Saved cards show the brand and the last four digits only.",
    ),
    (
        "Fix rounding of VAT in order totals",
        "urgent",
        "doing",
        ["bug", "checkout"],
        "Totals differ by one cent from the invoice when an order has more than ten lines.",
    ),
    (
        "Send the receipt by email after payment",
        "normal",
        "blocked",
        ["checkout", "email"],
        "Waits for saved cards: the receipt shows the card brand.",
    ),
    (
        "Rate-limit the sign-in endpoint",
        "high",
        "todo",
        ["security"],
        "Limit failed attempts per account and per address.",
    ),
    (
        "Show the order history in the account page",
        "normal",
        "todo",
        ["account"],
        "List orders with status, date and total; open an order for details.",
    ),
    (
        "Tolerate typos in product search",
        "normal",
        "todo",
        ["search"],
        "`chocolat` must find *chocolate*.",
    ),
    (
        "Sync stock levels with the warehouse API",
        "normal",
        "todo",
        ["inventory"],
        "Poll every five minutes; mark items out of stock at zero.",
    ),
    (
        "Convert product images to WebP",
        "low",
        "todo",
        ["performance"],
        "Keep the JPEG originals for the admin export.",
    ),
    (
        "Keep cart items for 30 days",
        "normal",
        "done",
        ["cart"],
        "Anonymous carts expire after 30 days without a visit.",
    ),
    ("Upgrade the PostgreSQL driver", "low", "done", ["maintenance"], ""),
    (
        "Dark theme for the storefront",
        "low",
        "cancelled",
        ["design"],
        "Cancelled: the brand team keeps one theme this year.",
    ),
]

COMMENTS = [
    (
        1,
        "Provider tokens work in the sandbox. The card form now uses the hosted fields:\n\n"
        "```python\ntoken = await payments.tokenize(form.card)\n"
        "await customer.cards.save(token, default=True)\n```",
    ),
    (
        1,
        "Review: show the expiry date next to the last four digits. "
        "Customers with two cards of one brand cannot tell them apart.",
    ),
    (1, "Done in the card list. Remaining: remove a card from the account page."),
]

LINKS = [
    (1, "part_of", 0, "Checkout step"),
    (2, "part_of", 0, "Checkout step"),
    (3, "part_of", 0, "Checkout step"),
    (3, "depends_on", 1, "The receipt shows the saved card brand"),
    (5, "related_to", 1, "Both change the account page"),
]

NOTES = [
    (
        "Prices are stored in cents",
        ["convention", "payments"],
        "Store every amount as an integer number of cents. Convert to a decimal string "
        "only for display. Never use floats for money.",
    ),
    (
        "Release on Tuesdays",
        ["process"],
        "Deploy the storefront to production on Tuesdays before noon, "
        "so the team can watch the first day of traffic.",
    ),
    (
        "Card data never reaches our servers",
        ["security", "payments"],
        "Use the hosted fields of the payment provider. Store only its token, the brand, "
        "the last four digits and the expiry date.",
    ),
]


def fill(base: str, checkouts: Path) -> dict[str, int | str]:
    """Create the sample projects, tasks, comments, links and notes.

    A project is registered for a directory that exists on the server computer, so the
    function creates one directory per project in `checkouts`. Return the project name
    and the id of the task with comments.
    """
    mcp = MCP(f"{base}/mcp?computer={COMPUTER}")
    for name in ("shop", "infra"):
        (checkouts / name).mkdir()
    shop = mcp.call(
        "project_save",
        root=str(checkouts / "shop"),
        name="Shop",
        description="Online store of Acme: catalog, cart and checkout.",
    )
    project = shop["full_name"]
    infra = mcp.call(
        "project_save",
        root=str(checkouts / "infra"),
        name="Infrastructure",
        description="Servers, deployments and monitoring of the store.",
    )
    principal = mcp.call("whoami")["principal"]
    ids: list[int] = []
    for title, priority, status, tags, body in TASKS:
        task = mcp.call(
            "task_add",
            project=project,
            title=title,
            priority=priority,
            status=status,
            tags=tags,
            body=body,
        )
        ids.append(int(task["id"]))
    for index, body in COMMENTS:
        mcp.call("task_comment_add", task_id=ids[index], body=body)
    for source, relation, target, reason in LINKS:
        mcp.call(
            "task_link", task=ids[source], relation=relation, target=ids[target], reason=reason
        )
    for index, marker in ((1, "checkout"), (2, "vat-fix")):
        mcp.call("task_claim", task=ids[index], expected=None, assigned=f"{principal}:{marker}")
    for title, tags, body in NOTES:
        mcp.call("memory_save", project=project, title=title, tags=tags, body=body, shared=True)
    for title, tags in (
        ("Renew the TLS certificate of the shop", ["tls"]),
        ("Add disk usage alerts", ["monitoring"]),
    ):
        mcp.call("task_add", project=infra["full_name"], title=title, tags=tags)
    return {"project": project, "task": ids[1]}


def save(page: Page, name: str, full_page: bool = False) -> None:
    """Take a screenshot and store it as a palette PNG to keep it small."""
    page.wait_for_timeout(400)
    image = Image.open(io.BytesIO(page.screenshot(full_page=full_page)))
    image = image.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT)
    path = OUTPUT / f"{name}.png"
    image.save(path, optimize=True)
    print(f"{path} {path.stat().st_size // 1024} KiB")


def sign_in(page: Page, base: str) -> None:
    """Sign in through the form and wait until the browser stores the credentials."""
    page.goto(f"{base}/ui/")
    page.get_by_label("Username").fill(USER)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    # The UI saves the credentials after the first page renders; a navigation before
    # that point shows the sign-in form again.
    page.wait_for_function(
        "Object.keys(localStorage).some(key => key.startsWith('mcp-console-credentials:'))"
    )


def shoot(base: str, data: dict[str, int | str], scheme: str) -> None:
    """Take the screenshots of one color scheme."""
    project = urllib.parse.quote(str(data["project"]), safe="")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=2,
            color_scheme=scheme,  # type: ignore[arg-type]
        )
        page = context.new_page()
        sign_in(page, base)
        page.goto(f"{base}/ui/?project={project}&view=kanban")
        page.locator(".board [data-task]").first.wait_for()
        if scheme == "dark":
            save(page, "board-dark")
            browser.close()
            return
        save(page, "board")

        page.goto(f"{base}/ui/")
        page.locator(".projects .project").first.wait_for()
        save(page, "projects")

        page.goto(f"{base}/ui/#{data['task']}")
        page.get_by_text("Provider tokens work").wait_for()
        save(page, "task", full_page=True)

        page.goto(f"{base}/ui/?project={project}")
        page.locator(".board [data-task]").first.wait_for()
        page.keyboard.press("ControlOrMeta+k")
        page.locator("#search-query").fill("card payment")
        page.locator("#search-results a").first.wait_for()
        save(page, "search")
        page.keyboard.press("Escape")

        page.goto(f"{base}/ui/?view=memory&project={project}")
        page.get_by_text("Prices are stored in cents").first.click()
        page.get_by_role("heading", name="Prices are stored in cents").wait_for()
        save(page, "memory")

        # The page suggests a random computer name; a fixed one keeps the shot stable.
        page.goto(f"{base}/ui/static/connect.html")
        page.locator("#computer").fill(COMPUTER)
        page.locator("#computer").blur()
        page.locator("#setup-output textarea").first.wait_for()
        save(page, "connect")

        # The console reads the credentials that the UI stored at sign-in.
        page.goto(f"{base}/console")
        page.get_by_role("button", name="Connect", exact=True).click()
        page.locator("button.item").filter(
            has=page.locator(".name", has_text=re.compile(r"^project_board"))
        ).click()
        page.get_by_role("button", name="Disconnect").wait_for()
        save(page, "console")
        browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir", type=Path, help="Keep the database and log here")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        workdir = args.workdir or Path(stack.enter_context(tempfile.TemporaryDirectory()))
        workdir.mkdir(parents=True, exist_ok=True)
        if (workdir / "demo.sqlite3").exists():
            raise SystemExit(f"{workdir / 'demo.sqlite3'} exists; choose an empty directory")
        base = stack.enter_context(server(workdir, free_port()))
        checkouts = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="acme-")))
        data = fill(base, checkouts)
        shoot(base, data, "light")
        shoot(base, data, "dark")


if __name__ == "__main__":
    main()
