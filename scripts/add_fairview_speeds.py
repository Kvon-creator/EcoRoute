"""Assign documented speed values to the prepared Fairview GraphML."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET

import networkx as nx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.speeds import add_edge_speeds, summarize_edge_speeds
from src.study_area import DEFAULT_GRAPH_PATH

GRAPH_PATH = ROOT / DEFAULT_GRAPH_PATH
REPORT_PATH = ROOT / "data/GIS/fairview_build_report.json"
GRAPHML_NS = "http://graphml.graphdrawing.org/xmlns"


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def add_speed_data_to_graphml(source, graph):
    text = source.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    key_names = {
        key.attrib["attr.name"]: key.attrib["id"]
        for key in root.findall(f"{{{GRAPHML_NS}}}key")
        if "attr.name" in key.attrib
    }
    used_ids = {
        key.attrib["id"]
        for key in root.findall(f"{{{GRAPHML_NS}}}key")
    }
    next_id = max(
        (int(match.group(1)) for value in used_ids
         if (match := re.fullmatch(r"d(\d+)", value))),
        default=-1,
    ) + 1
    for name, attr_type in (("speed_kph", "double"), ("speed_source", "string")):
        if name not in key_names:
            while f"d{next_id}" in used_ids:
                next_id += 1
            key_id = f"d{next_id}"
            next_id += 1
            used_ids.add(key_id)
            key_names[name] = key_id
            key_line = (
                f'  <key id="{key_id}" for="edge" '
                f'attr.name="{name}" attr.type="{attr_type}" />\n'
            )
            text = text.replace("  <graph ", key_line + "  <graph ", 1)

    speeds = {
        (str(u), str(v), str(key)): (data["speed_kph"], data["speed_source"])
        for u, v, key, data in graph.edges(keys=True, data=True)
    }
    data_keys = (key_names["speed_kph"], key_names["speed_source"])
    edge_pattern = re.compile(
        r"(?P<start><edge\b[^>]*>)(?P<body>.*?)(?P<end></edge>)",
        re.DOTALL,
    )
    updated = 0

    def replace_edge(match):
        nonlocal updated
        edge_tag = ET.fromstring(match.group("start")[:-1] + " />")
        identity = (
            edge_tag.attrib["source"],
            edge_tag.attrib["target"],
            edge_tag.attrib["id"],
        )
        try:
            speed, source_name = speeds.pop(identity)
        except KeyError as exc:
            raise ValueError(f"GraphML edge does not match assigned speed: {identity}") from exc

        body = re.sub(
            rf'\n[ \t]*<data key="(?:{re.escape(data_keys[0])}|'
            rf'{re.escape(data_keys[1])})">.*?</data>',
            "",
            match.group("body"),
        )
        trailing = re.search(r"\n(?P<indent>[ \t]*)$", body)
        if trailing is None:
            raise ValueError(f"Unexpected GraphML formatting for edge {identity}.")
        body = body[:trailing.start()]
        body += (
            f'\n      <data key="{data_keys[0]}">{speed:.17g}</data>'
            f'\n      <data key="{data_keys[1]}">{source_name}</data>'
            + trailing.group(0)
        )
        updated += 1
        return match.group("start") + body + match.group("end")

    text = edge_pattern.sub(replace_edge, text)
    if speeds:
        raise ValueError(f"{len(speeds)} graph edges were not found in GraphML.")
    if updated != graph.number_of_edges():
        raise ValueError("Not every GraphML edge received speed attributes.")
    return text


def main():
    if not GRAPH_PATH.is_file():
        raise FileNotFoundError(f"Prepared Fairview graph not found: {GRAPH_PATH}")
    if not REPORT_PATH.is_file():
        raise FileNotFoundError(f"GIS build report not found: {REPORT_PATH}")

    graph = nx.read_graphml(GRAPH_PATH, force_multigraph=True)
    counts = add_edge_speeds(graph)
    temporary_graph = GRAPH_PATH.with_name("fairview.speeds.tmp.graphml")
    try:
        temporary_graph.write_text(
            add_speed_data_to_graphml(GRAPH_PATH, graph),
            encoding="utf-8",
            newline="",
        )
        verified = nx.read_graphml(temporary_graph, force_multigraph=True)
        if (verified.number_of_nodes(), verified.number_of_edges()) != (
            graph.number_of_nodes(),
            graph.number_of_edges(),
        ):
            raise ValueError("GraphML round-trip changed the Fairview graph topology.")
        verified_counts = summarize_edge_speeds(verified)
        if verified_counts != counts:
            raise ValueError("GraphML round-trip changed speed values or provenance.")
        os.replace(temporary_graph, GRAPH_PATH)
    finally:
        temporary_graph.unlink(missing_ok=True)

    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    report["graph_sha256"] = digest(GRAPH_PATH)
    report["graph_size_bytes"] = GRAPH_PATH.stat().st_size
    report["edges_with_speed_kph"] = counts["total_edges"]
    report["speed_assignment"] = counts
    report["speed_assigned_at_utc"] = datetime.now(timezone.utc).isoformat()
    report["limitations"] = [
        item for item in report.get("limitations", [])
        if "speed" not in item.lower()
    ]
    report["limitations"].append(
        "speed_kph uses OSM posted maxspeed tags where numeric values exist and "
        "provisional road-class assumptions elsewhere; neither represents "
        "observed operating speeds."
    )
    temporary_report = REPORT_PATH.with_name("fairview_build_report.tmp.json")
    try:
        temporary_report.write_text(
            json.dumps(report, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary_report, REPORT_PATH)
    finally:
        temporary_report.unlink(missing_ok=True)

    print(json.dumps(counts, indent=2))
    print(f"Updated graph: {GRAPH_PATH}")
    print(f"Updated report: {REPORT_PATH}")


if __name__ == "__main__":
    main()
