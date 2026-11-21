"""Offline WD/EVA02 tagger for the on-demand AI Hub assistant.

SPDX-License-Identifier: BUSL-1.1
Copyright (c) 2026 Vajraastra.
Preprocessing adapted from the user's Panopticon provider:
modules/dataset_tagger/logic/providers/wd_tagger.py.
Its license is retained in licenses/PANOPTICON-LICENSE.txt.
Model/labels: SmilingWolf/wd-eva02-large-tagger-v3, Apache-2.0.
No model is downloaded, moved, modified or selected by a network service.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
import threading

import numpy as np
from PIL import Image

MODEL_FOLDER = "wd-eva02-large-tagger-v3"
CONFIG_PATH = Path(__file__).with_name("wd_tagger_paths.json")
GENERAL, CHARACTER, RATING = 0, 4, 9
_CACHE_LOCK = threading.RLock()
_CACHE_KEY = None
_CACHE_ENGINE = None


def _threshold(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} debe ser un número entre 0 y 1.")
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{label} debe ser un número finito entre 0 y 1.")
    return value


def resolve_model_directory(explicit=""):
    if explicit:
        candidates = [Path(explicit).expanduser()]
    else:
        candidates = []
        try:
            import folder_paths
            for root in folder_paths.get_folder_paths("taggers"):
                base = Path(root)
                candidates.extend([base / MODEL_FOLDER, base])
        except (ImportError, KeyError):
            pass
        if CONFIG_PATH.is_file():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            directory = data.get("model_directory") if isinstance(data, dict) else None
            if not isinstance(directory, str) or not directory.strip():
                raise ValueError("wd_tagger_paths.json requiere model_directory.")
            candidate = Path(directory).expanduser()
            candidates.append(candidate if candidate.is_absolute() else CONFIG_PATH.parent / candidate)
    for candidate in candidates:
        directory = candidate.resolve()
        if (directory / "model.onnx").is_file() and (directory / "selected_tags.csv").is_file():
            return directory
    raise FileNotFoundError(
        "No se encontró el par model.onnx + selected_tags.csv de WD EVA02-Large v3. "
        "Configura folder_paths['taggers'], wd_tagger_paths.json o model_directory. "
        "El nodo no descarga modelos."
    )


def _fingerprint(directory):
    result = [str(directory)]
    for filename in ("model.onnx", "selected_tags.csv"):
        info = (directory / filename).stat()
        result.extend([info.st_size, info.st_mtime_ns])
    return tuple(result)


@dataclass(frozen=True)
class Detection:
    raw_name: str
    name: str
    category: int
    probability: float


@dataclass(frozen=True)
class TagResult:
    text: str
    detections: tuple[Detection, ...]
    all_probabilities_finite: bool
    vocabulary_size: int


class WDTaggerEngine:
    """One read-only ONNX session, fixed to CPU, with the matching CSV vocabulary."""

    def __init__(self, model_directory):
        import onnxruntime as ort
        self.directory = Path(model_directory).resolve()
        self.names = []
        self.categories = []
        with (self.directory / "selected_tags.csv").open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                name = row.get("name")
                if not isinstance(name, str) or not name:
                    raise ValueError("El CSV contiene un nombre de etiqueta inválido.")
                self.names.append(name)
                self.categories.append(int(row["category"]))
        if not self.names:
            raise ValueError("El vocabulario WD está vacío.")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(self.directory / "model.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        if self.session.get_providers() != ["CPUExecutionProvider"]:
            raise RuntimeError("WD debe ejecutarse exclusivamente con CPUExecutionProvider.")
        inputs, outputs = self.session.get_inputs(), self.session.get_outputs()
        if len(inputs) != 1 or len(outputs) != 1:
            raise ValueError("Esquema ONNX inesperado para WD EVA02-Large v3.")
        self.input_name, self.output_name = inputs[0].name, outputs[0].name
        shape = inputs[0].shape
        if len(shape) != 4 or shape[-1] != 3 or not isinstance(shape[1], int) or shape[1] <= 0 or shape[1] != shape[2]:
            raise ValueError("El modelo debe recibir un lote NHWC cuadrado de tres canales.")
        self.target_size = shape[1]
        count = outputs[0].shape[-1]
        if isinstance(count, int) and count != len(self.names):
            raise ValueError("El CSV no corresponde al número de salidas del modelo ONNX.")

    def preprocess(self, image):
        # Faithful Panopticon/SmilingWolf preprocessing: flatten on white,
        # centered square pad, bicubic resize, 0..255 float32 BGR, NHWC.
        if image.mode != "RGB":
            if image.mode in ("RGBA", "LA", "P"):
                image = image.convert("RGBA")
                background = Image.new("RGBA", image.size, (255, 255, 255, 255))
                image = Image.alpha_composite(background, image).convert("RGB")
            else:
                image = image.convert("RGB")
        width, height = image.size
        side = max(width, height)
        if side <= 0:
            raise ValueError("La imagen está vacía.")
        square = Image.new("RGB", (side, side), (255, 255, 255))
        square.paste(image, ((side - width) // 2, (side - height) // 2))
        if side != self.target_size:
            square = square.resize((self.target_size, self.target_size), Image.Resampling.BICUBIC)
        array = np.asarray(square, dtype=np.float32)[:, :, ::-1]
        return np.ascontiguousarray(array[None, ...])

    def predict_pil(self, image, general_threshold=0.35, character_threshold=0.85,
                    include_characters=False, include_rating=False):
        general_threshold = _threshold(general_threshold, "Umbral general")
        character_threshold = _threshold(character_threshold, "Umbral de personaje")
        if type(include_characters) is not bool or type(include_rating) is not bool:
            raise ValueError("Las opciones de personajes y clasificación deben ser true/false.")
        probabilities = np.asarray(self.session.run(
            [self.output_name], {self.input_name: self.preprocess(image)}
        )[0])
        if probabilities.shape != (1, len(self.names)):
            raise ValueError("La salida ONNX no coincide con el vocabulario del CSV.")
        scores = probabilities[0]
        if not np.isfinite(scores).all():
            raise ValueError("El modelo produjo probabilidades no finitas.")
        if np.min(scores) < -0.00001 or np.max(scores) > 1.00001:
            raise ValueError("La salida WD no contiene probabilidades entre 0 y 1.")
        general, characters, ratings = [], [], []
        for name, category, score in zip(self.names, self.categories, scores):
            probability = float(score)
            detected = category == GENERAL and probability > general_threshold
            detected |= include_characters and category == CHARACTER and probability > character_threshold
            detected |= include_rating and category == RATING and probability > general_threshold
            if not detected:
                continue
            # Preserve short kaomoji such as o_o. No quality prefix is added.
            display = name.replace("_", " ") if len(name) > 3 else name
            item = Detection(name, display, category, probability)
            if category == GENERAL:
                general.append(item)
            elif category == CHARACTER:
                characters.append(item)
            elif category == RATING:
                ratings.append(item)
        for group in (characters, general, ratings):
            group.sort(key=lambda item: item.probability, reverse=True)
        selected = tuple(characters + general + ratings)
        return TagResult(", ".join(item.name for item in selected), selected, True, len(self.names))


def get_engine(model_directory=""):
    global _CACHE_KEY, _CACHE_ENGINE
    directory = resolve_model_directory(model_directory)
    key = _fingerprint(directory)
    with _CACHE_LOCK:
        if key != _CACHE_KEY:
            _CACHE_ENGINE = WDTaggerEngine(directory)
            _CACHE_KEY = key
        return _CACHE_ENGINE


def _image_to_pil(image):
    if hasattr(image, "detach"):
        array = image.detach().cpu().numpy()
    else:
        array = np.asarray(image)
    if array.ndim != 4 or array.shape[0] != 1 or array.shape[-1] not in (3, 4):
        raise ValueError("El asistente WD recibe una sola imagen RGB/RGBA por consulta.")
    if not np.isfinite(array).all():
        raise ValueError("La imagen contiene valores no finitos.")
    if np.min(array) < 0 or np.max(array) > 1:
        raise ValueError("El tensor IMAGE debe tener valores entre 0 y 1.")
    pixels = np.rint(array[0] * 255).astype(np.uint8)
    return Image.fromarray(pixels)


class AIHubWDTaggerTask:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE", {"tooltip": "Una imagen para proponer etiquetas; no modifica el dibujo."}),
                "general_threshold": ("FLOAT", {"default": 0.35, "min": 0.0, "max": 1.0, "step": 0.01}),
                "character_threshold": ("FLOAT", {"default": 0.85, "min": 0.0, "max": 1.0, "step": 0.01}),
            },
            "optional": {
                "include_characters": ("BOOLEAN", {"default": False}),
                "include_rating": ("BOOLEAN", {"default": False}),
                "model_directory": ("STRING", {"default": "", "tooltip": "Vacío: usa taggers o la configuración local. Nunca descarga."}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("tags",)
    FUNCTION = "tag"
    OUTPUT_NODE = True
    CATEGORY = "AI Hub/Asistentes"
    DESCRIPTION = (
        "Propone tags del vocabulario real WD EVA02-Large v3 mediante ONNX en CPU. "
        "Personajes y clasificación se omiten por defecto. No añade calidad, artistas "
        "ni etiquetas externas al CSV; los resultados requieren revisión."
    )

    @classmethod
    def IS_CHANGED(cls, model_directory="", **kwargs):
        return json.dumps(_fingerprint(resolve_model_directory(model_directory)))

    def tag(self, image, general_threshold=0.35, character_threshold=0.85,
            include_characters=False, include_rating=False, model_directory=""):
        result = get_engine(model_directory).predict_pil(
            _image_to_pil(image), general_threshold, character_threshold,
            include_characters, include_rating,
        )
        return {"ui": {"text": [result.text]}, "result": (result.text,)}


NODE_CLASS_MAPPINGS = {"AIHubWDTaggerTask": AIHubWDTaggerTask}
NODE_DISPLAY_NAME_MAPPINGS = {"AIHubWDTaggerTask": "Etiquetas WD · consulta (AI Hub)"}
