#!/usr/bin/env python3
"""Build dist/lovelylyrics.tar.gz and dist/lovelylyrics.zip.

Both archives contain one top folder, ``lovelylyrics/``, with the helper, the
web page, the C bridge source, the packaging files, the installers and the
docs, plus a generated ``VERSION`` file. Prebuilt Linux bridges found in
``build/lyricBridge-linux-*`` are added under ``bin/``.

Usage:
    python3 tools/make_archive.py [--version VERSION] [--out-dir dist]
                                   [--source DIR]
"""
import argparse
import io
import os
import subprocess
import sys
import tarfile
import time
import zipfile

TOP = "lovelylyrics"

INCLUDE_DIRS = ("helper", "web", "bridge", "packaging")
INCLUDE_FILES = (
    "install.sh",
    "install.ps1",
    "LICENSE",
    "README.md",
    "CREDITS.md",
    "SECURITY.md",
)
EXCLUDED_DIRS = {"__pycache__", "node_modules", ".git", "tests"}
EXCLUDED_FILES = {".DS_Store"}


def detect_version(root, given):
    if given:
        return given.strip()
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "describe", "--tags", "--always"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=15, check=False)
        text = (out.stdout or "").strip()
        if text:
            return text
    except Exception:
        pass
    version_file = os.path.join(str(root), "VERSION")
    if os.path.isfile(version_file):
        with open(version_file, encoding="utf-8") as f:
            text = f.read().strip().splitlines()
            if text and text[0].strip():
                return text[0].strip()
    return "dev"


def collect_entries(root):
    """(arcname, abspath) for every included file, sorted by arcname."""
    entries = []
    missing = []

    def add_dir(rel):
        base = os.path.join(str(root), rel)
        if not os.path.isdir(base):
            missing.append(rel)
            return
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in EXCLUDED_DIRS and d != ".git")
            for name in sorted(filenames):
                if name in EXCLUDED_FILES or name.endswith(".pyc"):
                    continue
                full = os.path.join(dirpath, name)
                relpath = os.path.relpath(full, str(root))
                entries.append((TOP + "/" + relpath.replace(os.sep, "/"), full))

    for rel in INCLUDE_DIRS:
        add_dir(rel)
    for rel in INCLUDE_FILES:
        full = os.path.join(str(root), rel)
        if not os.path.isfile(full):
            missing.append(rel)
        else:
            entries.append((TOP + "/" + rel, full))

    build = os.path.join(str(root), "build")
    if os.path.isdir(build):
        for name in sorted(os.listdir(build)):
            full = os.path.join(build, name)
            if name.startswith("lyricBridge-linux-") and os.path.isfile(full):
                entries.append((TOP + "/bin/" + name, full))

    if missing:
        raise SystemExit(
            "make_archive: missing required path(s) in %s: %s"
            % (root, ", ".join(missing)))
    entries.sort(key=lambda item: item[0])
    return entries


def write_tar_gz(path, entries, version):
    with tarfile.open(path, "w:gz") as tar:
        # Directory entries so the top folder exists even before files land.
        seen = set()
        for arcname, _full in entries:
            parts = arcname.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                d = "/".join(parts[:i]) + "/"
                if d not in seen:
                    seen.add(d)
                    info = tarfile.TarInfo(d)
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    info.mtime = 0
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    tar.addfile(info)
        for arcname, full in entries:
            info = tar.gettarinfo(full, arcname=arcname)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            with open(full, "rb") as f:
                tar.addfile(info, f)
        data = (version + "\n").encode("utf-8")
        info = tarfile.TarInfo(TOP + "/VERSION")
        info.size = len(data)
        info.mode = 0o644
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        tar.addfile(info, io.BytesIO(data))


def write_zip(path, entries, version):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for arcname, full in entries:
            st = os.stat(full)
            stamp = time.localtime(st.st_mtime)[:6]
            if stamp[0] < 1980:
                stamp = (1980, 1, 1, 0, 0, 0)
            info = zipfile.ZipInfo(arcname, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (st.st_mode & 0xFFFF) << 16
            with open(full, "rb") as f:
                zf.writestr(info, f.read())
        info = zipfile.ZipInfo(TOP + "/VERSION",
                                date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        zf.writestr(info, (version + "\n").encode("utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Build lovelylyrics.tar.gz and lovelylyrics.zip")
    ap.add_argument("--version",
                    help="VERSION file content (default: git describe --tags --always)")
    ap.add_argument("--out-dir", default=None,
                    help="output directory (default: <source>/dist)")
    ap.add_argument("--source", default=None,
                    help="checkout to archive (default: the repo this script is in)")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.source or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))))
    out_dir = os.path.abspath(args.out_dir or os.path.join(root, "dist"))
    os.makedirs(out_dir, exist_ok=True)

    version = detect_version(root, args.version)
    entries = collect_entries(root)
    if not any(name == TOP + "/helper/lovelylyrics/server.py" for name, _ in entries) \
            and not any(name.startswith(TOP + "/helper/") for name, _ in entries):
        raise SystemExit("make_archive: no helper/ files found under %s" % root)

    tar_path = os.path.join(out_dir, "lovelylyrics.tar.gz")
    zip_path = os.path.join(out_dir, "lovelylyrics.zip")
    write_tar_gz(tar_path, entries, version)
    write_zip(zip_path, entries, version)
    print("Wrote %s (version %s)" % (tar_path, version))
    print("Wrote %s (version %s)" % (zip_path, version))
    return 0


if __name__ == "__main__":
    sys.exit(main())
