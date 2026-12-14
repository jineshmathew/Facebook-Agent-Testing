"""Simple ADK agent that answers questions about a Meta ad account using
Meta's official hosted Ads MCP server (https://mcp.facebook.com/ads).

Sign in once (from the adk-workspace folder):
  .venv312/bin/python facebook_ads_agent/meta_login.py
Then run:
  .venv312/bin/adk web        # pick "facebook_ads_agent" in the UI
  .venv312/bin/adk run facebook_ads_agent
"""
import json
import os
import time

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

# Meta's tool list is a single SSE event larger than the MCP client's 1 MiB default,
# and ADK has no option for it, so raise the default for this process.
import mcp.client.streamable_http as _mcp_http

_MAX_SSE = 16 * 1024 * 1024
_mcp_http.streamable_http_client.__wrapped__.__kwdefaults__["max_sse_event_size"] = _MAX_SSE
_mcp_http.StreamableHTTPTransport.__init__.__kwdefaults__["max_sse_event_size"] = _MAX_SSE

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

MCP_URL = os.getenv("META_MCP_URL", "https://mcp.facebook.com/ads")
TOKEN_FILE = os.path.join(os.path.dirname(__file__), ".meta_oauth.json")
AD_ACCOUNT_ID = os.getenv("META_AD_ACCOUNT_ID", "")
APP_ID = os.getenv("META_APP_ID", "")

def _auth_headers(_ctx=None) -> dict:
    """Bearer token from the Facebook sign-in (meta_login.py). Read on every
    connection, so signing in again takes effect without restarting the agent."""
    if not os.path.exists(TOKEN_FILE):
        raise RuntimeError(
            "Not signed in to Facebook. Run: .venv312/bin/python facebook_ads_agent/meta_login.py"
        )
    tok = json.load(open(TOKEN_FILE))
    if tok.get("expires_at") and tok["expires_at"] < time.time():
        raise RuntimeError(
            "Facebook sign-in has expired. Run: .venv312/bin/python facebook_ads_agent/meta_login.py"
        )
    return {"Authorization": f"Bearer {tok['access_token']}"}


# Meta's server exposes ~117 tools, many of which change things (create, update,
# delete, activate, upload...). Only expose read-only ones to the model.
_WRITE_WORDS = ("create", "delete", "update", "upload", "activate", "boost", "duplicate",
                "connect", "finalize", "set_asset", "log_ui", "offer_report")
_READ_WORDS = ("_get", "_list", "_read", "insights", "library_search", "check_eligibility")


# Each tool schema is large (all read-only tools together are ~115k tokens per model
# call, which blows the Gemini free-tier limit), so by default expose a core set for
# account / ad set / performance / app (dataset) questions. META_TOOLS=all exposes
# every read-only tool.
CORE_TOOLS = {
    "ads_get_ad_accounts",          # ad accounts: name, status, currency, spend
    "ads_get_ad_entities",          # campaigns / ad sets / ads, with fields and insights
    "ads_insights_performance_trend",
    "ads_get_errors",               # delivery-blocking issues
    "ads_get_async_result",         # needed when a read returns an async job
    "ads_get_datasets",             # pixels / apps linked to the business
    "ads_get_dataset_details",      # app (dataset) metadata
    "ads_get_dataset_stats",        # app event volumes
    "ads_get_field_context",        # field/metric definitions
    "ads_get_help_article",
}
USE_ALL_TOOLS = os.getenv("META_TOOLS", "core").lower() == "all"


def read_only_tools(tool, readonly_context=None) -> bool:
    name = tool.name
    if any(w in name for w in _WRITE_WORDS) or not any(w in name for w in _READ_WORDS):
        return False
    return USE_ALL_TOOLS or name in CORE_TOOLS


meta_ads_mcp = McpToolset(
    connection_params=StreamableHTTPConnectionParams(url=MCP_URL, timeout=30.0),
    header_provider=_auth_headers,
    tool_filter=read_only_tools,
)

root_agent = Agent(
    model=os.getenv("ADK_MODEL", "gemini-flash-latest"),
    name="facebook_ads_agent",
    description="Answers questions about the Meta (Facebook) ad account, campaigns, ad sets and their performance.",
    instruction=f"""You are a Meta (Facebook) Ads assistant. Answer using the Meta Ads MCP tools.

Context:
- Default ad account: {AD_ACCOUNT_ID or "unknown - ask the user"}. Use it unless the user names another.
- Facebook app id: {APP_ID or "unknown"}.

Rules:
- Read-only. Never create, update, pause, delete or change budgets of anything,
  even if asked; explain that this agent is read-only.
- Always call a tool to get facts; never invent numbers or IDs.
- Keep answers short. Show money with its currency and state the date range for metrics
  (default to the last 7 days if the user does not say).
- If a tool returns an auth or permission error, explain what is missing
  (for example an expired token or the ads_read permission).""",
    tools=[meta_ads_mcp],
)
