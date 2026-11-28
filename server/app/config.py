import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_env()

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg2://geo:geo@localhost:5434/geo",
)
# 实战模式默认：禁用隐式 mock 回退（仅在 pytest 测试环境或显式 ALLOW_MOCK_FALLBACK=1 时启用测试桩）。
ALLOW_MOCK_FALLBACK = os.getenv("ALLOW_MOCK_FALLBACK", "0").strip().lower() in {
    "1",
    "true",
    "yes",
}
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai_compatible")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "3"))
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1024"))
USE_MOCK = os.getenv("USE_MOCK", "false").lower() in {"1", "true", "yes"}

WEB_SEARCH_PROVIDER = os.getenv("WEB_SEARCH_PROVIDER", "bocha").strip().lower()
WEB_SEARCH_API_KEY = os.getenv("WEB_SEARCH_API_KEY", "").strip()
WEB_SEARCH_TIMEOUT_SECONDS = float(os.getenv("WEB_SEARCH_TIMEOUT_SECONDS", "20"))
WEB_SEARCH_MAX_RESULTS = int(os.getenv("WEB_SEARCH_MAX_RESULTS", "6"))