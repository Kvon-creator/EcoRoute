import math

import networkx as nx
import pytest

from src.fuel_simulation import (
    AIR_DENSITY_KG_PER_M3,
    DIESEL_LHV_J_PER_L,
    GRAVITY_M_PER_S2,
    VehicleProfile,
    simulate_edge_fuel,
)


@pytest.fixture
def profile():
    return VehicleProfile.from_mapping(
        {
            "profile_id": "test-van",
            "description": "Test-only profile",
            "approval_status": "test",
            "mass_kg": 3000,
            "rolling_resistance_coefficient": 0.012,
            "drag_area_m2": 3.5,
            "engine_efficiency": 0.3,
            "drivetrain_efficiency": 0.9,
            "parameter_notes": {"mass_kg": "test value"},
        }
    )


def test_flat_edge_uses_road_load_equation_and_liters(profile):
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, key="a", length=1000, speed_kph=36, grade=0)

    result = simulate_edge_fuel(graph, profile)
    attrs = result[1][2]["a"]
    speed_mps = 10
    force = (
        0.012 * 3000 * GRAVITY_M_PER_S2
        + 0.5 * AIR_DENSITY_KG_PER_M3 * 3.5 * speed_mps**2
    )
    expected = force * 1000 / (0.3 * 0.9 * DIESEL_LHV_J_PER_L)

    assert attrs["fuel_liters"] == pytest.approx(expected)
    assert attrs["simulated_fuel_l_per_km"] == pytest.approx(expected)
    assert attrs["fuel_source"] == "illustrative_simulation"
    assert graph[1][2]["a"].get("fuel_liters") is None


def test_uphill_uses_more_fuel_than_flat_and_downhill_is_nonnegative(profile):
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, length=1000, speed_kph=30, grade=0)
    graph.add_edge(2, 3, length=1000, speed_kph=30, grade=0.05)
    graph.add_edge(3, 4, length=1000, speed_kph=30, grade=-0.5)

    result = simulate_edge_fuel(graph, profile)

    assert result[2][3][0]["fuel_liters"] > result[1][2][0]["fuel_liters"]
    assert result[3][4][0]["fuel_liters"] == 0


def test_higher_speed_increases_aerodynamic_fuel(profile):
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, key="slow", length=1000, speed_kph=20, grade=0)
    graph.add_edge(2, 3, key="fast", length=1000, speed_kph=40, grade=0)

    result = simulate_edge_fuel(graph, profile)

    assert result[2][3]["fast"]["fuel_liters"] > result[1][2]["slow"]["fuel_liters"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("mass_kg", 0),
        ("mass_kg", float("nan")),
        ("rolling_resistance_coefficient", -0.1),
        ("drag_area_m2", float("inf")),
        ("engine_efficiency", 1.1),
        ("drivetrain_efficiency", True),
    ],
)
def test_invalid_profile_parameters_are_rejected(field, value):
    config = {
        "profile_id": "test",
        "description": "test",
        "approval_status": "test",
        "mass_kg": 3000,
        "rolling_resistance_coefficient": 0.01,
        "drag_area_m2": 3,
        "engine_efficiency": 0.3,
        "drivetrain_efficiency": 0.9,
        "parameter_notes": {"all": "test"},
    }
    config[field] = value

    with pytest.raises(ValueError, match=field):
        VehicleProfile.from_mapping(config)


@pytest.mark.parametrize(
    "attribute,value",
    [
        ("length", 0),
        ("speed_kph", float("nan")),
        ("grade", float("inf")),
        ("speed_kph", None),
    ],
)
def test_invalid_edge_inputs_are_rejected(profile, attribute, value):
    graph = nx.MultiDiGraph()
    attributes = {"length": 100, "speed_kph": 30, "grade": 0}
    attributes[attribute] = value
    graph.add_edge(1, 2, **attributes)

    with pytest.raises(ValueError, match=attribute):
        simulate_edge_fuel(graph, profile)


def test_non_directed_multigraph_is_rejected(profile):
    with pytest.raises(TypeError, match="directed MultiDiGraph"):
        simulate_edge_fuel(nx.DiGraph(), profile)
