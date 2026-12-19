"""Confere os textos in AppStore/listing.md com os limites do App Store Connect.

    python3 scripts/check_listing.py

Each text is a fenced block whose tag names the field. Exit code 1 when one is too long or missing.
"""
import pathlib
import re
import sys

LIMITS = {"promo": 170, "description": 4000, "keywords": 100, "whatsnew": 4000, "notes": 4000}
INLINE = {"Name": 30, "Subtitle": 30}

text = (pathlib.Path(__file__).resolve().parent.parent / "AppStore" / "listing.md").read_text()
blocks = {tag: body.strip() for tag, body in re.findall(r"```(\w+)\n(.*?)```", text, flags=re.S)}
found = {field: blocks.get(field) for field in LIMITS}
for field in INLINE:
    row = re.search(rf"^\| {field} \| `([^`]*)`", text, flags=re.M)
    found[field] = row.group(1) if row else None

bad = False
for field, limit in {**INLINE, **LIMITS}.items():
    value = found[field]
    if value is None:
        print(f"{field:12} missing")
        bad = True
        continue
    over = len(value) > limit
    bad = bad or over
    print(f"{field:12} {len(value):5} of {limit:5}  {'TOO LONG' if over else 'ok'}")
if "keywords" in blocks and ", " in blocks["keywords"]:
    print("keywords     has a space after a comma: it counts against the limit")
    bad = True
sys.exit(1 if bad else 0)
