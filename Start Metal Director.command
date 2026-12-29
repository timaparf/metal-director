#!/bin/bash
# Double-click on macOS, or run with bash on Linux.
set -eu
cd "$(dirname "$0")"
on_exit() {
    if [ "$1" -ne 0 ] && [ -t 0 ]; then
        echo
        echo "Could not start. Check the message above, your Internet connection and folder permissions."
        read -r -p "Press Enter to close." _ || true
    fi
}
trap 'on_exit $?' EXIT
echo "Metal Director"
case "$(uname -s)-$(uname -m)" in
    Darwin-*)
        if [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 15 ]; then
            echo "Metal Director needs macOS 15 or later for OpenCV."
            exit 1
        fi
        if [ "$(uname -m)" = arm64 ]; then
            target=aarch64-apple-darwin
            digest=181427362c2020b901e316118aecf7f1c8960a5cba34981c597e2dde35b01793
        else
            target=x86_64-apple-darwin
            digest=7acd7e68e2acfc14a3ef90b9b542083a098cd2a34372827cc3169482b7516391
        fi ;;
    Linux-x86_64)
        target=x86_64-unknown-linux-gnu
        digest=f047c0214cc4e037b2189b0d48be9e499bb51d8342fe981d4584b2e1414f9740 ;;
    Linux-aarch64)
        target=aarch64-unknown-linux-gnu
        digest=afa942232391bfac4d2be350fc27cb5d9cff324ec3f1e6c512d7d3d9d59d8737 ;;
    *) echo "Unsupported operating system or processor. See README.md."; exit 1 ;;
esac

runtime="local/launcher/py31318-$target"
if [ ! -x "$runtime/python/bin/python3" ]; then
    echo "First setup - downloading a private copy of Python..."
    mkdir -p local/launcher
    stage=$(mktemp -d local/launcher/install.XXXXXX)
    trap 'status=$?; rm -rf "$stage"; on_exit $status' EXIT
    url="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-$target-install_only.tar.gz"
    curl -fL --progress-bar --retry 2 --connect-timeout 20 -o "$stage/python.tar.gz" "$url"
    if command -v sha256sum >/dev/null; then
        echo "$digest  $stage/python.tar.gz" | sha256sum -c -
    else
        echo "$digest  $stage/python.tar.gz" | shasum -a 256 -c -
    fi
    tar -xzf "$stage/python.tar.gz" -C "$stage"
    rm "$stage/python.tar.gz"
    "$stage/python/bin/python3" -I -c 'import os, sys; os.rename(*sys.argv[1:])' "$stage" "$runtime"
    trap 'on_exit $?' EXIT
fi
"$runtime/python/bin/python3" -I -u launch.py "$@"
