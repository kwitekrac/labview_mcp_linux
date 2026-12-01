"""Read-only MCP tools for an AI agent to inspect a LabVIEW project."""

import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .aixml import diagram, diagram_lines
from .core import inspect, load_index, overview, search, search_evidence

mcp = FastMCP("labview-project-qa")


def _index() -> dict:
    return load_index(Path(os.environ.get("LABVIEW_QA_INDEX", ".labview-index")))


@mcp.tool()
def project_overview() -> dict:
    """Count indexed files, list LabVIEW projects, and report extraction coverage."""
    return overview(_index())


@mcp.tool()
def search_project(query: str, limit: int = 10) -> list[dict]:
    """Find likely LabVIEW files using paths, VI references, labels and project metadata.

    Search results are leads, not verified claims. Inspect a result before answering.
    """
    return search(_index(), query, limit)


@mcp.tool()
def inspect_source(path: str) -> dict:
    """Get a source file's extracted labels, VI references, node kinds and parser warnings.

    Use the exact relative path returned by search_project. If warnings are present,
    report that the affected content may be incomplete. Source and extracted XML
    paths are included as citations for the human reviewer.
    """
    return inspect(_index(), path)


@mcp.tool()
def find_evidence(path: str, term: str, limit: int = 15) -> list[dict]:
    """Find cited XML or text source lines containing a literal term.

    Use an exact relative path from search_project. For VIs, searches extracted
    main and block XML files. For project and config files, searches the source.
    """
    return search_evidence(_index(), path, term, limit)


@mcp.tool()
def inspect_diagram(path: str) -> dict:
    """Summarize a VI's converted AIXML, calls, structure checks, and reader gaps."""
    return diagram(_index(), path)


@mcp.tool()
def read_diagram_lines(path: str, start: int = 1, count: int = 60) -> list[dict]:
    """Read cited lines of a converted diagram to inspect nodes and their connections.

    Start at line 1. Maximum 100 lines per call. Reader gaps in inspect_diagram
    must be considered when answering questions about behavior.
    """
    return diagram_lines(_index(), path, start, count)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
