from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import chain

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_array

from planning.forecast import DAY
from planning.schemas import PlanningInput, Shipment, Trip


class OptimizationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Offer:
    shipment: Shipment
    trip: Trip
    limit_kg: int


def compatible(shipment: Shipment, trip: Trip) -> bool:
    return (
        trip.origin in (shipment.origin, shipment.replacement_origin)
        and trip.destination == shipment.destination
        and shipment.cargo_type in trip.cargo_types
        and trip.departs_on >= shipment.ready_on
    )


def optimize(
    plan: PlanningInput, trip_limits: dict[str, int], deadlines: dict[str, date], *, approved_only: bool = False,
) -> dict[tuple[str, str], int]:
    offers = []
    for shipment in plan.shipments:
        approved = {row.trip_id: row.mass_kg for row in shipment.approved_plan}
        for trip in plan.trips:
            limit = min(shipment.editable_kg, trip_limits[trip.id])
            if approved_only:
                limit = min(limit, approved.get(trip.id, 0))
            if limit > 0 and compatible(shipment, trip):
                offers.append(Offer(shipment, trip, limit))
    if not offers:
        return {}

    by_shipment = defaultdict(list)
    by_trip = defaultdict(list)
    handling = defaultdict(list)
    for index, offer in enumerate(offers):
        by_shipment[offer.shipment.id].append(index)
        by_trip[offer.trip.id].append(index)
        for handling_id in offer.trip.handling_ids:
            handling[handling_id].append(index)

    trips = {offer.trip.id: offer.trip for offer in offers}
    trip_index = {ident: index for index, ident in enumerate(trips, len(offers))}
    size = len(offers) + len(trips)
    limits = [offer.limit_kg for offer in offers] + [1] * len(trips)
    rows = []
    lower, upper = [], []

    def constraint(coefficients: dict[int, int], high: int, low: float = -np.inf):
        rows.append(coefficients)
        lower.append(low)
        upper.append(high)

    for shipment in plan.shipments:
        constraint(dict.fromkeys(by_shipment[shipment.id], 1), shipment.editable_kg)
    vehicle_days = defaultdict(list)
    for ident, trip in trips.items():
        active = trip_index[ident]
        load = dict.fromkeys(by_trip[ident], 1)
        constraint(load | {active: -trip_limits[ident]}, 0)
        constraint(dict.fromkeys(load, -1) | {active: 1}, 0)
        for offset in range((trip.arrives_on - trip.departs_on).days + 1):
            for vehicle in trip.vehicles:
                vehicle_days[vehicle, trip.departs_on + offset * DAY].append(active)
    for active_trips in vehicle_days.values():
        if len(active_trips) > 1:
            constraint(dict.fromkeys(active_trips, 1), 1)
    for capacity in plan.handling:
        constraint(dict.fromkeys(handling[capacity.id], 1), capacity.capacity_kg)

    def coefficients(pairs) -> np.ndarray:
        objective = np.zeros(size)
        for index, value in pairs:
            objective[index] = value
        return objective

    def late_days(offer: Offer) -> int:
        return max(0, (offer.trip.arrives_on - deadlines[offer.shipment.id]).days)

    objectives = []
    for on_time_only in (True, False):
        for priority in (1, 2):
            objectives.append(coefficients(
                (index, -1) for index, offer in enumerate(offers)
                if offer.shipment.priority == priority and (not on_time_only or late_days(offer) == 0)
            ))
    objectives.extend([
        coefficients((index, -1) for index, offer in enumerate(offers)
                     if offer.shipment.priority == 3 and late_days(offer) == 0),
        coefficients((index, -1) for index in range(len(offers))),
        coefficients(chain(
            ((index, offer.trip.cost.per_kg_rub) for index, offer in enumerate(offers)),
            ((trip_index[trip.id], trip.cost.fixed_rub) for trip in trips.values()),
        )),
        coefficients((index, late_days(offer)) for index, offer in enumerate(offers)),
    ])
    bounds = Bounds(np.zeros(size), limits)
    solution = None
    for objective in objectives:
        if not objective.any():
            continue
        entries = [(i, j, v) for i, row in enumerate(rows) for j, v in row.items()]
        row_ids, col_ids, values = zip(*entries)
        matrix = coo_array((values, (row_ids, col_ids)), shape=(len(rows), size)).tocsc()
        result = milp(
            objective, integrality=np.ones(size), bounds=bounds,
            constraints=LinearConstraint(matrix, lower, upper),
            options={"time_limit": 5.0, "mip_rel_gap": 0.0},
        )
        if not result.success:
            raise OptimizationError(f"Unable to prove an optimum: {result.message}")
        solution = np.rint(result.x).astype(np.int64)
        optimum = int(objective @ solution)
        constraint({int(index): int(objective[index]) for index in np.flatnonzero(objective)}, optimum, optimum)

    return {
        (offer.shipment.id, offer.trip.id): int(solution[index])
        for index, offer in enumerate(offers) if solution[index] > 0
    }
