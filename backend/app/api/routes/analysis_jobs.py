from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.errors import AnalysisJobNotFoundError
from app.database import get_db
from app.models import AnalysisJob
from app.schemas.analysis_job import AnalysisJobSummary

router = APIRouter(prefix="/api/v1/analysis-jobs", tags=["analysis-jobs"])


@router.get("/{job_id}", response_model=AnalysisJobSummary)
def get_analysis_job(job_id: UUID, db: Session = Depends(get_db)) -> AnalysisJobSummary:
    job = db.get(AnalysisJob, job_id)
    if job is None:
        raise AnalysisJobNotFoundError(f"Analysis job {job_id} was not found.")
    return AnalysisJobSummary.model_validate(job)
