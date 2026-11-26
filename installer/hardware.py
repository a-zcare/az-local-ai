import json
import subprocess
from pathlib import Path

ram = int(
    Path("/proc/meminfo").read_text()
    .split("MemTotal:")[1].split()[0]
) / 1024 / 1024

gpu = None
vram = 0

try:
    result = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total",
            "--format=csv,noheader,nounits"
        ],
        text=True,
        stderr=subprocess.DEVNULL
    )

    devices = []

    for line in result.strip().splitlines():
        name, memory = line.rsplit(",", 1)
        devices.append((name.strip(), int(memory.strip())))

    gpu, vram = max(devices, key=lambda x: x[1])

except (OSError, ValueError, subprocess.SubprocessError):
    pass

if vram >= 24000 and ram >= 60:
    profile = "professional"
elif vram >= 15000 and ram >= 30:
    profile = "advanced"
elif vram >= 7500 and ram >= 7:
    profile = "standard"
else:
    profile = "lite"

result = {
    "ram_gib": round(ram, 2),
    "gpu": gpu,
    "vram_mib": vram,
    "recommended_profile": profile,
    "parallel_models": 1,
    "image_generation": vram >= 7500,
    "low_memory_mode": ram < 12
}

print(json.dumps(result, indent=2))
