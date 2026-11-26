"""Detect supported acceleration in the product's Linux environment."""
import json
import subprocess
from pathlib import Path

MODES = ("auto", "gpu", "cpu")
SMI = Path("/usr/lib/wsl/lib/nvidia-smi")


def nvidia_devices():
    if not Path("/dev/dxg").exists() or not SMI.is_file():
        return []
    try:
        result = subprocess.run(
            [str(SMI), "--query-gpu=name,driver_version,memory.total,compute_cap",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True, timeout=10,
        )
        devices = []
        for line in result.stdout.splitlines():
            name, driver, mib, capability = [field.strip() for field in line.rsplit(",", 3)]
            generation = tuple(map(int, capability.split(".")))
            if generation >= (6, 0) and int(driver.split(".")[0]) >= 531:
                devices.append({"name": name, "driver": driver, "vram_mib": int(mib),
                                "compute_capability": capability})
        return devices
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def resolve(mode, env):
    if mode == "cpu":
        return "cpu", "CPU explicitly selected"
    devices = nvidia_devices()
    reason = "Compatible NVIDIA CUDA device is unavailable in WSL2"
    if devices:
        reason = "Docker NVIDIA runtime is unavailable"
        try:
            result = subprocess.run(["docker", "info", "--format", "{{json .Runtimes}}"],
                                    env=env, capture_output=True, text=True, check=True, timeout=12)
            runtimes = json.loads(result.stdout)
            if isinstance(runtimes, dict) and "nvidia" in runtimes:
                return "gpu", devices[0]["name"]
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if mode == "gpu":
        raise RuntimeError(reason + ". Select Auto or CPU to use CPU inference.")
    return "cpu", reason
