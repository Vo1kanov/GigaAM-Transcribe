import json
import os
import platform
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

source = Path(SPECPATH)
prefix = Path(sys.prefix)
ffmpeg = prefix / "bin" / "ffmpeg"
ffprobe = prefix / "bin" / "ffprobe"
libsndfile = prefix / "lib" / "libsndfile.dylib"
for binary in (ffmpeg, ffprobe, libsndfile):
    if not binary.is_file():
        raise SystemExit(f"Required Conda binary was not found: {binary}")

data = [
    (str(source / "app.ico"), "."),
    (str(source / "Inter.ttf"), "."),
    (str(source / "Inter-OFL.txt"), "licenses"),
    (str(source / "LICENSE"), "licenses/application"),
    (str(source / "GPL-3.0.txt"), "licenses"),
    (str(source / "LGPL-3.0.txt"), "licenses"),
    (str(source / "THIRD-PARTY-NOTICES-macos.txt"), "licenses"),
    (str(source / "vendor" / "GigaAM-LICENSE.txt"), "licenses"),
    (str(prefix / "ssl" / "openssl.cnf"), "ssl"),
]
data.extend(collect_data_files("docx"))
for record in (prefix / "conda-meta").glob("*.json"):
    package = json.loads(record.read_text(encoding="utf-8"))
    if package["name"] not in {"ffmpeg", "pyside6", "qt6-main", "libtorch", "libsndfile", "python-docx", "lxml"}:
        continue
    if package_dir := (package.get("link") or {}).get("source"):
        licenses = Path(package_dir) / "info" / "licenses"
        if licenses.is_dir():
            data.append((str(licenses), f"licenses/{package['name']}"))
model_assets = os.environ.get("GIGAAM_MODEL_ASSETS")
if model_assets:
    sys.path.insert(0, str(source))
    from model_store import MODEL_FILES
    data.extend((str(Path(model_assets) / name), "model-assets") for name in MODEL_FILES)
for package in ("torch", "torchaudio", "transformers", "safetensors", "python-docx", "lxml"):
    data.extend(copy_metadata(package))

analysis = Analysis(
    [str(source / "app.py")], pathex=[str(source)],
    binaries=[(str(ffmpeg), "ffmpeg"), (str(ffprobe), "ffmpeg"), (str(libsndfile), ".")], datas=data,
    runtime_hooks=[str(source / "rthook-macos.py")],
    hiddenimports=["transformers.modeling_utils", "safetensors.torch", "torch.utils._pytree"],
    excludes=["onnx", "onnxruntime", "IPython", "matplotlib", "scipy", "tkinter", "pytest"],
)
analysis.datas = [entry for entry in analysis.datas if Path(entry[0]).name != "direct_url.json"]
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [], exclude_binaries=True, name="GigaAMTranscribe",
    debug=False, strip=False, upx=False, console=False, target_arch=platform.machine(),
)
dist = COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False, name="GigaAMTranscribe")
app = BUNDLE(
    dist, name="GigaAM Transcribe.app", icon=str(source / "app.icns"),
    bundle_identifier="com.gigaamtranscribe.desktop", version="2.3.0",
    info_plist={"CFBundleDisplayName": "GigaAM Transcribe"},
)
