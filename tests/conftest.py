import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent.orchestrator import AgentOrchestrator  # noqa: E402
from src.config import Settings  # noqa: E402


@pytest.fixture
def settings() -> Settings:
    return Settings(llm_provider="local")


@pytest.fixture
def orchestrator(settings) -> AgentOrchestrator:
    return AgentOrchestrator(settings=settings)


@pytest.fixture(scope="session")
def eval_data() -> dict:
    return json.loads((ROOT / "evaluation" / "eval_cases.json").read_text(encoding="utf-8"))
