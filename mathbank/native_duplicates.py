"""Optional v3 compute engine, loaded only from this source checkout."""

import importlib.machinery
import importlib.util
import os
import sys
import warnings


def load():
    if os.environ.get("MATHBANK_RUST_DUPLICATES") != "1":
        return None
    from mathbank.paths import PROJECT_ROOT

    filename = {
        "win32": "mathbank_python_bridge.dll",
        "darwin": "libmathbank_python_bridge.dylib",
    }.get(sys.platform, "libmathbank_python_bridge.so")
    binary = PROJECT_ROOT / "native" / "target" / "release" / filename
    name = "_mathbank_v3"
    try:
        loader = importlib.machinery.ExtensionFileLoader(name, str(binary))
        spec = importlib.util.spec_from_file_location(name, binary, loader=loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        if module.FINGERPRINT_VERSION == 3:
            return module
    except (ImportError, OSError, AttributeError):
        pass
    warnings.warn("Rust fingerprint v3 unavailable; using Python", RuntimeWarning, stacklevel=2)
    return None


engine = load()
