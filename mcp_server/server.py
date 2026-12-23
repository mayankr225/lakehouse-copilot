"""MCP server that gives an AI client read-only tools for the copilot lakehouse.

An AI client (Claude Desktop, the MCP Inspector or our own agent) starts this
program, asks which tools it offers, and calls them by name. The client never
connects to Databricks itself, so it can only do what these tools allow.
"""
import os
from functools import lru_cache

import sqlglot                              # SQL parser, used to check queries
from databricks.sdk import WorkspaceClient  # official Python client for Databricks
from databricks.sdk.service.sql import ExecuteStatementRequestOnWaitTimeout as OnTimeout
from fastmcp import FastMCP                 # handles the MCP protocol for us
from sqlglot import exp

# The only catalog the tools may read
CATALOG = "copilot"

# Limits for run_sql
SCHEMAS = {"bronze", "silver", "gold", "ops"}  # schemas the AI may query
MAX_ROWS = 200                                 # keeps answers small enough for the AI to read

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
            if table.name.startswith("doc_chunks"):  # docs are reached through search_docs
                continue
            tables.append({
                "table": table.full_name,            # e.g. copilot.gold.daily_trip_kpis
                "description": table.comment or "",  # written by 05_apply_descriptions
            })
    return tables

@mcp.tool
def describe_table(name: str) -> dict:
    """Describe one table in the copilot lakehouse: its purpose and its columns.

    Use this before writing SQL, to get the exact column names and what they mean.
    name is the full table name from list_tables, e.g. copilot.gold.daily_trip_kpis.
    Returns the table's description and each column's name, type and comment.
    """
    # Guardrail: refuse anything outside our catalog
    if not name.startswith(f"{CATALOG}."):
        return {"error": f"Table name must look like {CATALOG}.schema.table, got '{name}'"}
    # Return errors as text, so the AI can read them and try again
    try:
        table = workspace().tables.get(name)
    except Exception as e:
        return {"error": str(e)}
    return {
        "table": table.full_name,
        "description": table.comment or "",
        "columns": [
            {"name": col.name, "type": col.type_text, "comment": col.comment or ""}
            for col in table.columns or []
        ],
    }


# Not a tool (no @mcp.tool): a helper the AI can't call or skip.
def check_sql(query: str) -> str | None:
    """Return the reason a query is not allowed, or None if it may run."""
    # Parse the SQL into a tree, so we check what it does and not how it's spelled
    try:
        statements = sqlglot.parse(query, read="databricks")
    except sqlglot.errors.SqlglotError as e:
        return f"Could not parse the SQL: {e}"

    # Exactly one statement, and it must be a query. Blocks DROP, INSERT, "SELECT 1; DROP ..."
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        return "Only a single SELECT statement is allowed."

    # Every table must be in our catalog and schemas, even inside subqueries.
    # Names defined by the query itself (WITH x AS ...) are fine.
    cte_names = {cte.alias.lower() for cte in statements[0].find_all(exp.CTE)}
    for table in statements[0].find_all(exp.Table):
        if not table.db and table.name.lower() in cte_names:
            continue
        if table.catalog.lower() not in ("", CATALOG) or table.db.lower() not in SCHEMAS:
            return f"Not allowed: {table.sql(dialect='databricks')}. Use tables from list_tables."
    return None


@mcp.tool
def run_sql(query: str) -> dict:
    """Run one read-only SELECT query on the copilot lakehouse and return the rows.

    Use this to check real numbers, after describe_table has given you the column names.
    Write Databricks SQL with full table names, e.g. copilot.gold.daily_trip_kpis.
    Returns at most 200 rows, so aggregate or filter instead of selecting everything.
    If truncated is true, there were more rows than were returned.
    """
    problem = check_sql(query)
    if problem:
        return {"error": problem}  # refused before anything reaches Databricks

    try:
        # Use the warehouse from the environment variable, or the first one in the workspace
        warehouse_id = os.getenv("DATABRICKS_WAREHOUSE_ID") or next(iter(workspace().warehouses.list())).id
        response = workspace().statement_execution.execute_statement(
            statement=query,
            warehouse_id=warehouse_id,
            catalog=CATALOG,                   # lets gold.x mean copilot.gold.x
            row_limit=MAX_ROWS,                # enforced by Databricks, not by the AI
            wait_timeout="50s",                # wait up to 50 seconds...
            on_wait_timeout=OnTimeout.CANCEL,  # ...then stop the query
        )
    except Exception as e:
        return {"error": str(e)}

    # Return SQL mistakes as text, so the AI can fix the query and try again
    if response.status.state.value != "SUCCEEDED":
        error = response.status.error
        return {"error": error.message if error else f"Query {response.status.state.value}"}

    # Turn each row into {"column": value}, which is easier for the AI to read
    columns = [col.name for col in response.manifest.schema.columns]
    rows = response.result.data_array or []
    return {
        "rows": [dict(zip(columns, row)) for row in rows],
        "row_count": len(rows),
        "truncated": bool(response.manifest.truncated),
    }


# Runs only when this file is started as a program, not when it is imported by a test.
# mcp.run() waits for a client and talks to it over standard input and output.
if __name__ == "__main__":
    mcp.run()
