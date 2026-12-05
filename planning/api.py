from fastapi import APIRouter, HTTPException, Query

from planning.files import MODEL_PATH, read_json
from planning.navigation import build_forecast
from planning.optimizer import OptimizationError
from planning.retrospective import CASE_FILE, demo_inputs, run_demo, water_rows
from planning.schemas import ForecastInput, PlanningInput, Policy
from planning.service import plan_delivery


router = APIRouter(prefix="/api/planning", tags=["Прогноз и корректировка"])


def model() -> dict:
    try:
        return read_json(MODEL_PATH)
    except FileNotFoundError as error:
        raise HTTPException(503, "Модель не найдена. Запустите python -m planning.train.") from error


@router.get("/metrics")
def metrics():
    return model()


@router.get("/scenario")
def scenario():
    return demo_inputs(read_json(CASE_FILE), water_rows())


@router.get("/demo")
def demo(
    policy: Policy = "base",
    allow_air: bool = True,
    lightering_kg: int | None = Query(default=None, ge=0),
    compare: bool = False,
):
    try:
        return run_demo(model(), policy, allow_air=allow_air, lightering_kg=lightering_kg, compare=compare)
    except OptimizationError as error:
        raise HTTPException(503, str(error)) from error


@router.post("/forecast")
def forecast(inputs: ForecastInput):
    return build_forecast(model(), inputs)


@router.post("/solve")
def solve(inputs: PlanningInput, policy: Policy = "base"):
    try:
        return plan_delivery(model(), inputs, policy)
    except OptimizationError as error:
        raise HTTPException(503, str(error)) from error
