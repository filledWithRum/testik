from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from planning.forecast import DAY
from planning.navigation import build_forecast, load_limit, screening_windows
from planning.optimizer import optimize
from planning.schemas import PlanningInput, Policy, Shipment, Stock, Trip


@dataclass(frozen=True)
class Delivery:
    shipment_id: str
    mass_kg: int
    arrives_on: date
    cost_rub: int
    mode: str | None = None


def fixed_deliveries(plan: PlanningInput) -> list[Delivery]:
    return [
        Delivery(shipment.id, row.mass_kg, row.arrives_on, 0)
        for shipment in plan.shipments for row in shipment.fixed_arrivals
    ]


def simulate_stock(plan: PlanningInput, stock: Stock, deliveries: list[Delivery]) -> dict:
    relevant = {row.id for row in plan.shipments
                if (row.destination, row.cargo_type) == (stock.destination, stock.cargo_type)}
    receipts = defaultdict(int)
    for delivery in deliveries:
        if delivery.shipment_id in relevant:
            receipts[delivery.arrives_on] += delivery.mass_kg
    balance = stock.balance_kg + receipts[plan.as_of]
    shortage = 0
    days_short = 0
    first = None
    for offset in range(1, (stock.until - plan.as_of).days + 1):
        on = plan.as_of + offset * DAY
        balance += receipts[on] - stock.demand_per_day_kg
        if balance < 0:
            days_short += 1
            shortage -= balance
            first = first or on
            balance = 0
    return {
        "destination": stock.destination, "cargo_type": stock.cargo_type,
        "first_shortage_on": first, "days_short": days_short, "shortage_kg": shortage,
        "balance_at_end_kg": balance, "until": stock.until,
    }


def summarize(plan: PlanningInput, deliveries: list[Delivery]) -> dict:
    shipments = {row.id: row for row in plan.shipments}
    remaining = sum(row.mass_kg - row.delivered_kg for row in shipments.values())
    delayed = [(row.mass_kg, (row.arrives_on - shipments[row.shipment_id].due_on).days)
               for row in deliveries if row.arrives_on > shipments[row.shipment_id].due_on]
    late = sum(mass for mass, _ in delayed)
    delivered = sum(row.mass_kg for row in deliveries)
    on_time = delivered - late
    return {
        "to_deliver_kg": remaining, "delivered_kg": delivered,
        "on_time_kg": on_time, "late_kg": late, "unassigned_kg": remaining - delivered,
        "on_time_percent": round(100 * on_time / remaining, 1) if remaining else None,
        "max_delay_days": max((days for _, days in delayed), default=0),
        "air_kg": sum(row.mass_kg for row in deliveries if row.mode == "air"),
        "cost_rub": sum(row.cost_rub for row in deliveries),
        "stocks": [simulate_stock(plan, stock, deliveries) for stock in plan.stocks],
    }


def planned_deliveries(plan: PlanningInput, allocations: dict[tuple[str, str], int]) -> list[Delivery]:
    trips = {row.id: row for row in plan.trips}
    used = set()
    deliveries = fixed_deliveries(plan)
    for (shipment_id, trip_id), mass in allocations.items():
        trip = trips[trip_id]
        cost = trip.cost.per_kg_rub * mass
        if trip_id not in used:
            cost += trip.cost.fixed_rub
            used.add(trip_id)
        deliveries.append(Delivery(shipment_id, mass, trip.arrives_on, cost, trip.mode))
    return deliveries


def explain(shipment: Shipment, trip: Trip, deadline: date, checked: dict) -> list[str]:
    if trip.arrives_on <= deadline:
        timing = f"Успевает к дате потребности {deadline:%d.%m.%Y}."
    else:
        timing = f"Позднее даты потребности на {(trip.arrives_on - deadline).days} дн.; часть плана всё же исполнима."
    reasons = [timing, *checked["notes"], trip.basis]
    if trip.origin != shipment.origin:
        reasons.append("Замещающая партия из согласованного резерва; исходный груз остаётся на складе.")
    if trip.transfer_at:
        reasons.append("Операции: " + "; ".join(trip.transfer_at) + ".")
    return reasons


