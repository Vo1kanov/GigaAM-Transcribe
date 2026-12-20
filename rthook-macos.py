import os
import sys
from pathlib import Path


# Conda's libcrypto has an absolute configuration path in the build environment.
# Use the same configuration inside the relocated app before OpenSSL initializes.
os.environ.setdefault("OPENSSL_CONF", str(Path(sys._MEIPASS) / "ssl" / "openssl.cnf"))

import ctypes.util


system_find_library = ctypes.util.find_library


def find_library(name):
    if name == "sndfile":
        return str(Path(sys._MEIPASS) / "libsndfile.dylib")
    return system_find_library(name)


ctypes.util.find_library = find_library
