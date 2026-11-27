"""
«Edad»: ajusta los rasgos que hacen que una cara se perciba más joven o mayor.

Corre tools/age_modify.py (modelo FRAN de FaceFusion, MIT) en un subproceso con
el Python de ComfyUI, que ya tiene onnxruntime-gpu y los modelos de ReActor; así
el hub no carga dependencias pesadas. Detalle del algoritmo en ese script.
"""
import json
import os
import subprocess
import tempfile

from .comfy_runtime import APP, COMFY_DIR, comfy_python, models_root

_TOOL = APP / "tools" / "age_modify.py"
_REACTOR = COMFY_DIR / "custom_nodes" / "ComfyUI-ReActor"
_BUFFALO = COMFY_DIR / "models" / "insightface" / "models" / "buffalo_l"


class AgeError(Exception):
    pass


def model_path():
    return models_root() / "facefusion" / "fran.onnx"


def modify(image_png: bytes, mask_png: bytes | None, direction: int) -> tuple[bytes, dict]:
    """Devuelve (PNG modificado, {"age": estimada, "target": objetivo})."""
    py, model = comfy_python(), model_path()
    if not py.exists():
        raise AgeError(f"no encuentro el Python de ComfyUI ({py})")
    if not model.exists():
        raise AgeError(f"falta el modelo FRAN en {model}")
    with tempfile.TemporaryDirectory(prefix="fs_age_") as tmp:
        src, dst, msk = (os.path.join(tmp, n) for n in ("in.png", "out.png", "mask.png"))
        with open(src, "wb") as f:
            f.write(image_png)
        if mask_png:
            with open(msk, "wb") as f:
                f.write(mask_png)
        args = {"input": src, "output": dst, "mask": msk if mask_png else "",
                "direction": int(direction), "reactor_dir": str(_REACTOR),
                "buffalo_dir": str(_BUFFALO), "model": str(model)}
        try:
            out = subprocess.run([str(py), str(_TOOL), json.dumps(args)],
                                 capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise AgeError("el ajuste de «edad» tardó demasiado (>300 s)")
        if out.returncode != 0 or not os.path.exists(dst):
            raise AgeError((out.stderr or out.stdout).strip()[-400:] or "falló sin mensaje")
        try:
            info = json.loads(out.stdout.strip().splitlines()[-1])
        except Exception:
            info = {}
        with open(dst, "rb") as f:
            return f.read(), info
