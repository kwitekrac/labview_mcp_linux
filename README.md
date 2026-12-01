# LabVIEW source inspection MCP server

This read-only MCP server lets an AI assistant search a LabVIEW source tree and
inspect evidence from `.vi`, `.ctl`, `.lvproj`, `.lvlib`, `.lvclass`, and selected
text files. It works offline after installation and indexing; LabVIEW and NI's
gRPC service are not required. The server does not modify LabVIEW source files.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git,
then open a terminal in this repository. `uv` can download and manage a
Python 3.12 runtime automatically, so a separate Python installation is not
required. The first install downloads Python and package dependencies, including
the pinned [`pylabview`](https://github.com/mefistotelis/pylabview) revision.

```sh
uv sync --python 3.12
```

This installs the MCP server and its Python dependencies. It does not scan a
LabVIEW project.

## Test the MCP server

```sh
uv run labview-qa test-mcp
```

This starts the server over stdio, completes an MCP handshake, and lists its
tools. A `"status": "ok"` response confirms the MCP server works. This check
does not require a LabVIEW project or an index. An index is only needed when
you call tools that inspect project data.

If you prefer an installed Python 3.10 or newer instead of uv, create a virtual
environment and install this package with `python -m pip install -e .`. Run the
installed `labview-qa` command with the same arguments.

## Index a LabVIEW project

The MCP server reads a local index. Create one for the project you want to
inspect before connecting an MCP client. If a current `.labview-index` already
exists for your project on this machine, skip this step.

Linux example:

```sh
uv run labview-qa --index-dir .labview-index prepare /path/to/LabVIEW/project
```

Windows PowerShell example:

```powershell
uv run labview-qa --index-dir .labview-index prepare 'C:\LabVIEW\MyProject'
```

Replace the example source path with your project directory. To index the
example sources in the adjacent `labviewai` checkout on Linux, use
`../labviewai/labview-sources`.

`prepare` downloads a sparse checkout of the pinned
[`Zuehlke/labview-mcp`](https://github.com/Zuehlke/labview-mcp) Python reader
into `.reader`, extracts and indexes the source tree, and converts VIs to AIXML.
It can take several minutes for a large project. The index and extracted files
are stored under `.labview-index` and stay on this machine. Re-run `prepare`
after changing source files. The index directory must be outside the source tree.
For a quick trial, add `--limit 10` after the source path; this builds a partial
index and replaces any previous index in that directory. Git is needed for the
first `prepare`; an already downloaded reader can be used via `--reader-dir`.

## Connect an MCP client

Run `uv run labview-qa --index-dir .labview-index mcp-config` and copy its JSON
object into your client's stdio MCP server
configuration. The command is the absolute Python executable inside `.venv` and
the `LABVIEW_QA_INDEX` environment variable is an absolute index directory.
For clients that expect a `mcpServers` map, put the object under a name:

```json
{
  "mcpServers": {
    "labview-qa": {
      "command": "/absolute/path/to/labview_mcp_linux/.venv/bin/python",
      "args": ["-m", "labview_qa.server"],
      "env": {"LABVIEW_QA_INDEX": "/absolute/path/to/labview_mcp_linux/.labview-index"}
    }
  }
}
```

On Windows, use the paths printed by `mcp-config` instead of the Linux example.
Restart the MCP client after adding the server. Ask it to call `project_overview`
first to confirm the index is available. The tools are `project_overview`,
`search_project`, `inspect_source`, `find_evidence`, `inspect_diagram`, and
`read_diagram_lines`. Example questions include “Where is the C37 data frame
decoded?” and “Which VIs mention a PMU data set?”

The server reads only the saved index. It does not index automatically when an
MCP client starts. Check retrieval outside an MCP client with:

```sh
uv run labview-qa --index-dir .labview-index search "PMU data set"
```

## How it works

1. `pylabview` extracts XML from each binary VI and control file. Project and
   library XML plus configuration text are read directly.
2. The index records file paths, references, labels, node kinds, and parser
   warnings. Search ranks matches and returns source paths as leads.
3. The separate Python reader converts extracted VI XML to **AIXML**. AIXML is
   the structured, readable XML representation of a LabVIEW VI used by
   `Zuehlke/labview-mcp`. It describes controls, nodes, structures, calls, and
   connections using stable element IDs. It is an inspection view of a block
   diagram, not a LabVIEW source file or a guarantee of equivalent execution.
4. The converter checks XML structure, element IDs against the extracted heaps,
   and primitive coverage. MCP tools return summaries and cited lines of the
   converted diagram. `reader_gaps`, `unknown_names`, and
   `missing_primitive_uids` signal incomplete conversion.

The reader is pinned to commit `0a53384de1f016882f0171d6fd9246762eea50b8`.
`uv run labview-qa --index-dir .labview-index validate-aixml` rechecks saved
diagrams without rerunning conversion.

## Known issues and limits

- **XNodes cannot be converted as native XNodes.** The main AIXML view keeps an
  XNode call; the reader may attach its generated code as `xnodeinline` metadata.
  This does not preserve the XNode's editable state and is not a native XNode
  round trip. Internal operations may be absent from `read_diagram_lines`.
- `pylabview` may leave unsupported VI blocks as binary, emit parser warnings,
  or produce incomplete or invalid XML. A VI without extracted XML cannot be
  converted. Warnings are retained in the index.
- The AIXML reader can omit elements, use unknown primitive names, or fail to
  convert a VI. A structurally valid AIXML file can still miss primitives; check
  the reported gap and coverage fields before drawing behavior conclusions.
- Indexing is a snapshot. Re-run `prepare` after source changes. The MCP server
  cannot compile, run, or validate a VI in LabVIEW.
- The pinned reader is an external Git checkout. `prepare` needs Git and network
  access the first time; the Python packages also need downloading on first
  install. After moving this repository to another machine, reinstall the
  environment and build an index for the source path on that machine.
