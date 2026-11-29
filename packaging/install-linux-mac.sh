#!/bin/sh
# Install or update Annotald 2 and Treebank Studio (Linux and macOS).
#
#   sh install-linux-mac.sh
#
# Installs the newest treebankstudio-*.whl and annotald2-*.whl in the
# packages/ folder next to this script. It uses uv, a small installer for Python programs; if uv is
# missing it installs it first (from astral.sh, into ~/.local/bin). uv
# brings its own Python, so nothing else is needed.
#
# Uninstall:  uv tool uninstall annotald2
#             uv tool uninstall treebankstudio
set -e
here=$(cd "$(dirname "$0")" && pwd)/packages
tbs=$(ls "$here"/treebankstudio-*.whl 2>/dev/null | sort -V | tail -n 1)
ann=$(ls "$here"/annotald2-*.whl 2>/dev/null | sort -V | tail -n 1)
if [ -z "$tbs" ] && [ -z "$ann" ]; then
    echo "No treebankstudio-*.whl or annotald2-*.whl file found in $here." >&2
    exit 1
fi
orig_path="$PATH"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
    # uv is downloaded with curl or, if there is no curl, with wget
    if command -v curl >/dev/null 2>&1; then
        echo "Installing uv (the installer for Python programs) ..."
        curl -LsSf https://astral.sh/uv/install.sh | sh
    elif command -v wget >/dev/null 2>&1; then
        echo "Installing uv (the installer for Python programs) ..."
        wget -qO- https://astral.sh/uv/install.sh | sh
    else
        echo "To install, this script first downloads uv (an installer for Python" >&2
        echo "programs), which needs curl or wget. Neither is installed. Install" >&2
        echo "curl, then run 'sh install-linux-mac.sh' again:" >&2
        echo >&2
        if command -v apt-get >/dev/null 2>&1; then
            echo "    sudo apt install curl" >&2
        elif command -v dnf >/dev/null 2>&1; then
            echo "    sudo dnf install curl" >&2
        elif command -v yum >/dev/null 2>&1; then
            echo "    sudo yum install curl" >&2
        elif command -v pacman >/dev/null 2>&1; then
            echo "    sudo pacman -S curl" >&2
        elif command -v zypper >/dev/null 2>&1; then
            echo "    sudo zypper install curl" >&2
        elif command -v apk >/dev/null 2>&1; then
            echo "    sudo apk add curl" >&2
        else
            echo "    (with your system's package manager; the package is called curl)" >&2
        fi
        exit 1
    fi
    export PATH="$HOME/.local/bin:$PATH"
fi
for wheel in "$tbs" "$ann"; do
    [ -n "$wheel" ] || continue
    echo "Installing $(basename "$wheel") ..."
    uv tool install --force --python 3.12 "$wheel"
done
# make sure the folder with the commands is on the PATH of new terminals
# (asked with the PATH as it was, or uv thinks it is there already)
PATH="$orig_path" "$(command -v uv)" tool update-shell >/dev/null 2>&1 || true
echo
echo "Done. Open a new terminal and type:  annotald2 --help   (and  treebankstudio --help)"
