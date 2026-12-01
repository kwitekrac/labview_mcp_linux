"""Command line interface for indexing and checking retrieval."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .aixml import convert_index, diagram, setup_reader, validate_index
from .core import build_index, inspect, load_index, overview, search


async def _test_mcp(index_dir: Path) -> dict:
    """Verify stdio startup and MCP tool discovery without loading an index."""
    environment = dict(os.environ, LABVIEW_QA_INDEX=str(index_dir.resolve()))
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "labview_qa.server"],
        env=environment,
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            response = await session.list_tools()
    names = sorted(tool.name for tool in response.tools)
    expected = {"server_status", "open_project", "project_status", "project_overview", "search_project",
                "inspect_source", "find_evidence", "inspect_diagram", "read_diagram_lines"}
    missing = expected - set(names)
    if missing:
        raise RuntimeError(f"MCP server is missing tools: {', '.join(sorted(missing))}")
    return {"status": "ok", "tools": names}


def main() -> None:
    parser = argparse.ArgumentParser(description="Index LabVIEW sources for AI inspection")
    parser.add_argument("--index-dir", type=Path, default=Path(".labview-index"))
    commands = parser.add_subparsers(dest="command", required=True)
    index_command = commands.add_parser("index", help="Extract VIs and build the index")
    index_command.add_argument("source", type=Path)
    index_command.add_argument("--limit", type=int, help="Index only the first N files for a quick check")
    prepare_command = commands.add_parser("prepare", help="Download reader, index sources, and convert diagrams")
    prepare_command.add_argument("source", type=Path)
    prepare_command.add_argument("--reader-dir", type=Path, default=Path(".reader"))
    prepare_command.add_argument("--limit", type=int, help="Process only the first N files for a quick check")
    reader_command = commands.add_parser("setup-reader", help="Download the pinned AIXML reader")
    reader_command.add_argument("--reader-dir", type=Path, default=Path(".reader"))
    convert_command = commands.add_parser("convert-aixml", help="Convert extracted VIs to readable diagrams")
    convert_command.add_argument("--reader-dir", type=Path, default=Path(".reader"), help="Checkout of Zuehlke/labview-mcp")
    convert_command.add_argument("--limit", type=int, help="Convert only the first N VIs")
    commands.add_parser("validate-aixml", help="Check saved diagrams against extracted source IDs")
    commands.add_parser("overview", help="Show index coverage")
    commands.add_parser("test-mcp", help="Test the MCP handshake without a LabVIEW index")
    commands.add_parser("mcp-config", help="Print a JSON stdio server entry for an MCP client")
    search_command = commands.add_parser("search", help="Find relevant source files")
    search_command.add_argument("query")
    search_command.add_argument("--limit", type=int, default=10)
    inspect_command = commands.add_parser("inspect", help="Show evidence for one source path")
    inspect_command.add_argument("path")
    diagram_command = commands.add_parser("diagram", help="Show converted diagram summary")
    diagram_command.add_argument("path")
    args = parser.parse_args()
    if args.command == "test-mcp":
        result = asyncio.run(_test_mcp(args.index_dir))
    elif args.command == "mcp-config":
        result = {"command": sys.executable, "args": ["-m", "labview_qa.server"],
                  "env": {"LABVIEW_QA_INDEX": str(args.index_dir.resolve())}}
    elif args.command == "setup-reader":
        result = setup_reader(args.reader_dir)
    elif args.command == "prepare":
        setup_reader(args.reader_dir)
        build_index(args.source, args.index_dir, args.limit)
        result = convert_index(args.index_dir, args.reader_dir)
    elif args.command == "index":
        result = overview(build_index(args.source, args.index_dir, args.limit))
    elif args.command == "convert-aixml":
        result = convert_index(args.index_dir, args.reader_dir, args.limit)
    elif args.command == "validate-aixml":
        result = validate_index(args.index_dir)
    else:
        data = load_index(args.index_dir)
        if args.command == "overview":
            result = overview(data)
        elif args.command == "search":
            result = search(data, args.query, args.limit)
        elif args.command == "diagram":
            result = diagram(data, args.path)
        else:
            result = inspect(data, args.path)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
