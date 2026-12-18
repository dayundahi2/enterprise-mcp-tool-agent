"""환경변수 기반 설정.

기본값은 API 키 없이 100% 로컬에서 재현되도록 되어 있다.
`LLM_PROVIDER=auto`(기본)는 OPENAI_API_KEY가 없으면 로컬 결정론적 플래너를 사용한다.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

VALID_WINDOWS = ("5m", "15m", "1h", "6h", "24h")
DEFAULT_WINDOW = "15m"
MAX_STEPS_DEFAULT = 4


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    evaluation_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "evaluation")
    llm_provider: str = "auto"  # auto | local | openai
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    max_steps: int = MAX_STEPS_DEFAULT
    default_window: str = DEFAULT_WINDOW
    request_timeout: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = os.getenv("DATA_DIR")
        return cls(
            data_dir=Path(data_dir) if data_dir else PROJECT_ROOT / "data",
            evaluation_dir=PROJECT_ROOT / "evaluation",
            llm_provider=(os.getenv("LLM_PROVIDER") or "auto").strip().lower(),
            openai_api_key=(os.getenv("OPENAI_API_KEY") or "").strip(),
            openai_base_url=(os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").strip(),
            openai_model=(os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip(),
            max_steps=int(os.getenv("MAX_STEPS") or MAX_STEPS_DEFAULT),
            default_window=(os.getenv("DEFAULT_WINDOW") or DEFAULT_WINDOW).strip(),
            request_timeout=int(os.getenv("REQUEST_TIMEOUT") or 30),
        )

    @property
    def resolved_planner(self) -> str:
        """실제로 사용할 플래너 이름을 돌려준다."""
        if self.llm_provider == "openai" and self.openai_api_key:
            return "openai-compatible"
        if self.llm_provider == "local":
            return "local-deterministic"
        # auto: 키가 없으면 로컬로 폴백
        return "openai-compatible" if self.openai_api_key else "local-deterministic"

    @property
    def runbooks_dir(self) -> Path:
        return self.data_dir / "runbooks"

    @property
    def incidents_path(self) -> Path:
        return self.data_dir / "incidents" / "incident_history.json"

    @property
    def metrics_path(self) -> Path:
        return self.data_dir / "services" / "service_metrics.json"
