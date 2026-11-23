"""Assign transparent posted-limit and road-class speed estimates."""

import ast
from collections import Counter, defaultdict
import math
import re

import networkx as nx

MPH_TO_KPH = 1.609344
ROAD_CLASS_SPEEDS_MPH = {
    "primary": 55.0,
    "tertiary": 35.0,
    "residential": 25.0,
    "unclassified": 30.0,
    "living_street": 10.0,
}
SPEED_PROFILE_ID = "fairview-provisional-road-class-v1"
_NUMERIC_SPEED = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kph)?\s*$", re.IGNORECASE)


def _tag_values(value, name):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    if not isinstance(value, str):
        return [value]
    text = value.strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = ast.literal_eval(text)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"Invalid {name} tag: {value!r}") from exc
        if not isinstance(parsed, (list, tuple)):
            raise ValueError(f"Invalid {name} tag: {value!r}")
        return list(parsed)
    return [text]


def _highway_class(value, edge):
    values = _tag_values(value, "highway")
    if not values or not isinstance(values[0], str):
        raise ValueError(f"Edge {edge} has no usable highway class.")
    return values[0]


def _posted_speed_kph(value, edge):
    values = _tag_values(value, "maxspeed")
    speeds = []
    for item in values:
        match = _NUMERIC_SPEED.fullmatch(str(item))
        if match is None:
            raise ValueError(f"Edge {edge} has unsupported maxspeed tag {item!r}.")
        speed = float(match.group(1))
        unit = (match.group(2) or "km/h").lower()
        if unit == "mph":
            speed *= MPH_TO_KPH
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError(f"Edge {edge} has invalid maxspeed tag {item!r}.")
        speeds.append(speed)
    if not speeds:
        return None
    return sum(speeds) / len(speeds)


def add_edge_speeds(graph):
    """Set `speed_kph` and provenance on every edge; return assignment counts."""
    if not isinstance(graph, nx.MultiDiGraph):
        raise TypeError("Speed assignment requires a directed MultiDiGraph.")

    source_counts = Counter()
    class_counts = defaultdict(Counter)
    speeds = []

    for u, v, key, data in graph.edges(keys=True, data=True):
        edge = (u, v, key)
        highway = _highway_class(data.get("highway"), edge)
        speed = _posted_speed_kph(data.get("maxspeed"), edge)
        if speed is None:
            try:
                speed = ROAD_CLASS_SPEEDS_MPH[highway] * MPH_TO_KPH
            except KeyError as exc:
                raise ValueError(
                    f"Edge {edge} has no posted speed and highway class "
                    f"{highway!r} has no configured estimate."
                ) from exc
            source = "road_class_assumption"
        else:
            source = "osm_maxspeed"

        data["speed_kph"] = speed
        data["speed_source"] = source
        source_counts[source] += 1
        class_counts[highway][source] += 1
        speeds.append(speed)

    if not speeds:
        raise ValueError("Cannot assign speeds to a graph with no edges.")

    return {
        "profile_id": SPEED_PROFILE_ID,
        "total_edges": len(speeds),
        "speed_source_counts": dict(sorted(source_counts.items())),
        "by_highway_class": {
            highway: {
                "edge_count": sum(counts.values()),
                "osm_maxspeed_edges": counts["osm_maxspeed"],
                "road_class_assumption_edges": counts["road_class_assumption"],
            }
            for highway, counts in sorted(class_counts.items())
        },
        "speed_kph_range": [min(speeds), max(speeds)],
        "road_class_defaults_mph": dict(ROAD_CLASS_SPEEDS_MPH),
        "multiple_maxspeed_tags": "Arithmetic mean after converting each numeric tag to km/h.",
        "composite_highway_tags": "Use the first highway value, consistent with OSMnx.",
        "interpretation": "Posted limits and provisional class assumptions, not observed operating speeds.",
    }


def summarize_edge_speeds(graph):
    """Validate assigned speeds and summarize their provenance."""
    source_counts = Counter()
    class_counts = defaultdict(Counter)
    speeds = []

    for u, v, key, data in graph.edges(keys=True, data=True):
        edge = (u, v, key)
        speed = data.get("speed_kph")
        source = data.get("speed_source")
        if isinstance(speed, bool) or not isinstance(speed, (int, float)):
            raise ValueError(f"Edge {edge} has no numeric speed_kph.")
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError(f"Edge {edge} has invalid speed_kph.")
        if source not in {"osm_maxspeed", "road_class_assumption"}:
            raise ValueError(f"Edge {edge} has invalid speed_source.")
        highway = _highway_class(data.get("highway"), edge)
        speeds.append(float(speed))
        source_counts[source] += 1
        class_counts[highway][source] += 1

    if not speeds:
        raise ValueError("Cannot summarize speeds on a graph with no edges.")

    return {
        "profile_id": SPEED_PROFILE_ID,
        "total_edges": len(speeds),
        "speed_source_counts": dict(sorted(source_counts.items())),
        "by_highway_class": {
            highway: {
                "edge_count": sum(counts.values()),
                "osm_maxspeed_edges": counts["osm_maxspeed"],
                "road_class_assumption_edges": counts["road_class_assumption"],
            }
            for highway, counts in sorted(class_counts.items())
        },
        "speed_kph_range": [min(speeds), max(speeds)],
        "road_class_defaults_mph": dict(ROAD_CLASS_SPEEDS_MPH),
        "multiple_maxspeed_tags": "Arithmetic mean after converting each numeric tag to km/h.",
        "composite_highway_tags": "Use the first highway value, consistent with OSMnx.",
        "interpretation": "Posted limits and provisional class assumptions, not observed operating speeds.",
    }
