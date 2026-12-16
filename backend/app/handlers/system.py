"""Built-in baseline system job handlers for verification and foundation wiring."""

from typing import Any, Dict, Optional

from backend.app.handlers.base import JobContext, JobHandler


class SystemNoopJobHandler(JobHandler):
    """Lightweight deterministic verification handler for the job infrastructure.

    Demonstrates payload validation, staged progress reporting, cooperative
    cancellation checks, and structured bounded output without external side effects.
    """

    job_type = "system.noop"
    is_idempotent = True
    description = "Deterministic foundation verification handler with staged progress updates."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        steps = clean.get("steps", 1)
        if not isinstance(steps, int) or isinstance(steps, bool) or steps < 1 or steps > 20:
            raise ValueError("Payload field 'steps' must be an integer between 1 and 20.")
        message = clean.get("message", "ok")
        if not isinstance(message, str) or len(message) > 200:
            raise ValueError("Payload field 'message' must be a string up to 200 characters.")
        return {"steps": steps, "message": message}

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        steps = int(context.payload.get("steps", 1))
        message = str(context.payload.get("message", "ok"))

        for idx in range(1, steps + 1):
            context.check_cancelled()
            percent = round((idx / steps) * 95.0, 2) if idx < steps else 95.0
            context.update_progress(percent, stage=f"step_{idx}_of_{steps}")

        return {
            "status": "verified",
            "steps_executed": steps,
            "message": message,
            "repository_id": context.repository_id,
        }
