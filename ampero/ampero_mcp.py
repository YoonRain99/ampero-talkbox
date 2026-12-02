# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["mcp>=2.3,<3", "mido>=1.3", "python-rtmidi>=1.5"]
#
# [tool.uv]
# exclude-newer = "2026-11-25T00:00:00Z"
# ///
# Upper bound <3.13: python-rtmidi 1.5.8 ships Windows wheels only up to cp312.
"""MCP para controlar a pedaleira Hotone Ampero II Stomp via USB MIDI.

Usa a tabela "MIDI Control Information List" do manual oficial (firmware 1.3.0).
Na Stomp: GLOBAL > MIDI > MIDI IN SOURCE precisa estar em "USB Only" ou "Mixed",
e AMPERO_CHANNEL (padrão 5) tem que bater com "Input Channel (USB)".
O editor Ampero II pode ficar aberto ao mesmo tempo.
"""
from __future__ import annotations

import datetime
import functools
import json
import os
import re
import shutil
import struct
import sys
import threading
import time
import traceback
import unicodedata

import mido
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autobackup  # noqa: E402
import hotone  # noqa: E402
import level as level_meter  # noqa: E402
import lzo  # noqa: E402
import make_models  # noqa: E402
import paths  # noqa: E402
import tone_terms as tone_terms_table  # noqa: E402

mcp = MCPServer("ampero", instructions=(
    "Controla a Hotone Ampero II Stomp por USB MIDI. Patches no formato A00-1 a A99-3; slots A1-A6 (linha de "
    "cima) e B1-B6 (linha de baixo). Use read_patch antes de mexer em knob ou modelo. Mudanças de knob, modelo "
    "e cena valem na hora mas NÃO são salvas no patch: trocar de patch descarta tudo. "
    "SysEx writes are enabled only when AMPERO_FIRMWARE names a verified firmware version. "
    "Just before the first edit of a patch, a snapshot of it is saved in backups/auto/ under the data folder (AMPERO_HOME, shown as data_dir by status). "
    "save_patch only writes to the current patch (when a snapshot exists) or to an Empty slot. "
    "Selecting the same patch again keeps the edits; select_patch, step_patch and step_bank refuse to leave a "
    "patch with unsaved edits unless discard=True. "
    "Tone building. Read rig first and build for that gear. Read a request as a reference (a song or artist, "
    "named gear, or the current patch when none is given) plus changes (tone words). Korean tone words: call "
    "tone_terms before touching knobs. Song or artist: look for rig rundowns and interviews first, then the "
    "artist's usual gear, then fan lists, and say when nothing covers the song. A genre or mood with no song: "
    "agree on one reference song before setting values. Give a source for every block: a link, the editor "
    "description (describe_model), a guide or fan list, or your own guess; knob values are guesses unless a "
    "source gives them. Song tempo: compare two BPM sites and ask when half or double time is possible; set_tempo "
    "on scene 1; turn Sync on for delay and modulation and use the note the sources give, else 1/8. With no BPM, "
    "leave Sync off, set ms and say so. Change one knob per turn and wait for the user's verdict. Keep loudness "
    "constant: when raising a gain-type knob (boost Gain, an amp Volume without master, drive Gain), lower that "
    "block's or the next block's output in the same turn and ask whether the level matches; on a peak, undo the "
    "last gain move first. If the user can play, run measure_level with the same playing before and after a change "
    "and adjust the output until the loudness matches."))

RIG_PATH = os.path.join(paths.HOME, "rig.md")
RIG_EXAMPLE_PATH = os.path.join(paths.CODE_DIR, "rig.example.md")
PORT_HINT = "Ampero"
# Tracebacks of unexpected tool errors are appended here (see _serialized).
ERROR_LOG = os.path.join(paths.HOME, "logs", "errors.log")
# SysEx writes (param, model, save, scene) were verified only on these firmware versions. The dump layout
# may shift between versions, so a write on an undeclared version could land in the wrong slot.
VERIFIED_FIRMWARE = ("2.5.0",)
FIRMWARE = os.environ.get("AMPERO_FIRMWARE", "").strip()
CHANNEL = int(os.environ.get("AMPERO_CHANNEL", "5")) - 1  # Input Channel (USB) da Stomp
# Reentrant: a tool holds it for its whole request-reply / write-then-reread transaction, and _send re-takes it inside.
_lock = threading.RLock()
_out: mido.ports.BaseOutput | None = None
# patch index -> autobackup.save_snapshot result; lives only as long as this server process
_snapshots: dict[int, dict] = {}
# patch indexes edited in this session and not saved yet (leaving the patch drops these edits)
_dirty: set[int] = set()

SLOTS = ["A1", "A2", "A3", "A4", "A5", "A6", "B1", "B2", "B3", "B4", "B5", "B6"]
# Note divisions a Time/Rate/Speed knob takes while its Sync switch is on (index = knob value).
# Evidence: (1) the order of the "Tap Tempo and Tap Divide" table in the Ampero II Stage manual (firmware V1.5.1),
# which also lists 1/4 as the default; (2) editor DB: Infidelay 1 Time 2/3/4 have SyncDefault 7/8/5 and the model
# text says "Time 2=1/8, Time 3=1/8D, Time 4=1/4D"; (3) on the device (2.5.0) turning Sync on gave 4 (=1/4).
# The maximum, 10 (1/16), comes from the manual only: not yet checked on the Stomp.
TAP_DIVIDES = ("1/1", "1/2", "1/2D", "1/2T", "1/4", "1/4D", "1/4T", "1/8", "1/8D", "1/8T", "1/16")
SYNC_DEFAULT_DIVIDE = 4  # 1/4, used when the editor DB has no SyncDefault for the knob
SLOT_CC = {name: 48 + i for i, name in enumerate(SLOTS)}

LOOPER_CC = {
    "menu_on": (62, 127), "menu_off": (62, 0),
    "rec_overdub": (63, 127),
    "play": (64, 127), "stop": (64, 0),
    "half_speed": (65, 0), "normal_speed": (65, 127),
    "reverse": (66, 0), "forward": (66, 127),
    "undo_redo": (67, 127),
    "clear": (68, 127),
    "pre": (71, 127), "post": (71, 0),
    "chain_a": (72, 0), "chain_b": (72, 127),
}


def _serialized(fn):
    # One tool = one transaction: concurrent calls must not steal each other's replies or write mid-dump.
    # mcp 2.x hides the message of any exception that is not a ToolError, so every failure is converted here:
    # - ToolError passes through untouched (no double wrapping).
    # - ValueError/RuntimeError/TimeoutError are intended refusals: only the message goes to the AI.
    # - Any other Exception is a bug: its traceback is appended to ERROR_LOG (read at call time, so tests can
    #   swap it) and the AI gets the exception type and message. A failing log write never masks the error.
    # BaseException (KeyboardInterrupt etc.) is not touched.
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _lock:
            try:
                return fn(*args, **kwargs)
            except ToolError:
                raise
            except (ValueError, RuntimeError, TimeoutError) as exc:
                raise ToolError(str(exc)) from exc
            except Exception as exc:
                _log_unexpected(fn, args, kwargs)
                raise ToolError(
                    f"{type(exc).__name__}: {exc} (unexpected error; traceback in {ERROR_LOG})"
                ) from exc
    return wrapper


