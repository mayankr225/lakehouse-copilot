# Lakehouse Copilot

Lakehouse Copilot is a project to build an AI assistant for a Databricks lakehouse. The planned pieces are a bronze/silver/gold pipeline on NYC taxi data using Unity Catalog and Lakeflow Jobs, retrieval (RAG) over runbooks and table docs with Databricks vector search, a Python MCP server exposing read-only lakehouse tools, and an LLM agent that explains data incidents.

**Status: work in progress.** The repository currently contains only the project skeleton.

## Project layout

Each folder is a placeholder for the planned work described here.

- `pipeline/` - bronze, silver and gold pipeline code
- `metadata/` - table and column documentation
- `docs/runbooks/` - runbooks for handling data issues
- `docs/incidents/` - data incident write-ups
- `mcp_server/` - Python MCP server with read-only lakehouse tools
- `agent/` - LLM agent that explains data incidents
- `app/` - user-facing app
- `tests/` - tests
