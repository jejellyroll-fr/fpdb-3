"""Strict source decoding shared by contributor inventory and transformation."""

def decode_source(raw: bytes) -> str:
    """Accept UTF-8 histories, including an optional BOM."""
    try:
        return raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        from .contracts import BatchError

        raise BatchError("privacy.unsupported_encoding") from None