def plan_delivery(model: dict, plan: PlanningInput, policy: Policy, *, allow_air: bool = True) -> dict:
    forecast = build_forecast(model, plan)
    checks = {}
    for trip in plan.trips:
        if trip.mode == "air" and not allow_air:
            capacity, notes = 0, ["Резервная авиация отключена в сценарии."]
        else:
            capacity, notes = load_limit(trip, forecast, plan, policy)
        checks[trip.id] = {"id": trip.id, "label": trip.label, "limit_kg": capacity, "notes": notes}
    fixed = fixed_deliveries(plan)
    need_dates = {
        (stock.destination, stock.cargo_type): simulate_stock(plan, stock, fixed)["first_shortage_on"]
        for stock in plan.stocks
    }
    deadlines = {}
    for shipment in plan.shipments:
        shortage = need_dates.get((shipment.destination, shipment.cargo_type))
        deadlines[shipment.id] = min(shipment.due_on, shortage) if shortage else shipment.due_on

    limits = {key: value["limit_kg"] for key, value in checks.items()}
    approved = optimize(plan, limits, deadlines, approved_only=True)
    proposed = optimize(plan, limits, deadlines)
    approved_deliveries = planned_deliveries(plan, approved)
    new_deliveries = planned_deliveries(plan, proposed)

    trips = {row.id: row for row in plan.trips}
    schedules = defaultdict(list)
    for (shipment_id, trip_id), mass in proposed.items():
        schedules[shipment_id].append((trips[trip_id], mass))
    risks = []
    for shipment in plan.shipments:
        deadline = deadlines[shipment.id]
        timely_approved = sum(row.mass_kg for row in approved_deliveries
                              if row.shipment_id == shipment.id and row.arrives_on <= deadline)
        timely_new = sum(row.mass_kg for row in new_deliveries
                         if row.shipment_id == shipment.id and row.arrives_on <= deadline)
        remaining = shipment.mass_kg - shipment.delivered_kg
        assignments = sorted(schedules[shipment.id], key=lambda item: (item[0].arrives_on, item[0].id))
        unresolved = shipment.editable_kg - sum(mass for _, mass in assignments)
        original_trips = [
            {"id": allocation.trip_id, "requested_kg": allocation.mass_kg,
             "feasible_kg": approved.get((shipment.id, allocation.trip_id), 0)}
            for allocation in shipment.approved_plan
        ]
        risks.append({
            "id": shipment.id, "label": shipment.label, "destination": shipment.destination,
            "cargo_type": shipment.cargo_type,
            "priority": shipment.priority, "due_on": shipment.due_on, "need_by": deadline,
            "mass_kg": shipment.mass_kg, "delivered_kg": shipment.delivered_kg,
            "fixed_arrivals": [row.model_dump() for row in shipment.fixed_arrivals],
            "at_risk_kg": remaining - timely_approved, "still_at_risk_kg": remaining - timely_new,
            "unassigned_kg": unresolved, "approved_trips": original_trips,
            "recommendations": [
                {"trip_id": trip.id, "label": trip.label, "mode": trip.mode,
                 "origin": trip.origin, "mass_kg": mass, "departs_on": trip.departs_on,
                 "arrives_on": trip.arrives_on, "reasons": explain(shipment, trip, deadline, checks[trip.id])}
                for trip, mass in assignments
            ],
        })

    used_trips = []
    for trip in plan.trips:
        mass = sum(amount for (_, trip_id), amount in proposed.items() if trip_id == trip.id)
        if mass:
            used_trips.append({
                "id": trip.id, "label": trip.label, "vehicles": trip.vehicles,
                "mass_kg": mass, "departs_on": trip.departs_on, "arrives_on": trip.arrives_on,
                "cost_rub": trip.cost.fixed_rub + trip.cost.per_kg_rub * mass,
                "tariff": trip.cost.model_dump(), "transfer_at": trip.transfer_at,
            })
    return {
        "schema_version": 1, "name": plan.name, "data_status": plan.data_status, "policy": policy,
        "forecast": forecast, "windows": screening_windows(plan, forecast, policy),
        "trip_checks": list(checks.values()), "trips": used_trips, "shipments": risks,
        "approved": summarize(plan, approved_deliveries), "proposed": summarize(plan, new_deliveries),
    }
