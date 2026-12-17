import asyncio, os
from mcp import ClientSession
try:
    from mcp.client.streamable_http import streamablehttp_client as http_client
except ImportError:
    from mcp.client.streamable_http import streamable_http_client as http_client

URL = os.environ.get("K8S_MCP_URL", "http://127.0.0.1:8001/mcp")
TOKEN = os.environ.get("K8S_MCP_TOKEN")
HEADERS = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else None

async def main():
    async with http_client(URL, headers=HEADERS) as streams:
        async with ClientSession(streams[0], streams[1]) as s:
            await s.initialize()
            print([t.name for t in (await s.list_tools()).tools])
            print((await s.call_tool("list_pods", {"namespace": "evals"})).content)

asyncio.run(main())