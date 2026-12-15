"""Seed SAMPLE Cognee memories for the demo students maya and jordan (sample data only, not real students), so the
instructor dashboard has a class to show. Each sentence uses the same format LabScribe writes for a real mistake card,
in that student's own dataset (student_maya, student_jordan). Re-running first forgets those two datasets.

Run (server stopped: Cognee's local databases take one process at a time):
    .venv/bin/python demo/seed_memories.py
"""
import asyncio
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("CACHING", "false")
os.chdir(Path(__file__).resolve().parent.parent)
from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")
import cognee  # noqa: E402

PHOTO = "Take a photo of your setup with your iPhone"
BOTTLE = "Twist the water bottle cap open"
GEAR = "Put on your safety gear (headphones)"
SAMPLE = {
    "student_maya": [
        f"Student maya made a wrong_order mistake on step 2 ({BOTTLE}): You held up your iPhone to take a photo, which "
        f"is step 4, before opening the water bottle. Step 2 comes first: {BOTTLE}.",
        f"Student maya made a wrong_order mistake on step 2 ({BOTTLE}): You took the photo of your setup (step 4) before "
        f"twisting the water bottle cap open, so the record shows an experiment that has not run. Open the bottle first.",
    ],
    "student_jordan": [
        f"Student jordan made a missing_ppe mistake on step 1 ({GEAR}): You picked up the water bottle before putting on "
        f"your headphones. Step 1 comes first: {GEAR}.",
        f"Student jordan finished step 1 ({GEAR}) correctly in the next session: headphones on before touching any "
        f"materials, so the safety-gear habit is fixed.",
    ],
}


async def main():
    existing = {d.name for d in await cognee.datasets.list_datasets()}
    for ds, sentences in SAMPLE.items():
        if ds in existing:
            await cognee.forget(dataset=ds)
        for text in sentences:
            t = time.time()
            await cognee.remember(text, dataset_name=ds, self_improvement=False)
            print(f"[seed] {ds} in {time.time() - t:.1f}s: {text[:90]}", flush=True)
    print("[seed] datasets:", sorted(d.name for d in await cognee.datasets.list_datasets()), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
    sys.exit(0)
