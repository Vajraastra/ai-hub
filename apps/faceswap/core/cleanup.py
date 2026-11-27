"""
Pelo y estorbos (lentes): limpieza de los donantes y máscaras del receptor.

- Donantes: tools/clean_donor.py segmenta (BiSeNet) el pelo que cae sobre la cara
  y, si se pide, el armazón de los lentes, y los borra antes de extraer la
  identidad. Motivo medido: el vector de identidad codifica "flequillo" y el
  swapper lo dibuja como mancha de pelo sobre la frente del receptor.
- Receptor: tools/hair_mask.py guarda dos máscaras (pelo y frente) para que el
  post-proceso pueda devolver los píxeles originales del receptor en esas zonas.

Ambas herramientas corren en subproceso con el Python de ComfyUI.
"""
import json
import os
import subprocess
import tempfile

from .comfy_runtime import APP, COMFY_DIR, comfy_python, models_root

_TOOLS = APP / "tools"
_COMMON = {
    "reactor_dir": str(COMFY_DIR / "custom_nodes" / "ComfyUI-ReActor"),
    "buffalo_dir": str(COMFY_DIR / "models" / "insightface" / "models" / "buffalo_l"),
}


class CleanupError(Exception):
    pass


def parser_path():
    return models_root() / "facefusion" / "bisenet_resnet_34.onnx"


def available() -> bool:
    return parser_path().exists() and comfy_python().exists()


def _run(script: str, args: dict, timeout: int = 300) -> dict:
    full = {**_COMMON, "parser": str(parser_path()),
            "lama": str(models_root() / "inpaint" / "big-lama.pt"), **args}
    try:
        out = subprocess.run([str(comfy_python()), str(_TOOLS / script), json.dumps(full)],
                             capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CleanupError(f"{script} tardó demasiado (>{timeout} s)")
    if out.returncode != 0:
        raise CleanupError((out.stderr or out.stdout).strip()[-400:] or "falló sin mensaje")
    try:
        return json.loads(out.stdout.strip().splitlines()[-1])
    except Exception:
        return {}


def clean_donor(image: bytes, hair: bool, glasses: bool) -> tuple[bytes, dict]:
    """Devuelve (foto limpia PNG, {"similarity": parecido con la original, ...})."""
    if not available():
        raise CleanupError(f"falta el segmentador en {parser_path()}")
    remove = [k for k, on in (("hair", hair), ("glasses", glasses)) if on]
    with tempfile.TemporaryDirectory(prefix="fs_clean_") as tmp:
        src, dst = os.path.join(tmp, "in.png"), os.path.join(tmp, "out.png")
        with open(src, "wb") as f:
            f.write(image)
        info = _run("clean_donor.py", {"input": src, "output": dst, "remove": remove})
        with open(dst, "rb") as f:
            return f.read(), info


def receptor_masks(image: bytes) -> tuple[bytes, bytes]:
    """Máscaras (pelo, frente) del receptor en PNG gris del tamaño de la foto."""
    if not available():
        raise CleanupError(f"falta el segmentador en {parser_path()}")
    with tempfile.TemporaryDirectory(prefix="fs_rmask_") as tmp:
        src = os.path.join(tmp, "in.png")
        hair, fore = os.path.join(tmp, "hair.png"), os.path.join(tmp, "fore.png")
        with open(src, "wb") as f:
            f.write(image)
        _run("hair_mask.py", {"input": src, "output": hair, "forehead_output": fore})
        with open(hair, "rb") as f1, open(fore, "rb") as f2:
            return f1.read(), f2.read()
