"""Generate demo/sample_prep.pdf: the default LabScribe demo, a one-page "lab manual" that uses desk items
anyone has at a hackathon (headphones as safety gear, a water bottle as the solvent, a chip from an open snack bag as the reagent,
a phone to record results). Five visually distinct steps; step 1 is safety-critical (headphones).

Run: python demo/make_sample_prep.py
"""
from pathlib import Path

from pdfgen import build

OUT = Path(__file__).parent / "sample_prep.pdf"

CONTENT = [[
    ("title", "Sample Prep"),
    ("h1", "Demo Lab - Student Procedure"),
    ("small", "Lab DL-01  |  Time: 5 minutes  |  Desk items only: headphones, water bottle, open bag of chips, phone"),
    ("gap", ""),
    ("h2", "Materials"),
    ("body", "Headphones (safety gear), a water bottle with a screw cap (solvent), an open bag of chips such as "
             "Stacy's pita chips (reagent), a phone with a camera (to record results)."),
    ("h2", "Safety"),
    ("body", "Put on your safety gear (headphones) before handling any materials and keep it on until the end. "
             "Open the solvent (water bottle) before you take out the reagent (chip). Record results (photo) only "
             "after the experiment has run. Close the bottle when you are done."),
    ("h2", "Procedure"),
    ("body", "Step 1: SAFETY - Put on your safety gear (headphones)."),
    ("body", "Step 2: Twist the water bottle cap open."),
    ("body", "Step 3: Take one chip out of the snack bag and hold it up."),
    ("body", "Step 4: Take a photo of your setup with your phone."),
    ("body", "Step 5: Close the water bottle cap."),
    ("h2", "Results"),
    ("body", "Your photo from step 4 is the record of this run. Keep it with your lab record."),
]]

if __name__ == "__main__":
    build(CONTENT, OUT, title="Sample Prep (Demo Lab)")
