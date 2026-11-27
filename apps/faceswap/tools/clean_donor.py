"""
Limpieza del donante: quita el pelo que cae sobre la cara y los lentes antes de
extraer la identidad.

Por qué: el vector de identidad que usa el swapper también codifica "flequillo"
y "lentes", y el swapper los dibuja como manchas de pelo o sombras sobre la cara
del receptor (medido, ver BITACORA › Face Swap › Estorbos).

Cómo, sin difusión (no cambia facciones):
  1. recorte alineado de 512 px por 5 puntos (plantilla ffhq_512)
  2. segmentación facial BiSeNet (clases CelebAMask-HQ: 17 = pelo, 6 = lentes)
  3. máscara = pelo dentro del óvalo de la cara + lentes (engrosados)
  4. relleno liso (Telea) solo en esa máscara, en hasta 3 pasadas: se vuelve a
     segmentar y se borra el pelo residual. LaMa queda como opción ("fill":
     "lama") pero redibuja pelo a partir del que ve alrededor (medido)
  5. pegado de vuelta en la foto original, con borde suavizado
  6. parecido ArcFace original↔limpio, para comprobar que es la misma persona

Corre en el Python de ComfyUI (torch, onnxruntime-gpu, cv2).
Uso: python clean_donor.py '<json>' con claves: input, output, debug (opcional),
  remove (lista: "hair", "glasses"), reactor_dir, buffalo_dir, parser, lama.
Imprime una línea JSON con píxeles quitados y el parecido.
"""
import json
import sys

import cv2
import numpy as np
import onnxruntime as ort

SIZE = 512
FFHQ_512 = np.array([[0.37691676, 0.46864664], [0.62285697, 0.46912813],
                     [0.50123859, 0.61331904], [0.39308822, 0.72541100],
                     [0.61150205, 0.72490465]], dtype=np.float32)
HAIR, GLASSES = 17, 6
# óvalo de la cara en el recorte alineado: centro y semiejes. Arriba se corta en
# HAIR_TOP para no "rapar" la raíz del pelo: solo se quita lo que cae sobre la cara.
OVAL = ((256, 280), (150, 195))
HAIR_TOP = 120


def providers():
    try:
        ort.preload_dlls()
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


def parse(sess, crop):
    x = cv2.resize(crop, (SIZE, SIZE))[:, :, ::-1].astype(np.float32) / 255.0
    x = (x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    x = np.expand_dims(x.transpose(2, 0, 1), 0).astype(np.float32)
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0][0]
    return out.argmax(0).astype(np.uint8)


FACE_PARTS = (1, 2, 3, 4, 5, 6, 10, 11, 12, 13)   # piel, cejas, ojos, lentes, nariz, boca
FOREHEAD = (140, 372)                                # ancho de la frente en el recorte


def face_zone(labels):
    """Zona donde el pelo sí tapa la cara: contorno de las partes visibles de la
    cara + la franja de la frente (bajo un flequillo no hay piel que segmentar),
    recortada al óvalo. Deja fuera el pelo de los costados."""
    zone = np.zeros(labels.shape, np.uint8)
    ys, xs = np.nonzero(np.isin(labels, FACE_PARTS))
    if len(xs) > 10:
        hull = cv2.convexHull(np.stack([xs, ys], 1).astype(np.int32))
        cv2.fillConvexPoly(zone, hull, 255)
    zone[HAIR_TOP:240, FOREHEAD[0]:FOREHEAD[1]] = 255
    oval = np.zeros_like(zone)
    cv2.ellipse(oval, OVAL[0], OVAL[1], 0, 0, 360, 255, -1)
    zone &= oval
    zone[:HAIR_TOP] = 0
    return zone


def build_mask(labels, remove):
    m = np.zeros((SIZE, SIZE), np.uint8)
    if "hair" in remove:
        m |= ((labels == HAIR) & (face_zone(labels) > 0)).astype(np.uint8) * 255
    if "glasses" in remove:
        # el segmentador marca todo el cristal (ojos incluidos): solo se quita el
        # armazón = borde de la región, más el puente (delgado, la erosión lo borra)
        g = (labels == GLASSES).astype(np.uint8) * 255
        inner = cv2.erode(g, np.ones((11, 11), np.uint8))
        frame = cv2.subtract(g, inner)
        m |= cv2.dilate(frame, np.ones((3, 3), np.uint8))
    if m.any():
        m = cv2.dilate(m, np.ones((5, 5), np.uint8))   # bordes del mechón/armazón
    return m


