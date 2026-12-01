"""Extract, index, and retrieve evidence from a LabVIEW source tree."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

RSRC_SUFFIXES = {".vi", ".ctl"}
TEXT_SUFFIXES = {".lvproj", ".lvclass", ".lvlib", ".toml", ".csv", ".c", ".txt"}
TOKEN = re.compile(r"[a-z0-9]+")


def _unique(values: list[str], limit: int = 200) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))[:limit]


def _xml_evidence(xml_file: Path) -> tuple[list[str], list[str], dict[str, int]]:
    root = ET.parse(xml_file).getroot()
    references: list[str] = []
    labels: list[str] = []
    nodes: Counter[str] = Counter()
    if root.tag == "RSRC":
        for link in root.findall("./LIvi/Section/LVIN/*"):
            name = link.find("./LinkSaveQualName/String[last()]")
            if name is not None and name.text:
                references.append(name.text.strip())
        for child in xml_file.parent.glob(f"{xml_file.stem}_*.xml"):
            diagram = ET.parse(child).getroot()
            for element in diagram.iter():
                if element.tag == "SL__arrayElement":
                    node = element.get("class")
                    if node:
                        nodes[node] += 1
                if element.tag == "text" and element.text:
                    value = element.text.strip().strip('"').strip()
                    if value and not value.startswith("&#x"):
                        labels.append(value)
    else:
        for element in root.iter():
            if element.tag == "Item" and element.get("Name"):
                labels.append(element.get("Name", ""))
            if element.tag == "Item" and element.get("URL"):
                references.append(element.get("URL", ""))
    return _unique(references), _unique(labels), dict(nodes.most_common(40))


def _record(source: Path, path: Path, extraction: Path) -> dict:
    relative = path.relative_to(source).as_posix()
    record = {"path": relative, "kind": path.suffix.lower().lstrip("."), "references": [],
              "labels": [], "nodes": {}, "warnings": [], "extracted": None}
    if path.suffix.lower() in RSRC_SUFFIXES:
        target_dir = extraction / Path(relative).parent / path.name
        target_dir.mkdir(parents=True, exist_ok=True)
        xml_file = target_dir / f"{path.stem}.xml"
        result = subprocess.run(
            [sys.executable, "-m", "pylabview.readRSRC", "-x", "-i", str(path), "-m", str(xml_file)],
            cwd=target_dir, text=True, capture_output=True, timeout=120, check=False,
        )
        record["warnings"] = result.stderr.strip().splitlines()[-8:]
        if result.returncode != 0:
            record["warnings"].append(f"Extractor exited with status {result.returncode}")
        if xml_file.exists():
            record["extracted"] = xml_file.relative_to(extraction.parent).as_posix()
            try:
                record["references"], record["labels"], record["nodes"] = _xml_evidence(xml_file)
            except ET.ParseError as error:
                record["warnings"].append(f"Extracted XML could not be parsed: {error}")
    elif path.suffix.lower() in {".lvproj", ".lvclass", ".lvlib"}:
        record["references"], record["labels"], _ = _xml_evidence(path)
    else:
        content = path.read_text(encoding="utf-8", errors="replace")
        record["labels"] = _unique([line.strip()[:240] for line in content.splitlines()
                                      if line.strip() and not line.lstrip().startswith("#")], 150)
    return record


def build_index(source: Path, index_dir: Path, limit: int | None = None) -> dict:
    source = source.resolve()
    index_dir = index_dir.resolve()
    if not source.is_dir():
        raise ValueError(f"Source directory does not exist: {source}")
    if index_dir == source or source in index_dir.parents:
        raise ValueError("Index directory must be outside the source tree")
    extraction = index_dir / "extracted"
    extraction.mkdir(parents=True, exist_ok=True)
    paths = sorted(path for path in source.rglob("*") if path.is_file()
                   and path.suffix.lower() in RSRC_SUFFIXES | TEXT_SUFFIXES)
    if limit is not None:
        paths = paths[:limit]
    records = []
    for number, path in enumerate(paths, 1):
        try:
            records.append(_record(source, path, extraction))
        except (ET.ParseError, OSError, subprocess.TimeoutExpired, ValueError) as error:
            records.append({"path": path.relative_to(source).as_posix(), "kind": path.suffix.lower().lstrip("."),
                            "references": [], "labels": [], "nodes": {}, "warnings": [str(error)], "extracted": None})
        if number % 50 == 0:
            print(f"Indexed {number}/{len(paths)} files", file=sys.stderr)
    result = {"source": str(source), "records": records}
    (index_dir / "index.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def load_index(index_dir: Path) -> dict:
    index_file = index_dir / "index.json"
    if not index_file.exists():
        raise FileNotFoundError(f"Index missing: {index_file}. Run 'labview-qa index' first.")
    data = json.loads(index_file.read_text(encoding="utf-8"))
    data["_index_dir"] = str(index_dir.resolve())
    return data


def overview(index: dict) -> dict:
    records = index["records"]
    failed = [record["path"] for record in records
              if record["kind"] in {"vi", "ctl"} and record["extracted"] is None]
    result = {"source": index["source"], "files": len(records),
            "by_kind": dict(Counter(record["kind"] for record in records)),
            "extracted": sum(record["extracted"] is not None for record in records),
            "with_warnings": sum(bool(record["warnings"]) for record in records),
            "without_extracted_xml": failed,
            "unparseable_extracted_xml": [record["path"] for record in records if any(
                "Extracted XML could not be parsed" in warning for warning in record["warnings"])],
            "projects": [record["path"] for record in records if record["kind"] == "lvproj"]}
    if "aixml_reader" in index:
        from .aixml import aixml_overview
        result["aixml"] = aixml_overview(index)
    return result


def search(index: dict, query: str, limit: int = 10) -> list[dict]:
    terms = set(TOKEN.findall(query.lower()))
    if not terms:
        return []
    ranked = []
    for record in index["records"]:
        path_tokens = set(TOKEN.findall(record["path"].lower()))
        ref_tokens = set(TOKEN.findall(" ".join(record["references"]).lower()))
        label_tokens = set(TOKEN.findall(" ".join(record["labels"]).lower()))
        node_tokens = set(TOKEN.findall(" ".join(record["nodes"]).lower()))
        aixml = record.get("aixml_summary") or {}
        diagram_tokens = set(TOKEN.findall(" ".join(aixml.get("names", []) + aixml.get("calls", [])).lower()))
        score = 5 * len(terms & path_tokens) + 3 * len(terms & ref_tokens)
        score += 2 * len(terms & label_tokens) + len(terms & node_tokens)
        score += 2 * len(terms & diagram_tokens)
        if score:
            matched = [value for value in record["labels"] + record["references"]
                       if terms & set(TOKEN.findall(value.lower()))]
            matched.extend(value for value in aixml.get("names", []) + aixml.get("calls", [])
                           if terms & set(TOKEN.findall(value.lower())))
            ranked.append((score, {"path": record["path"], "score": score,
                                   "evidence": _unique(matched, 6), "warnings": record["warnings"][:2],
                                   "aixml_reader_gaps": aixml.get("reader_gap_count"),
                                   "aixml_missing_primitives": len(aixml.get("source_crosscheck", {}).get(
                                       "missing_primitive_uids", []))}))
    ranked.sort(key=lambda item: (-item[0], item[1]["path"]))
    return [item[1] for item in ranked[:max(1, min(limit, 50))]]


def inspect(index: dict, path: str) -> dict:
    matches = [record for record in index["records"] if record["path"] == path]
    if not matches:
        raise ValueError(f"Path is not in index: {path}")
    record = matches[0].copy()
    record["source_file"] = str(Path(index["source"]) / path)
    if record["extracted"] and "_index_dir" in index:
        record["extracted"] = str(Path(index["_index_dir"]) / record["extracted"])
    return record


def search_evidence(index: dict, path: str, term: str, limit: int = 15) -> list[dict]:
    """Find source lines in extracted XML or a text project/config file."""
    if not term.strip() or len(term) > 100:
        raise ValueError("Search term must contain 1 to 100 characters")
    record = inspect(index, path)
    if record["extracted"]:
        main = Path(record["extracted"])
        files = [main, *sorted(main.parent.glob(f"{main.stem}_*.xml"))]
    elif record["kind"] in {suffix.lstrip(".") for suffix in TEXT_SUFFIXES}:
        files = [Path(record["source_file"])]
    else:
        files = []
    results: list[dict] = []
    for file in files:
        with file.open(encoding="utf-8", errors="replace") as stream:
            for number, line in enumerate(stream, 1):
                if term.casefold() in line.casefold():
                    results.append({"file": str(file), "line": number, "text": line.strip()[:500]})
                    if len(results) >= max(1, min(limit, 50)):
                        return results
    return results
