import json
from pathlib import Path

TEMPLATE_DIR = Path("templates")

def load(name: str):
    path = TEMPLATE_DIR / f"{name}.json"
    return json.loads(path.read_text())