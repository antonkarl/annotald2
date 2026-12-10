"""Build the download of Annotald 2 with Treebank Studio:

    python3 tools/release.py [--force]

-> dist/annotald-tbs-v<version>.zip, holding the folder annotald-tbs-v<version>/:

    install-windows.cmd        installs or updates both programs on Windows
    install-linux-mac.sh       the same on Linux and macOS
    annotald-guide.html        getting started (packaging/annotald-guide.html)
    treebankstudio-guide.html  searching corpora, getting started
    treebankstudio-manual.html Treebank Studio's manual (both from
                               treebankstudio/packaging/, the export; the guide
                               from packaging/ for an export that has none)
    annotald-keys.html         the default keys (packaging/annotald-keys.html)
    example-settings.js        a copy of the built-in settings to start from
                               (src/annotald2/default_settings.js)
    example/                   a few trees, two checks and an annotald.toml
    LICENSE                    GPL 3
    packages/                  annotald2-<version>-py3-none-any.whl,
                               treebankstudio-<its version>-py3-none-any.whl,
                               install-windows.ps1 (run by install-windows.cmd)

<version> is Annotald's (src/annotald2/__init__.py), the one the download is
known by. Treebank Studio's wheel is built from treebankstudio/, the copy of
its code exported into this repository (treebankstudio/EXPORTED-FROM.txt), and
keeps its own number (treebankstudio/pyproject.toml): a release moves to a newer
Treebank Studio only when a new export is committed. A finished download is
never overwritten without --force.
"""
from __future__ import annotations

import argparse
import re
import tomllib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from annotald2 import __version__  # noqa: E402

TBS = ROOT / "treebankstudio"   # Treebank Studio's exported code


def windows_text(src: Path, dst: Path) -> None:
    """A script for Windows, with Windows line endings (cmd.exe misreads some
    batch files with \\n alone)."""
    text = src.read_text(encoding="ascii")
    dst.write_bytes(text.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="overwrite an existing download of this version")
    args = ap.parse_args()
    name = f"annotald-tbs-v{__version__}"
    bundle = ROOT / "dist" / f"{name}.zip"
    if bundle.exists() and not args.force:
        raise SystemExit(f"{bundle} exists (perhaps already sent): raise the version, or --force")
    tbs_version = tomllib.loads((TBS / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    out = ROOT / "dist" / name
    if out.exists():
        shutil.rmtree(out)
    pkg = out / "packages"
    pkg.mkdir(parents=True)

    shutil.rmtree(ROOT / "build", ignore_errors=True)  # setuptools would reuse stale files from it
    for project in (ROOT, TBS):
        subprocess.run(["uv", "build", "--wheel", "-q", "--out-dir", str(pkg)], cwd=project, check=True)
    (pkg / ".gitignore").unlink(missing_ok=True)  # written by uv build
    if not (pkg / f"treebankstudio-{tbs_version}-py3-none-any.whl").exists():
        raise SystemExit(f"no Treebank Studio {tbs_version} wheel was built")
    windows_text(ROOT / "packaging" / "install-windows.ps1", pkg / "install-windows.ps1")
    windows_text(ROOT / "packaging" / "install-windows.cmd", out / "install-windows.cmd")
    shutil.copy(ROOT / "packaging" / "install-linux-mac.sh", out / "install-linux-mac.sh")
    (out / "install-linux-mac.sh").chmod(0o755)
    for guide in ("annotald-guide.html", "treebankstudio-guide.html", "treebankstudio-manual.html"):
        # Treebank Studio's guides come with its export; older exports have none
        source = next((p for p in (TBS / "packaging" / guide, ROOT / "packaging" / guide) if p.exists()), None)
        if source is None:
            continue
        text = source.read_text(encoding="utf-8")
        # parts only for Treebank Studio's own download (install.sh, the IcePaHC zip)
        text = re.sub(r'<(span|div) class="standalone">.*?</\1>', "", text, flags=re.S)
        text = text.replace("{ANNOTALD_VERSION}", __version__).replace("{TBS_VERSION}", tbs_version)
        (out / guide).write_text(text, encoding="utf-8")
    shutil.copy(ROOT / "packaging" / "annotald-keys.html", out)
    shutil.copy(ROOT / "src" / "annotald2" / "default_settings.js", out / "example-settings.js")
    shutil.copytree(ROOT / "packaging" / "example", out / "example")
    shutil.copy(ROOT / "LICENSE", out / "LICENSE")

    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob("*")):
            if f.is_file():
                info = zipfile.ZipInfo.from_file(f, f"{name}/{f.relative_to(out).as_posix()}")
                with open(f, "rb") as fh:
                    z.writestr(info, fh.read(), zipfile.ZIP_DEFLATED)
    for f in sorted(out.rglob("*")):
        if f.is_file():
            print(f"{f.stat().st_size / 1e6:8.2f} MB  {f.relative_to(out).as_posix()}")
    print(f"-> {bundle} ({bundle.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
