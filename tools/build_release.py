"""Build the portable Windows x64 editor from pinned upstream distributions."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from tarfile import open as open_tar
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = "Kadropis-0.1.0-beta.4-preview.1-windows-x64"
PYTHON_ZIP = "python-3.14.10-embed-amd64.zip"
PYTHON_HASH = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
WHEELS = {
    "lxml-6.2.0-cp314-cp314-win_amd64.whl": "9f26ec085582ed756abd3acd4c305a2c34b2542d0cddc40ec692d2caf462fda6",
    "pillow-13.0.0-cp314-cp314-win_amd64.whl": "f7cbb7a64e7ec664775195e4f81923bc8a93d9451b963f844e59118f63147a7a",
    "python_docx-1.2.0-py3-none-any.whl": "3fd478f3250fbbbfd3b94fe1e985955737c145627498896a8a6bf81f4baf66c7",
    "python_pptx-1.0.2-py3-none-any.whl": "160838e0b8565a8b1f67947675886e9fea18aa5e795db7ae531606d68e785cba",
    "typing_extensions-4.16.0-py3-none-any.whl": "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
    "xlsxwriter-3.3.4-py3-none-any.whl": "da62fecb24fdd0f003c874c86109b9e1245ae89533052745ab85a085eb2b04d7",
    "vosk-0.3.45-py3-none-win_amd64.whl": "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac",
    "cffi-2.1.1-cp314-cp314-win_amd64.whl": "3222ba5d678f80a030e6afbcc33dc1ae5cb45facabb61cee2c7016b8432fde48",
    "pycparser-3.12-py3-none-any.whl": "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
    "requests-2.34.2-py3-none-any.whl": "2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0",
    "certifi-2026.11.20-py3-none-any.whl": "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f",
    "charset_normalizer-3.5.3-py3-none-any.whl": "96e268b0cbda016ac519513294fcd17032264085b600abaac58b93049477e132",
    "idna-3.13-py3-none-any.whl": "892ea0cde124a99ce773decba204c5552b69c3c67ffd5f232eb7696135bc8bb3",
    "urllib3-2.8.0-py3-none-any.whl": "0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3",
    "tqdm-4.70.1-py3-none-any.whl": "c293e525e6fef9c20e8728fd4612df02a0aa31bb5fe91ecd93e123b1b7bffa73",
    "colorama-0.4.6-py2.py3-none-any.whl": "4f1d9991f5acc0ca119f9d443620b77f9d6b33703e51011c16baf57afb285fc6",
    "websockets-17.4-py3-none-any.whl": "c6bd2c9781915592b209160d0f017d4c7c82ad53075e6b0c24d2a89299e7f9e9",
}
SRT_SOURCE = "srt-3.5.3.tar.gz"
SRT_HASH = "4884315043a4f0740fd1f878ed6caa376ac06d70e135f306a6dc44632eed0cc0"
VOSK_LICENSE = "VOSK-LICENSE.txt"
VOSK_LICENSE_HASH = "bb618af833c817ab01c1564bd3ec75ba4b4f9cf30910a4a2168e30a674ee8cc6"
APP_FILES = (
    "app.py", "studio.py", "uploads.py", "selection.py", "variables.py", "media_pipeline.py", "exporters.py",
    "tools/media/frames.py", "tools/media/speech.py", "tools/media/russian_variables.py",
    "web/app.js", "web/styles.css", "web/index.html",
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
    if name == VOSK_LICENSE:
        return "https://raw.githubusercontent.com/alphacep/vosk-api/cf2560c9f8a49d3d366b433fdabd78c518231bec/COPYING"
    package, version, *_ = name.removesuffix(".tar.gz").split("-")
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
    srt_source = obtain(cache / SRT_SOURCE, SRT_HASH)
    vosk_license = obtain(cache / VOSK_LICENSE, VOSK_LICENSE_HASH)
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
            add(VOSK_LICENSE, vosk_license.read_bytes())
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
            # srt has no upstream wheel. Copy the module and its license without running setup.py.
            with open_tar(srt_source, "r:gz") as source:
                for member, target in (("srt.py", "srt.py"), ("LICENSE", "srt-3.5.3.LICENSE")):
                    with source.extractfile(f"srt-3.5.3/{member}") as content:
                        add(f"runtime/Lib/site-packages/{target}", content.read())
            notices = (
                "Python 3.14.10: https://www.python.org/downloads/release/python-31410/\n"
                "Python and bundled components: runtime/LICENSE.txt\n\n"
                "Original library licenses and notices are included under runtime/Lib/site-packages.\n"
                "Vosk API by Alpha Cephei Inc., Apache-2.0: VOSK-LICENSE.txt\n"
                "srt 3.5.3: https://pypi.org/project/srt/3.5.3/\n"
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
