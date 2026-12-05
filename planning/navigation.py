from datetime import date
from math import floor

from planning.forecast import HORIZONS, WATER_SERIES, DAY, predict_ice, predict_water
from planning.schemas import ForecastInput, PlanningInput, Policy, PublishedWindow, Restriction, Trip


REACH_NAMES = {
    "kuyga_severny_cm": "Усть-Куйга — Северный",
    "severny_nizhneyansk_cm": "Северный — Нижнеянск",
}


def build_forecast(model: dict, inputs: ForecastInput) -> dict:
    history = {
        series: {
            row.date: getattr(row, series)
            for row in inputs.observations if getattr(row, series) is not None
        } for series in WATER_SERIES
    }
    return {
        "as_of": inputs.as_of,
        "observed_today": {series: history[series].get(inputs.as_of) for series in WATER_SERIES},
        "water": predict_water(model, inputs.as_of, history),
        "ice": predict_ice(model, inputs.as_of, {row.issued_on: row.features() for row in inputs.ice_inputs}),
    }


def passage_draft(
    reach: str, day: date, clearance_cm: int, forecast: dict, rules: list[Restriction], policy: Policy,
    published_windows: list[PublishedWindow],
) -> tuple[float | None, str]:
    name = REACH_NAMES[reach]
    limits = [rule for rule in rules if rule.reach == reach and rule.starts_on <= day <= rule.ends_on]
    closures = [rule.basis for rule in limits if rule.closed]
    if closures:
        return None, f"{name}, {day:%d.%m}: закрытие — {closures[0]}."
    calendar = [window for window in published_windows if window.reach == reach]
    published = next((window for window in calendar if window.opens_on <= day < window.closes_on), None)
    if calendar and not published:
        return None, f"{name}, {day:%d.%m}: вне опубликованного окна навигации."
    ice = forecast["ice"]
    if not published and ("ice_free" not in ice or "first_ice" not in ice):
        return None, f"{name}, {day:%d.%m}: нет оценки безлёдного периода."
    opening_key, closing_key = ("latest", "earliest") if policy == "cautious" else ("estimate", "estimate")
    opens = date.fromisoformat(ice["ice_free"][opening_key]) if "ice_free" in ice else date.min
    closes = date.fromisoformat(ice["first_ice"][closing_key]) if "first_ice" in ice else date.max
    if not opens <= day < closes:
        return None, f"{name}, {day:%d.%m}: вне прогнозного безлёдного окна."
    if day == forecast["as_of"]:
        depth = forecast["observed_today"].get(reach)
    else:
        estimate = forecast["water"].get(day.isoformat(), {}).get(reach, {})
        depth = estimate.get("lower_cm" if policy == "cautious" else "value_cm")
    if depth is None:
        return None, f"{name}, {day:%d.%m}: нет промера или прогноза глубины."
    caps = [rule.max_draft_cm for rule in limits if rule.max_draft_cm is not None]
    allowed = min(depth - clearance_cm, *caps) if caps else depth - clearance_cm
    rule_note = f"; ограничение по осадке {min(caps)} см" if caps else ""
    calendar_note = f"; окно по источнику: {published.basis}" if published else ""
    return allowed, f"{name}, {day:%d.%m}: глубина {depth:g} см, запас {clearance_cm} см{rule_note}{calendar_note}."


def load_limit(trip: Trip, forecast: dict, plan: PlanningInput, policy: Policy) -> tuple[int, list[str]]:
    capacity = trip.capacity_kg
    notes = []
    for passage in trip.passages:
        allowed, note = passage_draft(
            passage.reach, passage.on, passage.clearance_cm, forecast, plan.restrictions, policy, plan.published_windows,
        )
        notes.append(note)
        if allowed is None:
            capacity = 0
            continue
        if allowed < passage.empty_draft_cm:
            notes[-1] += (
                f" Допустимая осадка {max(0, allowed):g} см; "
                f"даже порожнему судну нужно {passage.empty_draft_cm} см."
            )
            capacity = 0
            continue
        if allowed < passage.full_draft_cm:
            fraction = (allowed - passage.empty_draft_cm) / (passage.full_draft_cm - passage.empty_draft_cm)
            capacity = min(capacity, floor(trip.capacity_kg * fraction))
    if trip.passages:
        notes.append(f"Допустимая загрузка по всем участкам: {capacity / 1000:g} т из {trip.capacity_kg / 1000:g} т.")
    return capacity, notes


def screening_windows(plan: PlanningInput, forecast: dict, policy: Policy) -> dict:
    """Consecutive eligible days for the reference draft of 120 cm + 20 cm clearance."""
    windows = {}
    for reach in REACH_NAMES:
        spans = []
        for offset in range(0, HORIZONS.stop):
            day = plan.as_of + offset * DAY
            draft, _ = passage_draft(reach, day, 20, forecast, plan.restrictions, policy, plan.published_windows)
            if draft is None or draft < 120:
                continue
            if spans and spans[-1]["to"] + DAY == day:
                spans[-1]["to"] = day
            else:
                spans.append({"from": day, "to": day})
        windows[reach] = spans
    return {"draft_cm": 120, "clearance_cm": 20, "reaches": windows}