def _log_unexpected(fn, args, kwargs) -> None:
    # Must run inside the except block (uses traceback.format_exc). Never raises.
    try:
        path = ERROR_LOG
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now().isoformat()}] tool={fn.__name__} "
                    f"args={args!r} kwargs={kwargs!r}\n{traceback.format_exc()}\n")
    except Exception:
        pass


def _find_port(names: list[str]) -> str | None:
    return next((n for n in names if PORT_HINT.lower() in n.lower()), None)


def _output() -> mido.ports.BaseOutput:
    global _out
    if _out is None or _out.closed:
        name = _find_port(mido.get_output_names())
        if not name:
            raise RuntimeError("Ampero II não encontrada. Confira o cabo USB e se a pedaleira está ligada.")
        _out = mido.open_output(name)
    return _out


def _send(*msgs: mido.Message) -> None:
    global _out
    with _lock:
        try:
            port = _output()
            for m in msgs:
                port.send(m)
        except Exception:
            # porta pode ter caído (USB reconectado): reabre uma vez
            if _out is not None:
                _out.close()
            _out = None
            port = _output()
            for m in msgs:
                port.send(m)


def _cc(cc: int, value: int, channel: int = CHANNEL) -> mido.Message:
    return mido.Message("control_change", control=cc, value=max(0, min(127, value)), channel=channel)


def _onoff(on: bool) -> int:
    return 127 if on else 0


def _patch_index(patch: str | int) -> int:
    """'A05-1', '05-1', 'P05-1' ou índice 0-299 -> índice 0-299."""
    if isinstance(patch, int) or str(patch).strip().isdigit():
        idx = int(patch)
    else:
        m = re.fullmatch(r"\s*[A-Za-z]?\s*(\d{1,2})\s*-\s*([123])\s*", str(patch))
        if not m:
            raise ValueError(f"Patch inválido: {patch!r}. Use 'A05-1' (banco 00-99, patch 1-3) ou índice 0-299.")
        idx = int(m.group(1)) * 3 + int(m.group(2)) - 1
    if not 0 <= idx <= 299:
        raise ValueError("Patch fora da faixa: são 300 patches (A00-1 a A99-3).")
    return idx


def _patch_label(idx: int) -> str:
    return f"A{idx // 3:02d}-{idx % 3 + 1}"


def _require_verified_firmware() -> None:
    if FIRMWARE not in VERIFIED_FIRMWARE:
        raise RuntimeError(
            f"SysEx writes are disabled: firmware {FIRMWARE or 'not set'} is not verified "
            f"(verified: {', '.join(VERIFIED_FIRMWARE)}). Set AMPERO_FIRMWARE in the MCP server env "
            "to your pedal's firmware version.")


@mcp.tool()
@_serialized
def status() -> dict:
    """Mostra as portas MIDI e se a Ampero II está conectada."""
    outs, ins = mido.get_output_names(), mido.get_input_names()
    return {
        "conectada": bool(_find_port(outs)),
        "porta_saida": _find_port(outs),
        "porta_entrada": _find_port(ins),
        "todas_saidas": outs,
        "todas_entradas": ins,
        "canal_midi": CHANNEL + 1,
        "firmware_declared": FIRMWARE or None,
        "data_dir": paths.HOME,
        "models_json": ("ok, %d models" % len(_db["models"])) if not MODELS_JSON_ERROR else MODELS_JSON_ERROR,
        "sysex_writes_enabled": FIRMWARE in VERIFIED_FIRMWARE,
        "lembrete": "Na Stomp: MIDI IN SOURCE em USB Only ou Mixed, e Input Channel (USB) igual a canal_midi (ou Omni).",
    }


