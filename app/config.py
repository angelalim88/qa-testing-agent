from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parents[1]
REPORTS_DIR = ROOT_DIR / "reports"
SCREENSHOTS_DIR = ROOT_DIR / "screenshots"
DATABASE_PATH = ROOT_DIR / "qa_testing_agent.db"

load_dotenv(ROOT_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    openrouter_api_key: str | None = os.getenv("OPENROUTER_API_KEY")
    openrouter_model: str = os.getenv("OPENROUTER_MODEL", "openai/gpt-oss-20b:free")
    app_name: str = "QA Testing Agent"
    max_discovery_pages: int = int(os.getenv("MAX_DISCOVERY_PAGES", "10"))
    screenshot_dir: Path = SCREENSHOTS_DIR
    reports_dir: Path = REPORTS_DIR
    database_path: Path = DATABASE_PATH
    request_timeout_seconds: int = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))


settings = Settings()
settings.screenshot_dir.mkdir(parents=True, exist_ok=True)
settings.reports_dir.mkdir(parents=True, exist_ok=True)
