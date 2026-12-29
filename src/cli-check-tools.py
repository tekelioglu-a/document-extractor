"""Report the established extraction dependencies without installing anything."""

from importlib import import_module
import os
import shutil
import subprocess


def check_tools():
    """Print tool availability and return 1 if a required tool is missing."""
    missing = False
    # Import libraries to detect broken installations, not just missing files.
    for name in ("pymupdf", "pypdf", "numpy", "PIL", "fontTools", "cupy", "pix2tex"):
        required = name not in ("cupy", "pix2tex")
        try:
            module = import_module(name)
            print(name, getattr(module, "__version__", "available"))
            if name == "cupy":
                print("CUDA devices:", module.cuda.runtime.getDeviceCount())
        except Exception as exc:
            print(f"{name}: {'required' if required else 'optional'} unavailable ({exc})")
            missing |= required

    # Check the external programs used for conversion and optional OCR.
    for name in ("pdftops", "tesseract", "ollama"):
        path = shutil.which(name)
        print(f"{name}: {path or 'not installed'}")
        missing |= name == "pdftops" and not path

    # Respect the processor affinity assigned to this process.
    print("Available logical CPUs:", len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count())
    # Query the local model inventory without downloading or running a model.
    if shutil.which("ollama"):
        try:
            result = subprocess.run(["ollama", "list"], capture_output=True, text=True, timeout=5)
            print("Local Ollama models:", result.stdout.strip() if result.returncode == 0 else result.stderr.strip())
        except (OSError, subprocess.TimeoutExpired) as exc:
            print("Ollama unavailable:", exc)
    return int(missing)
