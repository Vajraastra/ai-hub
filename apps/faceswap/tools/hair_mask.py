"""
Máscara del pelo del receptor que cae sobre la cara.

El swapper redibuja (borroso) el pelo del receptor que cruza la cara: queda una
mancha o un mechón difuso. Con esta máscara el post-proceso devuelve encima los
píxeles originales del receptor, así el pelo sale nítido y en su sitio.

Corre en el Python de ComfyUI. Reusa la segmentación de clean_donor.py.
Uso: python hair_mask.py '<json>' con claves: input, output, reactor_dir,
  buffalo_dir, parser. Escribe un PNG en escala de grises del tamaño del input.
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clean_donor as C  # noqa: E402


def forehead(labels):
    """Frente del receptor: piel por encima de las cejas, con fundido hacia ellas.
    Ahí el swapper inventa pelo (manchas) cuando el donante tiene flequillo, y la
    frente aporta muy poco a la identidad."""
    brows = np.isin(labels, (2, 3))
    ys = np.nonzero(brows)[0]
    top = int(np.percentile(ys, 5)) if len(ys) > 50 else 200   # borde superior de las cejas
    # piel ensanchada hacia los lados: la mancha suele llegar hasta la sien
    skin = cv2.dilate((labels == 1).astype(np.uint8), np.ones((5, 15), np.uint8)).astype(np.float32)
    skin *= (labels != C.HAIR) | (labels == 1)
    rows = np.arange(labels.shape[0], dtype=np.float32)[:, None]
    ramp = np.clip((top - 6 - rows) / 30.0, 0, 1)          # 1 arriba, 0 sobre las cejas
    return cv2.GaussianBlur(skin * ramp, (0, 0), 3)


def main():
    args = json.loads(sys.argv[1])
    sys.path.insert(0, args["reactor_dir"])
    from reactor_core.inswap import SCRFD

    prov = C.providers()
    img = cv2.imread(args["input"], cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit("no pude leer la foto del receptor")
    h, w = img.shape[:2]
    det = SCRFD(f'{args["buffalo_dir"]}/det_10g.onnx', providers=prov)
    bboxes, kpss = C.detect_faces(det, img)
    out = np.zeros((h, w), np.float32)
    fore = np.zeros((h, w), np.float32)
    parser = ort.InferenceSession(args["parser"], providers=prov)
    n = 0
    for i in range(bboxes.shape[0] if kpss is not None else 0):
        kps = kpss[i].astype(np.float32)
        m = cv2.estimateAffinePartial2D(kps, C.FFHQ_512 * C.SIZE, method=cv2.RANSAC,
                                        ransacReprojThreshold=100)[0]
        crop = cv2.warpAffine(img, m, (C.SIZE, C.SIZE), borderMode=cv2.BORDER_REPLICATE,
                              flags=cv2.INTER_AREA)
        labels = C.parse(parser, crop)
        # todo el pelo del recorte (no solo dentro de la cara): el borde entre
        # pelo y frente es justo donde el swapper deja la mancha
        hair = (labels == C.HAIR).astype(np.float32)
        hair = cv2.GaussianBlur(hair, (0, 0), 1.5)
        inv = cv2.invertAffineTransform(m)
        out = np.maximum(out, cv2.warpAffine(hair, inv, (w, h)))
        fore = np.maximum(fore, cv2.warpAffine(forehead(labels), inv, (w, h)))
        n += 1
    cv2.imwrite(args["output"], np.clip(out * 255, 0, 255).astype(np.uint8))
    if args.get("forehead_output"):
        cv2.imwrite(args["forehead_output"], np.clip(fore * 255, 0, 255).astype(np.uint8))
    print(json.dumps({"faces": n, "hair_px": int((out > 0.5).sum())}))


if __name__ == "__main__":
    main()
