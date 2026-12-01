"""MCP tools for preparing and inspecting local LabVIEW projects."""

import hashlib
import os
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from threading import Lock

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .aixml import convert_index, diagram, diagram_lines, setup_reader
from .core import build_index, inspect, load_index, overview, search, search_evidence

mcp = FastMCP("labview-project-qa")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
LOCAL_CACHE_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                    idempotentHint=True, openWorldHint=False)
_executor = ThreadPoolExecutor(max_workers=1)
_jobs: dict[str, Future] = {}
_active_project: str | None = None
_lock = Lock()


def _index_root() -> Path:
    return Path(os.environ.get("LABVIEW_QA_INDEX", ".labview-index")).resolve()


def _project_dir(project_id: str) -> Path:
    if len(project_id) != 16 or any(character not in "0123456789abcdef" for character in project_id):
        raise ValueError("Invalid project ID; use the ID returned by open_project")
    return _index_root() / "projects" / project_id


def _prepare(source: Path, index_dir: Path) -> None:
    reader_dir = Path(os.environ.get("LABVIEW_QA_READER", str(_index_root().parent / ".reader")))
    setup_reader(reader_dir)
    build_index(source, index_dir)
    convert_index(index_dir, reader_dir)


def _index(project_id: str | None = None) -> dict:
    with _lock:
        selected = project_id or _active_project
        job = _jobs.get(selected) if selected else None
    if selected:
        if job and not job.done():
            raise RuntimeError(f"Project {selected} is still indexing; call project_status")
        if job and job.exception():
            raise RuntimeError(f"Project {selected} indexing failed: {job.exception()}")
        return load_index(_project_dir(selected))
    return load_index(_index_root())


@mcp.tool(annotations=LOCAL_CACHE_WRITE)
def open_project(source: str, refresh: bool = False) -> dict:
    """Select a LabVIEW source directory or .lvproj file, caching its index.

    Call this when the user gives a project path or switches projects. It never
    edits source files. Indexing runs in the background; call project_status
    with the returned project_id and wait_seconds=20 until ready before inspecting.
    Set refresh=true after source changes to rebuild the cached snapshot.
    """
    source_path = Path(source).expanduser().resolve()
    if source_path.is_file():
        if source_path.suffix.lower() != ".lvproj":
            raise ValueError(f"Expected a project directory or .lvproj file: {source_path}")
        source_path = source_path.parent
    if not source_path.is_dir():
        raise ValueError(f"Project directory does not exist: {source_path}")
    project_id = hashlib.sha256(os.fsencode(source_path)).hexdigest()[:16]
    index_dir = _project_dir(project_id)
    if source_path == index_dir or source_path in index_dir.parents:
        raise ValueError("Project directory cannot contain the MCP index cache")
    global _active_project
    with _lock:
        _active_project = project_id
        job = _jobs.get(project_id)
        if job is None or job.done():
            saved = index_dir / "index.json"
            failed = job is not None and job.exception() is not None
            if refresh or failed or not saved.is_file():
                _jobs[project_id] = _executor.submit(_prepare, source_path, index_dir)
    return project_status(project_id)


@mcp.tool(annotations=READ_ONLY)
def project_status(project_id: str, wait_seconds: int = 0) -> dict:
    """Check open_project progress; use wait_seconds=20 while indexing (max 30)."""
    index_dir = _project_dir(project_id)
    with _lock:
        job = _jobs.get(project_id)
    if job and not job.done() and wait_seconds > 0:
        try:
            job.exception(timeout=min(wait_seconds, 30))
        except FutureTimeoutError:
            pass
    if job and not job.done():
        return {"project_id": project_id, "status": "indexing"}
    if job and job.exception():
        return {"project_id": project_id, "status": "error", "error": str(job.exception())}
    if not (index_dir / "index.json").is_file():
        return {"project_id": project_id, "status": "missing"}
    data = load_index(index_dir)
    return {"project_id": project_id, "status": "ready", "source": data["source"],
            "files": len(data["records"])}


@mcp.tool(annotations=READ_ONLY)
def server_status() -> dict:
    """Check that this MCP server is reachable; no project or index is needed."""
    with _lock:
        active = _active_project
    return {"status": "ok", "active_project": active}


@mcp.tool(annotations=READ_ONLY)
def project_overview(project_id: str | None = None) -> dict:
    """Count files and report extraction coverage for the selected project."""
    return overview(_index(project_id))


@mcp.tool(annotations=READ_ONLY)
def search_project(query: str, limit: int = 10, project_id: str | None = None) -> list[dict]:
    """Find likely LabVIEW files using paths, VI references, labels and project metadata.

    Search results are leads, not verified claims. Inspect a result before answering.
    """
    return search(_index(project_id), query, limit)


@mcp.tool(annotations=READ_ONLY)
def inspect_source(path: str, project_id: str | None = None) -> dict:
    """Get a source file's extracted labels, VI references, node kinds and parser warnings.

    Use the exact relative path returned by search_project. If warnings are present,
    report that the affected content may be incomplete. Source and extracted XML
    paths are included as citations for the human reviewer.
    """
    return inspect(_index(project_id), path)


@mcp.tool(annotations=READ_ONLY)
def find_evidence(path: str, term: str, limit: int = 15, project_id: str | None = None) -> list[dict]:
    """Find cited XML or text source lines containing a literal term.

    Use an exact relative path from search_project. For VIs, searches extracted
    main and block XML files. For project and config files, searches the source.
    """
    return search_evidence(_index(project_id), path, term, limit)


@mcp.tool(annotations=READ_ONLY)
def inspect_diagram(path: str, project_id: str | None = None) -> dict:
    """Summarize a VI's converted AIXML, calls, structure checks, and reader gaps."""
    return diagram(_index(project_id), path)


@mcp.tool(annotations=READ_ONLY)
def read_diagram_lines(path: str, start: int = 1, count: int = 60,
                       project_id: str | None = None) -> list[dict]:
    """Read cited lines of a converted diagram to inspect nodes and their connections.

    Start at line 1. Maximum 100 lines per call. Reader gaps in inspect_diagram
    must be considered when answering questions about behavior.
    """
    return diagram_lines(_index(project_id), path, start, count)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
