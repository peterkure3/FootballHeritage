"""
Aggregates the domain routers under a single APIRouter.

Kept as the import point for api.main (`from api.routes import router`).
The actual endpoints live in api/routers/*.
"""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))

from fastapi import APIRouter
from api.admin_tasks import router as admin_tasks_router

from api.routers.intelligence import router as intelligence_router
from api.routers.predictions import router as predictions_router
from api.routers.core import router as core_router
from api.routers.matchup import router as matchup_router
from api.routers.assistant import router as assistant_router
from api.routers.parlay import router as parlay_router
from api.routers.fpl import router as fpl_router
from api.routers.ncaab import router as ncaab_router
from api.routers.ai_picks import router as ai_picks_router
from api.routers.sport_models import router as sport_models_router
from api.routers.prediction_dashboard import router as prediction_dashboard_router
from api.routers.betting_intel import router as betting_intel_router
from api.routers.sport_schedule import router as sport_schedule_router

router = APIRouter()
router.include_router(admin_tasks_router)

router.include_router(intelligence_router)
router.include_router(predictions_router)
router.include_router(core_router)
router.include_router(matchup_router)
router.include_router(assistant_router)
router.include_router(parlay_router)
router.include_router(fpl_router)
router.include_router(ncaab_router)
router.include_router(ai_picks_router)
router.include_router(sport_models_router)
router.include_router(prediction_dashboard_router)
router.include_router(betting_intel_router)
router.include_router(sport_schedule_router)
