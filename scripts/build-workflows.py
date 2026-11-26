import json
from pathlib import Path

root = Path(__file__).resolve().parent.parent
out = root / "workflows/comfyui/api"
out.mkdir(parents=True, exist_ok=True)

profiles = [
    ("photorealistic",
     "Juggernaut-XL_v9_RunDiffusionPhoto_v2.safetensors",
     1024, 1024, 25, 5, "dpmpp_2m", "karras"),

    ("fast",
     "DreamShaperXL_Turbo_dpmppSdeKarras_half_pruned_6.safetensors",
     768, 768, 6, 2, "dpmpp_sde", "karras"),

    ("anime",
     "Illustrious-XL-v1.0.safetensors",
     1024, 1024, 25, 5, "euler", "normal"),

    ("universal",
     "sd_xl_base_1.0.safetensors",
     768, 768, 20, 6, "euler", "normal"),

    ("portrait",
     "Juggernaut-XL_v9_RunDiffusionPhoto_v2.safetensors",
     768, 1024, 25, 5, "dpmpp_2m", "karras")
]

def node(kind, **inputs):
    return {
        "class_type": kind,
        "inputs": inputs
    }

for name, model, width, height, steps, cfg, sampler, scheduler in profiles:

    graph = {
        "1": node(
            "CheckpointLoaderSimple",
            ckpt_name=model
        ),
        "2": node(
            "CLIPTextEncode",
            text="High quality image",
            clip=["1", 1]
        ),
        "3": node(
            "CLIPTextEncode",
            text="blurry, distorted, low quality",
            clip=["1", 1]
        ),
        "4": node(
            "EmptyLatentImage",
            width=width,
            height=height,
            batch_size=1
        ),
        "5": node(
            "KSampler",
            seed=42,
            steps=steps,
            cfg=cfg,
            sampler_name=sampler,
            scheduler=scheduler,
            denoise=1.0,
            model=["1", 0],
            positive=["2", 0],
            negative=["3", 0],
            latent_image=["4", 0]
        ),
        "6": node(
            "VAEDecode",
            samples=["5", 0],
            vae=["1", 2]
        ),
        "7": node(
            "SaveImage",
            filename_prefix=f"LocalAI-{name}",
            images=["6", 0]
        )
    }

    path = out / f"{name}.json"
    path.write_text(json.dumps(graph, indent=2))
    print("Created:", path.name)
