"""
Pipeline de face swap: escena real (driving) → LivePortrait reanima al donante
con la pose/expresión de la escena → ReActor (HyperSwap) compone el rostro
sobre la escena original.

El workflow se construye programáticamente (dict API de ComfyUI) porque la
estructura cambia según las opciones (con/sin reenactment), a diferencia de
Ideogram donde el grafo es fijo y se templatea.

Historial: apps/faceswap/data/history/<run_id>/ con las entradas (scene/donor),
el resultado, el intermedio de LivePortrait si existe y meta.json.
"""
import asyncio
import io
import json
import shutil
import datetime
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Callable

from .comfy_client import ComfyClient, ComfyError
from . import nsfw
from . import harmonize
from . import texture
from . import age
from . import cleanup

import numpy as np
from PIL import Image

DATA_DIR = Path(__file__).parent.parent / "data"
HISTORY_DIR = DATA_DIR / "history"

# Piezas elegidas por licencia (sesión 46): HyperSwap MIT — nunca inswapper.
DEFAULT_SWAP_MODEL = "hyperswap_1c_256.onnx"
DEFAULT_RESTORE = "GFPGANv1.4.pth"

FACE_DETECTORS = ["retinaface_resnet50", "retinaface_mobile0.25", "YOLOv5l", "YOLOv5n"]


class PipelineError(Exception):
    pass


@dataclass
class SwapParams:
    # Reenactment OFF por defecto: en shots en vivo (caso principal) el swapper
    # ya adopta la pose/expresión de la cara de la escena; LivePortrait solo
    # sirve si la pose del donante no casa NI de lejos (retrato formal, caso A).
    use_reenact: bool = False
    retargeting_eyes: float = 0.0
    retargeting_mouth: float = 0.0
    crop_factor: float = 1.7          # rango del nodo: 1.5–2.5
    command: str = ""                 # comandos avanzados de expresión del nodo ALP
    input_faces_index: str = "0"      # qué cara(s) de la escena se reemplazan
    source_faces_index: str = "0"     # qué cara del donante se usa
    facedetection: str = "retinaface_resnet50"
    swap_model: str = DEFAULT_SWAP_MODEL
    restore_model: str = DEFAULT_RESTORE   # "none" para desactivar
    restore_visibility: float = 0.8   # <1 conserva algo de textura real (menos plástico)
    codeformer_weight: float = 0.5
    # Compositing fino: recompone el swap sobre la escena con máscara SAM
    # (respeta oclusiones y bordes de pelo — el "pegote" del nodo básico
    # era la brecha de calidad contra FaceFusion).
    use_mask_helper: bool = True
    mask_blur: int = 12        # blur_radius: ancho de la zona difuminada del borde
    mask_dilation: int = 0     # sam_dilation: agranda(+)/achica(-) el área reemplazada
    mask_sigma: float = 1.0    # sigma_factor: suavidad del difuminado dentro del borde
    # Modelos del MaskHelper. Vacío = los resuelve la ruta desde lo que ComfyUI
    # tiene registrado (E:/Models/ultralytics/bbox y /sams vía Impact Pack), así
    # no se hardcodea un nombre que puede no existir en este equipo.
    mask_bbox_model: str = ""
    mask_sam_model: str = ""
    # Armonización de color (post-proceso CPU, ver harmonize.py). 0 = apagada.
    harmonize_strength: float = 0.6
    harmonize_mode: str = "color"      # "color" (L,a,b) | "luma" (solo brillo)
    # Textura original de la piel (post-proceso CPU, ver texture.py). 0 = apagada.
    texture_strength: float = 0.0
    # «Edad» (FRAN, ver age.py): años a sumar/restar a la edad estimada. 0 = apagado.
    age_direction: int = 0
    # Pelo y estorbos (ver cleanup.py). Todo apagado por defecto.
    clean_donor_hair: bool = False     # borrar el pelo que cae sobre la cara del donante
    clean_donor_glasses: bool = False  # borrar el armazón de los lentes (experimental)
    keep_forehead: float = 0.0         # devolver la frente original del receptor (0..1)
    keep_hair: float = 0.0             # devolver el pelo original del receptor (0..1)


# ═══════════════════════════════════════════════════════════════════════════
# Workflow
# ═══════════════════════════════════════════════════════════════════════════

