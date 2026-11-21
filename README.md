# ampero-talkbox

> **Unofficial project. Not affiliated with, endorsed by, or supported by Hotone.**
> This software reads and writes your pedal's memory over USB. You use it at your own risk:
> any problem with your device, including lost patches or a frozen USB connection, is your responsibility.
>
> **비공식 프로젝트입니다. Hotone과 관계가 없고 Hotone이 지원하지 않습니다.**
> 이 프로그램은 USB로 페달의 메모리를 읽고 씁니다. 패치가 지워지거나 USB 연결이 멈추는 일을 포함해
> 기기에 생기는 문제는 사용하는 사람이 책임집니다.

ampero-talkbox is a fork of [JuliaNazka/AmperoStompII-MCP](https://github.com/JuliaNazka/AmperoStompII-MCP)
by Júlia Nazka (GPL-3.0). The protocol work and the original servers below are hers.
This fork adds a full patch backup first, then more tools on top of it.

---

# AmperoStompII-MCP (upstream README)

Two MCP servers that let Claude control a **Hotone Ampero II Stomp** guitar processor and an
**M-Vave Chocolate Plus** foot controller, both connected to the PC over USB MIDI.

*Leia em português: [README.pt-BR.md](README.pt-BR.md)*

**Companion phone app:** [Ampero Remoto](https://github.com/JuliaNazka/ampero-remoto), the same protocol in JavaScript (Web MIDI PWA) to control the pedal from an Android phone. [Open it live](https://julianazka.github.io/ampero-remoto/).

<!-- DEMO: put a short GIF here (Claude switching a patch or turning a slot on, and the pedal reacting).
![demo](docs/demo.gif) -->

Personal project, not affiliated with Hotone or M-Vave. The SysEx protocol of both devices was decoded by
watching the traffic of the official editors; use at your own risk.

## Why this exists

```mermaid
flowchart TD
    P1["Ampero II Stomp<br/>the manual only documents CCs;<br/>scenes, knobs, models and saving<br/>only through the Windows editor"]
    P2["Chocolate Plus<br/>configured only in CubeSuite;<br/>firmware 010 ignored the<br/>advanced mode it wrote"]
    P3["Goal<br/>ask for changes in plain language<br/>and play live without a PC"]
    D["Decode the SysEx protocols<br/>by watching the official editors"]
    M["Two MCP servers<br/>Claude reads and writes both devices"]
    A["Ampero Remoto app<br/>same protocol on an Android phone"]
    L["Chocolate toggles Ampero slots<br/>over Bluetooth, no PC on stage"]
    P1 --> D
    P2 --> D
    P3 --> D
    D --> M
    D --> A
    M --> L
```

## Architecture

```mermaid
flowchart TB
    C["Claude<br/>(Claude Code / Desktop)"]

    subgraph PC["PC"]
        direction LR
        subgraph AMP["ampero_mcp.py"]
            H["hotone.py<br/>SysEx frames, nibbles, checksum"]
            Z["lzo.py<br/>LZO1X patch dump"]
            J["models.json<br/>from make_models.py"]
        end
        subgraph CHO["chocolate_mcp.py"]
            K["choco.py<br/>7-bit packing, memory map"]
            B[".fcp backups"]
        end
        R["mido + python-rtmidi"]
        E["Official editors<br/>Ampero II editor, CubeSuite<br/>(protocol reference only)"]
    end

    S["Hotone Ampero II Stomp"]
    F["M-Vave Chocolate Plus"]
    X["MS1 Bluetooth receiver"]
    W["Ampero Remoto<br/>Android Chrome, Web MIDI"]

    C -- "MCP over stdio" --> AMP
    C -- "MCP over stdio" --> CHO
    AMP --> R
    CHO --> R
    E -. "editor model database" .-> J
    R -- "USB MIDI: CC + SysEx" --> S
    R -- "USB MIDI: SysEx read/write memory" --> F
    F -- "Bluetooth MIDI: CC 48-59" --> X
    X -- "DIN MIDI IN" --> S
    W -- "USB OTG: same SysEx" --> S
```

## Example prompts

- *"Switch to patch A01-2 and turn on slot B3."*
- *"Read the current patch and tell me which amp model is in the chain."*
- *"Open the tuner."*
- *"Set pedal 1 on the Chocolate to toggle slot A1 on the Ampero."*

## ampero: Hotone Ampero II Stomp

Tested with firmware 2.4.0 and editor 1.4.0.

- **CC (table from manual 1.3.0):** `select_patch`, `step_patch`, `step_bank`, `set_slot` (turns A1–B6 on and off),
  `tuner`, `set_tempo`, `tap_tempo`, `set_patch_volume`, `expression`, `quick_access`, `looper`, `device_mode`,
  `send_raw`.
- **SysEx:** `read_patch` (chain, models, knobs, on/off and patch volume per scene), `list_patches`, `select_scene`,
  `set_param`, `set_model`, `save_patch`, `list_models`.
- `listen` shows what the pedal sends.

Knob, model and scene changes apply immediately, but they are only stored in the patch with `save_patch`.
Patch volume is stored per scene. Scenes 2 and 3 use scene 1's volume until `set_patch_volume` is sent while that
scene is active.

### Writes in this fork

- **Firmware gate.** `set_param`, `set_model`, `save_patch` and `select_scene` only run when the `AMPERO_FIRMWARE`
  variable names a verified firmware (`2.5.0`). The tools cannot read the firmware version from the pedal, so you
  declare it. With no value, or any other value, these four tools refuse to send anything.
- **Read-back check.** After `set_param` and `set_model`, the patch is read again. If any other slot changed, or the
  target slot did not get the value, the tool reports an error. Nothing is saved at that point; selecting the same
  patch again discards the edit.
- **Snapshot before the first edit.** The first time a patch is edited in a session (`set_param`, `set_model`,
  `set_slot`, `set_patch_volume`, `quick_access`), its current state is saved to `backups/auto/` in the data folder (`ampero`, or `AMPERO_HOME`) as a
  `.snap.json` and a `.prst` file. Use `snapshot_patch` before editing on the pedal or in the editor by hand.
  Snapshots are never deleted automatically.
- **Where `save_patch` can save.** Into the current patch, only when a snapshot of it exists. Into another slot,
  only when that slot is `Empty`. Overwriting another non-empty slot is not possible: reading that slot would load
  it on the pedal and discard the edit you want to save.
- **Undo a save.** Import the snapshot's `.prst` with Import Patch in the official editor.

`send_raw` and the other CC tools are not gated: they follow the MIDI table of the manual and do not depend on the
dump layout.

On the Stomp: GLOBAL > MIDI > MIDI IN SOURCE set to "USB Only" or "Mixed". The USB input channel must match
the `AMPERO_CHANNEL` variable (default 5).

**models.json** (model and parameter names) is not in the repository, because the data belongs to Hotone. With the
official editor installed, generate it with:

```
python ampero/make_models.py
```

It picks the newest editor database on its own and also stores each model's description and original gear, so the AI can search by pedal or amp name. If you generated `models.json` earlier, run it again.

**rig.md** holds your own gear. Copy `ampero/rig.example.md` to `ampero/rig.md` and fill in your guitar, pickups, external effects in the FX loop and output path. The AI reads it before building a tone, and it can also edit the file during a chat (the content before a change goes to `rig.md.bak`). The file stays on your PC and is not in git.

**Loudness check.** `measure_level` needs ffmpeg. It records the pedal's USB audio input for a few seconds and keeps only the loudness numbers, not the recording. Set `AMPERO_AUDIO_DEVICE` or `AMPERO_FFMPEG` to change the input name or the ffmpeg path.

Protocol details at the top of `ampero/hotone.py`. The patch dump is LZO1X-compressed (`ampero/lzo.py`).

## chocolate: M-Vave Chocolate Plus

Reads and writes the pedal configuration over USB, the same way CubeSuite does. The Chocolate switch must be set to **U**.

- `read_buttons` / `set_button`: Advanced custom mode (press mode and up to 16 messages per bank).
  Works on firmware 012; firmware 010 does not read this format.
- `read_stomp` / `set_stomp`: Custom mode, one CC per pedal, toggling 127/0 on each press.
- `listen`, `backup`, `restore`: listens to presses and saves or restores the whole memory (.fcp file, same as
  CubeSuite's Export).

Backups go to `chocolate/backups/` (outside the repository). Protocol and memory map at the top of
`chocolate/choco.py`.

## Install

### As a Claude Code plugin

You need Windows, the official Hotone Ampero II editor (the tools read its model list) and Claude Code 2.1.275 or
newer.

1. Install [uv](https://docs.astral.sh/uv/) once. It fetches a suitable Python and the server's packages:

   ```
   winget install --id astral-sh.uv -e
   ```

   Then close the terminal app and open it again, so that Claude Code starts with the new `PATH`.

2. In Claude Code, install the plugin:

   ```
   /plugin install ampero-talkbox --marketplace YoonRain99/ampero-talkbox
   ```

   Claude Code asks for three settings: a data folder, the pedal firmware (writes open only for `2.5.0`) and the
   pedal's USB MIDI channel. Backups, the error log, `rig.md` and `models.json` go to the data folder, so pick one
   outside the plugin, for example under Documents. If the install summary says `Run /reload-plugins to apply`, run
   it. No restart is needed.

3. The first start takes a little longer: uv installs the packages, and the server builds `models.json` in the data
   folder from the editor's data. `status` shows the data folder and whether `models.json` loaded.

### By hand

You need Windows, Python 3.11 or 3.12 (python-rtmidi has no Windows wheels for newer versions yet), and the official
Hotone Ampero II editor (the tools read its model list). By default the server keeps backups, the error log, `rig.md`
and `models.json` in the `ampero` folder; set `AMPERO_HOME` to use another folder.

1. Create a virtual environment in the repository folder and install the packages:

   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install mido python-rtmidi "mcp>=2"
   ```

2. Build `ampero/models.json` from the editor's data. The file stays on your PC and is not part of the repository:

   ```
   .venv\Scripts\python ampero\make_models.py
   ```

3. Optional: copy `ampero/rig.example.md` to `ampero/rig.md` and describe your gear; the `rig` tool reads it.
   `measure_level` needs [ffmpeg](https://ffmpeg.org/) (`AMPERO_FFMPEG` sets its path, `AMPERO_AUDIO_DEVICE` the
   recording device).

4. Register the server in Claude Code. Write the paths with forward slashes: if you run the command with Claude
   Code's `!` prefix, bash removes backslashes and the path breaks.

   ```
   claude mcp add ampero -s user -e AMPERO_FIRMWARE=2.5.0 -e AMPERO_CHANNEL=5 -- C:/path/to/ampero-talkbox/.venv/Scripts/python.exe C:/path/to/ampero-talkbox/ampero/ampero_mcp.py
   ```

   `AMPERO_CHANNEL` is the pedal's USB MIDI input channel (see the pedal settings above). `AMPERO_FIRMWARE` opens
   the writes described in "Writes in this fork".

5. Restart Claude Code. A session that is already running does not load a server added after it started. Check the
   registration with `claude mcp get ampero`: it should show `Connected`.

You can also register by hand in `~/.claude.json`, under `mcpServers`:

```json
"ampero": {
  "type": "stdio",
  "command": "C:/path/to/ampero-talkbox/.venv/Scripts/python.exe",
  "args": ["C:/path/to/ampero-talkbox/ampero/ampero_mcp.py"],
  "env": { "AMPERO_CHANNEL": "5", "AMPERO_FIRMWARE": "2.5.0" }
},
"chocolate": {
  "type": "stdio",
  "command": "C:/path/to/ampero-talkbox/.venv/Scripts/python.exe",
  "args": ["C:/path/to/ampero-talkbox/chocolate/chocolate_mcp.py"]
}
```

With the Microsoft Store Python, add `-E` before the script path.

## License

GPL-3.0, see [LICENSE](LICENSE). The LZO1X decompressor follows the miniLZO reference code, which is GPL.
