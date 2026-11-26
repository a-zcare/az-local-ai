import json
from pathlib import Path

workflow = {
    "1": {
        "class_type": "UNETLoader",
        "inputs": {
            "unet_name": "wan2.1_t2v_1.3B_fp16.safetensors",
            "weight_dtype": "default"
        }
    },
    "2": {
        "class_type": "CLIPLoader",
        "inputs": {
            "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
            "type": "wan",
            "device": "cpu"
        }
    },
    "3": {
        "class_type": "VAELoader",
        "inputs": {
            "vae_name": "wan_2.1_vae.safetensors"
        }
    },
    "4": {
        "class_type": "ModelSamplingSD3",
        "inputs": {
            "model": ["1", 0],
            "shift": 8.0
        }
    },
    "5": {
        "class_type": "CLIPTextEncode",
        "inputs": {
            "clip": ["2", 0],
            "text": "A red fox walking slowly through a snowy forest, cinematic, realistic, smooth movement"
        }
    },
    "6": {
        "class_type": "CLIPTextEncode",
        "inputs": {
            "clip": ["2", 0],
            "text": "blurry, distorted, flickering, low quality, watermark"
        }
    },
    "7": {
        "class_type": "EmptyHunyuanLatentVideo",
        "inputs": {
            "width": 480,
            "height": 272,
            "length": 33,
            "batch_size": 1
        }
    },
    "8": {
        "class_type": "KSampler",
        "inputs": {
            "model": ["4", 0],
            "positive": ["5", 0],
            "negative": ["6", 0],
            "latent_image": ["7", 0],
            "seed": 42,
            "steps": 20,
            "cfg": 6.0,
            "sampler_name": "uni_pc",
            "scheduler": "simple",
            "denoise": 1.0
        }
    },
    "9": {
        "class_type": "VAEDecode",
        "inputs": {
            "samples": ["8", 0],
            "vae": ["3", 0]
        }
    },
    "10": {
        "class_type": "CreateVideo",
        "inputs": {
            "images": ["9", 0],
            "fps": 16.0
        }
    },
    "11": {
        "class_type": "SaveVideo",
        "inputs": {
            "video": ["10", 0],
            "filename_prefix": "LocalAI-Video",
            "format": "mp4",
            "codec": "h264"
        }
    }
}

path = Path("workflows/comfyui/api/text-to-video.json")
path.write_text(json.dumps(workflow, indent=2) + "\n")

print("Video workflow created:", path)