def _send_select(idx: int) -> None:
    _send(_cc(0, idx // 128), mido.Message("program_change", program=idx % 128, channel=CHANNEL))


def _read_current_index() -> int:
    return _u32_reply(_request(0x00090000))


def _leaving_guard(discard: bool) -> int | None:
    """Index of the patch about to be left. Raises (nothing sent) if it has unsaved edits and discard is False.
    With no unsaved edits tracked, a failed read returns None instead of blocking the move."""
    try:
        cur = _read_current_index()
    except Exception:
        if _dirty:
            raise
        return None
    if cur in _dirty and not discard:
        raise ValueError(f"{_patch_label(cur)} has unsaved edits. Nothing was sent. "
                         "Save them with save_patch, or call again with discard=True to drop them.")
    return cur


@mcp.tool()
@_serialized
def rig(content: str | None = None) -> dict:
    """The user's gear (guitar, pickups, external effects in the FX loop, output path), kept in rig.md in the data folder (AMPERO_HOME, shown as data_dir by status).
    Read it before building or changing a tone and build for that gear. With no content it returns the file. When
    the user mentions gear, read first, show the user the merged new text, and write the whole file only after they
    agree. The file lives only on this PC and is not in git. Talks to no device."""
    if content is None:
        if not os.path.isfile(RIG_PATH):
            example = None
            if os.path.isfile(RIG_EXAMPLE_PATH):
                with open(RIG_EXAMPLE_PATH, encoding="utf-8") as f:
                    example = f.read()
            return {"rig": None, "path": RIG_PATH,
                    "note": "No rig file yet. Ask the user for the guitar, pickups, external gear in the FX loop and "
                            "the output path, then save it with rig(content=...).",
                    "example": example}
        with open(RIG_PATH, encoding="utf-8") as f:
            return {"rig": f.read(), "path": RIG_PATH}
    backup = None
    if os.path.isfile(RIG_PATH):
        backup = RIG_PATH + ".bak"
        shutil.copyfile(RIG_PATH, backup)
    with open(RIG_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    return {"saved": RIG_PATH, "backup": backup}


@mcp.tool()
@_serialized
def tone_terms(words: str | None = None) -> dict:
    """Look up the Korean tone-expression table. Call it when the user describes the sound in Korean, before
    changing any knob. Pass the user's words as they wrote them (e.g. "좀 먹먹한데"); omit words to get the rules
    and an index of all expressions. Each matched row gives the current sound state the phrase implies, the knob
    to touch first (editor names), a question to ask when the phrase can mean two things, and the evidence grade.
    A complaint means move the opposite way; "더 ~하게" means move the same way. Change one knob per turn and wait
    for the user's verdict. A row marked "뜻 확인 필요" moves nothing: ask the user instead. An expression not in
    the table: ask what it means, then offer to add a row. Matching is best effort (Korean conjugation); always
    check the returned index for expressions the match missed."""
    return tone_terms_table.lookup(words)


@mcp.tool()
@_serialized
def select_patch(patch: str, discard: bool = False) -> str:
    """Troca para um patch. Aceita 'A05-1' (banco 00-99, patch 1-3) ou índice 0-299.
    discard: refused while the current patch has unsaved edits unless discard=True (edits are dropped).
    With the same patch and discard=True, the tool goes to a neighbour patch and back to really drop the edits;
    selecting the same patch alone keeps them."""
    idx = _patch_index(patch)
    cur = _leaving_guard(discard)
    if cur == idx and discard:
        other = idx + 1 if idx < 299 else idx - 1
        _send_select(other)
        _wait_quiet()
        _send_select(idx)
        _dirty.discard(idx)
        return (f"Patch {_patch_label(idx)} enviado (CC0={idx // 128}, PC={idx % 128}); "
                "edits discarded by switching away and back.")
    _send_select(idx)
    if cur is not None:
        _dirty.discard(cur)
    msg = f"Patch {_patch_label(idx)} enviado (CC0={idx // 128}, PC={idx % 128})."
    if cur == idx:
        msg += " Selecting the same patch does not discard edits."
    return msg


@mcp.tool()
@_serialized
def step_patch(direction: str, discard: bool = False) -> str:
    """Patch anterior ou seguinte. direction: 'next' ou 'prev'.
    discard: refused while the current patch has unsaved edits unless discard=True (edits are dropped)."""
    cc = {"next": 27, "prev": 26}[direction]
    cur = _leaving_guard(discard)
    _send(_cc(cc, 127))
    if cur is not None:
        _dirty.discard(cur)
    return f"Patch {direction} enviado."


@mcp.tool()
@_serialized
def step_bank(direction: str, wait_mode: bool = False, discard: bool = False) -> str:
    """Banco anterior ou seguinte. direction: 'next' ou 'prev'. wait_mode: só troca o banco sem carregar o patch.
    discard: without wait_mode, refused while the current patch has unsaved edits unless discard=True
    (edits are dropped). wait_mode does not load a patch, so it is not guarded."""
    cc = {("prev", False): 22, ("next", False): 23, ("prev", True): 24, ("next", True): 25}[(direction, wait_mode)]
    cur = None if wait_mode else _leaving_guard(discard)
    _send(_cc(cc, 127))
    if cur is not None:
        _dirty.discard(cur)
    return f"Banco {direction} enviado{' (modo espera)' if wait_mode else ''}."


@mcp.tool()
@_serialized
def set_slot(slot: str, on: bool) -> str:
    """Liga/desliga um slot da cadeia de efeitos. slot: A1-A6 (linha de cima) ou B1-B6 (linha de baixo).
    The edit is not saved; leaving the patch (select_patch, step_patch, step_bank) is refused until
    save_patch or discard=True."""
    key = slot.strip().upper()
    if key not in SLOT_CC:
        raise ValueError(f"Slot inválido: {slot}. Use {', '.join(SLOTS)}.")
    note = _snapshot_current()
    idx = _read_current_index()
    _send(_cc(SLOT_CC[key], _onoff(on)))
    _dirty.add(idx)
    return f"Slot {key} {'ligado' if on else 'desligado'}." + _with_note(note)


@mcp.tool()
@_serialized
def tuner(on: bool) -> str:
    """Liga/desliga o afinador."""
    _send(_cc(60, _onoff(on)))
    return f"Afinador {'ligado' if on else 'desligado'}."


@mcp.tool()
@_serialized
def set_tempo(bpm: int) -> str:
    """Sets the patch tempo of the current scene (40-300). Verified on 2.5.0: the tempo is stored per scene inside
    the patch and is kept by save_patch. Scenes 2 and 3 follow scene 1 until given their own value, so set it on
    scene 1. Delay and modulation knobs follow the tempo only while their Sync switch is on. If the pedal's
    GLOBAL TEMPO setting is on, one global tempo replaces every patch tempo (per the Ampero II Stage manual;
    not verified on the Stomp)."""
    if not 40 <= bpm <= 300:
        raise ValueError("BPM entre 40 e 300.")
    msb, lsb = (0, bpm) if bpm <= 127 else (1, bpm - 128) if bpm <= 255 else (2, bpm - 256)
    _send(_cc(74, msb), _cc(75, lsb))
    return f"Tempo {bpm} BPM enviado."


@mcp.tool()
@_serialized
def tap_tempo(bpm: int | None = None, taps: int = 4) -> str:
    """Dá tap tempo. Sem bpm: um toque. Com bpm: dá 'taps' toques no intervalo desse BPM."""
    if bpm is None:
        _send(_cc(76, 127))
        return "Tap enviado."
    interval = 60.0 / bpm
    for i in range(taps):
        _send(_cc(76, 127))
        if i < taps - 1:
            time.sleep(interval)
    return f"{taps} taps a {bpm} BPM."


@mcp.tool()
@_serialized
def set_patch_volume(volume: int) -> str:
    """Patch volume of the current scene (0-100). Sent in scene 1, it also changes scenes 2 and 3 while they
    follow scene 1 (read_patch lists them in patch_volume_follows_scene_1). Sent in scene 2 or 3, it gives that
    scene its own volume, so later changes in scene 1 no longer reach it. Not saved in the patch until save_patch."""
    note = _snapshot_current()
    idx = _read_current_index()
    _send(_cc(7, max(0, min(100, volume))))
    _dirty.add(idx)
    return f"Volume do patch {volume}." + _with_note(note)


@mcp.tool()
@_serialized
def measure_level(seconds: float = 5) -> dict:
    """Record the pedal's USB audio output (the PC's recording device) for a few seconds and return only loudness
    numbers. The recording is not saved. The AI cannot hear, so use this to match loudness. Ask the user to start
    playing the same chord or phrase at the same strength, repeatedly, and call this while they play. Measure
    before and after changing a knob with the same playing, then close the gap with an output knob (Volume,
    Level, Master or set_patch_volume). The same applies when matching another patch to a reference patch the
    user picked. A difference in playing strength is measurement error. Needs ffmpeg (AMPERO_FFMPEG and
    AMPERO_AUDIO_DEVICE can override the path and the input name). seconds: 1-30."""
    if not 1 <= seconds <= 30:
        raise ValueError("seconds must be between 1 and 30.")
    return level_meter.measure(seconds)


@mcp.tool()
@_serialized
def expression(value: int | None = None, on: bool | None = None) -> str:
    """Pedal de expressão: value 0-127 move o pedal; on liga/desliga o EXP."""
    msgs, done = [], []
    if on is not None:
        msgs.append(_cc(13, _onoff(on)))
        done.append(f"EXP {'on' if on else 'off'}")
    if value is not None:
        msgs.append(_cc(11, value))
        done.append(f"posição {value}")
    if not msgs:
        raise ValueError("Informe value e/ou on.")
    _send(*msgs)
    return "Expressão: " + ", ".join(done) + "."


@mcp.tool()
@_serialized
def quick_access(param: int, value: int | None = None, nudge: str | None = None) -> str:
    """Parâmetros de acesso rápido 1-3 do patch. value 0-127 define direto; nudge 'up'/'down' anda um passo."""
    if param not in (1, 2, 3):
        raise ValueError("param deve ser 1, 2 ou 3.")
    base = 16 + (param - 1) * 2
    if value is not None:
        note = _snapshot_current()
        _send(_cc(base, value))
        return f"Quick Access {param} = {value}." + _with_note(note)
    if nudge in ("up", "down"):
        note = _snapshot_current()
        _send(_cc(base + 1, 127 if nudge == "up" else 0))
        return f"Quick Access {param} um passo {'acima' if nudge == 'up' else 'abaixo'}." + _with_note(note)
    raise ValueError("Informe value ou nudge ('up'/'down').")


@mcp.tool()
@_serialized
def looper(action: str, level: int | None = None) -> str:
    """Looper. action: menu_on, menu_off, rec_overdub, play, stop, half_speed, normal_speed,
    reverse, forward, undo_redo, clear, pre, post, chain_a, chain_b, rec_level, loop_level (com level 0-100)."""
    if action in ("rec_level", "loop_level"):
        if level is None:
            raise ValueError("Informe level 0-100.")
        _send(_cc(69 if action == "rec_level" else 70, max(0, min(100, level))))
        return f"Looper {action} = {level}."
    if action not in LOOPER_CC:
        raise ValueError(f"Ação inválida. Use: {', '.join(list(LOOPER_CC) + ['rec_level', 'loop_level'])}.")
    _send(_cc(*LOOPER_CC[action]))
    return f"Looper: {action}."


@mcp.tool()
@_serialized
def device_mode(unit_mode: str | None = None, display_mode: int | None = None,
                ctrl: str | None = None, screen_locked: bool | None = None) -> str:
    """Modos do aparelho. unit_mode: 'stomp'/'patch'; display_mode: 1/2; ctrl: 'A' (LED vermelho)/'B' (verde);
    screen_locked: trava/destrava a tela."""
    msgs, done = [], []
    if unit_mode:
        msgs.append(_cc(28, 127 if unit_mode == "patch" else 0)); done.append(f"modo {unit_mode}")
    if display_mode:
        msgs.append(_cc(29, 127 if display_mode == 2 else 0)); done.append(f"tela modo {display_mode}")
    if ctrl:
        msgs.append(_cc(73, 127 if ctrl.upper() == "B" else 0)); done.append(f"CTRL {ctrl.upper()}")
    if screen_locked is not None:
        msgs.append(_cc(77, 0 if screen_locked else 127)); done.append("tela travada" if screen_locked else "tela destravada")
    if not msgs:
        raise ValueError("Nada para mudar.")
    _send(*msgs)
    return ", ".join(done) + "."


@mcp.tool()
@_serialized
def send_raw(cc: int | None = None, value: int | None = None, program: int | None = None,
             channel: int | None = None) -> str:
    """MIDI cru, para comandos fora da tabela (ex.: cenas no firmware 2.x). cc+value ou program.
    channel 1-16; sem channel usa o canal configurado."""
    ch = CHANNEL if channel is None else channel - 1
    channel = ch + 1
    if program is not None:
        _send(mido.Message("program_change", program=program, channel=ch))
        return f"PC {program} (canal {channel})."
    if cc is None or value is None:
        raise ValueError("Informe cc e value, ou program.")
    _send(_cc(cc, value, ch))
    return f"CC{cc}={value} (canal {channel})."


# ---------- SysEx (protocolo do editor, ver hotone.py) ----------

POSITIONS = SLOTS  # A1..A6 = posições 0-5 na tela, B1..B6 = 6-11
MODELS_PATH = os.path.join(paths.HOME, "models.json")
MODELS_JSON_ERROR: str | None = None  # why models.json could not be loaded or built; None when it loaded


def _load_models() -> dict:
    """Load models.json, building it from the official editor data when missing. Never raises: on failure it
    keeps the reason in MODELS_JSON_ERROR (stderr and ERROR_LOG, never stdout) and returns an empty database."""
    global MODELS_JSON_ERROR
    try:
        if not os.path.isfile(MODELS_PATH):
            make_models.build(dst=MODELS_PATH)
        with open(MODELS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        MODELS_JSON_ERROR = f"models.json is missing: {type(exc).__name__}: {exc}"
        print(f"ampero: {MODELS_JSON_ERROR}", file=sys.stderr)
        try:
            os.makedirs(os.path.dirname(ERROR_LOG), exist_ok=True)
            with open(ERROR_LOG, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.datetime.now().isoformat()}] startup {MODELS_JSON_ERROR}\n")
        except Exception:
            pass
        return {"modules": [], "models": []}


_db = _load_models()


def _require_models() -> None:
    if MODELS_JSON_ERROR:
        raise RuntimeError(f"{MODELS_JSON_ERROR.rstrip('.')}. Install the official Hotone Ampero II editor, "
                           "then restart the MCP server.")


MODULE_NAME = {m["index"]: m["name"] for m in _db["modules"]}
MODEL_BY_CODE = {m["code"]: m for m in _db["models"]}


def _send_sysex(msg: bytes, op: int = 0x12) -> None:
    _send(*[mido.Message("sysex", data=f[1:-1]) for f in hotone.frames(msg, op)])


def _request(cmd: int, payload: bytes | None = None, timeout: float = 4.0, accept=None) -> bytes:
    """Pedido de leitura (op 0x11); devolve a carga da resposta com o mesmo cmd.
    accept (body -> bool), if given, filters same-cmd replies: rejected ones are skipped."""
    # Request-reply must be one transaction, so no other tool's reply or write interleaves.
    with _lock:
        name = _find_port(mido.get_input_names())
        if not name:
            raise RuntimeError("Porta de entrada da Ampero II não encontrada.")
        asm = hotone.Assembler()
        ignored = 0
        with mido.open_input(name) as inp:
            _send_sysex(hotone.inner(cmd, payload), op=0x11)
            end = time.time() + timeout
            while time.time() < end:
                for m in inp.iter_pending():
                    if m.type != "sysex":
                        continue
                    got = asm.feed(list(m.data))
                    if got:
                        c, body = hotone.split_inner(got[1])
                        if c == cmd:
                            # The official editor open at the same time makes the pedal send other slots'
                            # dumps with this same cmd; skip replies the caller rejects.
                            if accept is None or accept(body):
                                return body
                            ignored += 1
                time.sleep(0.003)
    msg = f"A pedaleira não respondeu ao pedido {cmd:08x}."
    if ignored:
        msg += f" (ignored {ignored} {'reply' if ignored == 1 else 'replies'} with the same command)"
    raise TimeoutError(msg)


def _wait_quiet(quiet: float = 0.35, max_wait: float = 3.0) -> None:
    """Espera a pedaleira parar de transmitir (dumps para nós e para o editor) antes de escrever.
    Escrever no meio de um dump travou o USB MIDI da Stomp uma vez."""
    # Waiting for quiet and the write that follows must stay one transaction.
    with _lock:
        name = _find_port(mido.get_input_names())
        if not name:
            return
        with mido.open_input(name) as inp:
            start = last = time.time()
            while time.time() - last < quiet and time.time() - start < max_wait:
                if any(True for _ in inp.iter_pending()):
                    last = time.time()
                time.sleep(0.01)


def _u32_reply(body: bytes) -> int:
    return struct.unpack_from("<I", body, 1)[0]


PATCH_PLAIN_LEN = 5072


def _patch_plain_for(body: bytes, idx: int) -> bytes | None:
    """Decompressed dump if body is a whole dump of slot idx, else None (other slot, truncated or corrupt)."""
    try:
        plain = hotone.decode_patch_dump(body)
    except Exception:
        return None
    if len(plain) != PATCH_PLAIN_LEN or struct.unpack_from("<H", plain, 0)[0] != idx:
        return None
    return plain


def _current_patch_raw() -> tuple[int, bytes, bytes]:
    """(index, compressed dump body, decompressed plain) of the patch in the edit buffer."""
    idx = _u32_reply(_request(0x00090000))
    got: list[bytes] = []

    def accept(b: bytes) -> bool:
        # The editor, if open, gets other slots' dumps with the same cmd on our port; keep only slot idx.
        plain = _patch_plain_for(b, idx)
        if plain is None:
            return False
        got.append(plain)
        return True

    body = _request(hotone.CMD_PATCH, struct.pack("<I", idx), accept=accept)
    return idx, body, got[-1]


def _current_patch() -> tuple[int, dict]:
    idx, _, plain = _current_patch_raw()
    return idx, hotone.parse_patch(plain)


def _same_float(a: float, b: float) -> bool:
    """a == b, except that two NaNs count as equal (unused knob cells in a dump can hold NaN)."""
    return a == b or (a != a and b != b)


def _same_floats(a, b) -> bool:
    return len(a) == len(b) and all(_same_float(x, y) for x, y in zip(a, b))


def _ensure_snapshot(idx: int, body: bytes) -> str:
    """Save a pre-edit snapshot of patch idx unless this session already has one. Returns a short note ("" if none)."""
    if idx in _snapshots:
        return ""
    snap = autobackup.save_snapshot(idx, body, firmware=FIRMWARE or None)
    _snapshots[idx] = snap
    note = f"Snapshot of {snap['label']} before the first edit: {os.path.basename(snap['prst'])}."
    if snap["differs_from_full_backup"]:
        note += (f" Warning: the snapshot differs from the latest full backup {snap['full_backup']}: the pedal may "
                 "have had unsaved edits, or the slot was saved after that backup.")
    return note


def _snapshot_current() -> str:
    """Read the current slot and make sure a snapshot exists. Raises (before any write) if the read fails."""
    idx, body, _ = _current_patch_raw()
    return _ensure_snapshot(idx, body)


def _with_note(note: str) -> str:
    return " " + note if note else ""


def _changed_slots(before: dict, after: dict, skip_sid: int | None) -> list[str]:
    """Screen positions (A1..B6) of slots, other than skip_sid, whose modules, codes, params or on/off changed."""
    out = []
    for sid in before["order"]:
        if sid == skip_sid:
            continue
        diff = (before["modules"][sid] != after["modules"][sid] or before["codes"][sid] != after["codes"][sid]
                or not all(_same_floats(before["params"][s][sid], after["params"][s][sid]) for s in range(3))
                or any(before["onoff"][s][sid] != after["onoff"][s][sid] for s in range(3)))
        if diff:
            out.append(POSITIONS[before["order"].index(sid)])
    return out


def _write_mismatch(what: str, detail: str) -> RuntimeError:
    return RuntimeError(f"Read-back check failed after {what}: {detail} Nothing was saved. "
                        "Switching to another patch and back discards the edit (selecting the same patch again does not).")


def _current_scene() -> int:
    return _u32_reply(_request(hotone.CMD_SCENE))


def _sync_switch(model: dict, knob: dict) -> dict | None:
    """The Sync switch widget of model that drives knob, or None (also when models.json predates sync_target)."""
    return next((s for s in model["params"] if s.get("sync_target") == knob["id"]), None)


def _sync_map(model: dict) -> dict:
    """{switch name: knob name} for every Sync switch of the model."""
    by_id = {w["id"]: w["name"] for w in model["params"]}
    return {s["name"]: by_id[s["sync_target"]] for s in model["params"]
            if s.get("sync_target") in by_id}


def _tap_divide_index(value) -> int:
    """User value for a knob whose Sync is on -> note index. Accepts '1/8D' (case and spaces ignored) or an int 0-10."""
    if isinstance(value, str):
        key = "".join(value.split()).upper()
        if key in TAP_DIVIDES:
            return TAP_DIVIDES.index(key)
    elif (not isinstance(value, bool) and isinstance(value, (int, float)) and value == int(value)
          and 0 <= value < len(TAP_DIVIDES)):
        return int(value)
    raise ValueError(f"Com Sync ligado o valor é uma divisão de nota: {', '.join(TAP_DIVIDES)} "
                     f"(ou o número 0-{len(TAP_DIVIDES) - 1}). Recebido: {value!r}.")


def _sync_on(model: dict, knob: dict, vals) -> bool:
    switch = _sync_switch(model, knob)
    return switch is not None and vals[switch["id"]] >= 0.5


def _range_text(w: dict) -> str:
    """'min~max (default)' for a knob; ' option' is appended when type != 0 (list or switch)."""
    text = f"{w['min']:g}~{w['max']:g} ({w['default']:g})"
    return text + " option" if w.get("type") != 0 else text


def _slot_info(p: dict, pos: int, scene: int) -> dict:
    sid = p["order"][pos]
    mod, code = p["modules"][sid], p["codes"][sid]
    info = {"slot": POSITIONS[pos], "slot_id": sid}
    if mod == 0xFF:
        return {**info, "module": None, "model": None}
    model = MODEL_BY_CODE.get(code)
    info.update(module=MODULE_NAME.get(mod, mod), model=model["name"] if model else f"código {code:#x}",
                on=bool(p["onoff"][scene][sid]))
    if model:
        vals = p["params"][scene][sid]
        info["params"] = {w["name"]: round(vals[w["id"]], 2) for w in model["params"]}
        info["ranges"] = {w["name"]: _range_text(w) for w in model["params"]}
        tap = {}
        for w in model["params"]:
            if _sync_on(model, w, vals):
                n = int(round(vals[w["id"]]))
                if 0 <= n < len(TAP_DIVIDES):
                    tap[w["name"]] = TAP_DIVIDES[n]
                dflt = TAP_DIVIDES[w.get("sync_default", SYNC_DEFAULT_DIVIDE)]
                info["ranges"][w["name"]] = f"Sync on, notes: {', '.join(TAP_DIVIDES)} (default {dflt})"
        if tap:
            info["tap_divide"] = tap
    return info


def _resolve_slot(slot: str) -> int:
    key = slot.strip().upper()
    if key not in POSITIONS:
        raise ValueError(f"Slot inválido: {slot}. Use {', '.join(POSITIONS)}.")
    return POSITIONS.index(key)


def _plain(text: str) -> str:
    return re.sub("[®™*]", "", text).lower().strip()


def _find_model(name: str, module: str | None = None) -> dict:
    _require_models()
    n = name.strip().lower()
    pool = [m for m in _db["models"] if module is None or MODULE_NAME[m["module"]].lower() == module.lower()]
    exact = [m for m in pool if m["name"].lower() == n]
    if exact:
        return exact[0]
    part = [m for m in pool if n in m["name"].lower()]
    if len(part) == 1:
        return part[0]
    if not part:
        raise ValueError(f"Modelo '{name}' não encontrado. Use list_models para ver os nomes.")
    raise ValueError("Mais de um modelo bate: " + ", ".join(f"{m['name']} ({MODULE_NAME[m['module']]})" for m in part[:15]))


@mcp.tool()
@_serialized
def read_patch() -> dict:
    """Lê o patch atual da pedaleira: nome, cena atual, e cada slot (A1-B6) com módulo, modelo,
    liga/desliga e valores dos knobs na cena atual (ao vivo, incluindo edições ainda não salvas).

    "routing" shows where the signal splits and merges: serial, or split_mix / split_no_mix with
    common_before, path_a, path_b and common_after (path B is the whole B row; split_no_mix means the
    two paths are not merged back together; output jack assignment is unverified). Read knob values
    together with routing: a value such as reverb mix 100 on one path can be intentional, so ask the
    user before "fixing" it.

    Each slot has "ranges" ("min~max (default)", plus " option" for list/switch knobs): check it before
    sending a value. Units are not in the data, so judge scale from the default.
    A knob whose Sync switch is on keeps its number in "params" and also appears in "tap_divide" as a note
    (e.g. {"Time": "1/4"}); its "ranges" entry lists the notes.

    "patch_volume" is the current scene's patch volume (0-100, the scale of set_patch_volume).
    "patch_volume_by_scene" lists scenes 1-3. A scene listed in "patch_volume_follows_scene_1" has no
    volume of its own and uses scene 1's."""
    idx, p = _current_patch()
    scene = _current_scene()
    vols = hotone.scene_volumes(p)
    routing = hotone.routing_paths(p["routing"])
    if routing["type"] in ("split_mix", "split_no_mix"):
        routing["split_mode"] = p["routing"]["split_mode"]
        routing["mix_mode"] = p["routing"]["mix_mode"]
    out = {
        "patch": _patch_label(idx), "name": p["name"], "style": p["style"],
        "scene": scene + 1, "scene_names": p["scene_names"],
        "patch_volume": vols[scene],
        "patch_volume_by_scene": vols,
        "patch_volume_follows_scene_1": [s + 1 for s in (1, 2) if p["volume_follow"][s]],
        "routing": routing,
        "slots": [_slot_info(p, pos, scene) for pos in range(12)],
    }
    if MODELS_JSON_ERROR:
        out["models_json_error"] = MODELS_JSON_ERROR
    return out


@mcp.tool()
@_serialized
def list_patches(search: str | None = None) -> list[str]:
    """Lista os 300 patches (A00-1 a A99-3) com nome. search filtra pelo nome."""
    plain = lzo.lzo1x_decompress(_request(0x01080000))
    names = [plain[600 + 17 * i:617 + 17 * i].split(b"\0")[0].decode("utf-8", "replace") for i in range(300)]
    rows = [f"{_patch_label(i)} {n}" for i, n in enumerate(names)]
    if search:
        rows = [r for r in rows if search.lower() in r.lower()]
    return rows


@mcp.tool()
@_serialized
def select_scene(scene: int) -> str:
    """Troca a cena do patch atual (1, 2 ou 3)."""
    _require_verified_firmware()
    if scene not in (1, 2, 3):
        raise ValueError("Cena 1, 2 ou 3.")
    _wait_quiet()
    _send_sysex(hotone.scene_msg(scene - 1))
    return f"Cena {scene} enviada."


@mcp.tool()
@_serialized
def set_param(slot: str, param: str, value: float | str) -> str:
    """Gira um knob de um slot. slot: A1-B6; param: nome do knob (ex.: 'Gain', 'Bass', 'Mix');
    value: na escala do editor (normalmente 0-100; listas e chaves usam o número da opção, a partir de 0).
    A mudança vale na hora, mas não é salva no patch.

    A Time/Rate/Speed knob whose Sync switch is on takes a note such as '1/8D' (case and spaces ignored;
    the number 0-10 also works). Turning Sync on resets the knob to its default note (usually 1/4).
    With Sync off, send numbers as usual; a note string is refused until the Sync switch is set to 1.
    describe_model lists each model's Sync switches."""
    _require_verified_firmware()
    _require_models()
    pos = _resolve_slot(slot)
    scene = _current_scene()
    idx, body, plain = _current_patch_raw()
    p = hotone.parse_patch(plain)
    sid = p["order"][pos]
    model = MODEL_BY_CODE.get(p["codes"][sid])
    if not model:
        raise ValueError(f"Slot {slot.upper()} está vazio ou com modelo desconhecido.")
    w = next((w for w in model["params"] if w["name"].lower() == param.strip().lower()), None)
    if not w:
        raise ValueError(f"{model['name']} não tem '{param}'. Knobs: {', '.join(x['name'] for x in model['params'])}.")
    shown = None
    if _sync_on(model, w, p["params"][scene][sid]):
        value = float(_tap_divide_index(value))
        shown = TAP_DIVIDES[int(value)]
    elif isinstance(value, str):
        switch = _sync_switch(model, w)
        if switch:
            raise ValueError(f"{w['name']} só aceita nota (ex.: '1/8D') com Sync ligado: ponha {switch['name']} em 1 antes.")
        raise ValueError(f"{w['name']} vai de {w['min']:g} a {w['max']:g}.")
    elif not w["min"] <= value <= w["max"]:
        raise ValueError(f"{w['name']} vai de {w['min']:g} a {w['max']:g}.")
    snap_note = _ensure_snapshot(idx, body)
    _wait_quiet()
    _send_sysex(hotone.param_msg(sid, w["id"], float(value)))
    _dirty.add(idx)
    _wait_quiet()

    def readback_problem() -> tuple[dict, str | None]:
        _, a = _current_patch()
        if a["order"] != p["order"]:
            return a, "the slot order changed."
        ch = _changed_slots(p, a, sid)
        if ch:
            return a, f"unexpected change in slot(s) {', '.join(ch)}."
        g = a["params"][scene][sid][w["id"]]
        if abs(g - value) > 1e-3 * max(1, abs(value)):
            return a, f"expected {w['name']} = {value:g} but read {g:g}."
        return a, None

    after, problem = readback_problem()
    if problem:
        # Retry once after the pedal goes quiet: a stray editor dump or a late update can skew one read.
        _wait_quiet()
        after, problem = readback_problem()
        if problem:
            raise _write_mismatch("set_param", problem)
    notes = []
    for s in range(3):
        for i in range(25):
            if (s, i) != (scene, w["id"]) and not _same_float(p["params"][s][sid][i], after["params"][s][sid][i]):
                notes.append(f"scene {s + 1} param id {i}")
    label = f"{shown} (número {value:g})" if shown else f"{value:g}"
    msg = f"{slot.upper()} {model['name']}: {w['name']} = {label} (não salvo). Verified by read-back."
    if notes:
        msg += " Note: the read-back also shows changes in the same slot at " + ", ".join(notes) + "."
    return msg + _with_note(snap_note)


_LEVEL_KNOBS = ("volume", "level", "output", "master")


def _routing_type(p: dict) -> str:
    return hotone.routing_paths(p["routing"])["type"]


def _model_label(code: int) -> str:
    mdl = MODEL_BY_CODE.get(code)
    return mdl["name"] if mdl else f"code {code:#x}"


def _level_note(old_code: int, new_code: int, before_vals, after_vals) -> str:
    """Level-type knobs (Volume/Level/Output/Master) present in both the old and the new model, as
    "name before -> now(default)", flagged when the new value is louder. before_vals/after_vals are the
    slot's param list in the current scene."""
    old, new = MODEL_BY_CODE.get(old_code), MODEL_BY_CODE.get(new_code)
    if not old or not new:
        return ""
    old_by_name = {w["name"].lower(): w for w in old["params"]}
    parts = []
    for w in new["params"]:
        key = w["name"].lower()
        if key not in _LEVEL_KNOBS or key not in old_by_name:
            continue
        b, n = before_vals[old_by_name[key]["id"]], after_vals[w["id"]]
        part = f"{w['name']} {b:g} -> {n:g}(default)"
        if n > b:
            part += " louder than before"
        parts.append(part)
    return ("Level knobs: " + "; ".join(parts) + ".") if parts else ""


@mcp.tool()
@_serialized
def set_model(slot: str, model: str, module: str | None = None) -> str:
    """Troca o modelo de um slot (ex.: set_model('A4', 'Voxy 30HW Norm')). module (DYN, AMP, DLY...)
    ajuda quando o nome existe em mais de um módulo. O slot liga e os knobs voltam ao padrão do modelo.
    Não salva o patch.

    Empty slot + CAB: right after an amp the pedal's matching setting puts that amp's paired cab instead
    of the requested one; the tool detects this and sends the request again (an occupied CAB slot takes
    it directly), and the result says so. With the pedal's amp/cab matching setting on, changing an
    AMP / PRE AMP also replaces the CAB next to it with the paired cab, even a cab the user chose; that
    is reported, not an error, and not undone automatically: ask the user whether to put the chosen cab
    back with set_model (the matching setting itself cannot be changed by this server). Changing the
    model resets the knobs to defaults: before switching to a model whose default Volume/Level/Master is
    louder, lower the Master/Volume of the slots before it first (the result lists the level knobs and
    flags "louder than before"). Putting a block in an empty B row of an empty patch makes the routing a
    parallel split after the input: the B row bypasses the A-row amp (the result warns; this server
    cannot write routing)."""
    _require_verified_firmware()
    pos = _resolve_slot(slot)
    m = _find_model(model, module)
    scene = _current_scene()
    idx, body, plain = _current_patch_raw()
    p = hotone.parse_patch(plain)
    sid = p["order"][pos]
    snap_note = _ensure_snapshot(idx, body)
    before_mod, before_code = p["modules"][sid], p["codes"][sid]
    before_route = _routing_type(p)
    _wait_quiet()
    _send_sysex(hotone.model_msg(sid, m["module"], m["code"]))
    _dirty.add(idx)
    _wait_quiet()
    _, after = _current_patch()
    if after["order"] != p["order"]:
        raise _write_mismatch("set_model", "the slot order changed.")
    notes = []
    req_mod = MODULE_NAME.get(m["module"])
    if (req_mod == "CAB" and MODULE_NAME.get(after["modules"][sid]) == "CAB"
            and after["codes"][sid] != m["code"]):
        first = _model_label(after["codes"][sid])
        _wait_quiet()
        _send_sysex(hotone.model_msg(sid, m["module"], m["code"]))
        _wait_quiet()
        _, after = _current_patch()
        if after["order"] != p["order"]:
            raise _write_mismatch("set_model", "the slot order changed.")
        notes.append(f"the pedal's amp/cab matching setting first put the paired cab {first} "
                     "in this empty slot; sent again.")
    if after["modules"][sid] != m["module"] or after["codes"][sid] != m["code"]:
        raise _write_mismatch("set_model", f"slot {slot.upper()} did not take module {m['module']} / code {m['code']:#x}.")
    changed = _changed_slots(p, after, sid)
    if req_mod in ("AMP", "PRE AMP"):
        unexpected = []
        match_tip = False
        for c in changed:
            osid = p["order"][POSITIONS.index(c)]
            if MODULE_NAME.get(p["modules"][osid]) == "CAB" and MODULE_NAME.get(after["modules"][osid]) == "CAB":
                old_label = _model_label(p['codes'][osid])
                tip = "" if match_tip else (
                    " Ask the user whether to put the chosen cab back. "
                    f"If yes, call set_model('{c}', '{old_label}', 'CAB') (an occupied CAB slot takes the "
                    "requested model). This server cannot change the matching setting; to stop this for "
                    "good the user turns it off on the pedal.")
                match_tip = True
                notes.append(f"amp/cab matching (pedal setting): the pedal also changed {c} {old_label} -> "
                             f"{_model_label(after['codes'][osid])}.{tip}")
            else:
                unexpected.append(c)
        changed = unexpected
    if changed:
        raise _write_mismatch("set_model", f"unexpected change in slot(s) {', '.join(changed)}.")
    if before_mod == m["module"]:
        lvl = _level_note(before_code, m["code"], p["params"][scene][sid], after["params"][scene][sid])
        if lvl:
            notes.append(lvl)
    if before_route not in ("split_mix", "split_no_mix") and _routing_type(after) in ("split_mix", "split_no_mix"):
        notes.append("the B row is now a parallel path that splits right after the input and does not pass through "
                     "the A-row amp; this server cannot write routing, change it in the official editor if that is not wanted.")
    extra = (" Notes: " + " ".join(notes)) if notes else ""
    return (f"{slot.upper()} agora é {m['name']} ({MODULE_NAME[m['module']]}), ligado, knobs no padrão (não salvo). "
            "Verified by read-back." + extra + _with_note(snap_note))


@mcp.tool()
@_serialized
def bypass_all() -> str:
    """Stand-in for "reset the patch": turns off all 12 slots (A1-B6) in the current scene with the same CC
    as set_slot. The blocks stay in the patch, only bypassed. To build a new tone, overwrite the slots
    (set_model / set_param) and turn on the ones you want. If the patch started as Empty, call
    select_patch(current patch, discard=True) to return to the truly empty state. Does not save."""
    note = _snapshot_current()
    idx = _read_current_index()
    for key in SLOTS:
        _send(_cc(SLOT_CC[key], 0))
    _dirty.add(idx)
    _wait_quiet()
    _, p = _current_patch()
    scene = _current_scene()
    still_on = []
    for pos in range(len(POSITIONS)):
        sid = p["order"][pos]
        if p["modules"][sid] != 0xFF and p["onoff"][scene][sid]:
            still_on.append(POSITIONS[pos])
    if still_on:
        raise RuntimeError(f"bypass_all: slots still on after sending: {', '.join(still_on)}. Nothing was saved.")
    return "All slots bypassed (not saved)." + _with_note(note)


@mcp.tool()
@_serialized
def snapshot_patch() -> str:
    """Force a new snapshot of the current patch (edit buffer, including unsaved edits) now and make it the
    session's pre-edit snapshot for that patch. Use it before editing by hand on the pedal or in the editor,
    or before saving a rename without any other edit. It only reads from the pedal, so there is no firmware gate."""
    idx, body, _ = _current_patch_raw()
    snap = autobackup.save_snapshot(idx, body, firmware=FIRMWARE or None)
    _snapshots[idx] = snap
    msg = f"Snapshot of {snap['label']} saved: {snap['prst']}."
    if snap["differs_from_full_backup"]:
        msg += (f" Note: it differs from the latest full backup {snap['full_backup']}: the pedal may have had "
                "unsaved edits, or the slot was saved after that backup.")
    return msg


@mcp.tool()
@_serialized
def save_patch(slot: str | None = None, name: str | None = None) -> str:
    """WRITES the edit buffer into the pedal's memory. Use only when the user asks to save.
    slot: A00-1..A99-3; empty = the current patch (saved over itself). name: up to 16 ASCII letters
    (empty = keep the name). Two targets are allowed. (1) The current patch, only if this session holds a
    pre-edit snapshot of it (taken automatically before the first edit, or with snapshot_patch); the
    result names the snapshot .prst to import in the official editor to undo. (2) An "Empty" slot.
    Any other slot is refused: its saved copy cannot be backed up without wiping the edit buffer.
    Use list_patches(search="Empty") to find free slots. After saving to another slot the pedal switches
    to it, as the editor does. After saving, the next edit takes a fresh snapshot."""
    _require_verified_firmware()
    idx, p = _current_patch()
    target = idx if slot is None else _patch_index(slot)
    plain = lzo.lzo1x_decompress(_request(0x01080000))
    old = plain[600 + 17 * target:617 + 17 * target].split(b"\0")[0].decode("utf-8", "replace")
    if target != idx and old != "Empty":
        raise ValueError(
            f"{_patch_label(target)} holds the patch '{old}'. Nothing was sent: the saved copy of another slot cannot "
            "be backed up without wiping the edit buffer. Save to an Empty slot (find one with "
            "list_patches(search=\"Empty\")) or to the current patch.")
    if target == idx and idx not in _snapshots:
        raise ValueError(
            f"No pre-edit snapshot of {_patch_label(idx)} exists in this session, so its state before saving cannot "
            "be kept. Nothing was sent. Call snapshot_patch before editing, then save.")
    clean = unicodedata.normalize("NFD", name or p["name"]).encode("ascii", "ignore").decode().strip()[:16] or p["name"]
    undo = ""
    if target == idx:
        undo = f" To undo, import {_snapshots[idx]['prst']} with Import Patch in the official editor."
    _wait_quiet()
    _send_sysex(hotone.save_msg(target, clean))
    _dirty.discard(target)
    _dirty.discard(idx)
    _snapshots.pop(target, None)  # the saved state is the new baseline: the next edit takes a new snapshot
    time.sleep(0.5)
    _wait_quiet()
    if target != idx:
        _send_sysex(hotone.select_msg(target))
    where = "por cima do atual" if target == idx else f"(antes: '{old}')"
    return f"Salvo em {_patch_label(target)} '{clean}' {where}.{undo}"


@mcp.tool()
@_serialized
def list_models(module: str | None = None, search: str | None = None) -> list[str]:
    """Lista modelos de efeito. module: DYN, FREQ, WAH, DRV, AMP, PRE AMP, CAB, IR, EQ, MOD, DLY, RVB, ...;
    search filtra pelo nome. Mostra os knobs de cada um.

    search also matches the original gear a model is based on (e.g. OCD, Tube Screamer), not only the model name.
    Each knob is shown as "name min~max (default)", plus " option" for list/switch knobs. Check the range
    before sending a value; units are not in the data, so judge scale from the default."""
    _require_models()
    needle = _plain(search) if search else ""
    rows = []
    for m in _db["models"]:
        if module and MODULE_NAME[m["module"]].lower() != module.lower():
            continue
        based = m.get("based_on")
        if needle and needle not in _plain(m["name"]) and needle not in _plain(based or ""):
            continue
        knobs = ", ".join(f"{w['name']} {_range_text(w)}" for w in m["params"])
        label = f"{m['name']} ({based})" if based else m["name"]
        rows.append(f"{MODULE_NAME[m['module']]} | {label} | {knobs}")
    return rows[:200]


@mcp.tool()
@_serialized
def describe_model(model: str, module: str | None = None) -> dict:
    """Describe one effect model: the original gear it is based on and what its knobs do.

    Call it when choosing a model or when you need the meaning or unit of a knob (e.g. maximum boost in dB).
    The text comes from the Hotone editor: summarize it in your own words, do not quote it verbatim.
    module narrows the name match (DRV, AMP, CAB, ...)."""
    m = _find_model(model, module)
    out = {"module": MODULE_NAME[m["module"]], "model": m["name"], "based_on": m.get("based_on"),
           "desc": m.get("desc"), "description": m.get("description"),
           "params": [f"{w['name']} {_range_text(w)}" for w in m["params"]]}
    sync = _sync_map(m)
    if sync:
        out["sync"] = sync
    if "desc" not in m:
        out["note"] = "models.json has no descriptions. Run python ampero/make_models.py again."
    return out


@mcp.tool()
@_serialized
def listen(seconds: float = 5.0) -> list[dict]:
    """Escuta o que a pedaleira manda pela USB por alguns segundos (CC, PC, SysEx)."""
    name = _find_port(mido.get_input_names())
    if not name:
        raise RuntimeError("Porta de entrada da Ampero II não encontrada.")
    got = []
    with mido.open_input(name) as inp:
        end = time.time() + min(seconds, 60)
        while time.time() < end:
            for m in inp.iter_pending():
                if m.type == "sysex":
                    got.append({"type": "sysex", "len": len(m.data), "head": list(m.data[:10])})
                else:
                    got.append({"type": m.type, **{k: v for k, v in m.dict().items() if k not in ("type", "time")}})
            time.sleep(0.005)
    return got


if __name__ == "__main__":
    mcp.run()
