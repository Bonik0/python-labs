import json
import logging
from datetime import datetime

from school_lab.jobs.models import AnalysisJob, utc_timestamp


class JobLogger:
    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger

    def log(
        self,
        job: AnalysisJob,
        event: str,
        attempt_no: int,
        *,
        error_code: str | None = None,
        analyzer_version: str | None = None,
        cause: str | None = None,
    ) -> None:
        duration_ms = 0.0
        if job.started_at:
            start = datetime.fromisoformat(job.started_at)
            end = datetime.fromisoformat(job.finished_at or utc_timestamp())
            duration_ms = (end - start).total_seconds() * 1000

        payload = {
            "event": event,
            "correlation_id": job.job_id,
            "job_id": job.job_id,
            "attempt_no": attempt_no,
            "cause": cause,
            "status": job.status,
            "duration_ms": round(duration_ms, 2),
            "error_code": error_code or job.error_code,
            "analyzer_id": job.analyzer_id,
            "analyzer_version": analyzer_version,
        }
        level = logging.ERROR if error_code else logging.INFO
        self._logger.log(level, json.dumps(payload))
