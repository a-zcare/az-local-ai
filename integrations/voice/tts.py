import argparse
import hashlib
import os
import tempfile
from pathlib import Path

KOKORO_REPO = "hexgrad/Kokoro-82M"
KOKORO_REVISION = "f3ff3571791e39611d31c381e3a41a3af07b4987"
SILERO_URL = "https://models.silero.ai/models/tts/ru/v4_ru.pt"
SILERO_SHA256 = "896ab96347d5bd781ab97959d4fd6885620e5aab52405d3445626eb7c1414b00"


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def silero_model(torch):
    cache = Path(torch.hub.get_dir()) / "checkpoints"
    cache.mkdir(parents=True, exist_ok=True)
    model = cache / f"silero-v4-ru-{SILERO_SHA256[:12]}.pt"
    if not model.exists():
        with tempfile.TemporaryDirectory(dir=cache) as staging:
            download = Path(staging) / model.name
            torch.hub.download_url_to_file(SILERO_URL, str(download), hash_prefix=SILERO_SHA256)
            download.replace(model)
    if digest(model) != SILERO_SHA256:
        raise RuntimeError(f"Silero cache checksum mismatch. Remove {model} and retry.")
    return torch.package.PackageImporter(str(model)).load_pickle("tts_models", "model")


def synthesize(text, language, output):
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
    import torch

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    with torch.inference_mode():
        if language == "ru":
            model = silero_model(torch)
            model.to("cpu")
            model.save_wav(text=text, speaker="aidar", sample_rate=48000, audio_path=str(output))
        else:
            import numpy as np
            import soundfile as sf
            from huggingface_hub import hf_hub_download
            from kokoro import KModel, KPipeline

            assets = {
                name: hf_hub_download(KOKORO_REPO, name, revision=KOKORO_REVISION)
                for name in ("config.json", "kokoro-v1_0.pth", "voices/am_michael.pt")
            }
            model = KModel(repo_id=KOKORO_REPO, config=assets["config.json"], model=assets["kokoro-v1_0.pth"])
            pipeline = KPipeline(lang_code="a", repo_id=KOKORO_REPO, model=model, device="cpu")
            chunks = [
                audio.numpy() for _, _, audio in pipeline(text, voice=assets["voices/am_michael.pt"])
                if audio is not None
            ]
            if not chunks:
                raise RuntimeError("Kokoro produced no audio")
            sf.write(str(output), np.concatenate(chunks), 24000)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("text")
    parser.add_argument("--lang", choices=["ru", "en"], default="ru")
    parser.add_argument("--output", default="speech.wav")
    args = parser.parse_args()

    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    synthesize(args.text, args.lang, output)
    print("Audio saved:", output)


if __name__ == "__main__":
    main()