def smooth_fill(crop, mask):
    """Relleno liso por difusión de los bordes (Telea): sin textura inventada."""
    return cv2.inpaint(crop, (mask > 0).astype(np.uint8) * 255, 9, cv2.INPAINT_TELEA)


_LAMA = {}


def lama_fill(model_path, crop, mask):
    import torch
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    if model_path not in _LAMA:
        _LAMA[model_path] = torch.jit.load(model_path, map_location=dev).eval()
    model = _LAMA[model_path]
    img = torch.from_numpy(crop[:, :, ::-1].copy()).float().div(255).permute(2, 0, 1)[None].to(dev)
    msk = torch.from_numpy((mask > 0).astype(np.float32))[None, None].to(dev)
    with torch.no_grad():
        out = model(img, msk)[0].permute(1, 2, 0).clamp(0, 1).cpu().numpy()
    return (out[:, :, ::-1] * 255.0).round().astype(np.uint8)


def paste_back(frame, crop, mask, m):
    h, w = frame.shape[:2]
    inv = cv2.invertAffineTransform(m)
    back = cv2.warpAffine(crop, inv, (w, h), borderMode=cv2.BORDER_REPLICATE)
    a = cv2.warpAffine(mask, inv, (w, h)).astype(np.float32)[..., None]
    return np.clip(frame * (1 - a) + back * a, 0, 255).astype(np.uint8)


def main():
    args = json.loads(sys.argv[1])
    remove = set(args.get("remove", ["hair", "glasses"]))
    sys.path.insert(0, args["reactor_dir"])
    from reactor_core.inswap import SCRFD, ArcFaceONNX
    from reactor_core.face_objects import Face

    prov = providers()
    img = cv2.imread(args["input"], cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit("no pude leer la foto del donante")
    det = SCRFD(f'{args["buffalo_dir"]}/det_10g.onnx', providers=prov)
    bboxes, kpss = detect_faces(det, img)
    if bboxes.shape[0] == 0 or kpss is None:
        raise SystemExit("no se detectó ninguna cara en el donante")
    i = int(np.argmax((bboxes[:, 2] - bboxes[:, 0]) * (bboxes[:, 3] - bboxes[:, 1])))
    kps = kpss[i].astype(np.float32)

    m = cv2.estimateAffinePartial2D(kps, FFHQ_512 * SIZE, method=cv2.RANSAC,
                                    ransacReprojThreshold=100)[0]
    crop = cv2.warpAffine(img, m, (SIZE, SIZE), borderMode=cv2.BORDER_REPLICATE,
                          flags=cv2.INTER_AREA)
    parser = ort.InferenceSession(args["parser"], providers=prov)
    labels = parse(parser, crop)
    mask = build_mask(labels, remove)
    stats = {"hair_px": int(((labels == HAIR) & (mask > 0)).sum()),
             "glasses_px": int(((labels == GLASSES) & (mask > 0)).sum()),
             "mask_px": int((mask > 0).sum()), "passes": 0}

    # El relleno ve pelo alrededor y tiende a redibujarlo: se vuelve a segmentar
    # el resultado y se borra el pelo residual, hasta que casi no quede.
    total = np.zeros_like(mask)
    work = crop.copy()
    for _ in range(int(args.get("passes", 3))):
        if (mask > 0).sum() < 200:
            break
        if args.get("fill", "smooth") == "smooth":
            work = smooth_fill(work, mask)
        else:
            work = lama_fill(args["lama"], work, mask)
        total |= mask
        stats["passes"] += 1
        mask = build_mask(parse(parser, work), remove & {"hair"})
    stats["residual_hair_px"] = int((mask > 0).sum())

    out = img
    if total.any():
        soft = cv2.GaussianBlur(total.astype(np.float32) / 255.0, (0, 0), 2.0)
        out = paste_back(img.astype(np.float32), work.astype(np.float32), soft, m)

    # parecido con la foto original (misma persona = > ~0.6 con w600k_r50)
    arc = ArcFaceONNX(f'{args["buffalo_dir"]}/w600k_r50.onnx', providers=prov)
    embs = []
    for im in (img, out):
        f = Face(bbox=bboxes[i, :4], kps=kps, det_score=bboxes[i, 4])
        arc.get(im, f)
        e = np.asarray(f.embedding, np.float32)
        embs.append(e / (np.linalg.norm(e) + 1e-8))
    stats["similarity"] = round(float(embs[0] @ embs[1]), 4)

    cv2.imwrite(args["output"], out)
    if args.get("debug"):
        vis = crop.copy()
        vis[mask > 0] = (0.5 * vis[mask > 0] + [0, 0, 127]).astype(np.uint8)
        cv2.imwrite(args["debug"], vis)
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
