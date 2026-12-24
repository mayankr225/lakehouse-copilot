"""The copilot agent: a model that investigates the lakehouse with the MCP tools."""
import asyncio
import json
import os
import sys
import mlflow

from databricks.sdk import WorkspaceClient
from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport
from pathlib import Path
from openai import OpenAI

MODEL = "system.ai.gpt-oss-120b"
# Databricks gives an app its own login. Everywhere else, use the saved one.
IN_APP = "DATABRICKS_APP_NAME" in os.environ
PROFILE = None if IN_APP else os.getenv("DATABRICKS_CONFIG_PROFILE", "lakehouse")
SERVER = Path("mcp_server/server.py")  # FastMCP starts this file as the tool server
MAX_STEPS = 25  # a full investigation takes 11 to 24 rounds; also stops a confused model from looping forever

# The model reads this before every question. It's a separate file so git shows each change.
SYSTEM_PROMPT = Path("agent/prompt.md").read_text()
# Save a trace of every question in Databricks, using the same login
mlflow.set_tracking_uri(f"databricks://{PROFILE}" if PROFILE else "databricks")
mlflow.set_experiment("/Shared/lakehouse-copilot")  # the page where the traces appear
mlflow.openai.autolog()  # records every model call for us


def model_client() -> OpenAI:
    """Return a client that sends requests to models on Databricks."""
    config = WorkspaceClient(profile=PROFILE).config  # change 1: your saved login

    # Login tokens expire, so fetch a fresh one for each request
    def token() -> str:
        return config.authenticate()["Authorization"].removeprefix("Bearer ")

    # change 2: the address comes from the login too
    return OpenAI(base_url=f"{config.host}/ai-gateway/mlflow/v1", api_key=token)


def print_step(name: str, args: dict) -> None:
    """Show a tool call in Terminal. The app passes its own version of this."""
    print(f"-> {name} {args}")


@mlflow.trace(name="copilot", span_type="AGENT")
async def ask(question: str, on_step=print_step) -> str:
    """Send one question to the model, along with the tools it may ask for."""
    llm = model_client()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]

    # Start the MCP server, and stop it when this block ends.
    # The tool server is a separate program, so hand it our environment (it holds the app's login)
    async with Client(PythonStdioTransport(SERVER, env=dict(os.environ))) as mcp:
        # Describe each tool in the format the model expects.
        # The descriptions are the docstrings you wrote in server.py.
        tools = []
        for tool in await mcp.list_tools():
            tools.append({
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,  # which arguments it takes
                },
            })

        for step in range(MAX_STEPS):
            last_round = step == MAX_STEPS - 1
            if last_round:
                # Out of rounds: no more tools, so it has to answer with what it found
                messages.append({"role": "user", "content": "You are out of tool calls. Write your final answer now from what you found."})

            response = llm.chat.completions.create(
                model=MODEL, messages=messages, tools=tools,
                tool_choice="none" if last_round else "auto",
            )
            reply = response.choices[0].message

            # No tool requested: the model is done, so this is the answer
            if not reply.tool_calls:
                if reply.content:
                    return reply.content
                if last_round:
                    break
                # gpt-oss sometimes ends a turn with only hidden reasoning and no
                # text or tool call. Ask again, and this time it must call a tool.
                response = llm.chat.completions.create(
                    model=MODEL, messages=messages, tools=tools, tool_choice="required",
                )
                reply = response.choices[0].message
                if not reply.tool_calls:
                    continue

            # Remember what the model asked for, but not its hidden reasoning.
            # If it sees that again, it starts writing tool calls there instead of making them.
            assistant = reply.model_dump(exclude_none=True)
            assistant.pop("reasoning_content", None)
            messages.append(assistant)

            # Run each tool it asked for and add the result to the conversation
            for call in reply.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")  # JSON text -> dict
                    on_step(call.function.name, args)
                    # raise_on_error=False: errors come back as text, so the model can fix them
                    # A span is one timed step inside the trace
                    with mlflow.start_span(name=call.function.name, span_type="TOOL") as span:
                        span.set_inputs(args)
                        result = await mcp.call_tool(call.function.name, args, raise_on_error=False)
                        text = result.content[0].text if result.content else "No result"
                        span.set_outputs(text)
                except json.JSONDecodeError as e:
                    text = f"The arguments were not valid JSON: {e}"

                # tool_call_id says which request this result belongs to
                messages.append({"role": "tool", "tool_call_id": call.id, "content": text})

    return f"Stopped after {MAX_STEPS} rounds without an answer."


# sys.argv[1] is the text you type after the file name in Terminal
if __name__ == "__main__":
    print(asyncio.run(ask(sys.argv[1])))