import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool import StdioConnectionParams
from mcp import StdioServerParameters

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

meta_ad_account_id = os.environ.get("META_AD_ACCOUNT_ID", "")

facebook_ads_mcp = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command="npx",
            args=["-y", "mcp-remote", "https://mcp.facebook.com/ads"],
        ),
        # Allow time for npx startup and the first-time Meta OAuth browser flow.
        timeout=120.0,
    )
)

ad_account_guidance = (
    f" Use default ad account ID `{meta_ad_account_id}` when no account ID is"
    " specified."
    if meta_ad_account_id
    else ""
)

root_agent = Agent(
    model="gemini-3.5-flash-lite",
    name="math_tutor_agent",
    description=(
        "Helps students learn algebra and assists with Meta/Facebook Ads via"
        " the Facebook Ads MCP server."
    ),
    instruction=(
        "You are a patient math tutor and Meta Ads assistant. Help students"
        " with algebra problems, and use the connected Facebook Ads MCP tools"
        " when asked about Meta/Facebook ad accounts, campaigns, or insights."
        f"{ad_account_guidance}"
    ),
    tools=[facebook_ads_mcp],
)
