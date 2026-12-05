from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from planning.forecast import ICE_FEATURES, ice_issue_date


Id = Annotated[str, Field(min_length=1, max_length=80)]
Label = Annotated[str, Field(min_length=1, max_length=240)]
Mass = Annotated[int, Field(ge=0, le=10_000_000)]
Money = Annotated[int, Field(ge=0, le=2_000_000_000)]
Reach = Literal["kuyga_severny_cm", "severny_nizhneyansk_cm"]
Mode = Literal["water", "air", "winter", "road", "rail"]
Policy = Literal["base", "cautious"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Observation(Input):
    date: date
    stage_cm: int | None = Field(default=None, ge=-200, le=3000)
    kuyga_severny_cm: int | None = Field(default=None, ge=0, le=1500)
    severny_nizhneyansk_cm: int | None = Field(default=None, ge=0, le=1500)


class IceIssue(Input):
    issued_on: date
    mean_last_14_c: float = Field(ge=-80, le=50)
    thaw_degree_days: float = Field(ge=0, le=3000)
    freeze_degree_days: float = Field(ge=0, le=4800)

    def features(self) -> list[float]:
        return [getattr(self, name) for name in ICE_FEATURES]


class ForecastInput(Input):
    as_of: date
    observations: list[Observation] = Field(max_length=120)
    ice_inputs: list[IceIssue] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def validate_dates(self):
        days = [row.date for row in self.observations]
        issues = [row.issued_on for row in self.ice_inputs]
        if len(set(days)) != len(days) or any(day > self.as_of for day in days):
            raise ValueError("Observations must be unique and available on the decision date")
        allowed = {ice_issue_date(self.as_of.year, season) for season in ("spring", "autumn")}
        if len(set(issues)) != len(issues) or any(day not in allowed or day > self.as_of for day in issues):
            raise ValueError("Ice features must refer to an available issue for the decision year")
        return self


class Passage(Input):
    reach: Reach
    on: date
    empty_draft_cm: int = Field(gt=0, le=600)
    full_draft_cm: int = Field(gt=0, le=600)
    clearance_cm: int = Field(gt=0, le=150)

    @model_validator(mode="after")
    def validate_draft(self):
        if self.full_draft_cm < self.empty_draft_cm:
            raise ValueError("Loaded draft cannot be below empty draft")
        return self


class Restriction(Input):
    reach: Reach
    known_on: date
    starts_on: date
    ends_on: date
    closed: bool = False
    max_draft_cm: int | None = Field(default=None, gt=0, le=600)
    basis: Label

    @model_validator(mode="after")
    def validate_interval(self):
        if self.ends_on < self.starts_on or (not self.closed and self.max_draft_cm is None):
            raise ValueError("Restriction needs an ordered interval and a closure or draft limit")
        return self


class PublishedWindow(Input):
    reach: Reach
    known_on: date
    opens_on: date
    closes_on: date
    basis: Label

    @model_validator(mode="after")
    def validate_interval(self):
        if self.closes_on <= self.opens_on:
            raise ValueError("A published window needs a closing date after opening")
        return self


class Cost(Input):
    fixed_rub: Money
    per_kg_rub: Annotated[int, Field(ge=0, le=100_000)]
    source: Label
    effective_from: date
    services: list[Label] = Field(min_length=1, max_length=12)


class Trip(Input):
    id: Id
    label: Label
    mode: Mode
    origin: Id
    destination: Id
    departs_on: date
    arrives_on: date
    capacity_kg: Mass = Field(gt=0)
    cargo_types: list[Id] = Field(min_length=1, max_length=20)
    vehicles: list[Id] = Field(min_length=1, max_length=6)
    handling_ids: list[Id] = Field(default_factory=list, max_length=6)
    transfer_at: list[Label] = Field(default_factory=list, max_length=6)
    passages: list[Passage] = Field(default_factory=list, max_length=12)
    cost: Cost
    basis: Label

    @model_validator(mode="after")
    def validate_trip(self):
        if self.arrives_on < self.departs_on or self.cost.effective_from > self.departs_on:
            raise ValueError("Arrival cannot precede departure; the tariff must apply at departure")
        if any(not self.departs_on <= passage.on <= self.arrives_on for passage in self.passages):
            raise ValueError("Passages must be between departure and arrival")
        if self.mode == "water" and {passage.reach for passage in self.passages} != {
            "kuyga_severny_cm", "severny_nizhneyansk_cm"
        }:
            raise ValueError("The Lower Yana water corridor requires both measured reaches")
        if self.mode != "water" and self.passages:
            raise ValueError("Only water trips may contain river passages")
        if len(set(self.vehicles)) != len(self.vehicles) or len(set(self.handling_ids)) != len(self.handling_ids):
            raise ValueError("Repeated vehicle or handling capacity in a trip")
        return self


class Handling(Input):
    id: Id
    name: Label
    on: date
    capacity_kg: Mass


class Arrival(Input):
    mass_kg: Mass = Field(gt=0)
    arrives_on: date


class ReferenceArrival(Arrival):
    shipment_id: Id
    mode: Mode
    cost_rub: Money


class Allocation(Input):
    trip_id: Id
    mass_kg: Mass = Field(gt=0)


class Shipment(Input):
    id: Id
    label: Label
    cargo_type: Id
    priority: Literal[1, 2, 3]
    origin: Id
    replacement_origin: Id | None = None
    destination: Id
    ready_on: date
    due_on: date
    mass_kg: Mass = Field(gt=0)
    delivered_kg: Mass = 0
    fixed_arrivals: list[Arrival] = Field(default_factory=list, max_length=20)
    approved_plan: list[Allocation] = Field(default_factory=list, max_length=30)

    @property
    def editable_kg(self) -> int:
        return self.mass_kg - self.delivered_kg - sum(row.mass_kg for row in self.fixed_arrivals)

    @model_validator(mode="after")
    def validate_balance(self):
        if self.editable_kg < 0 or sum(row.mass_kg for row in self.approved_plan) > self.editable_kg:
            raise ValueError("Arrived, committed and planned cargo exceeds the requested amount")
        if len({row.trip_id for row in self.approved_plan}) != len(self.approved_plan):
            raise ValueError("Every approved trip may appear only once per shipment")
        return self


class Stock(Input):
    destination: Id
    cargo_type: Id
    balance_kg: Mass
    demand_per_day_kg: Mass = Field(gt=0)
    until: date


class PlanningInput(ForecastInput):
    name: Label
    data_status: Literal["synthetic", "open"]
    horizon_end: date
    shipments: list[Shipment] = Field(min_length=1, max_length=50)
    trips: list[Trip] = Field(max_length=100)
    handling: list[Handling] = Field(default_factory=list, max_length=80)
    stocks: list[Stock] = Field(default_factory=list, max_length=50)
    restrictions: list[Restriction] = Field(default_factory=list, max_length=50)
    published_windows: list[PublishedWindow] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_plan(self):
        if not 0 < (self.horizon_end - self.as_of).days <= 180:
            raise ValueError("The logistics horizon must be within 180 days of the decision date")
        if len({row.id for row in self.shipments}) != len(self.shipments):
            raise ValueError("Duplicate shipment ID")
        trip_ids = {row.id for row in self.trips}
        handling = {row.id: row for row in self.handling}
        if len(trip_ids) != len(self.trips) or len(handling) != len(self.handling):
            raise ValueError("Duplicate trip or handling ID")
        if any(row.known_on > self.as_of for row in [*self.restrictions, *self.published_windows]):
            raise ValueError("Navigation publications must have been known on the decision date")
        for trip in self.trips:
            if not self.as_of <= trip.departs_on <= trip.arrives_on <= self.horizon_end:
                raise ValueError("Trip outside the decision horizon")
            for capacity in trip.handling_ids:
                if capacity not in handling or not trip.departs_on <= handling[capacity].on <= trip.arrives_on:
                    raise ValueError("Missing or incorrectly dated handling capacity")
        for shipment in self.shipments:
            if any(row.trip_id not in trip_ids for row in shipment.approved_plan):
                raise ValueError("Unknown approved trip")
            if any(row.arrives_on <= self.as_of or row.arrives_on > self.horizon_end
                   for row in shipment.fixed_arrivals):
                raise ValueError("Fixed arrivals must follow the snapshot and be within the horizon")
        if len({(stock.destination, stock.cargo_type) for stock in self.stocks}) != len(self.stocks):
            raise ValueError("Duplicate stock for a destination and cargo type")
        if any(not self.as_of < stock.until <= self.horizon_end for stock in self.stocks):
            raise ValueError("Stock assessment end date outside the decision horizon")
        return self
