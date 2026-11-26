import os
from pathlib import Path
import subprocess
import sys
from mcp.server.fastmcp import FastMCP

BASE = Path(os.environ.get("LOCAL_AI_HOME", str(Path.home() / "local-ai"))).expanduser().resolve()
ROOT = (BASE / "workspace").resolve()
mcp = FastMCP("Local Documents")

def safe_path(filename):
    p = (ROOT / filename).resolve()
    if not p.is_relative_to(ROOT):
        raise ValueError("Access denied")
    if not p.is_file():
        raise ValueError("File not found")
    if p.stat().st_size > 100 * 1024 * 1024:
        raise ValueError("File exceeds 100 MB")
    return p

def run(env, script, filename):
    p = safe_path(filename)
    result = subprocess.run(
        [
            str(BASE / env / "bin/python"),
            str(BASE / "tools" / script),
            str(p)
        ],
        capture_output=True,
        text=True,
        timeout=600
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:])
    return result.stdout[:100000]

@mcp.tool()
def convert_document(filename: str) -> str:
    """Convert a local PDF or Word document to Markdown."""
    return run("docling-env", "docling_convert.py", filename)

@mcp.tool()
def recognize_image(filename: str) -> str:
    """Recognize English text in a local image using OCR."""
    return run("paddle-env", "ocr_image.py", filename)

if __name__ == "__main__":
    mcp.run(transport="stdio")
