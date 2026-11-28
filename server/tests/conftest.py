"""A5：默认给测试客户端注入系统管理员会话。

- `TestClient(app)` 自动 POST /api/v1/auth/login（admin@geo.local）。
- 需要未登录场景时用 `TestClient(app, auto_login=False)`。
- 需要其他角色时用 `client.login("editor@geo.local", "Editor-demo-2026")`。
- 账号由 `scripts/seed/seed_users.py` 幂等种入；A0-A4 断言因此保持不变。
"""

import os
import sys
from pathlib import Path

import fastapi.testclient as _testclient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg2://geo:geo@localhost:5434/geo",
)
os.environ["LLM_PROVIDER"] = "mock"
os.environ["LLM_MODEL"] = "mock-geo-1"
os.environ["ENGINE_MODE"] = "local"
os.environ["SANDBOX_LLM_ENABLED"] = "0"
os.environ["SANDBOX_LLM_PROVIDER"] = "ollama"

SYSTEM_ADMIN_EMAIL = "admin@geo.local"
SYSTEM_ADMIN_PASSWORD = "Admin-demo-2026"

_OriginalTestClient = _testclient.TestClient


class GeoTestClient(_OriginalTestClient):
    def __init__(self, *args, **kwargs):
        self.auto_login = kwargs.pop("auto_login", True)
        super().__init__(*args, **kwargs)
        if self.auto_login and not self.cookies:
            self.login(SYSTEM_ADMIN_EMAIL, SYSTEM_ADMIN_PASSWORD)

    def login(self, email: str, password: str):
        response = self.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"login failed for {email}: "
                f"{response.status_code} {response.text}"
            )
        return response

    def logout(self):
        return self.post("/api/v1/auth/logout")


_testclient.TestClient = GeoTestClient
TestClient = GeoTestClient