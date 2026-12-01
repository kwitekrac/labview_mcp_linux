"""Run labview-mcp's Python VI reader on pylabview XML and assess its output."""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path

READER_COMMIT = "0a53384de1f016882f0171d6fd9246762eea50b8"
READER_REPO = "https://github.com/Zuehlke/labview-mcp.git"
NOTE = re.compile(r"<!--\s*vi2aixml:\s*(.*?)\s*-->", re.DOTALL)
XNODE_INLINE = re.compile(r'<\?lvmcp xnodeinline uid="[^"]+" frame="([^"]*)"\?>')


def _download_reader_archive(reader_dir: Path) -> None:
    """Install the pinned reader without requiring a system Git executable."""
    url = f"https://github.com/Zuehlke/labview-mcp/archive/{READER_COMMIT}.zip"
    with tempfile.TemporaryFile() as archive:
        with urllib.request.urlopen(url, timeout=120) as response:
            shutil.copyfileobj(response, archive)
        archive.seek(0)
        with zipfile.ZipFile(archive) as package:
            for member in package.infolist():
                parts = Path(member.filename).parts[1:]
                if member.is_dir() or len(parts) < 3:
                    continue
                if tuple(parts[:2]) not in {("scripts", "aixml-pylabview"),
                                            ("experiments", "pylabview")}:
                    continue
                if any(part in ("", ".", "..") for part in parts):
                    raise ValueError(f"Invalid path in reader archive: {member.filename}")
                target = reader_dir.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(member) as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
    (reader_dir / ".reader-revision").write_text(READER_COMMIT, encoding="ascii")


def setup_reader(reader_dir: Path) -> dict:
    """Install the tested, sparse, read-only AIXML reader checkout."""
    reader_dir = reader_dir.resolve()
    script = reader_dir / "scripts" / "aixml-pylabview" / "vi2aixml.py"
    revision = _reader_revision(reader_dir)
    if script.is_file() and revision == READER_COMMIT:
        return {"checkout": str(reader_dir), "revision": revision, "status": "ready"}
    if not reader_dir.exists() and shutil.which("git") is None:
        _download_reader_archive(reader_dir)
        if not script.is_file():
            raise RuntimeError(f"Reader archive is incomplete: {reader_dir}")
        return {"checkout": str(reader_dir), "revision": READER_COMMIT, "status": "installed"}
    commands = []
    if reader_dir.exists():
        if revision is None:
            raise ValueError(f"Reader directory exists but is not a Git checkout: {reader_dir}")
        status = subprocess.run(["git", "-C", str(reader_dir), "status", "--porcelain"],
                                capture_output=True, text=True, check=True)
        if status.stdout.strip():
            raise ValueError(f"Reader checkout has local changes; cannot select tested revision: {reader_dir}")
    else:
        commands.append(["git", "clone", "--depth", "1", "--filter=blob:none", "--sparse",
                         READER_REPO, str(reader_dir)])
    commands.extend([
        ["git", "-C", str(reader_dir), "sparse-checkout", "set", "scripts/aixml-pylabview", "experiments/pylabview"],
        ["git", "-C", str(reader_dir), "fetch", "--depth", "1", "origin", READER_COMMIT],
        ["git", "-C", str(reader_dir), "checkout", "--detach", READER_COMMIT],
    ])
    for command in commands:
        try:
            subprocess.run(command, check=True)
        except FileNotFoundError as error:
            raise RuntimeError("Git is required to download the AIXML reader") from error
    if not script.is_file() or _reader_revision(reader_dir) != READER_COMMIT:
        raise RuntimeError(f"Reader checkout is incomplete: {reader_dir}")
    return {"checkout": str(reader_dir), "revision": READER_COMMIT, "status": "installed"}


def _reader_revision(reader_dir: Path) -> str | None:
    marker = reader_dir / ".reader-revision"
    if marker.is_file():
        return marker.read_text(encoding="ascii").strip()
    if not (reader_dir / ".git").exists():
        return None
    try:
        result = subprocess.run(["git", "-C", str(reader_dir), "rev-parse", "HEAD"],
                                capture_output=True, text=True, check=False)
    except OSError:
        return None
    if result.returncode == 0:
        return result.stdout.strip()
    return None


