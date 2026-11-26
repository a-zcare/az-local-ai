#!/usr/bin/env bash
set -u

echo "===================================="
echo " Local AI Center - System Check"
echo "===================================="

echo
echo "===== OPERATING SYSTEM ====="
uname -srm
cat /etc/os-release | grep PRETTY_NAME

if grep -qi microsoft /proc/version; then
    echo "Environment: WSL"
    if grep -qi wsl2 /proc/sys/kernel/osrelease; then
        echo "WSL2: OK"
    else
        echo "WSL2: NOT CONFIRMED"
    fi
else
    echo "Environment: Native Linux"
fi

echo
echo "===== MEMORY ====="
free -h

echo
echo "===== STORAGE ====="
df -h "$HOME"

echo
echo "===== PROCESSOR ====="
lscpu | grep -E 'Model name|Architecture'

echo
echo "===== GPU ====="
if command -v nvidia-smi >/dev/null; then
    nvidia-smi \
      --query-gpu=name,memory.total,driver_version \
      --format=csv
elif command -v rocm-smi >/dev/null; then
    rocm-smi
else
    echo "GPU acceleration not detected"
fi

echo
echo "===== SOFTWARE ====="
for cmd in docker ollama git curl python3 uv node npm; do
    if command -v "$cmd" >/dev/null; then
        echo "$cmd: INSTALLED"
    else
        echo "$cmd: MISSING"
    fi
done

echo
echo "===== DOCKER ====="
docker compose version 2>/dev/null || true
docker info >/dev/null 2>&1 \
    && echo "Docker engine: READY" \
    || echo "Docker engine: NOT READY"

echo
echo "===== PORTS ====="
for port in 3001 4000 5678 6333 8010 8190 8888 11434; do
    if ss -ltnH "sport = :$port" | grep -q .; then
        echo "$port: IN USE"
    else
        echo "$port: FREE"
    fi
done

echo
echo "System check completed."
