"""Bounded validation and metadata removal for simple 8-bit PNG illustrations."""

import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 4 * 1024 * 1024
MAX_DIMENSION = 1024


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def canonical_png(raw):
    """Accept non-interlaced RGB/RGBA PNG; rebuild only essential chunks.

    Preserve validated filtered scanline data. No pixel conversion, palette,
    animation, external decoder, or ancillary metadata is needed for this subset.
    """
    if not raw.startswith(SIGNATURE) or len(raw) > MAX_PNG_BYTES:
        raise ValueError("Choose a PNG illustration of up to 4 MiB.")
    offset = len(SIGNATURE)
    header = None
    compressed = bytearray()
    ended = False
    data_finished = False
    while offset < len(raw):
        if len(raw) - offset < 12:
            raise ValueError("Truncated PNG chunk.")
        length = struct.unpack_from(">I", raw, offset)[0]
        kind = raw[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(raw) or not all(65 <= value <= 90 or 97 <= value <= 122 for value in kind):
            raise ValueError("Invalid PNG chunk.")
        data = raw[offset + 8:end - 4]
        if zlib.crc32(kind + data) != struct.unpack_from(">I", raw, end - 4)[0]:
            raise ValueError("PNG checksum mismatch.")
        offset = end
        if header is None and kind != b"IHDR":
            raise ValueError("PNG header is missing.")
        if kind == b"IHDR":
            if header is not None or length != 13:
                raise ValueError("Invalid PNG header.")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", data)
            if (not 0 < width <= MAX_DIMENSION or not 0 < height <= MAX_DIMENSION or depth != 8
                    or color not in (2, 6) or (compression, filtering, interlace) != (0, 0, 0)):
                raise ValueError("Use a non-interlaced 8-bit RGB/RGBA PNG up to 1024 × 1024 pixels.")
            header = data
            row_bytes = width * (3 if color == 2 else 4) + 1
        elif kind == b"IDAT":
            if data_finished:
                raise ValueError("PNG data chunks must be consecutive.")
            compressed.extend(data)
        elif kind == b"IEND":
            if length or offset != len(raw):
                raise ValueError("Invalid PNG ending.")
            ended = True
            break
        else:
            if compressed:
                data_finished = True
            if kind in (b"acTL", b"fcTL", b"fdAT", b"tRNS") or not (kind[0] & 32):
                raise ValueError("Unsupported PNG feature. Use a simple RGB/RGBA PNG.")
    if not ended or not compressed:
        raise ValueError("PNG data is incomplete.")
    expected = row_bytes * height
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(compressed, expected + 1)
    except zlib.error as exc:
        raise ValueError("Invalid compressed PNG data.") from exc
    if (len(pixels) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
            or any(pixels[index] > 4 for index in range(0, expected, row_bytes))):
        raise ValueError("Invalid PNG scanline data.")
    result = SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    if len(result) > MAX_PNG_BYTES:
        raise ValueError("Normalized PNG exceeds the size limit.")
    return result, {"width": width, "height": height, "color": "rgb" if color == 2 else "rgba"}
