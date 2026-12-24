"""Chat page for the lakehouse copilot."""
import asyncio
import csv
import re
import sys
from datetime import date
from pathlib import Path

import streamlit as st

sys.path.append("agent")  # so Python can find agent/agent.py
from agent import ask

# Shown on the start page: an icon, a label and the question it asks
EXAMPLES = [
    ("search", "Investigate a month", "Was anything wrong with the pipeline on any day in February 2016?"),
    ("rule", "Test our own checks", "Did our quality checks catch every wrong fare on February 20, 2016?"),
    ("bolt", "Get a quick fact", "Which day had the fewest taxi trips?"),
]


def tidy(text: str) -> str:
    """Fix the parts of an answer that Streamlit would display wrongly."""
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)  # line breaks inside table cells
    # Streamlit reads $...$ as a math formula, so write \$ everywhere except in code
    return re.sub(r"(`+[^`]*`+)|\$", lambda m: m.group(1) or r"\$", text)


@st.cache_data
def skyline() -> str:
    """Draw a city where every building is one day, as tall as that day's trips."""
    with open("app/daily_trips.csv") as f:
        days = list(csv.DictReader(f))  # exported from gold.daily_trip_kpis
    busiest = max(int(day["trips"]) for day in days)
    quietest = min(int(day["trips"]) for day in days)

    buildings = ""
    for day in days:
        trips = int(day["trips"])
        when = date.fromisoformat(day["trip_date"])
        css_class = "building quietest" if trips == quietest else "building"
        height = round(trips / busiest * 100)
        title = f"{when:%B} {when.day}, {when.year}: {trips} trips"
        buildings += f'<div class="{css_class}" style="height: {height}%" title="{title}"></div>'

    return (
        '<div class="city"><div class="moon"></div>'
        f'<div class="buildings">{buildings}</div>'
        '<div class="road"><div class="taxi"><i></i></div></div></div>'
    )


def show_step(name: str, args: dict) -> None:
    """Draw one tool call as a line that people can read."""
    if name == "run_sql":
        st.markdown(":material/database: Ran a query")
        st.code(args.get("query", ""), language="sql", wrap_lines=True)
    elif name == "describe_table":
        st.markdown(f":material/table: Read the columns of `{args.get('name', '')}`")
    elif name == "search_docs":
        st.markdown(f":material/menu_book: Searched the runbooks for “{args.get('question', '')}”")
    else:
        st.markdown(":material/list: Listed the tables")


def steps_label(steps: list) -> str:
    return f"Checked the data in {len(steps)} step{'s' if len(steps) != 1 else ''}"


def show_message(message: dict) -> None:
    """Draw one message from the chat history."""
    if message["role"] == "user":
        with st.container(key=f"question_{message['id']}"):
            st.markdown(tidy(message["content"]))
        return
    if message["steps"]:
        with st.expander(steps_label(message["steps"]), icon=":material/check:"):
            for name, args in message["steps"]:
                show_step(name, args)
    st.markdown(message["content"])


st.set_page_config(page_title="Lakehouse Copilot", page_icon="🚕", layout="centered")
st.html(Path("app/style.css"))  # the details that config.toml can't set

# Streamlit runs this whole file again after every click or message.
# session_state is the only thing that survives, so the chat lives there.
chat = st.session_state.setdefault("chat", [])

# Top bar: the name, and a button that clears the chat
with st.container(key="topbar", horizontal=True, vertical_alignment="center"):
    st.markdown("**Lakehouse Copilot**", width="stretch")
    if chat and st.button("New chat", icon=":material/add:"):
        chat.clear()
        st.rerun()

question = st.chat_input("Ask about a day, a zip code or a number that looks wrong")

# Start page, only until the first question. st.empty lets us remove it again.
start = st.empty()
if not chat and not question:
    with start.container(key="start"):
        st.title("What happened in the pipeline?")
        st.markdown("Ask about the NYC taxi data. The copilot queries the lakehouse, reads the runbooks and shows its evidence.")
        for number, column in enumerate(st.columns(len(EXAMPLES))):
            icon, label, example = EXAMPLES[number]
            # A click on an example works the same as typing it
            if column.button(f":material/{icon}:  \n**{label}**  \n{example}", key=f"example_{number}", width="stretch"):
                question = example
        st.caption("Each building below is one day of trips in January and February 2016. The gap is the January 23 blizzard.")
        st.html(skyline())

for message in chat:
    show_message(message)

if question:
    start.empty()
    asked = {"role": "user", "content": question, "id": len(chat)}
    show_message(asked)

    steps = []
    with st.status("Investigating...", expanded=True) as status:
        def on_step(name: str, args: dict) -> None:
            """The agent calls this before every tool call, so we can show it live."""
            steps.append((name, args))
            show_step(name, args)

        try:
            answer = tidy(asyncio.run(ask(question, on_step)))
            status.update(label=steps_label(steps), state="complete", expanded=False)
        except Exception as e:
            answer = f"The copilot couldn't finish: {e}"
            status.update(label="Stopped", state="error", expanded=False)

    chat += [asked, {"role": "assistant", "content": answer, "steps": steps}]
    st.rerun()  # draw the page again from the saved chat
