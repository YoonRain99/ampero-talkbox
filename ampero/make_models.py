"""Gera models.json (enxuto) a partir do banco do editor oficial Ampero II, que precisa estar instalado.

uso: python make_models.py [caminho do vX.Y.Z_alg_data.json]
Sem argumento, usa o v*_alg_data.json de maior versão na pasta de dados do editor.
Além de nomes e parâmetros, guarda desc, description e based_on (equipamento original) de cada modelo.
O models.json não vai para o repositório: os dados são da Hotone.
"""
import glob
import json
import os
import re
import sys

import paths

DATA_DIR = r"C:\Program Files\Hotone\Ampero II\data\flutter_assets\assets\data"


def _version(path: str) -> tuple:
    m = re.match(r"v(\d+(?:\.\d+)*)_alg_data\.json$", os.path.basename(path))
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _latest() -> str:
    files = [f for f in glob.glob(os.path.join(DATA_DIR, "v*_alg_data.json")) if _version(f)]
    if not files:
        raise FileNotFoundError(f"No v*_alg_data.json found in {DATA_DIR}; the official Ampero II editor must be installed.")
    return max(files, key=_version)


def _param(w: dict) -> dict:
    """Knob entry for models.json. sync_target: id of the knob this Sync switch drives; sync_default: note index when Sync turns on."""
    out = {"name": w["Name"], "id": int(w["ID"]), "min": float(w["DisplayMin"]),
           "max": float(w["DisplayMax"]), "type": int(w["Type"]), "default": float(w["DefaultValue"])}
    if w.get("Sync") not in (None, ""):
        out["sync_target"] = int(w["Sync"])
    if w.get("SyncDefault") not in (None, ""):
        out["sync_default"] = int(w["SyncDefault"])
    return out


_BASED = re.compile(r"based on\s+(.+?)(?:\.(?:\s|$)|[\r\n]|$)", re.I)


def _based_on(desc: str, text: str):
    head = re.split(r"controls", text, maxsplit=1, flags=re.I)[0]
    for chunk in (desc, head):
        m = _BASED.search(chunk)
        if m:
            s = re.sub("[\u00ae\u2122*]", "", m.group(1))
            s = re.sub(r"^(?:the|a|an)\s+", "", s.strip(), flags=re.I)
            s = re.sub(r"\s+", " ", s).strip()
            if s:
                return s
    return None


def build(src: str | None = None, dst: str | None = None) -> dict:
    """Write models.json from the editor data; return module count, model count and path."""
    src = src or _latest()
    dst = dst or os.path.join(paths.HOME, "models.json")
    cat = json.load(open(src, encoding="utf-8"))["PluginProperties"]["Modules"]["Catalog"]
    modules, models = [], []
    for c in cat:
        mi = int(c["Index"])
        modules.append({"index": mi, "name": c["Name"]})
        for a in c.get("Alg", []):
            ws = a.get("Widget", [])
            ws = [ws] if isinstance(ws, dict) else ws
            desc = (a.get("desInforEN") or "").strip()
            text = a.get("descriptionEN") or ""
            models.append({
                "module": mi, "name": a["Name"], "code": int(a["Code"]), "classify": a.get("classify", ""),
                "desc": desc, "description": text, "based_on": _based_on(desc, text),
                "params": [_param(w) for w in ws if isinstance(w, dict)],
            })
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        json.dump({"source": f"Ampero II editor, {os.path.basename(src)}", "modules": modules, "models": models},
                  f, ensure_ascii=False)
    return {"modules": len(modules), "models": len(models), "path": dst}


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):  # cp949 pipe/file: avoid UnicodeEncodeError
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(errors="replace")
    try:
        r = build(sys.argv[1] if len(sys.argv) > 1 else None)
    except FileNotFoundError as e:
        sys.exit(str(e))
    print(r["modules"], "módulos", r["models"], "modelos ->", r["path"])
