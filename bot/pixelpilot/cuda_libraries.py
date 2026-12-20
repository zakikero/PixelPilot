"""Make the CUDA libraries shipped as Python wheels visible to CTranslate2.

faster-whisper loads cuBLAS and cuDNN by name at the first GPU inference.
The nvidia-* wheels install them inside the venv, outside the loader's search
path. On Linux, loading them once with RTLD_GLOBAL lets those later lookups
succeed without exporting LD_LIBRARY_PATH before every launch. On Windows,
the wheels' ``bin`` directories are added to the DLL search path and PATH.
"""

import ctypes
import os
import sys
from importlib.util import find_spec
from pathlib import Path

from loguru import logger

# Dependencies first: cuBLASLt before cuBLAS, cuDNN's graph and ops before the rest.
_LIBRARIES = (
    ("nvidia.cublas", ("libcublasLt.so.12", "libcublas.so.12")),
    (
        "nvidia.cudnn",
        (
            "libcudnn_graph.so.9",
            "libcudnn_ops.so.9",
            "libcudnn_cnn.so.9",
            "libcudnn_adv.so.9",
            "libcudnn_engines_precompiled.so.9",
            "libcudnn_engines_runtime_compiled.so.9",
            "libcudnn_heuristic.so.9",
            "libcudnn.so.9",
        ),
    ),
)
_WINDOWS_DLLS = (
    ("nvidia.cublas", ("cublasLt64_12.dll", "cublas64_12.dll")),
    ("nvidia.cudnn", ("cudnn64_9.dll",)),
)
_loaded = False
# Keep the handles returned by os.add_dll_directory alive for the process lifetime.
_dll_directories: list[object] = []


def _package_dirs(package: str, subdir: str) -> list[Path]:
    try:
        spec = find_spec(package)
    except ModuleNotFoundError:
        return []
    locations = spec.submodule_search_locations if spec else None
    return [Path(location) / subdir for location in locations or ()]


def _preload_linux() -> None:
    for package, names in _LIBRARIES:
        dirs = _package_dirs(package, "lib")
        for name in names:
            path = next((d / name for d in dirs if (d / name).is_file()), None)
            if path is None:
                continue
            try:
                ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
            except OSError as error:
                logger.warning("Could not load {}: {}", path, error)


def _preload_windows() -> None:
    if sys.platform != "win32":
        return
    # cuDNN loads its sub-libraries with plain LoadLibrary, which searches PATH
    # but not os.add_dll_directory entries, so register each directory both ways.
    for package, names in _WINDOWS_DLLS:
        for directory in _package_dirs(package, "bin"):
            if not directory.is_dir():
                continue
            _dll_directories.append(os.add_dll_directory(str(directory)))
            os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
            for name in names:
                path = directory / name
                if not path.is_file():
                    continue
                try:
                    ctypes.WinDLL(str(path))
                except OSError as error:
                    logger.warning("Could not load {}: {}", path, error)


def preload_cuda_libraries() -> None:
    """Load the venv CUDA libraries once; missing ones fall back to the system."""
    global _loaded
    if _loaded:
        return
    if sys.platform.startswith("linux"):
        _loaded = True
        _preload_linux()
    elif sys.platform == "win32":
        _loaded = True
        _preload_windows()
