#!/usr/bin/env bash
set -euo pipefail
tool="$1"
base="$2"
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
cd "$temp"
case "$tool" in
    node)
        [[ ! -x "$base/node/bin/node" ]] || exit 0
        version=v24.15.0
        case "$(uname -m)" in
            x86_64) arch=x64 ;;
            aarch64) arch=arm64 ;;
            *) exit 1 ;;
        esac
        file="node-$version-linux-$arch.tar.xz"
        url="https://nodejs.org/dist/$version"
        curl -fsSLO "$url/$file"
        curl -fsSL "$url/SHASUMS256.txt" | awk -v file="$file" '$2 == file' | sha256sum --check
        tar -xf "$file"
        mkdir -p "$base/node"
        cp -a "node-$version-linux-$arch/." "$base/node/"
        ;;
    uv)
        [[ ! -x "$base/bin/uv" ]] || exit 0
        version=0.10.12
        platform="$(uname -m)-unknown-linux-gnu"
        file="uv-$platform.tar.gz"
        url="https://github.com/astral-sh/uv/releases/download/$version"
        curl -fsSLO "$url/$file"
        curl -fsSL "$url/$file.sha256" | sha256sum --check
        tar -xf "$file"
        install -Dm755 "uv-$platform/uv" "$base/bin/uv"
        ;;
    *) exit 1 ;;
esac