def summarize_aixml(xml_file: Path, source_name: str, extracted_xml: Path) -> dict:
    """Check XML structure and report the reader's explicit omissions."""
    xml_text = xml_file.read_text(encoding="utf-8")
    root = ET.fromstring(xml_text)
    if root.tag != "VI":
        raise ValueError(f"Expected VI root, found {root.tag}")
    elements = list(root.iter())
    uids = [element.get("uid") for element in elements if element.get("uid")]
    uid_set = set(uids)
    inline_uids: set[str] = set()
    for frame in XNODE_INLINE.findall(xml_text):
        inline_root = ET.fromstring(html.unescape(frame))
        inline_uids.update(element.get("uid") for element in inline_root.iter() if element.get("uid"))
    unresolved = sorted({element.get("uid_parent", "") for element in elements
                         if element.get("uid_parent") not in (None, "root", "")
                         and element.get("uid_parent") not in uid_set})
    names = [element.get("_name", "") for element in elements if element.get("_name")]
    calls = [element.get("target", "") for element in elements if element.tag == "Call"]
    notes = [" ".join(note.split()) for note in NOTE.findall(xml_text)]
    unknown = [name for name in names if name.startswith("?")]
    identity = (root.get("_name") or "").split(":")[-1] == source_name
    counts = Counter(element.tag for element in elements if element is not root)
    structurally_valid = identity and len(uids) == len(uid_set) and not unresolved
    crosscheck = {}
    source_uids: set[str] = set()
    primitives: set[str] = set()
    for suffix in ("_BDHb.xml", "_FPHb.xml"):
        heap = extracted_xml.with_name(extracted_xml.stem + suffix)
        if not heap.is_file():
            continue
        source_root = ET.parse(heap).getroot()
        source_uids.update(element.get("uid") for element in source_root.iter() if element.get("uid"))
        if suffix == "_BDHb.xml":
            primitives = {element.get("uid") for element in source_root.iter("SL__arrayElement")
                          if element.get("class") == "prim" and element.get("uid")}
    if source_uids:
        represented = primitives & (uid_set | inline_uids)
        crosscheck = {"unmatched_source_uids": sorted(uid_set - source_uids)[:100],
                      "raw_primitive_count": len(primitives),
                      "represented_primitives": len(represented),
                      "inline_xnode_primitives": len(primitives & inline_uids),
                      "missing_primitive_uids": sorted(primitives - represented)[:100]}
    return {"structurally_valid": structurally_valid, "identity_match": identity,
            "unique_uids": len(uids) == len(uid_set), "unresolved_parents": unresolved,
            "element_counts": dict(counts), "names": list(dict.fromkeys(names))[:200],
            "calls": list(dict.fromkeys(calls))[:100], "unknown_names": list(dict.fromkeys(unknown))[:100],
            "reader_gap_count": len(notes), "reader_gaps": notes[:100],
            "source_crosscheck": crosscheck}


def convert_index(index_dir: Path, reader_dir: Path, limit: int | None = None) -> dict:
    """Convert previously extracted VIs using the external Python reader."""
    index_dir = index_dir.resolve()
    reader = reader_dir.resolve() / "scripts" / "aixml-pylabview" / "vi2aixml.py"
    if not reader.is_file():
        raise FileNotFoundError(f"VI reader missing: {reader}")
    index_file = index_dir / "index.json"
    data = json.loads(index_file.read_text(encoding="utf-8"))
    candidates = [record for record in data["records"] if record["kind"] == "vi"]
    if limit is not None:
        candidates = candidates[:limit]
    output_root = index_dir / "aixml"
    output_root.mkdir(parents=True, exist_ok=True)
    for number, record in enumerate(candidates, 1):
        record["aixml"] = None
        record["aixml_error"] = None
        record.pop("aixml_summary", None)
        if not record["extracted"]:
            record["aixml_error"] = "No extracted XML"
            continue
        source_xml = index_dir / record["extracted"]
        output = output_root / (record["path"] + ".xml")
        output.parent.mkdir(parents=True, exist_ok=True)
        try:
            result = subprocess.run([sys.executable, str(reader), str(source_xml), str(output)],
                                    cwd=reader.parent, text=True, capture_output=True,
                                    timeout=120, check=False)
            if result.returncode != 0:
                message = (result.stderr or result.stdout).strip().splitlines()
                record["aixml_error"] = message[-1][:500] if message else f"Reader exited {result.returncode}"
            elif not output.is_file():
                record["aixml_error"] = "Reader did not create an output file"
            else:
                record["aixml_summary"] = summarize_aixml(output, Path(record["path"]).name, source_xml)
                record["aixml"] = output.relative_to(index_dir).as_posix()
        except (OSError, ET.ParseError, ValueError, subprocess.TimeoutExpired) as error:
            record["aixml_error"] = str(error)[:500]
        if number % 50 == 0:
            print(f"Converted {number}/{len(candidates)} VIs", file=sys.stderr)
    data["aixml_reader"] = {"repository": READER_REPO, "tested_commit": READER_COMMIT,
                            "revision": _reader_revision(reader_dir),
                            "checkout": str(reader_dir.resolve())}
    index_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return aixml_overview(data)


