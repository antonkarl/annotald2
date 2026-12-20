"""Corpus packages: one file (a zip, `ID.corpus`) that hands a corpus to
another Treebank Studio user (`tbs corpus export`, `tbs corpus import`).

A package holds the corpus's own files, not an index: an index is tied to
one version of Treebank Studio, and import builds it. Inside:

    package.json          format, the corpus's id, name, version, license,
                          citation, and a SHA-256 for every other file
    treebankstudio.toml   the description, every path relative to the package
    texts.tsv ...         every file the description names: tree files,
                          metadata tables, info pages, the license's text

Nothing the description does not name goes in (texts.removed.tsv, notes,
older versions). The same corpus gives the same file, byte for byte: the
files in a fixed order, with fixed times.

Import checks everything before anything is put in place: a format it
knows, no path that leaves the package, the checksums, and a description
whose paths stay inside it.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tomllib
import zipfile
import zlib
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import __version__
from .errors import UserError
from .files import file_order

FORMAT = 1
SUFFIX = ".corpus"
INFO = "package.json"
CONFIG = "treebankstudio.toml"
ZIP_TIME = (1980, 1, 1, 0, 0, 0)          # the earliest a zip can say: the same file every time


class PackageError(UserError):
    pass


# -- a TOML writer, for a description whose paths had to change ---------------------------

def _key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def _value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{_key(k)} = {_value(x)}" for k, x in v.items()) + "}"
    raise PackageError(f"cannot write {v!r} in a corpus description")


def _tables(v) -> bool:
    return isinstance(v, list) and bool(v) and all(isinstance(x, dict) for x in v)


def dump_toml(data: dict, path: tuple = ()) -> str:
    """TOML for a parsed description (comments are not kept)."""
    out = [f"{_key(k)} = {_value(v)}" for k, v in data.items() if not isinstance(v, dict) and not _tables(v)]
    for k, v in data.items():
        here = path + (k,)
        if isinstance(v, dict):
            out += ["", f"[{'.'.join(map(_key, here))}]", dump_toml(v, here).strip("\n")]
        elif _tables(v):
            for item in v:
                out += ["", f"[[{'.'.join(map(_key, here))}]]", dump_toml(item, here).strip("\n")]
    return "\n".join(x for i, x in enumerate(out) if x or i) + "\n"


# -- what a description names ---------------------------------------------------------------

def _pattern(base: Path, p: str) -> str:
    """A path or pattern from a description as an absolute, normalized one."""
    if not os.path.isabs(p):
        p = f"{glob.escape(base.as_posix())}/{p}"
    return os.path.normpath(p).replace(os.sep, "/")


def _glob(pattern: str) -> list[Path]:
    return sorted((Path(p) for p in glob.glob(pattern, recursive=True) if Path(p).is_file()), key=file_order)


def corpus_files(m) -> tuple[list[Path], dict]:
    """The files a corpus's description (a Manifest) names, and what each
    path in it stands for: (files, {(section, key, index): absolute
    pattern or path})."""
    base = m.path.parent
    c, meta = m.raw.get("corpus", {}), m.raw.get("metadata", {})
    places = {}
    files = list(m.files())
    for i, p in enumerate([c["files"]] if isinstance(c["files"], str) else c["files"]):
        places[("files", i)] = _pattern(base, p)
    for i, p in enumerate(c.get("exclude", [])):
        places[("exclude", i)] = _pattern(base, p)
    if c.get("license_file"):
        lic = m.license_path()
        if lic and lic.is_file():
            files.append(lic)
            places[("license_file",)] = lic.as_posix()
    for i, t in enumerate(meta.get("tables", [])):
        p = Path(_pattern(base, t["file"]))
        if not p.is_file():
            raise PackageError(f"{m.path}: the table {t['file']} is not there")
        files.append(p)
        places[("table", i)] = p.as_posix()
    if "info_pages" in meta:
        pattern = _pattern(base, meta["info_pages"]["files"])
        files += _glob(pattern)
        places[("info_pages",)] = pattern
    seen, out = set(), []
    for f in files:
        f = f.resolve()
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out, places


def _root(m, files: list[Path]) -> Path:
    """The folder the package's paths start from: the description's own
    folder if everything is in it, else the deepest folder all files share."""
    base = m.path.parent.resolve()
    if all(base in f.parents for f in files):
        return base
    return Path(os.path.commonpath([f.parent for f in files]))


def _relative_pattern(pattern: str, root: Path) -> str | None:
    for prefix in (glob.escape(root.as_posix()) + "/", root.as_posix() + "/"):
        if pattern.startswith(prefix):
            return pattern[len(prefix):]
    return None


def packaged_description(m, root: Path, files: list[Path], places: dict) -> str:
    """The description as it goes into the package: the file as it is when
    its paths are already relative to the package, else rewritten."""
    base = m.path.parent.resolve()
    raw = m.raw
    c, meta = raw.get("corpus", {}), raw.get("metadata", {})
    plain = base == root and all(
        not os.path.isabs(p) and ".." not in PurePosixPath(p).parts
        for p in ([c["files"]] if isinstance(c["files"], str) else c["files"])
        + list(c.get("exclude", [])) + [c.get("license_file") or "x"]
        + [t["file"] for t in meta.get("tables", [])]
        + ([meta["info_pages"]["files"]] if "info_pages" in meta else []))
    if plain:
        return m.path.read_text(encoding="utf-8")
    data = json.loads(json.dumps(raw))          # a copy
    dc, dm = data["corpus"], data.get("metadata", {})
    pats = [_relative_pattern(places[("files", i)], root)
            for i in range(len([c["files"]] if isinstance(c["files"], str) else c["files"]))]
    if any(p is None for p in pats):            # outside the root: the files themselves, by name
        trees = [f for f in m.files()]
        pats = [glob.escape(f.relative_to(root).as_posix()) for f in trees]
        dc.pop("exclude", None)
    dc["files"] = pats[0] if isinstance(c["files"], str) and len(pats) == 1 else pats
    if "exclude" in dc:
        dc["exclude"] = [x for i in range(len(c["exclude"]))
                         if (x := _relative_pattern(places[("exclude", i)], root)) is not None]
    if ("license_file",) in places:
        dc["license_file"] = Path(places[("license_file",)]).relative_to(root).as_posix()
    else:
        dc.pop("license_file", None)
    for i, t in enumerate(dm.get("tables", [])):
        t["file"] = Path(places[("table", i)]).relative_to(root).as_posix()
    if ("info_pages",) in places:
        rel = _relative_pattern(places[("info_pages",)], root)
        if rel is None:
            raise PackageError(f"{m.path}: the info pages are outside {root}")
        dm["info_pages"]["files"] = rel
    return ("# Treebank Studio's description of this corpus, as packaged: its paths are\n"
            "# relative to this file. Rewritten from the original, without its comments.\n\n"
            + dump_toml(data))


# -- export ----------------------------------------------------------------------------------

def package_name(corpus_id: str, version: str | None) -> str:
    v = re.sub(r"[^a-z0-9._-]+", "-", (version or "").lower()).strip("-.")
    if not v or corpus_id.lower().endswith(v.lower()):
        return corpus_id + SUFFIX
    return f"{corpus_id}-{v}{SUFFIX}"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _entry(name: str) -> zipfile.ZipInfo:
    z = zipfile.ZipInfo(name, ZIP_TIME)
    z.compress_type = zipfile.ZIP_DEFLATED
    z.external_attr = (stat.S_IFREG | 0o644) << 16
    z.create_system = 3                          # the same on every system
    return z


def export(m, dest: Path) -> dict:
    """Write the package of the corpus that the description `m` (a
    Manifest) describes to `dest` (a file, or a folder for the default
    name). Returns package.json's contents, with 'path' and 'bytes'."""
    files, places = corpus_files(m)
    root = _root(m, files)
    description = packaged_description(m, root, files, places).encode("utf-8")
    names = {f: f.relative_to(root).as_posix() for f in files}
    if CONFIG in names.values() or INFO in names.values():
        names = {f: n for f, n in names.items() if n not in (CONFIG, INFO)}
    c = m.raw.get("corpus", {})
    lic = places.get(("license_file",))
    info = {
        "format": FORMAT,
        "treebankstudio": __version__,
        "id": m.id, "name": m.name, "version": c.get("version", ""),
        "license": c.get("license", ""), "license_url": c.get("license_url", ""),
        "license_file": names.get(Path(lic)) if lic else "",
        "citation": c.get("citation") or {},
        # the newest file's day: the same corpus gives the same package
        "date": datetime.fromtimestamp(max(f.stat().st_mtime for f in files)).strftime("%Y-%m-%d"),
        "files": {CONFIG: hashlib.sha256(description).hexdigest()},
    }
    for f in sorted(names, key=lambda f: file_order(Path(names[f]))):
        info["files"][names[f]] = _sha256(f)
    dest = Path(dest)
    if dest.is_dir():
        dest = dest / package_name(m.id, info["version"])
    if dest.suffix != SUFFIX:
        raise PackageError(f"a package's name ends in {SUFFIX}: {dest.name}")
    if dest.resolve() in set(files):
        raise PackageError(f"{dest} is one of the corpus's files")
    tmp = dest.with_name(dest.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            z.writestr(_entry(INFO), json.dumps(info, ensure_ascii=False, indent=1) + "\n")
            z.writestr(_entry(CONFIG), description)
            for f, n in sorted(names.items(), key=lambda x: file_order(Path(x[1]))):
                with open(f, "rb") as src, z.open(_entry(n), "w") as w:
                    shutil.copyfileobj(src, w, 1 << 20)
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return {**info, "path": str(dest), "bytes": dest.stat().st_size}


# -- import ----------------------------------------------------------------------------------

# What is asked about before unpacking. Parsed text compresses 3-6 times, and
# the largest corpora known have under 100 MB of files; a damaged or malicious
# zip can expand thousands of times.
LARGE = 2 * 10**9           # bytes unpacked
DENSE, DENSE_FROM = 50, 100 * 10**6     # this many times the package's size, from this many bytes
INDEX_TIMES = 3             # the index is 2-4 times the size of the files
MAX_INFO = 50 * 10**6       # bytes of package.json


def size_text(n: int) -> str:
    return f"{n / 1e9:,.1f} GB" if n >= 1e9 else f"{max(1, round(n / 1e6)):,} MB"


def check_size(path: Path, folder: Path, confirm=None, large: bool = False) -> None:
    """Before unpacking: whether there is room for a package in ``folder``
    (which need not exist yet), and whether it is of a usual size. No room
    for its files: PackageError. Unusually large, or little room for the
    index: confirm(question) decides, or ``large`` (do not ask); with
    neither, PackageError. A zip cannot unpack to more than the sizes it
    states: reading stops there."""
    try:
        with zipfile.ZipFile(path) as z:
            size = sum(i.file_size for i in z.infolist())
    except (zipfile.BadZipFile, OSError) as e:
        raise PackageError(f"{path} is not a corpus package ({e})") from None
    packed = max(1, path.stat().st_size)
    there = folder
    while not there.exists() and there != there.parent:
        there = there.parent
    free = shutil.disk_usage(there).free
    if size >= free:
        raise PackageError(f"not enough room: unpacked, {path.name} takes {size_text(size)}, and {there} has "
                           f"{size_text(free)} free. Nothing was imported. Make room, or choose a folder on "
                           "another disk with --to")
    if large:
        return
    if size > LARGE or (size > DENSE_FROM and size > DENSE * packed):
        why = (f"{path.name} is {size_text(packed)}, but takes {size_text(size)} unpacked, which is unusual for a "
               "corpus. If you do not know where it comes from, do not import it.")
    elif size * (1 + INDEX_TIMES) > free:
        why = (f"unpacked, {path.name} takes {size_text(size)}, and its index about {size_text(INDEX_TIMES * size)} "
               f"more; {there} has {size_text(free)} free, so there may not be enough room.")
    else:
        return
    if confirm is None:
        raise PackageError(f"{why} Nothing was imported; to import it anyway: --large")
    if not confirm(f"{why} Import it anyway?"):
        raise PackageError("Nothing was imported.")


def _safe(name: str) -> bool:
    p = PurePosixPath(name)
    return (bool(name) and "\\" not in name and not p.is_absolute() and ".." not in p.parts
            and not re.match(r"^[A-Za-z]:", name) and p.parts[0] != "" and "\0" not in name)


def read_info(path: Path) -> dict:
    """package.json of a package, after checking that it is one this
    version can read."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise PackageError(f"{path} is not a corpus package ({e})") from None
    with z:
        try:
            if z.getinfo(INFO).file_size > MAX_INFO:
                raise PackageError(f"{path}: its {INFO} is too large to be one")
            info = json.loads(z.read(INFO))
        except KeyError:
            raise PackageError(f"{path} is not a corpus package (no {INFO} in it)") from None
        except ValueError as e:
            raise PackageError(f"{path}: its {INFO} cannot be read ({e})") from None
    fmt = info.get("format") if isinstance(info, dict) else None
    if not isinstance(fmt, int) or fmt < 1:
        raise PackageError(f"{path}: its {INFO} does not say a package format")
    if fmt > FORMAT:
        raise PackageError(f"{path} was made by a newer Treebank Studio ({info.get('treebankstudio', '?')}, "
                           f"package format {fmt}; this one reads format {FORMAT}): update Treebank Studio")
    for key in ("id", "files"):
        if key not in info:
            raise PackageError(f"{path}: its {INFO} has no {key!r}")
    return info


def unpack(path: Path, into: Path) -> dict:
    """Check a package and unpack it into the empty folder `into`.
    Raises PackageError, leaving `into` to be removed by the caller, if
    anything is wrong."""
    info = read_info(path)
    want = info["files"]
    if not isinstance(want, dict) or CONFIG not in want:
        raise PackageError(f"{path}: its {INFO} lists no {CONFIG}")
    with zipfile.ZipFile(path) as z:
        members = [i for i in z.infolist() if not i.is_dir()]
        names = [i.filename for i in members]
        bad = [n for n in names + list(want) if not _safe(n)]
        if bad:
            raise PackageError(f"{path}: a path that leaves the package: {bad[0]!r}")
        if len(set(names)) != len(names):
            raise PackageError(f"{path}: a file in it twice")
        for i in members:
            if stat.S_ISLNK(i.external_attr >> 16):
                raise PackageError(f"{path}: {i.filename} is a link")
        extra = set(names) - set(want) - {INFO}
        missing = set(want) - set(names)
        if extra or missing:
            which = sorted(extra or missing)[0]
            raise PackageError(f"{path}: {which} is {'not listed in' if extra else 'listed in, but not in'} "
                               f"its {INFO}")
        for i in members:
            if i.filename == INFO:
                continue
            target = into / i.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            try:
                with z.open(i) as src, open(target, "wb") as dst:
                    for block in iter(lambda: src.read(1 << 20), b""):
                        h.update(block)
                        dst.write(block)
            except (zipfile.BadZipFile, zlib.error) as e:
                raise PackageError(f"{path}: {i.filename} cannot be unpacked ({e}): the file is damaged; "
                                   "get it again") from None
            if h.hexdigest() != want[i.filename]:
                raise PackageError(f"{path}: {i.filename} is not as it was packed (its checksum "
                                   "differs): the file is damaged; get it again")
        (into / INFO).write_bytes(z.read(INFO))
    check_description(into / CONFIG)
    return info


def check_description(config: Path) -> None:
    """A packaged description may only name files inside the package."""
    try:
        raw = tomllib.loads(config.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise PackageError(f"the package's {CONFIG} cannot be read: {e}") from None
    c, meta = raw.get("corpus", {}), raw.get("metadata", {})
    files = c.get("files", [])
    paths = ([files] if isinstance(files, str) else list(files)) + list(c.get("exclude", []))
    paths += [c["license_file"]] if c.get("license_file") else []
    paths += [t.get("file", "") for t in meta.get("tables", [])]
    paths += [meta["info_pages"].get("files", "")] if "info_pages" in meta else []
    for p in paths:
        if not isinstance(p, str) or not _safe(p):
            raise PackageError(f"the package's {CONFIG} names a file outside the package: {p!r}")


def say_info(info: dict, folder: Path | None, out=sys.stderr) -> None:
    """Name, version, license and citation of a package, for the person
    importing it."""
    from .citation import apa
    print(f"{info.get('name') or info['id']}" + (f", version {info['version']}" if info.get("version") else ""),
          file=out)
    lic = info.get("license") or ""
    where = "; ".join(x for x in (info.get("license_url") or "",
                                  f"text: {folder / info['license_file']}" if folder and info.get("license_file")
                                  else "") if x)
    print(f"license: {lic or 'none given'}" + (f" ({where})" if where else ""), file=out)
    if info.get("citation"):
        try:
            print(f"cite as: {apa(info['citation'])}", file=out)
        except (KeyError, TypeError, AttributeError):
            pass
