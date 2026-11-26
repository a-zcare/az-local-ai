import json
import argparse
import urllib.request
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--json", action="store_true")
parser.add_argument("--existing", action="store_true")
args = parser.parse_args()

root = Path(__file__).resolve().parent.parent
config = {}

if (root / ".env").exists():
    config = dict(
        line.split("=", 1)
        for line in (root / ".env").read_text().splitlines()
        if "=" in line and not line.startswith("#")
    )

def port(key, default):
    return default if args.existing else config.get(key, default)

services = {
    "Ollama": (11434, "/api/tags"),
    "Open WebUI": (port("WEBUI_PORT", 3001), "/health"),
    "SearXNG": (port("SEARXNG_PORT", 8888), "/"),
    "Qdrant": (port("QDRANT_PORT", 6333), "/collections"),
    "n8n": (port("N8N_PORT", 5678), "/healthz"),
    "ComfyUI": (8190, "/system_stats"),
    "LiteLLM": (4000, "/health/readiness"),
    "MCP Gateway": (8010, "/docs")
}

def check(item):
    name, (port, path) = item
    start = time.monotonic()

    result = {
        "name": name,
        "port": int(port),
        "status": "UNREACHABLE"
    }

    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}{path}",
            timeout=3
        ) as response:
            result["status"] = "ONLINE"
            result["http"] = response.status
    except Exception as error:
        result["error"] = str(error)

    result["latency_ms"] = round(
        (time.monotonic() - start) * 1000
    )

    return result

with ThreadPoolExecutor(max_workers=4) as pool:
    results = list(pool.map(check, services.items()))

if args.json:
    print(json.dumps(results, indent=2))
else:
    print(f'{"SERVICE":20} {"PORT":7} {"STATUS":14} LATENCY')
    print("-" * 58)

    for r in results:
        print(
            f'{r["name"]:20} '
            f'{r["port"]:<7} '
            f'{r["status"]:14} '
            f'{r["latency_ms"]} ms'
        )
