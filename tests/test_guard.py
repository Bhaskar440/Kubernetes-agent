import unittest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient
from k8s_mcp.server import Guard

TOKEN = "t" * 40

async def ok(request):
    return PlainTextResponse("ok")

class GuardTests(unittest.TestCase):
    def setUp(self):
        inner = Starlette(routes=[Route("/mcp", ok, methods=["GET", "POST"])])
        self.c = TestClient(Guard(inner, TOKEN))

    def test_health_is_open(self):
        self.assertEqual(self.c.get("/healthz").status_code, 200)

    def test_missing_token(self):
        self.assertEqual(self.c.post("/mcp").status_code, 401)

    def test_wrong_token(self):
        self.assertEqual(self.c.post("/mcp", headers={"Authorization": "Bearer nope"}).status_code, 403)

    def test_right_token(self):
        self.assertEqual(self.c.post("/mcp", headers={"Authorization": f"Bearer {TOKEN}"}).status_code, 200)