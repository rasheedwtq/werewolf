"""
strip_bom.py - Remove UTF-8 BOM from text files in the project directory.
Run via:  python strip_bom.py
or:       build.bat  (step 4/5)
"""
import os
import sys

EXTS = (".py", ".bat", ".yaml", ".yml", ".txt", ".cfg", ".toml", ".md", ".spec")
HERE = os.path.dirname(os.path.abspath(__file__))

cleaned = []
for name in os.listdir(HERE):
    if not name.endswith(EXTS):
        continue
    p = os.path.join(HERE, name)
    if not os.path.isfile(p):
        continue
    try:
        with open(p, "rb") as f:
            data = f.read()
    except Exception as e:
        print(f"  [skip] {name}: {e}")
        continue
    n = 0
    while data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
        n += 1
    if n:
        try:
            with open(p, "wb") as f:
                f.write(data)
            cleaned.append((name, n))
        except Exception as e:
            print(f"  [error] {name}: {e}")

if cleaned:
    print(f"  Cleaned {len(cleaned)} file(s):")
    for name, n in cleaned:
        print(f"    - {name}: removed {n} BOM(s)")
else:
    print("  No BOM found - all files clean.")

# Always exit 0 (this script should never fail)
sys.exit(0)
