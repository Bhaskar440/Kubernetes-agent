import functools
import hmac
import json
import logging
import os
import sys

import uvicorn
from mcp.server.fastmcp import FastMCP

from . import tools

HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_PORT", "8001"))
TOKEN = os.environ.get("MCP_BEARER_TOKEN", "")
LOCAL = HOST in ("127.0.0.1", "localhost", "::1")

# Fail closed: never listen on a reachable interface without a real token.
if not LOCAL and len(TOKEN) < 32:
    sys.exit("Refusing to start: MCP_HOST is not localhost, so MCP_BEARER_TOKEN (32+ chars) is required.")

log = logging.getLogger("k8s_mcp")

mcp = FastMCP("k8s-investigator", host=HOST, port=PORT,
              stateless_http=True, json_response=True)


def _audited(fn):
    """Log which tool was called with which arguments (never the output)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        log.info("tool=%s args=%s", fn.__name__, kwargs or args)
        return fn(*args, **kwargs)
    return wrapper


# investigate_log_file is deliberately NOT registered: over a network it would let
# the LLM, or text injected through a log line, read any file on the server.
for fn in (tools.list_pods, tools.get_pod_events, tools.get_pod_logs,
           tools.get_deployment_history, tools.describe_pod, tools.get_nodes,
           tools.describe_node, tools.get_service_endpoints):
    mcp.tool()(_audited(fn))


async def _reply(send, status, body):
    payload = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(payload)).encode())]})
    await send({"type": "http.response.body", "body": payload})


class Guard:
    """Pure ASGI guard. /healthz is open; everything else needs the bearer token."""
    def __init__(self, app, token):
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"] == "/healthz":
            return await _reply(send, 200, {"status": "ok"})
        if self.token:
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if not auth.startswith(b"Bearer "):
                return await _reply(send, 401, {"error": "authorization required"})
            if not hmac.compare_digest(auth[7:], self.token.encode()):
                return await _reply(send, 403, {"error": "forbidden"})
        return await self.app(scope, receive, send)


app = mcp.streamable_http_app()
app.add_middleware(Guard, token=TOKEN)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host=HOST, port=PORT)