"""Read and write Hotone editor patch files (.prst).

A .prst file is ASCII Base64 text. Decoded, it is a JSON array of byte values (0..255) with no spaces.
Those bytes form an LZO1X stream that decompresses to 5068 bytes, which equals the pedal dump [4:]
(the pedal dump is 5072 bytes and starts with a u32 LE slot number).

Writing never compresses: the stream is a single literal run, which every LZO1X decoder accepts.
No pedal access happens in this module.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup  # noqa: E402
import hotone  # noqa: E402
import lzo  # noqa: E402

PRST_PLAIN_LEN = 5068
_END_MARK = b"\x11\x00\x00"
_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|]')


def lzo1x_compress_literal(data: bytes) -> bytes:
    """Build a valid LZO1X stream made of one literal run (no compression)."""
    n = len(data)
    if n == 0:
        return _END_MARK
    if n <= 238:
        return bytes([n + 17]) + data + _END_MARK
    # Long run: first byte 0, then the decoder reads zero bytes (+255 each) and one non-zero byte b,
    # and copies 15 + 255*zeros + b + 3 literals. So (n - 18) = 255*zeros + b with b in 1..255.
    k = n - 18
    zeros = (k - 1) // 255
    last = k - 255 * zeros
    return b"\x00" + b"\x00" * zeros + bytes([last]) + data + _END_MARK


def _decode_text(raw: bytes) -> bytes:
    b64 = re.sub(rb"\s+", b"", raw)
    arr = json.loads(base64.b64decode(b64, validate=True).decode("ascii"))
    if not isinstance(arr, list) or not all(isinstance(v, int) and 0 <= v <= 255 for v in arr):
        raise ValueError("Not a .prst file: payload is not a JSON array of bytes.")
    return lzo.lzo1x_decompress(bytes(arr))


def read_prst(path: str) -> bytes:
    """Return the decompressed 5068-byte patch. Raises ValueError on any malformed input."""
    with open(path, "rb") as f:
        raw = f.read()
    try:
        plain = _decode_text(raw)
    except ValueError:
        raise
    except Exception as e:  # base64, json, lzo index errors
        raise ValueError(f"Cannot read {path!r} as a .prst file: {e}") from e
    if len(plain) != PRST_PLAIN_LEN:
        raise ValueError(f"Decompressed length {len(plain)}, expected {PRST_PLAIN_LEN}.")
    return plain


def prst_bytes(plain5068: bytes) -> bytes:
    """File content (Base64 ASCII, single line, no trailing newline)."""
    if len(plain5068) != PRST_PLAIN_LEN:
        raise ValueError(f"Expected {PRST_PLAIN_LEN} bytes, got {len(plain5068)}.")
    arr = list(lzo1x_compress_literal(bytes(plain5068)))
    return base64.b64encode(json.dumps(arr, separators=(",", ":")).encode("ascii"))


def write_prst(path: str, plain5068: bytes) -> str:
    data = prst_bytes(plain5068)
    with open(path, "wb") as f:
        f.write(data)
    return path


def dump_to_prst_plain(dump_plain5072: bytes) -> bytes:
    if len(dump_plain5072) != backup.PLAIN_LEN:
        raise ValueError(f"Expected {backup.PLAIN_LEN} bytes, got {len(dump_plain5072)}.")
    return bytes(dump_plain5072[4:])


def prst_plain_to_dump(plain5068: bytes, index: int) -> bytes:
    if len(plain5068) != PRST_PLAIN_LEN:
        raise ValueError(f"Expected {PRST_PLAIN_LEN} bytes, got {len(plain5068)}.")
    return struct.pack("<I", index) + bytes(plain5068)


def _unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{root}-{n}{ext}"):
        n += 1
    return f"{root}-{n}{ext}"


def export_from_backup(backup_path: str, ref, out_path: "str | None" = None, edit_buffer: bool = False) -> str:
    """Export one patch of a backup file to .prst. Never overwrites: adds -2, -3 ... if needed."""
    data = backup.load_backup(backup_path)
    idx = backup.parse_patch_ref(ref)
    plain = dump_to_prst_plain(backup.patch_plain(data, idx, edit_buffer=edit_buffer))
    if out_path is None:
        name = hotone.parse_patch(prst_plain_to_dump(plain, idx))["name"]
        name = _BAD_NAME_CHARS.sub("_", name).strip() or "patch"
        out_path = os.path.join(os.path.dirname(os.path.abspath(backup_path)),
                                f"{backup.label(idx)}-{name}.prst")
    return write_prst(_unique_path(out_path), plain)


# ---------- CLI ----------

def _cmd_show(args) -> int:
    plain = read_prst(args.file)
    db = None
    db_path = os.path.join(os.path.dirname(os.path.abspath(args.file)), "models.json")
    if os.path.exists(db_path):
        with open(db_path, encoding="utf-8") as f:
            db = json.load(f)
    d = backup.describe(prst_plain_to_dump(plain, 0), scene=args.scene - 1, db=db)
    print(f"{d['name']!r} style={d['style']!r} (scene {args.scene})")
    print("scenes: " + ", ".join(repr(s) for s in d["scene_names"]))
    for s in d["slots"]:
        if s["module"] is None:
            print(f"  {s['slot']:>2}  -")
            continue
        state = "on " if s["on"] else "off"
        print(f"  {s['slot']:>2}  {state} {s['module']} / {s['model']}")
        for k, v in s.get("params", {}).items():
            print(f"        {k} = {v}")
    return 0


def _cmd_export(args) -> int:
    path = export_from_backup(args.file, args.patch, out_path=args.out, edit_buffer=args.edit_buffer)
    print(f"saved: {path}")
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # cp949 pipe/file: avoid UnicodeEncodeError
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Hotone editor .prst files")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show", help="print a .prst patch")
    s.add_argument("file")
    s.add_argument("--scene", type=int, default=1, choices=[1, 2, 3])
    e = sub.add_parser("export", help="export one patch of a backup file to .prst")
    e.add_argument("file", metavar="BACKUP")
    e.add_argument("patch", metavar="PATCH")
    e.add_argument("--out", default=None)
    e.add_argument("--edit-buffer", action="store_true")
    args = ap.parse_args(argv)
    return {"show": _cmd_show, "export": _cmd_export}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
