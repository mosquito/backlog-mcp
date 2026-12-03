"""Sphinx configuration. The pages are Markdown, parsed by MyST."""

project = "backlog-mcp"
language = "en"
author = "Dmitry Orlov"
copyright = "2026, Dmitry Orlov"  # noqa: A001 -- the name Sphinx reads

extensions = ["myst_parser"]

myst_enable_extensions = ["colon_fence", "deflist", "fieldlist"]
myst_heading_anchors = 3

html_theme = "furo"
html_title = "backlog-mcp"
html_static_path = ["_static"]
# The tab icon is the MCP server icon; _static/favicon-LICENSE.txt names its source.
html_favicon = "_static/favicon.svg"
html_theme_options = {
    "source_repository": "https://github.com/mosquito/backlog-mcp",
    "source_branch": "master",
    "source_directory": "docs/",
    # The wordmark of the web UI header, for each colour theme.
    "light_logo": "logo-light.svg",
    "dark_logo": "logo-dark.svg",
    # The wordmark already names the project.
    "sidebar_hide_name": True,
}

# The fixtures of the Markdown examples are not pages.
exclude_patterns = ["_build", "conftest.py"]
