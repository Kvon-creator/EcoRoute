import networkx as nx
import numpy as np

from scripts.run_sensitivity_analysis import (
    Scenario,
    evaluate_scenario,
    scenarios,
)


def _small_graph():
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, key="direct", length=1000, grade=0.08, highway="residential")
    graph.add_edge(1, 3, key="a", length=600, grade=0.01, highway="residential")
    graph.add_edge(3, 2, key="b", length=600, grade=0.01, highway="residential")
    return graph


def test_scenario_set_contains_three_one_factor_ranges():
    values = scenarios()

    assert len(values) == 9
    assert [scenario.mass_kg for scenario in values[:3]] == [2400, 3000, 3600]
    assert [scenario.speed_scale for scenario in values[3:6]] == [0.9, 1.0, 1.1]
    assert [scenario.drivetrain_efficiency for scenario in values[6:]] == [
        0.20, 0.25, 0.30,
    ]


def test_evaluate_scenario_reports_surrogate_route_regret_against_simulator():
    rng = np.random.default_rng(42)
    training = np.column_stack((
        rng.uniform(15, 90, 300),
        rng.uniform(-0.25, 0.25, 300),
    ))
    holdout = np.column_stack((
        rng.uniform(15, 90, 100),
        rng.uniform(-0.25, 0.25, 100),
    ))

    summary, trips = evaluate_scenario(
        _small_graph(),
        [(1, 2)],
        Scenario("nominal", "baseline", "nominal"),
        training,
        holdout,
    )

    assert summary["trip_count"] == 1
    assert 0 <= summary["route_agreement_percent"] <= 100
    assert summary["holdout_rmse_liters_per_km"] >= 0
    assert len(trips) == 1
    assert trips[0]["route_agreement"] in (True, False)
    assert trips[0]["model_route_regret_liters"] >= -1e-10
