"""The copilot agent: a model that investigates the lakehouse with the MCP tools."""
import asyncio
import json
import os
import sys

from databricks.sdk import WorkspaceClient
from fastmcp import Client
from pathlib import Path
from openai import OpenAI

MODEL = "system.ai.gpt-oss-120b"
PROFILE = os.getenv("DATABRICKS_CONFIG_PROFILE", "lakehouse")
SERVER = Path("mcp_server/server.py")  # FastMCP starts this file as the tool server
MAX_STEPS = 15  # stop a confused model from looping forever

# The model reads this before every question. We'll write a better one in Step 2.
SYSTEM_PROMPT = "You are an on-call data engineer. Use the tools to answer from real data."


def model_client() -> OpenAI:
    """Return a client that sends requests to models on Databricks."""
    config = WorkspaceClient(profile=PROFILE).config  # change 1: your saved login

    # Login tokens expire, so fetch a fresh one for each request
    def token() -> str:
        return config.authenticate()["Authorization"].removeprefix("Bearer ")

    # change 2: the address comes from the login too
    return OpenAI(base_url=f"{config.host}/ai-gateway/mlflow/v1", api_key=token)


async def ask(question: str) -> str:
    """Send one question to the model, along with the tools it may ask for."""
    llm = model_client()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]

    # Start the MCP server, and stop it when this block ends
    async with Client(SERVER) as mcp:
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

        for _ in range(MAX_STEPS):
            response = llm.chat.completions.create(model=MODEL, messages=messages, tools=tools)
            reply = response.choices[0].message

            # No tool requested: the model is done, so this is the answer
            if not reply.tool_calls:
                if reply.content:
                    return reply.content
                # gpt-oss sometimes ends a turn with only hidden reasoning and no
                # text or tool call. Ask it to carry on instead of returning nothing.
                messages.append({"role": "user", "content": "Continue: call the next tool, or give your final answer."})
                continue

            # Remember what the model asked for
            messages.append(reply.model_dump(exclude_none=True))

            # Run each tool it asked for and add the result to the conversation
            for call in reply.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")  # JSON text -> dict
                    print(f"-> {call.function.name} {args}")
                    # raise_on_error=False: errors come back as text, so the model can fix them
                    result = await mcp.call_tool(call.function.name, args, raise_on_error=False)
                    text = result.content[0].text if result.content else "No result"
                except json.JSONDecodeError as e:
                    text = f"The arguments were not valid JSON: {e}"

                # tool_call_id says which request this result belongs to
                messages.append({"role": "tool", "tool_call_id": call.id, "content": text})

    return f"Stopped after {MAX_STEPS} rounds without an answer."


# sys.argv[1] is the text you type after the file name in Terminal
if __name__ == "__main__":
    print(asyncio.run(ask(sys.argv[1])))