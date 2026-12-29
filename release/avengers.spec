# PyInstaller spec for the Avengers Beta (one folder, no Python needed on the target PC).
# Build with:  python -m release.build      (do not run pyinstaller by hand: build.py adds models, sounds,
#                                             defaults and the installer, and keeps personal files out)
# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [(os.path.join(ROOT, "ui", "assets"), os.path.join("ui", "assets"))]   # icons (found via __file__)
datas += collect_data_files("faster_whisper")            # silero VAD model
datas += collect_data_files("llama_cpp")
binaries = collect_dynamic_libs("llama_cpp") + collect_dynamic_libs("ctranslate2")

hidden = ["pyttsx3.drivers", "pyttsx3.drivers.sapi5", "comtypes.client", "comtypes.stream",
          "sounddevice", "_sounddevice_data"]
for pkg in ("agents", "core", "voice", "ui"):
    hidden += collect_submodules(pkg)
for opt in ("pywinauto", "pycaw", "screen_brightness_control"):      # optional: packed only if installed
    try:
        __import__(opt)
        hidden += collect_submodules(opt)
    except ImportError:
        print(f"note: {opt} is not installed - the build uses the same fallback as this PC")

# Big packages that exist on the build PC but are never used at runtime (training / notebooks only).
EXCLUDE = ["torch", "torchvision", "torchaudio", "transformers", "tensorflow", "keras", "matplotlib", "pandas",
           "scipy", "sklearn", "datasets", "peft", "accelerate", "bitsandbytes", "IPython", "jupyter", "notebook",
           "numba", "cv2", "sympy", "pytest", "training", "tests",
           "pyarrow", "pydantic", "pydantic_core", "cryptography", "fastapi", "starlette", "uvicorn", "gradio",
           "Pythonwin", "win32ui", "IPython", "PyQt5", "PySide6", "lxml", "h5py", "grpc", "google"]

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=EXCLUDE,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Avengers",
    icon=os.path.join(SPECPATH, "avengers.ico"),
    console=True,          # Beta: the console shows replies, takes typed commands and yes/no answers
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Avengers")
