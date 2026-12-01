from app.engine.workflow import Workflow
from app.workflows import lead_intake, support_triage

REGISTRY: dict[str, Workflow] = {
    wf.name: wf for wf in (lead_intake.WORKFLOW, support_triage.WORKFLOW)
}
