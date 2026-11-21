"""Build a resumable image/caption dataset from a local folder."""

import filecmp
import json
import logging
import os
from pathlib import Path
import shutil

import folder_paths
from PIL import Image, ImageOps

from .wd_tagger import get_engine


LLM = "Descripción LLM"
WD = "Etiquetas WD"
VISION_MODEL = "qwen3vl_8b_fp8_scaled.safetensors"
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
MARKER = ".aihub-dataset.json"
DEFAULT_INSTRUCTION = (
    "Write a concise English caption for this training image in one or two sentences. "
    "Describe the visible subject, action, appearance, clothing, framing, background and lighting "
    "when relevant. Mention the visual medium when evident. Use only visible details. "
    "Return just the caption, with no heading, quotes, list, or commentary."
)
LOG = logging.getLogger(__name__)


def images_in(source, recursive):
    images = []
    for directory, children, names in os.walk(source, onerror=_raise):
        folder = Path(directory)
        if recursive:
            children[:] = [name for name in children
                           if not (folder / name).is_symlink() and not (folder / name).is_junction()]
        else:
            children.clear()
        for name in names:
            path = folder / name
            if path.suffix.lower() in EXTENSIONS and not path.is_symlink() and path.is_file():
                images.append(path.relative_to(source))
    images.sort(key=lambda path: path.as_posix().casefold())
    if not images:
        raise ValueError("La carpeta seleccionada no contiene imágenes PNG, JPG, JPEG, WebP o BMP.")
    captions = {}
    for image in images:
        key = image.with_suffix(".txt").as_posix().casefold()
        if key in captions:
            raise ValueError(f"Dos imágenes usarían el mismo .txt: {captions[key]} y {image}. Cambia uno de los nombres.")
        captions[key] = image
    return images


def _raise(error):
    raise error