def validate_index(index_dir: Path) -> dict:
    """Recheck saved AIXML against its source heaps without running the reader."""
    index_dir = index_dir.resolve()
    index_file = index_dir / "index.json"
    data = json.loads(index_file.read_text(encoding="utf-8"))
    if data.get("aixml_reader", {}).get("checkout"):
        data["aixml_reader"]["revision"] = _reader_revision(Path(data["aixml_reader"]["checkout"]))
    for record in data["records"]:
        if not record.get("aixml"):
            continue
        output = index_dir / record["aixml"]
        source_xml = index_dir / record["extracted"]
        try:
            record["aixml_summary"] = summarize_aixml(output, Path(record["path"]).name, source_xml)
        except (OSError, ET.ParseError, ValueError) as error:
            record["aixml_error"] = f"Validation failed: {error}"
            record["aixml"] = None
            record.pop("aixml_summary", None)
    index_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return aixml_overview(data)


def aixml_overview(index: dict) -> dict:
    records = [record for record in index["records"] if record["kind"] == "vi"]
    converted = [record for record in records if record.get("aixml")]
    summaries = [record["aixml_summary"] for record in converted]
    return {"vis": len(records), "converted": len(converted),
            "structurally_valid": sum(summary["structurally_valid"] for summary in summaries),
            "with_unmatched_source_uids": sum(bool(summary["source_crosscheck"].get(
                "unmatched_source_uids")) for summary in summaries),
            "raw_primitives": sum(summary["source_crosscheck"].get("raw_primitive_count", 0)
                                  for summary in summaries),
            "represented_primitives": sum(summary["source_crosscheck"].get("represented_primitives", 0)
                                          for summary in summaries),
            "with_missing_primitives": [record["path"] for record in converted if record[
                "aixml_summary"]["source_crosscheck"].get("missing_primitive_uids")],
            "with_reader_gaps": sum(summary["reader_gap_count"] > 0 for summary in summaries),
            "with_unknown_names": [record["path"] for record in converted if record[
                "aixml_summary"]["unknown_names"]],
            "conversion_failures": [{"path": record["path"], "error": record["aixml_error"]}
                                    for record in records if record.get("aixml_error")],
            "reader": index.get("aixml_reader")}


def diagram(index: dict, path: str) -> dict:
    record = next((item for item in index["records"] if item["path"] == path), None)
    if record is None:
        raise ValueError(f"Path is not in index: {path}")
    if record["kind"] != "vi":
        raise ValueError(f"Path is not a VI: {path}")
    if not record.get("aixml"):
        return {"path": path, "error": record.get("aixml_error") or "AIXML conversion has not run"}
    return {"path": path, "aixml_file": str(Path(index["_index_dir"]) / record["aixml"]),
            **record["aixml_summary"]}


def diagram_lines(index: dict, path: str, start: int = 1, count: int = 60) -> list[dict]:
    info = diagram(index, path)
    if "aixml_file" not in info:
        return [info]
    file = Path(info["aixml_file"])
    lines = file.read_text(encoding="utf-8").splitlines()
    start = max(1, start)
    count = max(1, min(count, 100))
    return [{"file": str(file), "line": number, "text": lines[number - 1]}
            for number in range(start, min(start + count, len(lines) + 1))]
