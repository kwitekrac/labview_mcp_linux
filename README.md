# LabVIEW source inspection MCP server

This MCP server lets an AI assistant search a LabVIEW source tree and
inspect evidence from `.vi`, `.ctl`, `.lvproj`, `.lvlib`, `.lvclass`, and selected
text files. It works offline after installation and indexing; LabVIEW and NI's
gRPC service are not required. The server does not modify LabVIEW source files.

## 1. Install

Get this repository by cloning it or downloading its ZIP from GitHub, and open
a terminal in the `labview_mcp_linux` directory. Install
[uv](https://docs.astral.sh/uv/getting-started/installation/) and the Codex CLI.
`uv` can download and manage a
Python 3.12 runtime automatically, so a separate Python installation is not
required. The first install downloads Python and package dependencies, including
the pinned [`pylabview`](https://github.com/mefistotelis/pylabview) revision.

```sh
uv sync --python 3.12
```

This installs the MCP server and its Python dependencies. It does not scan a
LabVIEW project.

If you prefer an installed Python 3.10 or newer instead of uv, create a virtual
environment and install this package with `python -m pip install -e .`. Run the
installed `labview-qa` command with the same arguments.

## 2. Test the MCP server

```sh
uv run labview-qa test-mcp
```

This starts the server over stdio, completes an MCP handshake, and lists its
tools. A `"status": "ok"` response confirms the MCP server works. This check
does not require a LabVIEW project or an index. It tests the server process and
MCP protocol.

## 3. Add the server to Codex

Print the absolute Python and index paths for this installation:

```sh
uv run labview-qa --index-dir .labview-index mcp-config
```

Use the printed `command` and `LABVIEW_QA_INDEX` values in `codex mcp add`.
If `codex mcp list` already shows `labview-qa`, skip registration. Linux example:

```sh
codex mcp add labview-qa --env LABVIEW_QA_INDEX=/absolute/path/to/labview_mcp_linux/.labview-index -- /absolute/path/to/labview_mcp_linux/.venv/bin/python -m labview_qa.server
```

Windows PowerShell example, using the absolute `.venv\Scripts\python.exe` and
index paths printed by `mcp-config`:

```powershell
codex mcp add labview-qa --env 'LABVIEW_QA_INDEX=C:\path\to\labview_mcp_linux\.labview-index' -- 'C:\path\to\labview_mcp_linux\.venv\Scripts\python.exe' -m labview_qa.server
```

The registration is saved in Codex's user configuration.

## 4. Test it from Codex

Run `codex mcp list` and confirm `labview-qa` is enabled. Start a **new** Codex
session so it loads the new server. In the Codex terminal UI, `/mcp` shows the
connected server. Then ask:

> Call the labview-qa `server_status` tool and report its status.

A returned `ok` confirms Codex actually called the MCP server. This test needs
no LabVIEW project or index.

## 5. Use it with a LabVIEW project

Give Codex the path to the project directory or its `.lvproj` file. For example:

> Open the LabVIEW project at `/path/to/LabVIEW/MyProject.lvproj` and find where the C37
> data frame is decoded. Use the labview-qa MCP tools and cite source paths.

On Windows, use a path such as `C:\LabVIEW\MyProject\MyProject.lvproj`. Codex calls
`open_project` with that path. The server creates a cached index and
converts VIs to AIXML in the background. Codex checks `project_status` until
the project is ready, then uses the inspection tools. The first preparation can
take several minutes; later requests reuse the cache. To inspect another
project, give Codex its path. To pick up source changes, ask Codex to reopen
the project with `refresh=true`.

The cache stays under `.labview-index/projects/` and does not change LabVIEW
source files. The first project requires network access to download the pinned
[`Zuehlke/labview-mcp`](https://github.com/Zuehlke/labview-mcp) reader into
`.reader`. Git is used when available; the server can download the reader as an
archive without Git. `open_project` writes only to the local cache, so Codex may ask
for approval when you first use it. The read-only tools are `server_status`,
`project_status`, `project_overview`, `search_project`, `inspect_source`,
`find_evidence`, `inspect_diagram`, and `read_diagram_lines`.

If Codex says `open_project` requires approval but the approval policy is
`never`, allow this one cache-writing tool in `~/.codex/config.toml` and start a
new Codex session:

```toml
[mcp_servers.labview-qa.tools.open_project]
approval_mode = "approve"
```

## Other MCP clients

Use the JSON object printed by `mcp-config` as a stdio server entry. For clients
that expect a `mcpServers` map, put it under a name:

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

Use the paths printed by `mcp-config` in place of the Linux examples.

The server does not scan projects when it starts. It prepares a project only
after `open_project` receives a source path.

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
- Indexing is a snapshot. Ask Codex to reopen a changed project with
  `refresh=true`. The MCP server cannot compile, run, or validate a VI in
  LabVIEW.
- The pinned reader comes from an external repository. The first `open_project`
  needs network access; the Python packages also need downloading on first
  install. After moving this repository to another machine, reinstall the
  environment and build an index for the source path on that machine.
