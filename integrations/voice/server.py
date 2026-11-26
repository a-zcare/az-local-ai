import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
COMPONENTS = set(os.environ.get("LAC_VOICE_COMPONENTS", "whisper,silero,kokoro").split(","))

app = FastAPI(title="Local AI Voice API", version="0.1.0")

lock = Lock()

class SpeechRequest(BaseModel):
    model: str = "local-tts"
    input: str = Field(min_length=1, max_length=4000)
    voice: str = "ru"
    response_format: str = "mp3"
    speed: float = 1.0

@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def studio():
    return (ROOT / "studio.html").read_text(encoding="utf-8")


@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/v1/models")
def models():
    available = []
    if COMPONENTS & {"silero", "kokoro"}:
        available.append("local-tts")
    if "whisper" in COMPONENTS:
        available.append("whisper-1")
    return {"object": "list", "data": [{"id": name, "object": "model"} for name in available]}

@app.post("/v1/audio/speech")
def speech(request: SpeechRequest):
    if request.response_format not in ("wav", "mp3"):
        raise HTTPException(400, "Unsupported audio format")

    if not 0.5 <= request.speed <= 2:
        raise HTTPException(400, "Invalid speed")

    language = (
        "ru" if request.voice in ("ru", "aidar")
        else "en"
    )

    if ("silero" if language == "ru" else "kokoro") not in COMPONENTS:
        raise HTTPException(503, "Requested voice is not installed")

    with lock, tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "speech.wav"

        subprocess.run([
            sys.executable,
            str(ROOT / "tts.py"),
            request.input,
            "--lang", language,
            "--output", str(wav)
        ], check=True, timeout=180)

        output = Path(tmp) / (
            "output." + request.response_format
        )

        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(wav),
            "-filter:a", f"atempo={request.speed}",
            str(output)
        ], check=True, timeout=60)

        return Response(
            output.read_bytes(),
            media_type=(
                "audio/wav"
                if request.response_format == "wav"
                else "audio/mpeg"
            )
        )

@app.post("/v1/audio/transcriptions")
def transcribe(
    file: UploadFile = File(...),
    model: str = Form("whisper-1"),
    language: str = Form("ru")
):
    whisper = shutil.which("whisper")

    if "whisper" not in COMPONENTS or not whisper:
        raise HTTPException(503, "Whisper not installed")

    data = file.file.read(25 * 1024 * 1024 + 1)

    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "Audio exceeds 25 MB")

    with lock, tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "input.audio"
        source.write_bytes(data)

        subprocess.run([
            whisper, str(source),
            "--model", "base",
            "--language", language or "ru",
            "--device", "cpu",
            "--fp16", "False",
            "--output_dir", tmp,
            "--output_format", "txt"
        ], check=True, timeout=600)

        return {
            "text": (Path(tmp) / "input.txt").read_text().strip()
        }
