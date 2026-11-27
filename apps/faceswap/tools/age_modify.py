"""
«Edad» — ajusta los rasgos que hacen que una cara se perciba más joven o mayor.

Reimplementa el age modifier de FaceFusion con el modelo FRAN (Face Re-Aging
Network, MIT): recorte alineado de 1024 px por 5 puntos → FRAN con
[edad estimada, edad objetivo] → pegado con máscara de caja difuminada.

Corre en el Python de ComfyUI (onnxruntime-gpu, cv2) y usa el detector y el
estimador de edad de buffalo_l que ya trae ReActor, sin depender de insightface.

Uso: python age_modify.py '<json>'  con claves:
  input, output, mask (opcional), direction (-100..100), reactor_dir,
  buffalo_dir, model
Imprime una línea JSON: {"age": edad estimada, "target": edad objetivo}.
"""
import json
import sys

import cv2
import numpy as np
import onnxruntime as ort

# Piso de la edad objetivo: el control corrige cómo se percibe una cara adulta,
# nunca la lleva hacia aspecto infantil.
AGE_FLOOR = 20

FFHQ_512 = np.array([[0.37691676, 0.46864664], [0.62285697, 0.46912813],
                     [0.50123859, 0.61331904], [0.39308822, 0.72541100],
                     [0.61150205, 0.72490465]], dtype=np.float32)
CROP = (1024, 1024)
FACE_MASK_BLUR = 0.3            # default de FaceFusion


def providers():
    try:
        ort.preload_dlls()          # sin esto CUDA no encuentra cuDNN fuera de ComfyUI
    except Exception:
        pass
    avail = ort.get_available_providers()
    return [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in avail]


def detect_faces(det, img):
    """Como ReActor: si no hay caras a 640, reintenta con escalas menores
    (en primeros planos la cara es demasiado grande para la escala de 640)."""
    for size in (640, 320, 160):
        bboxes, kpss = det.detect(img, det_thresh=0.5, input_size=(size, size))
        if bboxes.shape[0] and kpss is not None:
            return bboxes, kpss
    return bboxes, None


def warp(img, kps):
    m = cv2.estimateAffinePartial2D(kps, FFHQ_512 * CROP[0], method=cv2.RANSAC,
                                    ransacReprojThreshold=100)[0]
    crop = cv2.warpAffine(img, m, CROP, borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_AREA)
    return crop, m


def box_mask(size, blur):
    w, h = size
    amount = int(w * 0.5 * blur)
    area = max(amount // 2, 1)
    mask = np.ones((h, w), np.float32)
    mask[:area, :] = 0
    mask[-area:, :] = 0
    mask[:, :area] = 0
    mask[:, -area:] = 0
    if amount > 0:
        mask = cv2.GaussianBlur(mask, (0, 0), amount * 0.25)
    return mask


def paste_back(frame, crop, mask, m):
    h, w = frame.shape[:2]
    ch, cw = crop.shape[:2]
    inv = cv2.invertAffineTransform(m)
    pts = cv2.transform(np.array([[[0, 0]], [[cw, 0]], [[cw, ch]], [[0, ch]]], np.float32), inv).reshape(-1, 2)
    x1, y1 = np.clip(np.floor(pts.min(0)).astype(int), 0, [w, h])
    x2, y2 = np.clip(np.ceil(pts.max(0)).astype(int), 0, [w, h])
    pm = inv.copy()
    pm[0, 2] -= x1
    pm[1, 2] -= y1
    size = (int(x2 - x1), int(y2 - y1))
    inv_mask = cv2.warpAffine(mask, pm, size).clip(0, 1)[..., None]
    inv_crop = cv2.warpAffine(crop, pm, size, borderMode=cv2.BORDER_REPLICATE)
    out = frame.copy().astype(np.float32)
    region = out[y1:y2, x1:x2]
    out[y1:y2, x1:x2] = region * (1 - inv_mask) + inv_crop * inv_mask
    return np.clip(out, 0, 255).astype(np.uint8)


def pick_face(bboxes, kpss, mask):
    """La cara que cubre la máscara del swap; sin máscara, la de mayor área."""
    best, score = 0, -1.0
    for i, b in enumerate(bboxes):
        x1, y1, x2, y2 = [int(v) for v in b[:4]]
        if mask is not None:
            sub = mask[max(y1, 0):max(y2, 0), max(x1, 0):max(x2, 0)]
            s = float(sub.mean()) if sub.size else 0.0
        else:
            s = float((x2 - x1) * (y2 - y1))
        if s > score:
            best, score = i, s
    return bboxes[best], kpss[best]


def main():
    args = json.loads(sys.argv[1])
    sys.path.insert(0, args["reactor_dir"])
    from reactor_core.inswap import SCRFD, Attribute
    from reactor_core.face_objects import Face

    prov = providers()
    img = cv2.imread(args["input"], cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit("no pude leer la imagen de entrada")
    mask = None
    if args.get("mask"):
        mk = cv2.imread(args["mask"], cv2.IMREAD_GRAYSCALE)
        if mk is not None:
            mask = cv2.resize(mk, (img.shape[1], img.shape[0])).astype(np.float32) / 255.0

    det = SCRFD(f'{args["buffalo_dir"]}/det_10g.onnx', providers=prov)
    bboxes, kpss = detect_faces(det, img)
    if bboxes.shape[0] == 0 or kpss is None:
        raise SystemExit("no se detectó ninguna cara en el resultado")
    bbox, kps = pick_face(bboxes, kpss, mask)

    face = Face(bbox=bbox[:4], kps=kps, det_score=bbox[4])
    Attribute(f'{args["buffalo_dir"]}/genderage.onnx', providers=prov).get(img, face)
    age = float(face.age)
    target = max(age + float(args["direction"]), AGE_FLOOR)

    crop, m = warp(img, kps.astype(np.float32))
    cmask = box_mask(CROP, FACE_MASK_BLUR)
    x = crop[:, :, ::-1].astype(np.float32) / 255.0
    x = np.expand_dims(x.transpose(2, 0, 1), 0).astype(np.float32)
    direction = (np.array([age, target], np.float32) / 100).clip(0, 1)

    sess = ort.InferenceSession(args["model"], providers=prov)
    y = sess.run(None, {"target": x, "direction": direction})[0][0]
    y = y.transpose(1, 2, 0).clip(0, 1)[:, :, ::-1] * 255.0

    out = paste_back(img, y, cmask, m)
    cv2.imwrite(args["output"], out)
    print(json.dumps({"age": age, "target": target}))


if __name__ == "__main__":
    main()
