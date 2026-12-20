import os
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata

source = Path(SPECPATH)
ffmpeg = Path(os.environ["GIGAAM_FFMPEG_ROOT"])
data = [
    (str(source / "app.ico"), "."),
    (str(source / "Inter.ttf"), "."),
    (str(source / "Inter-OFL.txt"), "licenses"),
    (str(source / "LICENSE"), "licenses/application"),
    (str(source / "GPL-3.0.txt"), "licenses"),
    (str(source / "LGPL-3.0.txt"), "licenses"),
    (str(source / "THIRD-PARTY-NOTICES.txt"), "licenses"),
    (str(source / "vendor" / "GigaAM-LICENSE.txt"), "licenses"),
    (str(ffmpeg / "LICENSE.txt"), "licenses"),
    (str(ffmpeg / "bin" / "ffmpeg.exe"), "ffmpeg"),
    (str(ffmpeg / "bin" / "ffprobe.exe"), "ffmpeg"),
    *((str(dll), "ffmpeg") for dll in (ffmpeg / "bin").glob("*.dll")),
]
for package in ("PySide6-Essentials", "shiboken6", "torch", "torchaudio", "transformers", "safetensors", "soundfile", "sentencepiece", "hydra-core", "omegaconf", "numpy"):
    data.extend(copy_metadata(package))

analysis = Analysis(
    [str(source / "app.py")], pathex=[str(source)], datas=data,
    hiddenimports=["transformers.modeling_utils", "safetensors.torch", "torch.utils._pytree"],
    excludes=["onnx", "onnxruntime", "IPython", "matplotlib", "scipy", "tkinter", "pytest"],
)
# Installation metadata may contain a private path to a local wheel.
analysis.datas = [entry for entry in analysis.datas if Path(entry[0]).name != "direct_url.json"]
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [], exclude_binaries=True, name="GigaAMTranscribe",
    debug=False, strip=False, upx=False, console=False, icon=str(source / "app.ico"),
)
dist = COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False, name="GigaAMTranscribe")
