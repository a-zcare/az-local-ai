import argparse
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("text")
parser.add_argument("--lang", choices=["ru", "en"], default="ru")
parser.add_argument("--output", default="speech.wav")
args = parser.parse_args()

output = Path(args.output).resolve()
output.parent.mkdir(parents=True, exist_ok=True)

if args.lang == "ru":
    import torch

    torch.set_num_threads(4)

    model, _ = torch.hub.load(
        repo_or_dir="snakers4/silero-models:e382298387332f2bf461fe6eadfde99104611b0c",
        model="silero_tts",
        language="ru",
        speaker="v4_ru",
        trust_repo=True
    )

    model.to("cpu")

    model.save_wav(
        text=args.text,
        speaker="aidar",
        sample_rate=48000,
        audio_path=str(output)
    )

else:
    import numpy as np
    import soundfile as sf
    from kokoro import KPipeline

    pipeline = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M")

    chunks = [
        audio
        for _, _, audio in pipeline(
            args.text,
            voice="am_michael"
        )
    ]

    if not chunks:
        raise RuntimeError("No audio generated")

    sf.write(str(output), np.concatenate(chunks), 24000)

print("Audio saved:", output)
