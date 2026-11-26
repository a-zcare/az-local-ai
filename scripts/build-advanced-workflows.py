import json
from pathlib import Path
from copy import deepcopy

root = Path(__file__).resolve().parent.parent
folder = root / "workflows/comfyui/api"

original = json.loads(
    (folder / "photorealistic.json").read_text()
)

schemas = json.loads(
    (root / "configs/comfyui-nodes.json").read_text()
)

def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}

def save(name, graph):
    (folder / f"{name}.json").write_text(
        json.dumps(graph, indent=2)
    )
    print("Created:", name)

# FaceDetailer
g = deepcopy(original)

g["8"] = node(
    "UltralyticsDetectorProvider",
    model_name="bbox/face_yolov8n.pt"
)

g["9"] = node(
    "SAMLoader",
    model_name="sam_vit_b_01ec64.pth",
    device_mode="CPU"
)

params = {}

for key, spec in schemas["FaceDetailer"]["input"]["required"].items():
    if len(spec) > 1 and isinstance(spec[1], dict):
        if "default" in spec[1]:
            params[key] = spec[1]["default"]
    if isinstance(spec[0], list):
        params[key] = spec[0][0]

params.update(
    image=["6", 0],
    model=["1", 0],
    clip=["1", 1],
    vae=["1", 2],
    positive=["2", 0],
    negative=["3", 0],
    bbox_detector=["8", 0],
    sam_model_opt=["9", 0],
    wildcard="",
    guide_size=512,
    max_size=768,
    steps=15,
    cfg=5,
    denoise=0.3,
    sampler_name="dpmpp_2m",
    scheduler="karras",
    cycle=1
)

g["10"] = node("FaceDetailer", **params)
g["7"]["inputs"]["images"] = ["10", 0]

save("face-detailer", g)

# IPAdapter face reference
g = deepcopy(original)

g["8"] = node("LoadImage", image="reference.png")

g["9"] = node(
    "IPAdapterUnifiedLoader",
    model=["1", 0],
    preset="PLUS FACE (portraits)"
)

g["10"] = node(
    "IPAdapter",
    model=["9", 0],
    ipadapter=["9", 1],
    image=["8", 0],
    weight=0.75,
    start_at=0.0,
    end_at=0.85,
    weight_type="standard"
)

g["5"]["inputs"]["model"] = ["10", 0]

save("face-reference", g)

# OpenPose: requires a prepared pose map
g = deepcopy(original)

g["8"] = node("LoadImage", image="pose.png")

g["9"] = node(
    "ControlNetLoader",
    control_net_name="control-lora-openposeXL2-rank256.safetensors"
)

g["10"] = node(
    "ControlNetApplyAdvanced",
    positive=["2", 0],
    negative=["3", 0],
    control_net=["9", 0],
    image=["8", 0],
    strength=0.8,
    start_percent=0.0,
    end_percent=0.85
)

g["5"]["inputs"]["positive"] = ["10", 0]
g["5"]["inputs"]["negative"] = ["10", 1]

save("openpose", g)

# CyberRealistic Z-Image Turbo GGUF
g = deepcopy(original)

g["1"] = node(
    "UnetLoaderGGUF",
    unet_name="zit_CyberRealistic_v9-Q4_K.gguf"
)

g["8"] = node(
    "CLIPLoaderGGUF",
    clip_name="Qwen3-4B-Q4_K_M.gguf",
    type="lumina2"
)

g["9"] = node(
    "VAELoader",
    vae_name="ae.safetensors"
)

g["10"] = node(
    "ModelSamplingAuraFlow",
    model=["1", 0],
    shift=3.0
)

g["2"]["inputs"]["clip"] = ["8", 0]

g["3"] = node(
    "ConditioningZeroOut",
    conditioning=["2", 0]
)

g["4"]["inputs"].update(
    width=768,
    height=768
)

g["5"]["inputs"].update(
    model=["10", 0],
    steps=9,
    cfg=1.0,
    sampler_name="euler",
    scheduler="simple"
)

g["6"]["inputs"]["vae"] = ["9", 0]

g["4"]["class_type"] = "EmptySD3LatentImage"

save("cyberrealistic-gguf", g)
