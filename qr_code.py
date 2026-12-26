"""Offline QR/SVG generation for OneClick.

Segno is vendored in ./vendor so this module needs only Python's standard
library at runtime. No QR image or script is fetched from the internet.
"""

import io
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VENDOR_DIR = os.path.join(BASE_DIR, "vendor")
if VENDOR_DIR not in sys.path:
    sys.path.insert(0, VENDOR_DIR)

try:
    import segno
except ImportError:  # PIN pairing still works if the optional QR module is missing.
    segno = None


def available():
    return segno is not None


def make_svg(payload):
    """Return a self-contained SVG QR code for *payload*."""
    if segno is None:
        raise RuntimeError("QR generator is not available")
    # Low error correction keeps the symbol smaller and easier for phone cameras
    # to scan on a laptop screen; the pairing ticket is still HMAC-signed.
    code = segno.make(payload, error="l", micro=False, boost_error=False)
    output = io.BytesIO()
    code.save(
        output,
        kind="svg",
        xmldecl=False,
        scale=4,
        border=4,
        dark="#000000",
        light="#ffffff",
    )
    return output.getvalue().decode("utf-8")
