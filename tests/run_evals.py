"""Score the copilot against questions with known answers."""
import asyncio
import re
import sys
from datetime import date
from pathlib import Path

import yaml

sys.path.append("agent")  # so Python can find agent/agent.py
from agent import ask

QUESTIONS = yaml.safe_load(Path("tests/eval_questions.yml").read_text())


def clean(text: str) -> str:
    """Make different ways of writing the same thing look the same."""
    text = re.sub(r"[\u2010-\u2015]", "-", text.lower())   # special dashes -> normal dash
    text = re.sub(r"[\u00a0\u2009\u202f]", " ", text)      # special spaces -> normal space
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)          # 5,276 -> 5276
    return re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text)     # 5th -> 5


def spellings(fact) -> list[str]:
    """Return every way of writing a fact that we accept."""
    if isinstance(fact, date):  # YAML turns 2016-02-05 into a date
        return [fact.strftime("%m-%d")] + [
            text
            for month in (fact.strftime("%B"), fact.strftime("%b"))
            for text in (f"{month} {fact.day}", f"{fact.day} {month}", f"{month} {fact:%d}")
        ]
    return fact


def missing_facts(answer: str, facts: list) -> list[str]:
    """Return the facts that the answer doesn't mention."""
    text = clean(answer)

    def found(spelling: str) -> bool:
        # (?<!\w) and (?!\w) match whole words only, so 78 isn't found inside 1780
        return re.search(rf"(?<!\w){re.escape(clean(spelling))}(?!\w)", text) is not None

    return [str(fact) for fact in facts if not any(found(s) for s in spellings(fact))]


if __name__ == "__main__":
    # Try one question: python tests/run_evals.py fewest_trips
    item = next(q for q in QUESTIONS if q["id"] == sys.argv[1])
    answer = asyncio.run(ask(item["question"]))
    print(answer)
    print("\nMissing facts:", missing_facts(answer, item["facts"]) or "none")