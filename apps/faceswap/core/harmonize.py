"""
Armonización de color de la cara intercambiada (solo numpy + PIL).

La máscara del MaskHelper resuelve la costura de *forma* (pelo, bordes) pero no
la de *tono*: HyperSwap + restaurador dejan la cara con otra temperatura/brillo
que el cuello y las orejas. Acá se corrige en espacio CIELAB: se mide la media y
la dispersión de la cara ORIGINAL de la escena (dentro de la máscara) y se
acercan a ellas las de la cara intercambiada, con fuerza regulable. El cambio se
aplica solo bajo la máscara suavizada, así que fuera de la cara no se toca nada.

Corre en CPU sobre imágenes ya guardadas, por eso se puede reaplicar desde el
historial con otra fuerza sin volver a gastar GPU.
"""
import io

import numpy as np
from PIL import Image, ImageFilter

MODES = ("color", "luma")        # color = L,a,b · luma = solo luminancia
_D65 = np.array([0.95047, 1.0, 1.08883])
_M = np.array([[0.4124564, 0.3575761, 0.1804375],
               [0.2126729, 0.7151522, 0.0721750],
               [0.0193339, 0.1191920, 0.9503041]])
_MI = np.linalg.inv(_M)


def _to_lab(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    xyz = (lin @ _M.T) / _D65
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16,
                     500 * (f[..., 0] - f[..., 1]),
                     200 * (f[..., 1] - f[..., 2])], axis=-1)


def _from_lab(lab: np.ndarray) -> np.ndarray:
    fy = (lab[..., 0] + 16) / 116
    fx = fy + lab[..., 1] / 500
    fz = fy - lab[..., 2] / 200
    f = np.stack([fx, fy, fz], axis=-1)
    xyz = np.where(f ** 3 > 0.008856, f ** 3, (f - 16 / 116) / 7.787) * _D65
    lin = np.clip(xyz @ _MI.T, 0, 1)
    c = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    return np.clip(c * 255.0, 0, 255)


def derive_mask(scene: np.ndarray, swapped: np.ndarray) -> np.ndarray:
    """Máscara aproximada (0..1) de lo que cambió el swap, para runs sin MaskHelper."""
    diff = np.abs(scene.astype(np.float32) - swapped.astype(np.float32)).max(axis=-1)
    m = Image.fromarray((diff > 12).astype(np.uint8) * 255)
    m = m.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(6))
    return np.asarray(m, dtype=np.float32) / 255.0


def _stats(lab: np.ndarray, sel: np.ndarray):
    px = lab[sel]
    return px.mean(axis=0), px.std(axis=0) + 1e-3


def harmonize(scene: np.ndarray, swapped: np.ndarray, mask: np.ndarray | None,
              strength: float = 0.6, mode: str = "color") -> np.ndarray:
    """scene/swapped: HxWx3 uint8 · mask: HxW float 0..1 o None → HxWx3 uint8."""
    strength = float(np.clip(strength, 0.0, 1.0))
    if strength == 0.0 or mode not in MODES:
        return swapped
    if mask is None:
        mask = derive_mask(scene, swapped)
    m = np.clip(mask, 0, 1).astype(np.float32)

    # núcleo estable: centro de la cara, sin el borde donde se mezcla con la escena
    core_img = Image.fromarray((m > 0.5).astype(np.uint8) * 255)
    area = float((m > 0.5).sum())
    if area < 64:
        return swapped                      # no hay cara que armonizar
    k = int(max(1, 0.08 * area ** 0.5)) * 2 + 1
    core = np.asarray(core_img.filter(ImageFilter.MinFilter(k))) > 0
    if core.sum() < 64:
        core = m > 0.5

    sc = _to_lab(scene.astype(np.float32))
    sw = _to_lab(swapped.astype(np.float32))
    mu_r, sd_r = _stats(sc, core)
    mu_s, sd_s = _stats(sw, core)

    chans = (0,) if mode == "luma" else (0, 1, 2)
    out = sw.copy()
    for c in chans:
        # la escala se limita: una cara casi uniforme no debe explotar el contraste
        ratio = float(np.clip(sd_r[c] / sd_s[c], 0.8, 1.25)) ** strength
        out[..., c] = (sw[..., c] - mu_s[c]) * ratio + mu_s[c] + (mu_r[c] - mu_s[c]) * strength

    corrected = _from_lab(out)
    w = m[..., None]
    res = swapped.astype(np.float32) * (1 - w) + corrected * w
    return np.clip(res + 0.5, 0, 255).astype(np.uint8)


def harmonize_bytes(scene_png: bytes, swapped_png: bytes, mask_png: bytes | None,
                    strength: float, mode: str) -> bytes:
    scene = np.asarray(Image.open(io.BytesIO(scene_png)).convert("RGB"))
    swapped_img = Image.open(io.BytesIO(swapped_png)).convert("RGB")
    swapped = np.asarray(swapped_img)
    if scene.shape != swapped.shape:        # la escena puede venir reescalada por ReActor
        scene = np.asarray(Image.fromarray(scene).resize(swapped_img.size, Image.LANCZOS))
    mask = None
    if mask_png:
        mimg = Image.open(io.BytesIO(mask_png)).convert("L").resize(swapped_img.size, Image.BILINEAR)
        mask = np.asarray(mimg, dtype=np.float32) / 255.0
    out = harmonize(scene, swapped, mask, strength, mode)
    buf = io.BytesIO()
    Image.fromarray(out).save(buf, format="PNG")
    return buf.getvalue()