RESULT_NODE = "20"
REENACT_NODE = "21"
MASK_NODE = "22"      # máscara del MaskHelper, para armonizar y reaplicar desde historial

# Fallbacks si la ruta no resolvió modelos desde ComfyUI (last resort).
MASK_BBOX_MODEL = "bbox/face_yolov8s.pt"
MASK_SAM_MODEL = "sam_vit_b_01ec64.pth"


def build_workflow(p: SwapParams, scene_ref: str, donor_refs: list[str]) -> dict:
    """Grafo API de ComfyUI. Nodos: 1=escena, 2/5/6=donantes, 7/8=batch,
    9=BuildFaceModel (multi-donante), 3=LivePortrait (opcional), 4=ReActor,
    10=MaskHelper (opcional), 20=SaveImage resultado, 21=SaveImage intermedio."""
    if not donor_refs:
        raise PipelineError("hace falta al menos una foto del donante")
    wf = {
        "1": {"class_type": "LoadImage", "inputs": {"image": scene_ref}},
        "2": {"class_type": "LoadImage", "inputs": {"image": donor_refs[0]}},
    }

    # Con varias fotos del donante: mezclar embeddings en un FACE_MODEL
    # (media) — identidad más estable que una foto suelta.
    face_model = None
    if len(donor_refs) > 1 and not p.use_reenact:
        prev = ["2", 0]
        for i, ref in enumerate(donor_refs[1:3]):
            load_id, batch_id = str(5 + i), str(7 + i)
            wf[load_id] = {"class_type": "LoadImage", "inputs": {"image": ref}}
            wf[batch_id] = {"class_type": "ImageBatch", "inputs": {
                "image1": prev, "image2": [load_id, 0]}}
            prev = [batch_id, 0]
        wf["9"] = {"class_type": "ReActorBuildFaceModel", "inputs": {
            "save_mode": False, "send_only": False,
            "face_model_name": "faceswap_tmp", "compute_method": "Mean",
            "images": prev}}
        face_model = ["9", 0]

    if p.use_reenact:
        # reenactment usa solo la primera foto del donante
        wf["3"] = {"class_type": "AdvancedLivePortrait", "inputs": {
            "retargeting_eyes": p.retargeting_eyes,
            "retargeting_mouth": p.retargeting_mouth,
            "crop_factor": p.crop_factor,
            "turn_on": True,
            "tracking_src_vid": False,
            "animate_without_vid": False,
            "command": p.command,
            "src_images": ["2", 0],
            "driving_images": ["1", 0],
        }}
        source = ["3", 0]
        wf[REENACT_NODE] = {"class_type": "SaveImage", "inputs": {
            "images": ["3", 0], "filename_prefix": "faceswap_reenact"}}
    else:
        source = ["2", 0]

    reactor_inputs = {
        "enabled": True,
        "input_image": ["1", 0],
        "swap_model": p.swap_model,
        "facedetection": p.facedetection,
        "face_restore_model": p.restore_model,
        "face_restore_visibility": p.restore_visibility,
        "codeformer_weight": p.codeformer_weight,
        "detect_gender_input": "no",
        "detect_gender_source": "no",
        "input_faces_index": p.input_faces_index,
        "source_faces_index": p.source_faces_index,
        "console_log_level": 1,
    }
    if face_model is not None:
        reactor_inputs["face_model"] = face_model
    else:
        reactor_inputs["source_image"] = source
    wf["4"] = {"class_type": "ReActorFaceSwap", "inputs": reactor_inputs}

    final = ["4", 0]
    if p.use_mask_helper:
        wf["10"] = {"class_type": "ReActorMaskHelper", "inputs": {
            "image": ["1", 0],
            "swapped_image": ["4", 0],
            "bbox_model_name": p.mask_bbox_model or MASK_BBOX_MODEL,
            "bbox_threshold": 0.5,
            "bbox_dilation": 10,
            "bbox_crop_factor": 3.0,
            "bbox_drop_size": 10,
            "sam_model_name": p.mask_sam_model or MASK_SAM_MODEL,
            "sam_dilation": p.mask_dilation,
            "sam_threshold": 0.93,
            "bbox_expansion": 0,
            "mask_hint_threshold": 0.7,
            "mask_hint_use_negative": "False",
            "morphology_operation": "dilate",
            "morphology_distance": 0,
            "blur_radius": p.mask_blur,
            "sigma_factor": p.mask_sigma,
        }}
        final = ["10", 0]
        wf["23"] = {"class_type": "MaskToImage", "inputs": {"mask": ["10", 1]}}
        wf[MASK_NODE] = {"class_type": "SaveImage", "inputs": {
            "images": ["23", 0], "filename_prefix": "faceswap_mask"}}

    wf[RESULT_NODE] = {"class_type": "SaveImage", "inputs": {
        "images": final, "filename_prefix": "faceswap_result"}}
    return wf


