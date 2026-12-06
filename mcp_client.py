from contextlib import AsyncExitStack
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from tools_schema import TOOL_SCHEMAS
import os
from config import WORKSPACE, VEDIC_DIR, ANDROID_DIR


NPX = "npx.cmd" if os.name == "nt" else "npx"

BROWSER_SERVERS = {
    "headless": StdioServerParameters(
        command=NPX,
        args=["@playwright/mcp@latest", "--cdp-endpoint", "ws://127.0.0.1:9222/devtools/browser"]),
    "visible": StdioServerParameters(
        command=NPX,
        args=["@playwright/mcp@latest", "--isolated"]),
}
browser_sessions: dict[str, ClientSession] = {}
browser_state = {"mode": "headless"}

# ARXIV_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workspace", "papers")

ANDROID_TOOLS = {
    "device_info", "unlock", "open_app", "list_apps", "open_url", "start_intent",
    "wait_for_text", "current_activity", "snapshot", "tap_element", "tap_text",
    "tap_id", "tap", "type_text", "press_key", "scroll", "swipe",
}
ANDROID_ENV = {k: os.environ[k] for k in ("ANDROID_SERIAL", "ANDROID_PIN", "ANDROID_LOCAL_DIR") if k in os.environ}
ANDROID_ENV["ANDROID_ALLOW_SHELL"] = "0"

MCP_SERVERS = {
    "time": StdioServerParameters(command="uvx", args = ["mcp-server-time"]),
    "scrapling": StdioServerParameters(command="scrapling", args=["mcp"]),
    "pandoc": StdioServerParameters(command="uvx", args=["mcp-pandoc"]),
    "context7": StdioServerParameters(command=NPX, args=["-y", "@upstash/context7-mcp"]),
    "arxiv": StdioServerParameters(
        command="uvx",
        args=["arxiv-mcp-server", "--storage-path", str(WORKSPACE)]),
    "vedic": StdioServerParameters(
        command="uv",
        args=["--directory", VEDIC_DIR, "run", "main.py"]),
    "android": StdioServerParameters(
        command="uv",
        args=["--directory", str(ANDROID_DIR), "run", "main.py"],
        env=ANDROID_ENV),
}

mcp_session: dict[str, ClientSession] = {}

ALLOWED = {"get_current_time", "make_request", "convert-contents", "resolve-library-id", "query-docs", "get-library-docs"}
ALLOWED |= {"search_papers", "download_paper", "list_papers"}
ALLOWED |= {"get_birth_chart", "get_dasha", "get_transits", "get_horoscope"}
HIDDEN_TOOLS = {"make_request", "convert-contents"}
BROWSER_ALLOWED = {"browser_navigate", "browser_snapshot", "browser_click",
                   "browser_type", "browser_fill_form", "browser_press_key",
                   "browser_wait_for"}
ALLOWED |= ANDROID_TOOLS
HIDDEN_TOOLS |= ANDROID_TOOLS

def clean_schema(s) -> dict:
    s = dict(s or {})
    s.pop("$schema", None)
    s.pop("additionalProperties", None)
    s.setdefault("type", "object")
    s.setdefault("properties", {})
    s.setdefault("required", [])
    return s

async def connect_browsers(stack: AsyncExitStack):
    registered = False
    for mode, params in BROWSER_SERVERS.items():
        try:
            read, write = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            tools = (await session.list_tools()).tools
        except Exception as e:
            print(f" [mcp] FAILED: browser {mode}: {type(e).__name__}: {e}")
            continue
        browser_sessions[mode] = session
        if registered:
            continue
        for tool in tools:
            if tool.name not in BROWSER_ALLOWED:
                continue
            schema = clean_schema(getattr(tool, "inputSchema", None))
            if tool.name == "browser_navigate":
                schema["properties"].setdefault("url", {"type": "string", "description": "Full link starting with https://"})
                schema["required"] = ["url"]
            TOOL_SCHEMAS.append({"type": "function", "function": {
                "name": tool.name, "description": (tool.description or "")[:200], "parameters": schema}})
        registered = True
        print(f" [mcp] browser tools registered: {[t.name for t in tools if t.name in BROWSER_ALLOWED]}")


# Make connection to MCP servers that are allowed
async def connect_mcp(stack: AsyncExitStack):
    for name, params in MCP_SERVERS.items():
        try:
            read, write = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            tools = (await session.list_tools()).tools
            # print(f" [mcp] {name} offers: {[t.name for t in tools]}")
        except Exception as e:
            print(f" [mcp] FAILED: {name}: {type(e).__name__}: {e}")
            continue

        loaded = []
        for tool in tools:
            if tool.name not in ALLOWED:
                continue
            mcp_session[tool.name] = session
            loaded.append(tool.name)
            if tool.name in HIDDEN_TOOLS:
                continue
            if any(t["function"]["name"] == tool.name for t in TOOL_SCHEMAS):
                continue
            schema = clean_schema(getattr(tool, "inputSchema", None))
            if tool.name in {"get_birth_chart", "get_dasha", "get_transits", "get_horoscope"}:
                for k in ("date", "time", "lat", "lon", "tz"):
                    schema["properties"].pop(k, None)
                schema["required"] = [r for r in schema["required"]
                                      if r not in ("date", "time", "lat", "lon", "tz")]
            TOOL_SCHEMAS.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": (tool.description or "")[:500],
                        "parameters": schema,
                    },
                }
            )
        print(f" [mcp] connected: {name}: {loaded}")
    await connect_browsers(stack)