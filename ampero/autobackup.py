"""Pre-edit snapshot of one patch slot of a Hotone Ampero II Stomp.

Before a write to a slot, the compressed dump the pedal returned for that slot is saved as a pair of files
with the same stem: a *.snap.json (dump as base64 plus metadata) and a *.prst (importable in the Hotone editor).
Existing files are never overwritten. No pedal access happens in this module.

File format: one JSON file (*.snap.json) holding the compressed dump of one slot (base64).
"""
from __future__ import annotations

import base64
import glob
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup  # noqa: E402
import hotone  # noqa: E402
import prst  # noqa: E402

FORMAT = "ampero-talkbox-snapshot"
VERSION = 1
AUTO_DIR = os.path.join(backup.DEFAULT_DIR, "auto")

_REQUIRED = {"format": str, "version": int, "created": str, "index": int, "label": str,
             "name": str, "dump": str}


# ---------- comparison with the latest full backup ----------

def latest_full_backup(backup_dir: "str | None" = None) -> "str | None":
    """Path of the newest *.ampbak.json directly inside backup_dir (subfolders are ignored), by mtime."""
    folder = backup_dir or backup.DEFAULT_DIR
    files = [p for p in glob.glob(os.path.join(folder, "*.ampbak.json")) if os.path.isfile(p)]
    if not files:
        return None
    return max(files, key=lambda p: (os.path.getmtime(p), p))


def compare_with_full(idx: int, plain: bytes, backup_dir: "str | None" = None) -> "tuple[str | None, bool | None]":
    """Compare plain with the same slot in the latest full backup.

    Returns (file name, differs). Returns (None, None) when there is no full backup or it cannot be read."""
    path = latest_full_backup(backup_dir)
    if path is None:
        return None, None
    try:
        saved = backup.patch_plain(backup.load_backup(path), idx)
    except Exception:
        return None, None
    return os.path.basename(path), saved != plain


# ---------- file ----------

def _free_stem(out_dir: str, stem: str) -> str:
    """First stem ('x', 'x-2', 'x-3'...) for which neither output file exists."""
    cand, n = stem, 2
    while os.path.exists(os.path.join(out_dir, cand + ".snap.json")) or os.path.exists(os.path.join(out_dir, cand + ".prst")):
        cand = f"{stem}-{n}"
        n += 1
    return cand


def save_snapshot(idx: int, body: bytes, firmware: "str | None" = None, out_dir: "str | None" = None,
                  backup_dir: "str | None" = None, now: "datetime | None" = None) -> dict:
    """Save the compressed dump body of slot idx as <stamp>_<label>.snap.json and .prst."""
    plain = hotone.decode_patch_dump(body)
    if len(plain) != backup.PLAIN_LEN:
        raise ValueError(f"Slot {backup.label(idx)}: decompressed length {len(plain)}, expected {backup.PLAIN_LEN}.")
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    out_dir = out_dir or AUTO_DIR
    os.makedirs(out_dir, exist_ok=True)
    lab = backup.label(idx)
    name = hotone.parse_patch(plain)["name"]
    full_name, differs = compare_with_full(idx, plain, backup_dir)
    data = {
        "format": FORMAT,
        "version": VERSION,
        "created": now.isoformat(timespec="seconds"),
        "index": idx,
        "label": lab,
        "name": name,
        "firmware": firmware,
        "dump": backup._b64(body),
        "full_backup": full_name,
        "differs_from_full_backup": differs,
    }
    stem = _free_stem(out_dir, f"{now.strftime('%Y%m%d-%H%M%S')}_{lab}")
    json_path = os.path.join(out_dir, stem + ".snap.json")
    prst_path = os.path.join(out_dir, stem + ".prst")
    with open(json_path, "x", encoding="utf-8") as f:  # "x": fail instead of overwrite
        json.dump(data, f, ensure_ascii=False, indent=1)
    prst.write_prst(prst_path, prst.dump_to_prst_plain(plain))
    return {"json": json_path, "prst": prst_path, "label": lab, "name": name,
            "full_backup": full_name, "differs_from_full_backup": differs}


def load_snapshot(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"Not an {FORMAT} file.")
    if data.get("version") != VERSION:
        raise ValueError(f"Unsupported version: {data.get('version')!r} (expected {VERSION}).")
    for key, typ in _REQUIRED.items():
        if not isinstance(data.get(key), typ) or isinstance(data.get(key), bool):
            raise ValueError(f"Missing or bad field: {key}.")
    if not 0 <= data["index"] < backup.PATCH_COUNT:
        raise ValueError(f"Index out of range: {data['index']}")
    for key in ("firmware", "full_backup"):
        if key in data and data[key] is not None and not isinstance(data[key], str):
            raise ValueError(f"Bad field: {key}.")
    if "differs_from_full_backup" in data and data["differs_from_full_backup"] is not None \
            and not isinstance(data["differs_from_full_backup"], bool):
        raise ValueError("Bad field: differs_from_full_backup.")
    return data


def snapshot_plain(path: str) -> bytes:
    """Decompressed 5072-byte patch stored in a snapshot file."""
    data = load_snapshot(path)
    try:
        plain = hotone.decode_patch_dump(base64.b64decode(data["dump"], validate=True))
    except Exception as e:
        raise ValueError(f"Cannot decode the dump in {path!r}: {e}") from e
    if len(plain) != backup.PLAIN_LEN:
        raise ValueError(f"Decompressed length {len(plain)}, expected {backup.PLAIN_LEN}.")
    return plain