# ═══════════════════════════════════════════════════════════════════════════
# Ejecución
# ═══════════════════════════════════════════════════════════════════════════

async def generate(
    comfy: ComfyClient,
    params: SwapParams,
    scene_bytes: bytes,
    donor_list: list[bytes],
    on_phase: Callable[[str, dict], None] | None = None,
    on_step: Callable[[int, int], None] | None = None,
) -> dict:
    """Flujo completo: subir entradas → render → guardar historial.
    donor_list: 1..3 fotos del donante (varias = identidad promediada).
    Devuelve el manifest del run."""
    def phase(name, **extra):
        if on_phase:
            on_phase(name, extra)

    if not donor_list:
        raise PipelineError("hace falta al menos una foto del donante")
    if not await comfy.health_check():
        raise PipelineError("ComfyUI no responde en :8188 — arráncalo desde el hub")

    run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + \
        __import__("uuid").uuid4().hex[:4]

    clean_info = None
    originals = list(donor_list[:3])
    if params.clean_donor_hair or params.clean_donor_glasses:
        phase("clean")
        cleaned, clean_info = [], []
        for d in originals:
            try:
                c, info = await asyncio.to_thread(
                    cleanup.clean_donor, d, params.clean_donor_hair, params.clean_donor_glasses)
            except cleanup.CleanupError as e:
                raise PipelineError(f"no se pudo limpiar un donante: {e}")
            cleaned.append(c)
            clean_info.append(info)
        donor_list = cleaned

    phase("upload")
    scene_ref = await comfy.upload_image(f"fs_{run_id}_scene.png", scene_bytes)
    donor_refs = []
    for i, d in enumerate(donor_list[:3]):
        donor_refs.append(await comfy.upload_image(f"fs_{run_id}_donor{i}.png", d))

    phase("render")
    wf = build_workflow(params, scene_ref, donor_refs)
    try:
        outputs = await comfy.run_prompt(wf, on_progress=on_step)
    except ComfyError:
        raise
    except Exception as e:
        raise PipelineError(f"fallo hablando con ComfyUI: {e}")

    # Si el filtro NSFW bloqueó, ReActor devuelve un cuadro negro mudo. Lo
    # detectamos por el reporte del nodo y damos un error accionable (subí el
    # umbral / apagá el filtro) en vez de guardar el rectángulo negro.
    last = nsfw.last_score()
    if last.get("blocked"):
        raise PipelineError(
            f"El filtro NSFW bloqueó la foto (score {last.get('score')}, "
            f"umbral {nsfw.get_config()['threshold']:.3f}). Sube la tolerancia con el "
            f"slider — o apaga el corrector — y reintenta.")

    if RESULT_NODE not in outputs:
        raise PipelineError("ComfyUI terminó sin producir el resultado "
                            f"(outputs: {list(outputs)})")
    result = await comfy.get_output_image(outputs[RESULT_NODE])
    reenact = None
    if REENACT_NODE in outputs:
        reenact = await comfy.get_output_image(outputs[REENACT_NODE])

    mask = None
    if MASK_NODE in outputs:
        mask = await comfy.get_output_image(outputs[MASK_NODE])

    age_info = None
    swap_only = None
    if params.age_direction:
        phase("age")
        try:
            swap_only = result
            result, age_info = await asyncio.to_thread(
                age.modify, result, mask, params.age_direction)
        except age.AgeError as e:
            raise PipelineError(f"no se pudo aplicar la «edad»: {e}")

    # Máscaras del receptor (pelo y frente): se calculan siempre que el
    # segmentador esté disponible, para que los sliders funcionen desde el
    # historial sin volver a procesar. Si fallan, el swap sigue.
    rmasks = None
    if cleanup.available():
        try:
            rmasks = await asyncio.to_thread(cleanup.receptor_masks, scene_bytes)
        except cleanup.CleanupError as e:
            print(f"[faceswap] máscaras del receptor omitidas: {e}")

    phase("save")
    run_dir = HISTORY_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "scene.png").write_bytes(scene_bytes)
    (run_dir / "donor.png").write_bytes(originals[0])
    if clean_info is not None:
        (run_dir / "donor_clean.png").write_bytes(donor_list[0])
    if rmasks:
        (run_dir / "rhair.png").write_bytes(rmasks[0])
        (run_dir / "rfore.png").write_bytes(rmasks[1])
    (run_dir / "raw.png").write_bytes(result)      # sin armonizar: base para reaplicar
    if swap_only:
        (run_dir / "swap.png").write_bytes(swap_only)  # antes de la «edad»
    if mask:
        (run_dir / "mask.png").write_bytes(mask)
    final = result
    if _post_active(params.harmonize_strength, params.texture_strength,
                    params.keep_forehead, params.keep_hair):
        phase("harmonize")
        try:
            final = postprocess_bytes(scene_bytes, result, mask, params.harmonize_strength,
                                      params.harmonize_mode, params.texture_strength,
                                      params.keep_forehead, params.keep_hair,
                                      rmasks[0] if rmasks else None,
                                      rmasks[1] if rmasks else None)
        except Exception as e:              # el retoque es un extra: nunca tumba el swap
            final = result
            params.harmonize_strength = 0.0
            params.texture_strength = 0.0
            params.keep_forehead = params.keep_hair = 0.0
            print(f"[faceswap] post-proceso omitido: {e}")
    (run_dir / "result.png").write_bytes(final)
    if reenact:
        (run_dir / "reenact.png").write_bytes(reenact)
    meta = {
        "id": run_id,
        "ts": datetime.datetime.now().isoformat(timespec="seconds"),
        "params": asdict(params),
        "has_reenact": reenact is not None,
        "nsfw_score": last.get("score"),
        "donor_count": len(donor_refs),
        "age_info": age_info,
        "clean_info": clean_info,
    }
    (run_dir / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta


# ═══════════════════════════════════════════════════════════════════════════
# Historial
# ═══════════════════════════════════════════════════════════════════════════

IMAGE_KINDS = ("result", "raw", "swap", "mask", "scene", "donor", "donor_clean",
               "reenact", "rhair", "rfore")


def list_history() -> list[dict]:
    if not HISTORY_DIR.exists():
        return []
    runs = []
    for d in sorted(HISTORY_DIR.iterdir(), reverse=True):
        meta_f = d / "meta.json"
        if d.is_dir() and meta_f.exists():
            try:
                runs.append(json.loads(meta_f.read_text(encoding="utf-8")))
            except Exception:
                continue
    return runs


def _run_dir(run_id: str) -> Path:
    # el run_id viene de la URL: nunca dejar que escape del historial
    if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
        raise PipelineError(f"run_id inválido: {run_id!r}")
    d = HISTORY_DIR / run_id
    if not d.is_dir():
        raise PipelineError(f"run {run_id} no existe")
    return d


def history_meta(run_id: str) -> dict:
    return json.loads((_run_dir(run_id) / "meta.json").read_text(encoding="utf-8"))


def history_image(run_id: str, kind: str = "result") -> Path:
    if kind not in IMAGE_KINDS:
        raise PipelineError(f"tipo de imagen inválido: {kind}")
    p = _run_dir(run_id) / f"{kind}.png"
    if not p.exists():
        raise PipelineError(f"{kind} no existe en el run {run_id}")
    return p


def _post_active(harmonize_strength, texture_strength, keep_forehead, keep_hair) -> bool:
    return any(v > 0 for v in (harmonize_strength, texture_strength, keep_forehead, keep_hair))


def _gray(png: bytes | None, size) -> np.ndarray | None:
    if not png:
        return None
    img = Image.open(io.BytesIO(png)).convert("L").resize(size, Image.BILINEAR)
    return np.asarray(img, dtype=np.float32) / 255.0


def postprocess_bytes(scene_png: bytes, raw_png: bytes, mask_png: bytes | None,
                      harmonize_strength: float, harmonize_mode: str,
                      texture_strength: float, keep_forehead: float = 0.0,
                      keep_hair: float = 0.0, rhair_png: bytes | None = None,
                      rfore_png: bytes | None = None) -> bytes:
    """Post-proceso CPU sobre el swap crudo: color → textura de piel → devolver
    frente/pelo originales del receptor (al final, para que el color no los mueva)."""
    raw_img = Image.open(io.BytesIO(raw_png)).convert("RGB")
    swapped = np.asarray(raw_img)
    scene = Image.open(io.BytesIO(scene_png)).convert("RGB")
    if scene.size != raw_img.size:          # el receptor puede venir reescalado por ReActor
        scene = scene.resize(raw_img.size, Image.LANCZOS)
    scene = np.asarray(scene)
    mask = None
    if mask_png:
        mimg = Image.open(io.BytesIO(mask_png)).convert("L").resize(raw_img.size, Image.BILINEAR)
        mask = np.asarray(mimg, dtype=np.float32) / 255.0
    else:
        mask = harmonize.derive_mask(scene, swapped)
    out = swapped
    if harmonize_strength > 0:
        out = harmonize.harmonize(scene, out, mask, harmonize_strength, harmonize_mode)
    if texture_strength > 0:
        out = texture.transfer(scene, out, mask, texture_strength)
    keep = np.zeros(out.shape[:2], np.float32)
    for amount, png in ((keep_forehead, rfore_png), (keep_hair, rhair_png)):
        g = _gray(png, raw_img.size) if amount > 0 else None
        if g is not None:
            keep = np.maximum(keep, np.clip(amount, 0, 1) * g)
    if keep.any():
        w = keep[..., None]
        out = np.clip(out.astype(np.float32) * (1 - w) + scene.astype(np.float32) * w + 0.5,
                      0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(out).save(buf, format="PNG")
    return buf.getvalue()


def reharmonize(run_id: str, strength: float, mode: str,
                texture_strength: float | None = None,
                keep_forehead: float | None = None, keep_hair: float | None = None) -> dict:
    """Reaplica el post-proceso (color + textura) sobre el swap crudo del historial (sin GPU)."""
    d = _run_dir(run_id)
    raw, scene = d / "raw.png", d / "scene.png"
    if not raw.exists() or not scene.exists():
        raise PipelineError("este run es anterior a la armonización: no guarda la imagen base")
    if mode not in harmonize.MODES:
        raise PipelineError(f"modo inválido: {mode}")
    strength = max(0.0, min(1.0, float(strength)))
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    if texture_strength is None:
        texture_strength = meta["params"].get("texture_strength", 0.0)
    texture_strength = max(0.0, min(1.0, float(texture_strength)))
    prm = meta["params"]
    keep_forehead = max(0.0, min(1.0, float(prm.get("keep_forehead", 0.0)
                                            if keep_forehead is None else keep_forehead)))
    keep_hair = max(0.0, min(1.0, float(prm.get("keep_hair", 0.0)
                                        if keep_hair is None else keep_hair)))
    mask_f = d / "mask.png"
    rh, rf = d / "rhair.png", d / "rfore.png"
    if _post_active(strength, texture_strength, keep_forehead, keep_hair):
        out = postprocess_bytes(scene.read_bytes(), raw.read_bytes(),
                                mask_f.read_bytes() if mask_f.exists() else None,
                                strength, mode, texture_strength, keep_forehead, keep_hair,
                                rh.read_bytes() if rh.exists() else None,
                                rf.read_bytes() if rf.exists() else None)
    else:
        out = raw.read_bytes()
    (d / "result.png").write_bytes(out)
    meta["params"]["harmonize_strength"] = strength
    meta["params"]["harmonize_mode"] = mode
    meta["params"]["texture_strength"] = texture_strength
    meta["params"]["keep_forehead"] = keep_forehead
    meta["params"]["keep_hair"] = keep_hair
    (d / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta


def history_dir(run_id: str) -> tuple[Path, Path]:
    d = _run_dir(run_id)
    return d, d / "result.png"


def delete_run(run_id: str):
    shutil.rmtree(_run_dir(run_id))
