import ast
import json
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parent.parent
errors = []
count = 0

folders = [
    "scripts", "installer", "configs",
    "models", "integrations", "launcher",
    "workflows", "release", "tests"
]

files = [root / "install.sh"]

for folder in folders:
    files.extend((root / folder).rglob("*"))

for p in sorted(files):
    if not p.is_file():
        continue

    try:
        if p.suffix == ".py":
            ast.parse(p.read_text())
        elif p.suffix == ".json":
            json.loads(p.read_text())
        elif p.suffix == ".sh":
            subprocess.run(
                ["bash", "-n", str(p)],
                check=True
            )
        else:
            continue

        count += 1
        print("PASS", p.relative_to(root))

    except Exception as e:
        errors.append(str(p))
        print("FAIL", p.relative_to(root), e)

print(f"\nChecked: {count}")
print(f"Errors: {len(errors)}")

raise SystemExit(bool(errors))
