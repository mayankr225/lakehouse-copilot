"""MCP server that gives an AI client read-only tools for the copilot lakehouse.

An AI client (Claude Desktop, the MCP Inspector or our own agent) starts this
program, asks which tools it offers, and calls them by name. The client never
connects to Databricks itself, so it can only do what these tools allow.
"""
import os
from functools import lru_cache

from databricks.sdk import WorkspaceClient  # official Python client for Databricks
from fastmcp import FastMCP                 # handles the MCP protocol for us

# The only catalog the tools may read
CATALOG = "copilot"

# Name of the login saved by `databricks auth login` in ~/.databrickscfg.
# Set the environment variable to use a different login without editing the code.
PROFILE = os.getenv("DATABRICKS_CONFIG_PROFILE", "lakehouse")

# Create the server. Clients see this name when they connect.
mcp = FastMCP("lakehouse-copilot")


# lru_cache remembers the result, so we log in once and reuse the connection.
# Connecting on first use, not at startup, lets the server start and list its
# tools even when the login has expired.
@lru_cache
def workspace() -> WorkspaceClient:
    """Return a Databricks connection that uses the saved CLI login (no token in code)."""
    return WorkspaceClient(profile=PROFILE)


# @mcp.tool turns a normal function into a tool the AI can call. FastMCP sends the
# client the function's name, its parameters and types, and its docstring.
# The docstring is a prompt: the AI reads it to decide when to use the tool.
@mcp.tool
def list_tables() -> list[dict]:
    """List every table in the copilot lakehouse with a short description.

    Use this first when you don't know which table holds the data you need.
    Returns the full table name and what one row of the table represents.
    """
    tables = []
    # Unity Catalog names have three levels: catalog.schema.table.
    # Go through each schema (bronze, silver, gold, ops), then each table in it.
    for schema in workspace().schemas.list(catalog_name=CATALOG):
        if schema.name == "information_schema":  # Unity Catalog's own system views
            continue
        for table in workspace().tables.list(catalog_name=CATALOG, schema_name=schema.name):
            tables.append({
                "table": table.full_name,            # e.g. copilot.gold.daily_trip_kpis
                "description": table.comment or "",  # written by 05_apply_descriptions
            })
    return tables


# Runs only when this file is started as a program, not when it is imported by a test.
# mcp.run() waits for a client and talks to it over standard input and output.
if __name__ == "__main__":
    mcp.run()
