from dataclasses import dataclass

from app.config import Settings
from app.db import Database
from app.integrations.crm import CRM
from app.integrations.outbound import Outbound
from app.integrations.slack import Slack
from app.llm import AutomationModel, build_model


@dataclass
class Deps:
    """Everything a step may touch. Tests build one with fakes; nothing is a global."""

    settings: Settings
    db: Database
    model: AutomationModel
    slack: Slack
    crm: CRM


def build_deps(
    settings: Settings, model: AutomationModel | None = None, outbound: Outbound | None = None
) -> Deps:
    db = Database(settings.database_path)
    outbound = outbound or Outbound(settings, db)
    return Deps(
        settings=settings,
        db=db,
        model=model or build_model(settings),
        slack=Slack(outbound, settings.slack_webhook_url),
        crm=CRM(outbound, db, settings.crm_webhook_url),
    )
