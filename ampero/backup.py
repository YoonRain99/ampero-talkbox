"""Full backup of the 300 patch slots of a Hotone Ampero II Stomp over USB MIDI SysEx.

Only read requests (op 0x11) are ever sent. Reading a slot's dump makes the pedal LOAD that slot,
so the backup reads the current slot first (live edit buffer), then every other slot, then the
current slot again so the pedal ends where it started.

File format: one JSON file (*.ampbak.json) holding the compressed dump of every slot (base64).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import struct
import sys
import time
from datetime import datetime

import mido

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hotone  # noqa: E402
import lzo  # noqa: E402,F401

FORMAT = "ampero-talkbox-backup"
VERSION = 1
DEFAULT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backups")
PATCH_COUNT = 300
PLAIN_LEN = 5072

CMD_NAMES = 0x01080000
NAMES_OFFSET = 600
NAME_STRIDE = 17
SLOT_POSITIONS = ["A1", "A2", "A3", "A4", "A5", "A6", "B1", "B2", "B3", "B4", "B5", "B6"]


# ---------- patch references ----------

def label(idx: int) -> str:
    """268 -> 'A89-2'."""
    return f"A{idx // 3:02d}-{idx % 3 + 1}"


def parse_patch_ref(ref: "str | int") -> int:
    """'A89-2', '89-2', '268' or 268 -> 268 (same rules as ampero_mcp._patch_index)."""
    if isinstance(ref, int) or str(ref).strip().isdigit():
        idx = int(ref)
    else:
        m = re.fullmatch(r"\s*[A-Za-z]?\s*(\d{1,2})\s*-\s*([123])\s*", str(ref))
        if not m:
            raise ValueError(f"Invalid patch: {ref!r}. Use 'A05-1' (bank 00-99, patch 1-3) or index 0-299.")
        idx = int(m.group(1)) * 3 + int(m.group(2)) - 1
    if not 0 <= idx < PATCH_COUNT:
        raise ValueError("Patch out of range: there are 300 patches (A00-1 to A99-3).")
    return idx


# ---------- transport ----------

def _read_request_frames(cmd: int, payload: "bytes | None") -> "list[list[int]]":
    """The only place that builds outgoing frames. Always a read request (op 0x11)."""
    op = 0x11
    assert op == 0x11, "backup must only send read requests"
    return hotone.frames(hotone.inner(cmd, payload), op=op)


def _find_port(names: "list[str]", hint: str) -> "str | None":
    return next((n for n in names if hint.lower() in n.lower()), None)


class Link:
    """Holds the input port open for a whole backup. Output goes through `send` if given
    (a callable taking a list of mido.Message), otherwise opens its own output port."""

    def __init__(self, send=None, port_hint: str = "Ampero"):
        self._send = send
        self._hint = port_hint
        self._inp = None
        self._out = None
        self.skipped: "list[dict]" = []

    def __enter__(self):
        name = _find_port(mido.get_input_names(), self._hint)
        if not name:
            raise RuntimeError("Ampero input port not found. Check the USB cable and power.")
        self._inp = mido.open_input(name)
        if self._send is None:
            out_name = _find_port(mido.get_output_names(), self._hint)
            if not out_name:
                self._inp.close()
                self._inp = None
                raise RuntimeError("Ampero output port not found.")
            self._out = mido.open_output(out_name)
            self._send = lambda msgs: [self._out.send(m) for m in msgs]
        return self

    def __exit__(self, *exc):
        for port in (self._inp, self._out):
            if port is not None:
                try:
                    port.close()
                except Exception:
                    pass
        self._inp = self._out = None
        return False

    def request(self, cmd: int, payload: "bytes | None" = None, timeout: float = 4.0) -> bytes:
        if self._inp is None or self._send is None:
            raise RuntimeError("Link is not open; use it in a 'with' block.")
        for _ in self._inp.iter_pending():  # drop stale input
            pass
        asm = hotone.Assembler()
        msgs = [mido.Message("sysex", data=f[1:-1]) for f in _read_request_frames(cmd, payload)]
        self._send(msgs)
        end = time.time() + timeout
        while time.time() < end:
            for m in self._inp.iter_pending():
                if m.type != "sysex":
                    continue
                data = list(m.data)
                if any(v > 15 for v in data[12:]):  # not a nibble frame
                    self.skipped.append({"cmd": cmd, "len": len(data), "head": data[:16]})
                    continue
                try:
                    got = asm.feed(data)
                except ValueError:
                    self.skipped.append({"cmd": cmd, "len": len(data), "head": data[:16]})
                    continue
                if got:
                    c, body = hotone.split_inner(got[1])
                    if c == cmd:
                        return body
                    self.skipped.append({"cmd": cmd, "other_cmd": c, "len": len(body)})
            time.sleep(0.003)
        raise TimeoutError(f"The pedal did not answer request {cmd:08x}.")


# ---------- reading ----------

def read_current_index(link) -> int:
    body = link.request(hotone.CMD_CURRENT)
    return struct.unpack_from("<I", body, 1)[0]


def read_names(link) -> "list[str]":
    plain = hotone.decode_patch_dump(link.request(CMD_NAMES))
    return [plain[NAMES_OFFSET + NAME_STRIDE * i:NAMES_OFFSET + NAME_STRIDE * (i + 1)]
            .split(b"\0")[0].decode("utf-8", "replace") for i in range(PATCH_COUNT)]


def read_dump(link, idx: int, retries: int = 1) -> bytes:
    """Compressed dump body of slot idx (loads that slot on the pedal)."""
    if not 0 <= idx < PATCH_COUNT:
        raise ValueError(f"Index out of range: {idx}")
    last: "Exception | None" = None
    for _ in range(retries + 1):
        try:
            body = link.request(hotone.CMD_PATCH, struct.pack("<I", idx))
        except TimeoutError as e:
            last = e
            continue
        plain = hotone.decode_patch_dump(body)
        if len(plain) != PLAIN_LEN:
            raise ValueError(f"Slot {label(idx)}: decompressed length {len(plain)}, expected {PLAIN_LEN}.")
        return body
    raise last  # type: ignore[misc]


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def run_backup(link, progress=None, pause: float = 0.05) -> dict:
    t0 = time.time()
    cur = read_current_index(link)
    names = read_names(link)
    edit = read_dump(link, cur)  # current slot: live edit buffer
    dumps: "dict[int, bytes]" = {}
    others = [i for i in range(PATCH_COUNT) if i != cur]
    for n, i in enumerate(others):
        dumps[i] = read_dump(link, i)
        if progress:
            progress(n + 1, len(others), label(i))
        time.sleep(pause)
    stored = read_dump(link, cur)  # stored copy; also returns the pedal to the original slot
    dumps[cur] = stored
    after = read_current_index(link)

    edit_plain = hotone.decode_patch_dump(edit)
    stored_plain = hotone.decode_patch_dump(stored)
    mismatches = []
    patches = []
    for i in range(PATCH_COUNT):
        inner_name = hotone.parse_patch(hotone.decode_patch_dump(dumps[i]))["name"]
        if inner_name != names[i]:
            mismatches.append(label(i))
        patches.append({"index": i, "label": label(i), "name": names[i], "dump": _b64(dumps[i])})
    result = {
        "format": FORMAT,
        "version": VERSION,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "device": "Ampero II Stomp",
        "current": {"index": cur, "label": label(cur)},
        "returned_to_current": after == cur,
        "edit_buffer": {"name": hotone.parse_patch(edit_plain)["name"], "dump": _b64(edit),
                        "differs_from_stored": edit_plain != stored_plain},
        "patches": patches,
        "name_mismatches": mismatches,
        "elapsed_sec": round(time.time() - t0, 1),
        "skipped_frames": list(getattr(link, "skipped", [])),
    }
    return result


# ---------- file ----------

def save_backup(data: dict, folder: "str | None" = None) -> str:
    folder = folder or DEFAULT_DIR
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.fromisoformat(data["created"]).strftime("%Y%m%d-%H%M%S")
    path = os.path.join(folder, f"{stamp}.ampbak.json")
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{stamp}-{n}.ampbak.json")
        n += 1
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return path


def load_backup(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"Not an {FORMAT} file.")
    if data.get("version") != VERSION:
        raise ValueError(f"Unsupported version: {data.get('version')!r} (expected {VERSION}).")
    patches = data.get("patches")
    if not isinstance(patches, list) or len(patches) != PATCH_COUNT:
        raise ValueError(f"Expected {PATCH_COUNT} patches, found {len(patches) if isinstance(patches, list) else 'none'}.")
    for i, p in enumerate(patches):
        if p.get("index") != i or not isinstance(p.get("dump"), str):
            raise ValueError(f"Bad patch entry at position {i}.")
    return data


def patch_plain(data: dict, ref, edit_buffer: bool = False) -> bytes:
    """Decompressed 5072-byte patch. edit_buffer=True returns the live edit buffer of the current slot."""
    idx = parse_patch_ref(ref)
    if edit_buffer:
        if idx != data["current"]["index"]:
            raise ValueError(f"The edit buffer belongs to {data['current']['label']}, not {label(idx)}.")
        raw = base64.b64decode(data["edit_buffer"]["dump"])
    else:
        raw = base64.b64decode(data["patches"][idx]["dump"])
    plain = hotone.decode_patch_dump(raw)
    if len(plain) != PLAIN_LEN:
        raise ValueError(f"Decompressed length {len(plain)}, expected {PLAIN_LEN}.")
    return plain


# ---------- describe ----------

def describe(plain: bytes, scene: int = 0, db: "dict | None" = None) -> dict:
    p = hotone.parse_patch(plain)
    modules = {m["index"]: m["name"] for m in db["modules"]} if db else {}
    models = {m["code"]: m for m in db["models"]} if db else {}
    slots = []
    for pos in range(12):
        sid = p["order"][pos]
        mod, code = p["modules"][sid], p["codes"][sid]
        info = {"slot": SLOT_POSITIONS[pos], "slot_id": sid}
        if mod == 0xFF:
            slots.append({**info, "module": None, "model": None})
            continue
        on = bool(p["onoff"][scene][sid])
        if db:
            model = models.get(code)
            info.update(module=modules.get(mod, mod), model=model["name"] if model else f"code {code:#x}", on=on)
            if model:
                vals = p["params"][scene][sid]
                info["params"] = {w["name"]: round(vals[w["id"]], 2) for w in model["params"]}
        else:
            info.update(module=mod, model=code, on=on)
        slots.append(info)
    return {"name": p["name"], "style": p["style"], "scene_names": p["scene_names"],
            "routing": hotone.routing_paths(p["routing"]), "slots": slots}


# ---------- CLI ----------

def _cmd_backup(args) -> int:
    def progress(done, total, lab):
        print(f"\r{done}/{total} {lab}   ", end="", flush=True)

    with Link() as link:
        data = run_backup(link, progress=progress)
    print()
    path = save_backup(data, args.dir)
    non_empty = sum(1 for p in data["patches"] if p["name"] != "Empty")
    print(f"saved: {path}")
    print(f"elapsed: {data['elapsed_sec']}s")
    print(f"non-Empty slots: {non_empty}/{PATCH_COUNT}")
    print(f"edit buffer differs from stored: {data['edit_buffer']['differs_from_stored']}")
    print(f"returned to current slot: {data['returned_to_current']}")
    print(f"skipped frames: {len(data['skipped_frames'])}")
    if data["name_mismatches"]:
        print("name mismatches: " + ", ".join(data["name_mismatches"]))
    return 0


def _fmt_routing(r: dict) -> str:
    def rng(xs):
        return f"{xs[0]}-{xs[-1]}" if len(xs) == 6 else " ".join(xs)
    t = r["type"]
    if t == "serial":
        return "routing: serial (A1-A6 -> B1-B6)"
    if t == "unknown":
        return f"routing: unknown (kind={r['kind']}, split={r['split']}, mix={r['mix']})"
    head = f"split after {r['split_after']}, " + (f"mix after {r['mix_after']}" if t == "split_mix" else "no mix")
    parts = [head]
    if r["common_before"]:
        parts.append("common " + " ".join(r["common_before"]))
    parts.append("path A " + " ".join(r["path_a"]))
    parts.append("path B " + rng(r["path_b"]))
    if r["common_after"]:
        parts.append("after " + " ".join(r["common_after"]))
    return "routing: " + " | ".join(parts)


def _cmd_show(args) -> int:
    data = load_backup(args.file)
    idx = parse_patch_ref(args.patch)
    plain = patch_plain(data, idx, edit_buffer=args.edit_buffer)
    db = None
    db_path = os.path.join(os.path.dirname(os.path.abspath(args.file)), "models.json")
    if os.path.exists(db_path):
        with open(db_path, encoding="utf-8") as f:
            db = json.load(f)
    d = describe(plain, scene=args.scene - 1, db=db)
    src = "edit buffer" if args.edit_buffer else "stored"
    print(f"{label(idx)} {d['name']!r} style={d['style']!r} ({src}, scene {args.scene})")
    print("scenes: " + ", ".join(repr(s) for s in d["scene_names"]))
    print(_fmt_routing(d["routing"]))
    for s in d["slots"]:
        if s["module"] is None:
            print(f"  {s['slot']:>2}  -")
            continue
        state = "on " if s["on"] else "off"
        print(f"  {s['slot']:>2}  {state} {s['module']} / {s['model']}")
        for k, v in s.get("params", {}).items():
            print(f"        {k} = {v}")
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # cp949 pipe/file: avoid UnicodeEncodeError
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Ampero II Stomp full backup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup", help="read all 300 slots into a backup file")
    b.add_argument("--dir", default=None)
    s = sub.add_parser("show", help="print one patch from a backup file")
    s.add_argument("file")
    s.add_argument("patch")
    s.add_argument("--scene", type=int, default=1, choices=[1, 2, 3])
    s.add_argument("--edit-buffer", action="store_true")
    args = ap.parse_args(argv)
    return {"backup": _cmd_backup, "show": _cmd_show}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
