import json
from pathlib import Path
from copy import deepcopy

root = Path(__file__).resolve().parent.parent
folder = root / "workflows/comfyui/api"

original = json.loads(
    (folder / "universal.json").read_text()
)

def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}

def save(name, graph):
    path = folder / f"{name}.json"
    path.write_text(json.dumps(graph, indent=2))
    print("Created:", path.name)

# Image-to-Image
graph = deepcopy(original)

graph["4"] = node(
    "LoadImage", image="input.png"
)

graph["8"] = node(
    "VAEEncode",
    pixels=["4", 0],
    vae=["1", 2]
)

graph["5"]["inputs"].update(
    latent_image=["8", 0],
    denoise=0.45
)

graph["7"]["inputs"]["filename_prefix"] = "LocalAI-Edit"

save("image-to-image", graph)

# Inpainting
graph = deepcopy(original)

graph["4"] = node(
    "LoadImage", image="masked-input.png"
)

graph["8"] = node(
    "VAEEncodeForInpaint",
    pixels=["4", 0],
    mask=["4", 1],
    vae=["1", 2],
    grow_mask_by=6
)

graph["5"]["inputs"].update(
    latent_image=["8", 0],
    denoise=0.85
)

graph["7"]["inputs"]["filename_prefix"] = "LocalAI-Inpaint"

save("inpainting", graph)

# Upscaling
graph = {
    "1": node(
        "LoadImage",
        image="input.png"
    ),
    "2": node(
        "UpscaleModelLoader",
        model_name="RealESRGAN_x4plus.pth"
    ),
    "3": node(
        "ImageUpscaleWithModel",
        upscale_model=["2", 0],
        image=["1", 0]
    ),
    "4": node(
        "SaveImage",
        filename_prefix="LocalAI-Upscale",
        images=["3", 0]
    )
}

save("upscale", graph)
