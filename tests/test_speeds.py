import networkx as nx
import pytest

from src.speeds import (
    MPH_TO_KPH,
    ROAD_CLASS_SPEEDS_MPH,
    add_edge_speeds,
    summarize_edge_speeds,
)


def test_uses_posted_mph_and_class_estimates_for_missing_limits():
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, highway="tertiary", maxspeed="35 mph")
    graph.add_edge(2, 3, highway="residential")
    graph.add_edge(3, 4, highway="['unclassified', 'residential']")

    result = add_edge_speeds(graph)

    assert graph[1][2][0]["speed_kph"] == pytest.approx(35 * MPH_TO_KPH)
    assert graph[1][2][0]["speed_source"] == "osm_maxspeed"
    assert graph[2][3][0]["speed_kph"] == pytest.approx(
        ROAD_CLASS_SPEEDS_MPH["residential"] * MPH_TO_KPH
    )
    assert graph[2][3][0]["speed_source"] == "road_class_assumption"
    assert graph[3][4][0]["speed_kph"] == pytest.approx(
        ROAD_CLASS_SPEEDS_MPH["unclassified"] * MPH_TO_KPH
    )
    assert result["speed_source_counts"] == {
        "osm_maxspeed": 1,
        "road_class_assumption": 2,
    }
    assert "not observed operating speeds" in result["interpretation"]


def test_unqualified_numeric_maxspeed_is_kph():
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, highway="primary", maxspeed="50")

    add_edge_speeds(graph)

    assert graph[1][2][0]["speed_kph"] == 50


@pytest.mark.parametrize("maxspeed", ["signals", "35 mph;45 mph", "0 mph"])
def test_rejects_unsupported_or_invalid_posted_speed(maxspeed):
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, highway="tertiary", maxspeed=maxspeed)

    with pytest.raises(ValueError, match="maxspeed"):
        add_edge_speeds(graph)


def test_unknown_class_without_posted_speed_is_rejected():
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, highway="service")

    with pytest.raises(ValueError, match="no configured estimate"):
        add_edge_speeds(graph)


def test_speed_summary_checks_complete_assignment():
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, highway="primary", maxspeed="45 mph")
    add_edge_speeds(graph)

    assert summarize_edge_speeds(graph)["total_edges"] == 1
    del graph[1][2][0]["speed_source"]
    with pytest.raises(ValueError, match="speed_source"):
        summarize_edge_speeds(graph)
