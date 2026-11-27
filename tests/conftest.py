import os
import re
import tempfile

import pytest

from . import mock_gemini

_tmp = tempfile.mkdtemp()
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["APP_SECRET"] = "test-secret"
os.environ["GEMINI_BASE_URL"] = mock_gemini.start()
os.environ["AGNO_TELEMETRY"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


class Browser:
    """Окремий клієнт = окремий користувач зі своїми cookie."""

    def __init__(self):
        self.c = TestClient(app)
        self.c.__enter__()

    def csrf(self, path="/login"):
        return csrf_of(self.c.get(path).text)

    def register(self, username, password="password123"):
        return self.c.post("/register", data={"username": username, "password": password, "csrf": self.csrf("/register")})

    def set_key(self, key="GOOD_KEY", model="gemini-3.5-flash-lite"):
        return self.c.post("/settings", data={"api_key": key, "model_id": model, "csrf": self.csrf("/settings")})

    def chat(self, text):
        token = csrf_of(self.c.get("/chat").text)
        return self.c.post("/api/chat", json={"message": text}, headers={"X-CSRF-Token": token})


@pytest.fixture
def browser():
    return Browser()
