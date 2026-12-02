"""Build the portable Windows x64 editor from pinned upstream distributions."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = "Kadropis-0.1.0-beta.3-windows-x64"
PYTHON_ZIP = "python-3.14.10-embed-amd64.zip"
PYTHON_HASH = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
WHEELS = {
    "lxml-6.2.0-cp314-cp314-win_amd64.whl": "9f26ec085582ed756abd3acd4c305a2c34b2542d0cddc40ec692d2caf462fda6",
    "pillow-13.0.0-cp314-cp314-win_amd64.whl": "f7cbb7a64e7ec664775195e4f81923bc8a93d9451b963f844e59118f63147a7a",
    "python_docx-1.2.0-py3-none-any.whl": "3fd478f3250fbbbfd3b94fe1e985955737c145627498896a8a6bf81f4baf66c7",
    "python_pptx-1.0.2-py3-none-any.whl": "160838e0b8565a8b1f67947675886e9fea18aa5e795db7ae531606d68e785cba",
    "typing_extensions-4.16.0-py3-none-any.whl": "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
    "xlsxwriter-3.3.4-py3-none-any.whl": "da62fecb24fdd0f003c874c86109b9e1245ae89533052745ab85a085eb2b04d7",
}
APP_FILES = (
    "app.py", "studio.py", "uploads.py", "selection.py", "variables.py", "media_pipeline.py", "exporters.py",
    "tools/media/frames.py", "tools/media/speech.py", "web/app.js", "web/styles.css", "web/index.html",
    "start.cmd", "run.ps1", "setup-media.cmd", "setup-media.ps1", "requirements.txt",
    "docs/media.md", "docs/media-setup-windows.md",
    "examples/demo/README.md", "examples/demo/video.mp4", "examples/demo/material.txt",
    "examples/demo/subtitles.srt", "examples/demo/lesson.json", "examples/demo/build_demo.py",
    "examples/demo/frames/01.jpg", "examples/demo/frames/02.jpg", "examples/demo/frames/03.jpg",
)


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def upstream_url(name):
    if name == PYTHON_ZIP:
        return f"https://www.python.org/ftp/python/3.14.10/{name}"
    package, version, *_ = name.split("-")
    with urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=30) as response:
        files = json.load(response)["urls"]
    return next(item["url"] for item in files if item["filename"] == name)


def obtain(path, expected):
    if path.is_file() and digest(path) == expected:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        incoming = Path(scratch) / path.name
        with urlopen(upstream_url(path.name), timeout=90) as response, incoming.open("wb") as output:
            shutil.copyfileobj(response, output)
        if digest(incoming) != expected:
            raise ValueError(f"Unexpected SHA-256 for {path.name}")
        incoming.replace(path)
    return path


def build(cache, destination):
    embedded = obtain(cache / PYTHON_ZIP, PYTHON_HASH)
    wheels = [obtain(cache / "wheels" / name, checksum) for name, checksum in WHEELS.items()]
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"{PRODUCT}.zip"
    with tempfile.TemporaryDirectory(dir=destination) as scratch:
        staged = Path(scratch) / archive.name
        with ZipFile(staged, "w") as result:
            def add(name, data):
                entry = ZipInfo(f"{PRODUCT}/{name}", date_time=(2026, 11, 28, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                result.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=6)

            for name in APP_FILES:
                add(name, (ROOT / name).read_bytes())
            add("Как пользоваться.txt", (ROOT / "docs/quickstart-ru.txt").read_text(encoding="utf-8").encode("utf-8-sig"))
            with ZipFile(embedded) as source:
                for name in source.namelist():
                    if name == "python314._pth":
                        # Use only the packaged stdlib, extensions, libraries and app code.
                        add("runtime/" + name, b"python314.zip\n.\nLib/site-packages\n..\n")
                    else:
                        add("runtime/" + name, source.read(name))
            for wheel in wheels:
                with ZipFile(wheel) as source:
                    for name in source.namelist():
                        if name.endswith("/") or ".data/scripts/" in name:
                            continue
                        if ".data/" in name:
                            raise ValueError(f"Wheel needs an explicit file mapping: {name}")
                        add(f"runtime/Lib/site-packages/{name}", source.read(name))
            notices = (
                "Python 3.14.10: https://www.python.org/downloads/release/python-31410/\n"
                "Python and bundled components: runtime/LICENSE.txt\n\n"
                "Original library licenses and notices are included under runtime/Lib/site-packages.\n"
                + "\n".join(f"{name.split('-')[0]} {name.split('-')[1]}: "
                            f"https://pypi.org/project/{name.split('-')[0]}/{name.split('-')[1]}/" for name in WHEELS)
            )
            add("THIRD-PARTY.txt", (notices + "\n").encode())
        with ZipFile(staged) as check:
            if bad := check.testzip():
                raise ValueError(f"Damaged archive member: {bad}")
        checksum = digest(staged)
        staged.replace(archive)
    archive.with_suffix(".zip.sha256").write_bytes(f"{checksum}  {archive.name}\n".encode("ascii"))
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".local/release-cache")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    print(build(args.cache, args.out))
