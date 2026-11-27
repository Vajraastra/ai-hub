"""
Rutas del Python de ComfyUI y del almacén de modelos, para las herramientas del
módulo que corren en subproceso (medir filtro, «edad»).

Desde la migración de runtimes ComfyUI ya no tiene `apps/comfyui/venv`: usa el
runtime compartido que declara `hub/config/app_registry.json` (`shared_runtime`).
Aquí se resuelve igual que el hub, con el venv antiguo como respaldo.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]          # raíz del repo
APP = ROOT / "apps" / "faceswap"
COMFY_DIR = ROOT / "apps" / "comfyui"


def comfy_python() -> Path:
    try:
        reg = json.loads((ROOT / "hub" / "config" / "app_registry.json").read_text(encoding="utf-8"))
        apps = reg.get("apps", reg)
        runtime = apps.get("comfyui", {}).get("shared_runtime")
        if runtime:
            py = ROOT / "runtimes" / runtime / "Scripts" / "python.exe"
            if py.exists():
                return py
    except Exception:
        pass
    return COMFY_DIR / "venv" / "Scripts" / "python.exe"


def models_root() -> Path:
    """Almacén compartido de modelos (ruta configurable del hub)."""
    try:
        cfg = json.loads((ROOT / "hub" / "hub_config.json").read_text(encoding="utf-8"))
        p = cfg.get("paths", {}).get("models")
        if p:
            return Path(p)
    except Exception:
        pass
    return Path("E:/Models")
