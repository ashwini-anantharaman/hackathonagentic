"""Cognee memory for the lab data.

Usage:
    python memory_app.py load              # store every file in data/ in the "lab" dataset
    python memory_app.py ask "question"    # recall from that memory (works after a restart)
"""

import asyncio
import pathlib
import sys

from dotenv import load_dotenv

# Load LLM / embedding settings from .env before Cognee reads its config.
load_dotenv(pathlib.Path(__file__).parent / ".env")

import cognee  # noqa: E402

DATASET = "lab"
DATA_DIR = pathlib.Path(__file__).parent / "data"


async def load():
    files = sorted(p for p in DATA_DIR.glob("*") if p.is_file())
    if not files:
        print(f"No files found in {DATA_DIR}")
        return
    for path in files:
        text = path.read_text(encoding="utf-8")
        await cognee.remember(f"Source: {path.name}\n\n{text}", dataset_name=DATASET)
        print(f"Loaded {path.name}")
    print("Done. Memory is stored on disk; you can quit now.")


async def ask(question):
    results = await cognee.recall(question)
    if not results:
        print("No results. Run `python memory_app.py load` first.")
        return
    for result in results:
        print(result)


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "load":
        asyncio.run(load())
    elif command == "ask" and len(sys.argv) > 2:
        asyncio.run(ask(" ".join(sys.argv[2:])))
    else:
        print('Usage: python memory_app.py load | ask "your question"')
        sys.exit(1)


if __name__ == "__main__":
    main()
