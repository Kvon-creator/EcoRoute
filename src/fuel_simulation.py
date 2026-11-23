"""Illustrative steady-speed road-load fuel simulation."""

from dataclasses import dataclass
import math
from numbers import Real
from typing import Any, Mapping

import networkx as nx

GRAVITY_M_PER_S2 = 9.80665
AIR_DENSITY_KG_PER_M3 = 1.225
DIESEL_LHV_J_PER_L = 128_488 * 1055.05585262 / 3.785411784
SIMULATION_ID = "steady-speed-road-load-v1"


@dataclass(frozen=True)
class VehicleProfile:
    """Fixed parameters for an explicitly provisional van profile."""

    profile_id: str
    description: str
    mass_kg: float
    rolling_resistance_coefficient: float
    drag_area_m2: float
    engine_efficiency: float
    drivetrain_efficiency: float
    approval_status: str
    parameter_notes: Mapping[str, str]

    def __post_init__(self):
        for field in (
            "mass_kg",
            "rolling_resistance_coefficient",
            "drag_area_m2",
            "engine_efficiency",
            "drivetrain_efficiency",
        ):
            value = getattr(self, field)
            if (
                isinstance(value, bool)
                or not isinstance(value, Real)
                or not math.isfinite(float(value))
                or value <= 0
            ):
                raise ValueError(f"Vehicle profile {field} must be finite and positive.")
        for field in ("engine_efficiency", "drivetrain_efficiency"):
            if getattr(self, field) > 1:
                raise ValueError(f"Vehicle profile {field} must be at most 1.")

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "VehicleProfile":
        required = {
            "profile_id",
            "description",
            "mass_kg",
            "rolling_resistance_coefficient",
            "drag_area_m2",
            "engine_efficiency",
            "drivetrain_efficiency",
            "approval_status",
            "parameter_notes",
        }
        missing = required - data.keys()
        if missing:
            raise ValueError(f"Vehicle profile is missing: {', '.join(sorted(missing))}.")

        numeric_fields = (
            "mass_kg",
            "rolling_resistance_coefficient",
            "drag_area_m2",
            "engine_efficiency",
            "drivetrain_efficiency",
        )
        values = {}
        for field in numeric_fields:
            value = data[field]
            if isinstance(value, bool) or not isinstance(value, Real):
                raise ValueError(f"Vehicle profile {field} must be a finite number.")
            value = float(value)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"Vehicle profile {field} must be finite and positive.")
            values[field] = value
        for field in ("engine_efficiency", "drivetrain_efficiency"):
            if values[field] > 1:
                raise ValueError(f"Vehicle profile {field} must be at most 1.")

        for field in ("profile_id", "description", "approval_status"):
            if not isinstance(data[field], str) or not data[field].strip():
                raise ValueError(f"Vehicle profile {field} must be a non-empty string.")
        if not isinstance(data["parameter_notes"], Mapping):
            raise ValueError("Vehicle profile parameter_notes must be an object.")
        if any(not isinstance(note, str) or not note.strip()
               for note in data["parameter_notes"].values()):
            raise ValueError("Every vehicle parameter needs a non-empty note.")

        return cls(
            profile_id=data["profile_id"],
            description=data["description"],
            approval_status=data["approval_status"],
            parameter_notes=dict(data["parameter_notes"]),
            **values,
        )


def _number(value: object, field: str, edge: tuple[object, object, object]) -> float:
    if isinstance(value, bool):
        raise ValueError(f"Edge {edge!r}: {field} must be a finite number.")
    if isinstance(value, Real):
        result = float(value)
    elif isinstance(value, str):
        try:
            result = float(value)
        except ValueError as exc:
            raise ValueError(f"Edge {edge!r}: {field} must be a finite number.") from exc
    else:
        raise ValueError(f"Edge {edge!r}: {field} must be a finite number.")
    if not math.isfinite(result):
        raise ValueError(f"Edge {edge!r}: {field} must be a finite number.")
    return result


def _positive_number(value: object, field: str, edge: tuple[object, object, object]) -> float:
    result = _number(value, field, edge)
    if result <= 0:
        raise ValueError(f"Edge {edge!r}: {field} must be finite and positive.")
    return result


def simulate_edge_fuel(
    graph: nx.MultiDiGraph,
    profile: VehicleProfile,
) -> nx.MultiDiGraph:
    """Return a copy with simulated liters per edge; never modify the input.

    Each edge is treated as constant-speed, steady-state travel. Negative wheel
    work is clipped to zero; idling, acceleration, regenerative braking,
    accessories, and traffic are not modeled.
    """
    if not isinstance(graph, nx.MultiDiGraph):
        raise TypeError("Fuel simulation requires a directed MultiDiGraph.")

    result = graph.copy()
    for u, v, key, attributes in result.edges(keys=True, data=True):
        edge = (u, v, key)
        length_m = _positive_number(attributes.get("length"), "length", edge)
        speed_kph = _positive_number(attributes.get("speed_kph"), "speed_kph", edge)
        grade = _number(attributes.get("grade"), "grade", edge)

        speed_m_per_s = speed_kph / 3.6
        grade_angle = math.atan(grade)
        rolling_force_n = (
            profile.rolling_resistance_coefficient
            * profile.mass_kg
            * GRAVITY_M_PER_S2
            * math.cos(grade_angle)
        )
        grade_force_n = profile.mass_kg * GRAVITY_M_PER_S2 * math.sin(grade_angle)
        aerodynamic_force_n = (
            0.5 * AIR_DENSITY_KG_PER_M3 * profile.drag_area_m2 * speed_m_per_s**2
        )
        wheel_energy_j = max(
            0.0,
            (rolling_force_n + grade_force_n + aerodynamic_force_n) * length_m,
        )
        fuel_liters = wheel_energy_j / (
            profile.engine_efficiency
            * profile.drivetrain_efficiency
            * DIESEL_LHV_J_PER_L
        )

        attributes["fuel_liters"] = fuel_liters
        attributes["fuel_source"] = "illustrative_simulation"
        attributes["fuel_simulation_id"] = SIMULATION_ID
        attributes["simulated_fuel_l_per_km"] = fuel_liters / (length_m / 1000)

    return result