def dataset_path(source, name, settings):
    name = name.strip()
    if not name or name in (".", "..") or name.endswith(".") or any(c in name for c in '<>:"/\\|?*'):
        raise ValueError("En Nombre del dataset escribe solo el nombre de una carpeta.")
    output = Path(folder_paths.get_output_directory()).resolve(strict=True)
    datasets = output / "datasets"
    destination = datasets / name
    if any(path.is_symlink() or path.is_junction() for path in (datasets, destination)):
        raise ValueError("La carpeta de salida debe ser una carpeta normal dentro de output/datasets.")
    destination = destination.resolve()
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        raise ValueError("Escoge una carpeta de origen separada de la salida del dataset.")
    marker = destination / MARKER
    if destination.exists():
        if not marker.is_file() or marker.is_symlink() or marker.is_junction():
            raise ValueError("Ese nombre ya existe en output/datasets. Escribe otro nombre.")
        previous = json.loads(marker.read_text(encoding="utf-8"))
        if previous != settings:
            raise ValueError("Ese dataset usa otro origen o método de descripción. Escribe otro nombre para esta salida.")
    else:
        destination.mkdir(parents=True, exist_ok=False)
        with marker.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(settings, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    return destination


def _stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def _pair_state(source, image, text):
    if any(path.is_symlink() or path.is_junction() for path in (image, text)):
        raise FileExistsError("La salida ya contiene un enlace con este nombre.")
    if image.exists() and (not image.is_file() or not filecmp.cmp(source, image, shallow=False)):
        raise FileExistsError("Ya hay una imagen diferente con este nombre en el destino.")
    if text.exists() and (not image.is_file() or not text.is_file()):
        raise FileExistsError("Hay una descripción existente sin su imagen correspondiente.")
    return text.is_file(), image.is_file()


def write_pair(source, image, text, caption, image_exists, expected_stamp):
    created = []
    try:
        if not image_exists:
            with source.open("rb") as original, image.open("xb") as copy:
                created.append(image)
                shutil.copyfileobj(original, copy)
        if _stamp(source) != expected_stamp:
            raise OSError("La imagen de origen cambió durante el análisis.")
        with text.open("x", encoding="utf-8", newline="\n") as stream:
            created.append(text)
            stream.write(caption + "\n")
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise


def _llm_captioner(instruction):
    import numpy as np
    import torch
    from nodes import NODE_CLASS_MAPPINGS

    prompt_node = NODE_CLASS_MAPPINGS.get("PixaromaAIPrompt")
    if prompt_node is None:
        raise RuntimeError("La descripción LLM necesita el asistente Pixaroma que usa AI Hub.")
    if folder_paths.get_full_path("text_encoders", VISION_MODEL) is None:
        raise FileNotFoundError(f"No se encontró el modelo de visión {VISION_MODEL} en ComfyUI.")
    engine = prompt_node()
    state = json.dumps({
        "idea": instruction, "formula": "", "model": VISION_MODEL, "clip_type": "minimax",
        "max_length": 256, "thinking": False, "do_sample": False, "release_model": False,
        "mtp": False, "seed": 0, "use_default_template": True,
    })

    def caption(image):
        picture = image.convert("RGB")
        picture.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        tensor = torch.from_numpy(np.array(picture)).to(dtype=torch.float32).div_(255).unsqueeze(0)
        result = engine.run(image=tensor, AIPromptState=state)
        response = result["ui"]["pixaroma_ai_prompt"][0]
        if not response["generated"]:
            raise RuntimeError("El asistente de visión no ejecutó el modelo.")
        return response["text"]

    return caption


def _wd_captioner(threshold):
    engine = get_engine()

    def caption(image):
        return engine.predict_pil(image, general_threshold=threshold).text

    return caption


def _image_caption(source, captioner):
    try:
        with Image.open(source) as original:
            oriented = ImageOps.exif_transpose(original)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise InvalidImage(str(error)) from error
    with oriented:
        return captioner(oriented)


class InvalidImage(Exception):
    """An individual source cannot be decoded."""


class AIHubDatasetCaption:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "carpeta_origen": ("STRING", {"default": "", "tooltip": "Pega la ruta completa de la carpeta con imágenes."}),
                "metodo": ([LLM, WD], {"default": LLM, "tooltip": "Qwen3-VL para frases. WD/EVA02 para etiquetas."}),
                "nombre_dataset": ("STRING", {"default": "mi_dataset", "tooltip": "Nombre de la carpeta que se guardará en output/datasets."}),
                "incluir_subcarpetas": ("BOOLEAN", {"default": False, "label_on": "Incluir", "label_off": "Solo esta carpeta"}),
                "token_activacion": ("STRING", {"default": "", "tooltip": "Opcional. Se añade delante de cada descripción."}),
                "instruccion_llm": ("STRING", {"default": DEFAULT_INSTRUCTION, "multiline": True,
                                                 "tooltip": "Solo se usa en Descripción LLM."}),
                "umbral_wd": ("FLOAT", {"default": 0.35, "min": 0.0, "max": 1.0, "step": 0.01, "advanced": True,
                                        "tooltip": "Solo se usa en Etiquetas WD. Súbelo para aceptar menos etiquetas."}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("resumen",)
    FUNCTION = "describe"
    CATEGORY = "AI Hub/Datasets"
    DESCRIPTION = "Genera un TXT por imagen, guarda pares en un dataset separado y reanuda al volver a ejecutar."

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("nan")

    def describe(self, carpeta_origen, metodo, nombre_dataset, incluir_subcarpetas, token_activacion,
                 instruccion_llm, umbral_wd):
        from comfy.model_management import throw_exception_if_processing_interrupted
        from comfy.utils import ProgressBar

        raw_path = carpeta_origen.strip().strip('"')
        source = Path(raw_path)
        if not raw_path or not source.is_absolute() or not source.is_dir():
            raise ValueError("Pega la ruta completa de una carpeta de imágenes existente en Carpeta origen.")
        source = source.resolve(strict=True)
        images = images_in(source, incluir_subcarpetas)
        trigger = " ".join(token_activacion.split()).strip(", ")
        instruction = instruccion_llm.strip()
        if metodo == LLM and not instruction:
            raise ValueError("Escribe una instrucción para el LLM.")
        mode_settings = {"modelo": VISION_MODEL, "instruccion": instruction} if metodo == LLM else {"umbral": umbral_wd}
        settings = {"version": 1, "origen": os.path.normcase(str(source)), "metodo": metodo,
                    "recursivo": incluir_subcarpetas, "token": trigger, **mode_settings}
        destination = dataset_path(source, nombre_dataset, settings)
        progress = ProgressBar(len(images))
        captioner = None
        saved = existing = omitted = 0
        first_caption = None
        issues = []
        for index, relative in enumerate(images, start=1):
            throw_exception_if_processing_interrupted()
            original = source / relative
            image = destination / relative
            text = image.with_suffix(".txt")
            try:
                if not image.parent.resolve().is_relative_to(destination):
                    raise FileExistsError("La subcarpeta de destino sale del dataset.")
                complete, image_exists = _pair_state(original, image, text)
                if complete:
                    existing += 1
                    continue
                expected_stamp = _stamp(original)
                if captioner is None:
                    captioner = _llm_captioner(instruction) if metodo == LLM else _wd_captioner(umbral_wd)
                caption = " ".join(_image_caption(original, captioner).split())
                throw_exception_if_processing_interrupted()
                if not caption:
                    raise InvalidImage("El modelo no devolvió una descripción.")
                caption = f"{trigger}, {caption}" if trigger else caption
                image.parent.mkdir(parents=True, exist_ok=True)
                write_pair(original, image, text, caption, image_exists, expected_stamp)
                saved += 1
                if first_caption is None:
                    first_caption = f"{relative.name}\n{caption}"
            except (FileExistsError, InvalidImage) as error:
                omitted += 1
                LOG.warning("Dataset %s, %s: %s", nombre_dataset, relative, error)
                if len(issues) < 5:
                    issues.append(f"{relative.as_posix()} · {error}")
            finally:
                progress.update_absolute(index, len(images))
        parts = [str(destination), f"Nuevas: {saved} · Ya listas: {existing} · Omitidas: {omitted}"]
        if first_caption is not None:
            parts.extend(("", "Ejemplo", first_caption))
        if issues:
            parts.extend(("", "Imágenes omitidas", *issues))
        return ("\n".join(parts),)


NODE_CLASS_MAPPINGS = {"AIHubDatasetCaption": AIHubDatasetCaption}
NODE_DISPLAY_NAME_MAPPINGS = {"AIHubDatasetCaption": "Describir carpeta · Dataset (AI Hub)"}
