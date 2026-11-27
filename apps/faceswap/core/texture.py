"""
Textura original de la piel sobre la cara intercambiada (solo numpy + PIL).

El swapper trabaja a 256 px y el restaurador alisa: la cara nueva pierde poros,
grano de la foto y marcas finas de expresión. Eso la hace ver "retocada" y, en
algunos pares donante/receptor, más joven o de otra foto. Aquí se devuelve el
detalle fino del receptor por separación de frecuencias: de la cara nueva se
conservan el color y la forma (baja frecuencia) y se cambia su textura fina por
la del receptor.

Los rasgos del receptor (bordes de ojos, cejas, boca) también son alta
frecuencia, pero de mucha amplitud: se atenúan con una compuerta suave para que
solo pase la textura de poca amplitud y no aparezcan "fantasmas" de la cara
original. El cambio se aplica solo bajo la máscara.

Corre en CPU sobre imágenes ya guardadas: se puede reaplicar desde el historial.
"""
import numpy as np
from PIL import Image, ImageFilter

_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def _highpass(y: np.ndarray, sigma: float) -> np.ndarray:
    """Detalle fino de un canal de luminancia (float32, 0..255)."""
    img = Image.fromarray(np.clip(y, 0, 255).astype(np.uint8))
    low = np.asarray(img.filter(ImageFilter.GaussianBlur(sigma)), dtype=np.float32)
    return y - low


def _gate(hp: np.ndarray, sel: np.ndarray) -> np.ndarray:
    """Deja pasar la textura (poca amplitud) y apaga los bordes de rasgos."""
    vals = np.abs(hp[sel])
    k = float(np.median(vals)) / 0.6745 + 1e-3          # escala robusta del ruido/poro
    return hp * np.exp(-(hp / (4.0 * k)) ** 2)


def transfer(scene: np.ndarray, swapped: np.ndarray, mask: np.ndarray | None,
             strength: float = 0.0) -> np.ndarray:
    """scene/swapped: HxWx3 uint8 · mask: HxW float 0..1 → HxWx3 uint8."""
    strength = float(np.clip(strength, 0.0, 1.0))
    if strength == 0.0 or mask is None:
        return swapped
    m = np.clip(mask, 0, 1).astype(np.float32)
    sel = m > 0.5
    area = float(sel.sum())
    if area < 256:
        return swapped
    # escala del detalle proporcional al tamaño de la cara: poros, no rasgos
    sigma = max(1.0, area ** 0.5 / 180.0)

    y_sc = scene.astype(np.float32) @ _LUMA
    y_sw = swapped.astype(np.float32) @ _LUMA

    def bands(y):
        fine = _highpass(y, sigma)                       # poros, grano
        mid = _highpass(y, 3 * sigma) - fine             # marcas finas de expresión
        return _gate(fine, sel), _gate(mid, sel)

    f_sc, m_sc = bands(y_sc)
    f_sw, m_sw = bands(y_sw)
    # se reemplaza la textura (no se suma encima de la que ya hay); la banda
    # media pesa menos porque es la que podría arrastrar rasgos del receptor
    delta = strength * ((f_sc - f_sw) + 0.5 * (m_sc - m_sw)) * m
    out = swapped.astype(np.float32) + delta[..., None]
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)
