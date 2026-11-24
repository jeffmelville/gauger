#!/usr/bin/env python3
"""
hermes_strings.py — Hermes bytecode (HBC v74-v96) string-table extractor.

Parses the string table of a React Native / Expo Hermes bytecode bundle
(assets/index.android.bundle) and prints every string literal, one per line.
Useful for reverse-engineering RN apps whose bundle is Hermes bytecode
(no readable JS), e.g. to recover API URLs, endpoint paths, header names,
storage keys, and response field names.

Format per hermes/include/hermes/BCGen/HBC/BytecodeFileFormat.h (MIT license):

  File header (128 bytes, packed):
    magic(8) version(4) sourceHash(20)
    19 x uint32 fields:
      fileLength globalCodeIndex functionCount stringKindCount identifierCount
      stringCount overflowStringCount stringStorageSize bigIntCount
      bigIntStorageSize regExpCount regExpStorageSize arrayBufferSize
      objKeyBufferSize objValueBufferSize segmentID cjsModuleCount
      functionSourceCount debugInfoOffset
    options(1) + padding(19)                 -> total 128 bytes

  Segment order (visitBytecodeSegmentsInOrder):
    SmallFuncHeader[functionCount]           16 bytes each
    StringKind[stringKindCount]               4 bytes each
    IdentifierHash[identifierCount]           4 bytes each
    SmallStringTableEntry[stringCount]        4 bytes each, bitfields
      (LSB first): isUTF16:1 | offset:23 | length:8 (length = top byte)
    OverflowStringTableEntry[overflowStringCount] 8 bytes each (offset, length)
    StringStorage[stringStorageSize]          concatenated UTF-8/UTF-16 strings

Usage:
    python hermes_strings.py <index.android.bundle> [> strings.txt]
    python hermes_strings.py <app.apk>          # finds assets/index.android.bundle
    python hermes_strings.py <app.xapk>         # finds the base APK inside the XAPK

Stdlib only. Exit code 0 on success; the parse summary goes to stderr so
stdout can be redirected/piped cleanly.

Validated against HBC v96 (Expo SDK 51, "GREMLIN Tank Monitoring" 5.9.5) and
cross-checked with live API probes.
"""

import io
import struct
import sys
import zipfile

MAGIC = 0x1F1903C103BC1FC6          # "Hermes" in ancient Greek, UTF-16BE, 8 bytes
DELTA_MAGIC = MAGIC ^ 0xFFFFFFFFFFFFFFFF   # "delta prepped" form; same table layout
HEADER_SIZE = 128                   # includes options byte + 19 bytes padding
SMALL_FUNC_HEADER_SIZE = 16         # SmallFuncHeader per FUNC_HEADER_FIELDS
SHA1_NUM_BYTES = 20


def _open_bundle_bytes(path: str) -> bytes:
    """Return the raw bytes of an Hermes bundle from a .bundle, .apk or .xapk file."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head == struct.pack("<Q", MAGIC) or head == struct.pack("<Q", DELTA_MAGIC):
        return open(path, "rb").read()

    # ZIP-based containers (.apk = zip; .xapk = zip of APKs)
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise SystemExit(f"error: {path!r} is neither a Hermes bundle nor a zip container")

    names = zf.namelist()
    if "assets/index.android.bundle" in names:                      # plain APK
        return zf.read("assets/index.android.bundle")
    apks = [n for n in names if n.lower().endswith(".apk")]          # XAPK
    for apn in apks:
        with zipfile.ZipFile(io.BytesIO(zf.read(apn))) as inner:
            if "assets/index.android.bundle" in inner.namelist():
                return inner.read("assets/index.android.bundle")
    raise SystemExit("error: no assets/index.android.bundle found inside the container")


def parse_strings(data: bytes):
    """Parse a Hermes bytecode buffer; return the list of all string-table strings."""
    if len(data) < HEADER_SIZE:
        raise SystemExit("error: file too small to be a Hermes bundle")

    magic = struct.unpack_from("<Q", data, 0)[0]
    if magic not in (MAGIC, DELTA_MAGIC):
        raise SystemExit(f"error: not a Hermes bundle (magic {magic:#x})")
    version = struct.unpack_from("<I", data, 8)[0]
    if version < 74 or version > 96:
        # Layout below is per modern hermes; older/future versions may differ.
        print(f"warning: untested HBC version {version}; attempting v74-v96 layout",
              file=sys.stderr)

    def u32(idx):  # header field by index (fields start after magic+version+SHA1)
        return struct.unpack_from("<I", data, 32 + idx * 4)[0]

    file_length = u32(0)
    if file_length != len(data):
        raise SystemExit(f"error: fileLength {file_length:,} != actual size {len(data):,} "
                         "— header layout mismatch for this HBC version")
    function_count = u32(2)
    string_kind_count = u32(3)
    identifier_count = u32(4)
    string_count = u32(5)
    overflow_string_count = u32(6)
    string_storage_size = u32(7)

    small_table = (HEADER_SIZE + function_count * SMALL_FUNC_HEADER_SIZE +
                   string_kind_count * 4 + identifier_count * 4)
    overflow_table = small_table + string_count * 4
    storage = overflow_table + overflow_string_count * 8
    if storage + string_storage_size > len(data):
        raise SystemExit("error: string storage extends past end of file "
                         "— section layout mismatch for this HBC version")

    strings = []
    for i in range(string_count):
        word = struct.unpack_from("<I", data, small_table + i * 4)[0]
        is_utf16 = word & 1
        offset = (word >> 1) & 0x007FFFFF
        length = word >> 24
        raw = data[storage + offset: storage + offset + length]
        strings.append(raw.decode("utf-16-le", "replace") if is_utf16
                       else raw.decode("utf-8", "replace"))
    for i in range(overflow_string_count):
        offset, length = struct.unpack_from("<II", data, overflow_table + i * 8)
        raw = data[storage + offset: storage + offset + length]
        strings.append(raw.decode("utf-8", "replace"))

    print(f"HBC v{version}: fileLength={file_length:,} functions={function_count:,} "
          f"strings={string_count:,} storage={string_storage_size:,}B "
          f"overflow={overflow_string_count}", file=sys.stderr)
    return strings


def main(argv):
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print(__doc__.strip(), file=sys.stderr)
        return 0 if len(argv) == 2 else 2
    data = _open_bundle_bytes(argv[1])
    strings = parse_strings(data)
    out = "\n".join(strings)
    sys.stdout.reconfigure(errors="replace")   # tolerate junk bytes in stdout
    print(f"# {len(strings)} strings", file=sys.stderr)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
