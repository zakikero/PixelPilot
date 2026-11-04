"""Make the CUDA libraries shipped as Python wheels visible to CTranslate2.

faster-whisper loads cuBLAS and cuDNN by soname at the first GPU inference.
The nvidia-* wheels install them inside the venv, outside the loader's search
path. Loading them once with RTLD_GLOBAL lets those later lookups succeed
without exporting LD_LIBRARY_PATH before every launch.
"""

import ctypes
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
_loaded = False


def _lib_dirs(package: str) -> list[Path]:
    try:
        spec = find_spec(package)
    except ModuleNotFoundError:
        return []
    locations = spec.submodule_search_locations if spec else None
    return [Path(location) / "lib" for location in locations or ()]


def preload_cuda_libraries() -> None:
    """Load the venv CUDA libraries once; missing ones fall back to the system."""
    global _loaded
    if _loaded or not sys.platform.startswith("linux"):
        return
    _loaded = True
    for package, names in _LIBRARIES:
        dirs = _lib_dirs(package)
        for name in names:
            path = next((d / name for d in dirs if (d / name).is_file()), None)
            if path is None:
                continue
            try:
                ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
            except OSError as error:
                logger.warning("Could not load {}: {}", path, error)
