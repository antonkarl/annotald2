"""Build the download of Annotald 2 with Treebank Studio:

    python3 tools/release.py [--tbs-version X.Y.Z] [--tbs-dist DIR] [--force]

-> dist/annotald-tbs-v<version>.zip, holding the folder annotald-tbs-v<version>/:

    install-windows.cmd        installs or updates both programs on Windows
    install-linux-mac.sh       the same on Linux and macOS
    annotald-guide.html        getting started (packaging/annotald-guide.html)
    treebankstudio-guide.html  searching corpora (packaging/treebankstudio-guide.html)
    annotald-keys.html         the default keys (packaging/annotald-keys.html)
    example/                   a few trees, two checks and an annotald.toml
    LICENSE                    GPL 3
    packages/                  annotald2-<version>-py3-none-any.whl,
                               treebankstudio-<TBS_VERSION>-py3-none-any.whl,
                               install-windows.ps1 (run by install-windows.cmd)

<version> is Annotald's (src/annotald2/__init__.py), the one the download is
known by; Treebank Studio keeps its own number, fixed here (TBS_VERSION), so
that a release moves to a newer one only on purpose. Its wheel comes from
--tbs-dist. A finished download is never overwritten without --force.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from annotald2 import __version__  # noqa: E402

TBS_VERSION = "0.4.0"   # the Treebank Studio this release ships with


def windows_text(src: Path, dst: Path) -> None:
    """A script for Windows, with Windows line endings (cmd.exe misreads some
    batch files with \\n alone)."""
    text = src.read_text(encoding="ascii")
    dst.write_bytes(text.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tbs-dist", default=str(Path.home() / "work" / "treebankstudio" / "dist"),
                    help="the folder with Treebank Studio's wheel")
    ap.add_argument("--tbs-version", default=TBS_VERSION)
    ap.add_argument("--force", action="store_true", help="overwrite an existing download of this version")
    args = ap.parse_args()
    name = f"annotald-tbs-v{__version__}"
    bundle = ROOT / "dist" / f"{name}.zip"
    if bundle.exists() and not args.force:
        raise SystemExit(f"{bundle} exists (perhaps already sent): raise the version, or --force")
    tbs_wheel = Path(args.tbs_dist).expanduser() / f"treebankstudio-{args.tbs_version}-py3-none-any.whl"
    if not tbs_wheel.exists():
        raise SystemExit(f"no {tbs_wheel}: build Treebank Studio {args.tbs_version}'s wheel first, "
                         "or give --tbs-dist / --tbs-version")
    out = ROOT / "dist" / name
    if out.exists():
        shutil.rmtree(out)
    pkg = out / "packages"
    pkg.mkdir(parents=True)

    shutil.rmtree(ROOT / "build", ignore_errors=True)  # setuptools would reuse stale files from it
    subprocess.run(["uv", "build", "--wheel", "-q", "--out-dir", str(pkg)], cwd=ROOT, check=True)
    (pkg / ".gitignore").unlink(missing_ok=True)  # written by uv build
    shutil.copy(tbs_wheel, pkg)
    windows_text(ROOT / "packaging" / "install-windows.ps1", pkg / "install-windows.ps1")
    windows_text(ROOT / "packaging" / "install-windows.cmd", out / "install-windows.cmd")
    shutil.copy(ROOT / "packaging" / "install-linux-mac.sh", out / "install-linux-mac.sh")
    (out / "install-linux-mac.sh").chmod(0o755)
    for guide in ("annotald-guide.html", "treebankstudio-guide.html"):
        text = (ROOT / "packaging" / guide).read_text(encoding="utf-8")
        text = text.replace("{ANNOTALD_VERSION}", __version__).replace("{TBS_VERSION}", args.tbs_version)
        (out / guide).write_text(text, encoding="utf-8")
    shutil.copy(ROOT / "packaging" / "annotald-keys.html", out)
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
