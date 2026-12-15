"""Print the numbered steps from data/manual.txt."""

import re
from pathlib import Path

MANUAL = Path(__file__).parent / "data" / "manual.txt"
STEP = re.compile(r"^\s*(\d+)\.\s+(.+)$")


def read_steps(path=MANUAL):
    """Return the manual's title and its (number, instruction) steps."""
    lines = path.read_text(encoding="utf-8").splitlines()
    title = next((line.strip() for line in lines if line.strip()), "")
    steps = [(int(m[1]), m[2].strip()) for m in map(STEP.match, lines) if m]
    return title, steps


if __name__ == "__main__":
    title, steps = read_steps()
    print(title)
    for number, instruction in steps:
        print(f"Step {number}: {instruction}")
