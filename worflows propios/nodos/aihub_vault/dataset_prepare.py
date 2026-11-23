"""Modular dataset preparation: source, cutout, canvas, new background and save.

Every stage passes ``(imagen, opacidad)``: an RGB image plus an opacity mask where
1 means opaque. Keeping them separate avoids RGBA tensors in core nodes and the
inverted alpha convention of LoadImage. Each stage has an ``activar`` switch and,
when off, forwards its input unchanged.
"""

import hashlib
import os
from pathlib import Path
import random
import re

import numpy as np
import torch
from PIL import Image, ImageFilter, ImageOps
from PIL.PngImagePlugin import PngInfo

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
SINGLE = "Imagen única"
FOLDER = "Carpeta"
CATEGORY = "AI Hub/Dataset"


def list_images(folder, recursive):
    root = Path(folder.strip().strip('"'))
    if not root.is_dir():
        raise ValueError("Carpeta origen no existe. Pega la ruta completa de una carpeta.")
    found = []
    for directory, children, names in os.walk(root, onerror=_raise):
        base = Path(directory)
        if recursive:
            children[:] = [c for c in children if not (base / c).is_symlink() and not (base / c).is_junction()]
        else:
            children.clear()
        for name in names:
            path = base / name
            if path.suffix.lower() in EXTENSIONS and path.is_file() and not path.is_symlink():
                found.append(path)
    found.sort(key=lambda p: p.relative_to(root).as_posix().casefold())
    if not found:
        raise ValueError("La carpeta no contiene imágenes PNG, JPG, JPEG, WebP o BMP.")
    return root, found


def _raise(error):
    raise error


def read_image(path):
    """Return (rgb [1,H,W,3] float, opacity [1,H,W] float) with EXIF rotation applied."""
    with Image.open(path) as source:
        picture = ImageOps.exif_transpose(source).convert("RGBA")
    pixels = np.asarray(picture, dtype=np.float32) / 255
    rgb = torch.from_numpy(pixels[..., :3].copy()).unsqueeze(0)
    alpha = torch.from_numpy(pixels[..., 3].copy()).unsqueeze(0)
    return rgb, alpha


class AIHubDatasetSource:
    @classmethod
    def INPUT_TYPES(cls):
        import folder_paths

        files = sorted(f for f in os.listdir(folder_paths.get_input_directory())
                       if (Path(folder_paths.get_input_directory()) / f).is_file()
                       and Path(f).suffix.lower() in EXTENSIONS)
        return {
            "required": {
                "modo": ([SINGLE, FOLDER], {"default": SINGLE, "tooltip": "Imagen única usa la subida; Carpeta recorre una carpeta con el índice."}),
                "imagen": (files, {"image_upload": True}),
                "carpeta": ("STRING", {"default": "", "tooltip": "Ruta completa de la carpeta (modo Carpeta)."}),
                "indice": ("INT", {"default": 0, "min": 0, "max": 2**31 - 1, "control_after_generate": True,
                                    "tooltip": "Imagen de la carpeta. Con «increment», cada ejecución avanza una: pon Batch count = total."}),
                "recursivo": ("BOOLEAN", {"default": False, "label_on": "Con subcarpetas", "label_off": "Solo esta carpeta"}),
            }
        }

    RETURN_TYPES = ("IMAGE", "MASK", "STRING", "STRING", "INT", "INT")
    RETURN_NAMES = ("imagen", "opacidad", "nombre", "info", "indice", "total")
    FUNCTION = "load"
    CATEGORY = CATEGORY

    @classmethod
    def VALIDATE_INPUTS(cls, modo, imagen):
        # The upload list can be empty (or stale) while the node runs in folder mode.
        if modo not in (SINGLE, FOLDER):
            return "Modo debe ser Imagen única o Carpeta."
        if modo == SINGLE:
            import folder_paths

            if not imagen or not Path(folder_paths.get_annotated_filepath(imagen)).is_file():
                return "Sube una imagen en Imagen de origen."
        return True

    @classmethod
    def IS_CHANGED(cls, modo, imagen, carpeta, indice, recursivo):
        try:
            if modo == FOLDER:
                root, found = list_images(carpeta, recursivo)
                target = found[indice % len(found)]
            else:
                import folder_paths

                target = Path(folder_paths.get_annotated_filepath(imagen))
            stat = target.stat()
            return hashlib.sha256(f"{target}|{stat.st_size}|{stat.st_mtime_ns}|{len(found) if modo == FOLDER else 0}".encode()).hexdigest()
        except Exception:
            return float("nan")

    def load(self, modo, imagen, carpeta, indice, recursivo):
        if modo == FOLDER:
            root, found = list_images(carpeta, recursivo)
            position = indice % len(found)
            path = found[position]
            relative = path.relative_to(root)
            name = "__".join(relative.with_suffix("").parts)
            lap = indice // len(found)
            info = f"Imagen {position + 1} de {len(found)}: {relative.as_posix()}" + (f" (vuelta {lap + 1})" if lap else "")
            total = len(found)
        else:
            import folder_paths

            path = Path(folder_paths.get_annotated_filepath(imagen))
            if not path.is_file():
                raise ValueError("Sube una imagen en Imagen de origen.")
            name = path.stem
            info = f"Imagen única: {path.name}"
            position, total = 0, 1
        rgb, alpha = read_image(path)
        return (rgb, alpha, name, info, position, total)


class AIHubDatasetCutout:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "imagen": ("IMAGE",),
                "opacidad": ("MASK",),
                "activar": ("BOOLEAN", {"default": True, "label_on": "Quitar fondo", "label_off": "Conservar"}),
            },
            "optional": {"primer_plano": ("MASK", {"lazy": True, "tooltip": "Máscara de BiRefNet (1 = sujeto)."})},
        }

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("imagen", "opacidad")
    FUNCTION = "cut"
    CATEGORY = CATEGORY

    def check_lazy_status(self, imagen, opacidad, activar, primer_plano=None):
        return ["primer_plano"] if activar and primer_plano is None else []

    def cut(self, imagen, opacidad, activar, primer_plano=None):
        if not activar:
            return (imagen, opacidad)
        if primer_plano is None:
            raise ValueError("Conecta la máscara de BiRefNet a Primer plano.")
        height, width = imagen.shape[1:3]
        mask = primer_plano.to(imagen)
        if mask.shape[-2:] != (height, width):
            mask = torch.nn.functional.interpolate(mask.unsqueeze(1), size=(height, width), mode="bilinear").squeeze(1)
        return (imagen, (opacidad.to(imagen) * mask).clamp(0, 1))


class AIHubDatasetFit:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "imagen": ("IMAGE",),
                "opacidad": ("MASK",),
                "activar": ("BOOLEAN", {"default": True, "label_on": "Ajustar medidas", "label_off": "Conservar"}),
                "ancho": ("INT", {"default": 832, "min": 16, "max": 4096, "step": 8}),
                "alto": ("INT", {"default": 1248, "min": 16, "max": 4096, "step": 8}),
                "ajuste": (["Contener", "Cubrir y recortar"], {"default": "Contener",
                           "tooltip": "Contener deja márgenes vacíos; Cubrir llena el lienzo y recorta lo que sobre."}),
                "margen": ("INT", {"default": 5, "min": 0, "max": 45, "tooltip": "% del lienzo reservado a cada lado (solo Contener)."}),
                "recortar_sujeto": ("BOOLEAN", {"default": True, "label_on": "Encuadrar al sujeto", "label_off": "Imagen completa",
                                                  "tooltip": "Recorta primero al contorno de lo visible (útil tras quitar el fondo)."}),
            }
        }

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("imagen", "opacidad")
    FUNCTION = "fit"
    CATEGORY = CATEGORY

    def fit(self, imagen, opacidad, activar, ancho, alto, ajuste, margen, recortar_sujeto):
        if not activar:
            return (imagen, opacidad)
        rgb_out, alpha_out = [], []
        for rgb, alpha in zip(imagen, opacidad.to(imagen)):
            pixels = rgb.clamp(0, 1).mul(255).round().to(torch.uint8).cpu().numpy()
            matte = alpha.clamp(0, 1).mul(255).round().to(torch.uint8).cpu().numpy()
            color, mask = Image.fromarray(pixels[..., :3]), Image.fromarray(matte)
            if recortar_sujeto:
                box = Image.fromarray(matte > 127).getbbox()
                if box:
                    color, mask = color.crop(box), mask.crop(box)
            width, height = color.size
            if ajuste == "Contener":
                room_w = ancho - 2 * round(ancho * margen / 100)
                room_h = alto - 2 * round(alto * margen / 100)
                scale = min(room_w / width, room_h / height)
            else:
                scale = max(ancho / width, alto / height)
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            color = color.resize(size, Image.Resampling.LANCZOS)
            mask = mask.resize(size, Image.Resampling.LANCZOS)
            canvas_color = Image.new("RGB", (ancho, alto), (0, 0, 0))
            canvas_mask = Image.new("L", (ancho, alto), 0)
            offset = ((ancho - size[0]) // 2, (alto - size[1]) // 2)
            canvas_color.paste(color, offset)
            canvas_mask.paste(mask, offset)
            rgb_out.append(np.asarray(canvas_color, dtype=np.float32) / 255)
            alpha_out.append(np.asarray(canvas_mask, dtype=np.float32) / 255)
        return (torch.from_numpy(np.stack(rgb_out)), torch.from_numpy(np.stack(alpha_out)))


class AIHubDatasetPromptList:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompts": ("STRING", {"multiline": True, "default": "", "tooltip": "Un prompt por línea. Las líneas vacías y las que empiezan con # se ignoran."}),
                "archivo": ("STRING", {"default": "", "tooltip": "Opcional: ruta de un .txt con un prompt por línea. Sustituye al cuadro."}),
                "modo": (["Aleatorio", "En orden"], {"default": "Aleatorio"}),
                "semilla": ("INT", {"default": 0, "min": 0, "max": 2**31 - 1, "control_after_generate": True,
                                     "tooltip": "Aleatorio: la semilla decide. En orden: semilla mod nº de prompts; enlaza el índice de la fuente para que vayan a la par."}),
                "prefijo": ("STRING", {"default": "", "tooltip": "Texto fijo antes de cada prompt."}),
                "sufijo": ("STRING", {"default": "", "tooltip": "Texto fijo después de cada prompt."}),
            }
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("prompt", "info")
    FUNCTION = "pick"
    CATEGORY = CATEGORY

    @staticmethod
    def parse(text):
        return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]

    def pick(self, prompts, archivo, modo, semilla, prefijo, sufijo):
        if archivo.strip():
            path = Path(archivo.strip().strip('"'))
            if not path.is_file():
                raise ValueError("Archivo de prompts no existe.")
            prompts = path.read_text(encoding="utf-8-sig")
        options = self.parse(prompts)
        if not options:
            raise ValueError("Escribe al menos un prompt de fondo (una línea cada uno).")
        position = random.Random(semilla).randrange(len(options)) if modo == "Aleatorio" else semilla % len(options)
        text = " ".join(part for part in (prefijo.strip(), options[position], sufijo.strip()) if part)
        return (text, f"Prompt {position + 1} de {len(options)}")

    @classmethod
    def IS_CHANGED(cls, prompts, archivo, modo, semilla, prefijo, sufijo):
        if archivo.strip() and Path(archivo.strip().strip('"')).is_file():
            return str(Path(archivo.strip().strip('"')).stat().st_mtime_ns)
        return ""


class AIHubDatasetBackgroundSize:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "imagen": ("IMAGE",),
                "multiplo": ("INT", {"default": 16, "min": 8, "max": 64, "step": 8}),
                "lado_maximo": ("INT", {"default": 1536, "min": 256, "max": 4096, "step": 64,
                                         "tooltip": "El fondo se genera como máximo con este lado y se ajusta después."}),
            }
        }

    RETURN_TYPES = ("INT", "INT")
    RETURN_NAMES = ("ancho", "alto")
    FUNCTION = "size"
    CATEGORY = CATEGORY

    def size(self, imagen, multiplo, lado_maximo):
        height, width = imagen.shape[1:3]
        scale = min(1.0, lado_maximo / max(width, height))
        snap = lambda value: max(multiplo, round(value * scale / multiplo) * multiplo)
        return (snap(width), snap(height))


class AIHubDatasetBackground:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "imagen": ("IMAGE",),
                "opacidad": ("MASK",),
                "activar": ("BOOLEAN", {"default": True, "label_on": "Reponer fondo", "label_off": "Conservar"}),
                "contraer_borde": ("INT", {"default": 1, "min": 0, "max": 20, "tooltip": "Píxeles que se come el contorno del sujeto para evitar halos del fondo viejo."}),
                "suavizar_borde": ("INT", {"default": 1, "min": 0, "max": 20, "tooltip": "Radio de desenfoque del contorno."}),
            },
            "optional": {
                "fondo": ("IMAGE", {"lazy": True}),
                "nota": ("STRING", {"forceInput": True, "tooltip": "Prompt del fondo; sale vacío si el paso está apagado."}),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK", "STRING")
    RETURN_NAMES = ("imagen", "opacidad", "nota")
    FUNCTION = "composite"
    CATEGORY = CATEGORY

    def check_lazy_status(self, imagen, opacidad, activar, contraer_borde, suavizar_borde, fondo=None, nota=None):
        return ["fondo"] if activar and fondo is None else []

    def composite(self, imagen, opacidad, activar, contraer_borde, suavizar_borde, fondo=None, nota=None):
        if not activar:
            return (imagen, opacidad, "")
        if fondo is None:
            raise ValueError("Conecta el fondo generado.")
        height, width = imagen.shape[1:3]
        back = fondo.to(imagen)[..., :3]
        if back.shape[1:3] != (height, width):
            back = torch.nn.functional.interpolate(back.permute(0, 3, 1, 2), size=(height, width), mode="bicubic",
                                                    align_corners=False).permute(0, 2, 3, 1).clamp(0, 1)
        if back.shape[0] != imagen.shape[0]:
            back = back[:1].expand(imagen.shape[0], -1, -1, -1)
        matte = []
        for alpha in opacidad.to(imagen):
            picture = Image.fromarray(alpha.clamp(0, 1).mul(255).round().to(torch.uint8).cpu().numpy())
            if contraer_borde:
                picture = picture.filter(ImageFilter.MinFilter(2 * contraer_borde + 1))
            if suavizar_borde:
                picture = picture.filter(ImageFilter.GaussianBlur(suavizar_borde))
            matte.append(np.asarray(picture, dtype=np.float32) / 255)
        a = torch.from_numpy(np.stack(matte)).to(imagen).unsqueeze(-1)
        return (imagen[..., :3] * a + back * (1 - a), torch.ones_like(opacidad), nota or "")


class AIHubDatasetSave:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "imagen": ("IMAGE",),
                "opacidad": ("MASK",),
                "nombre": ("STRING", {"default": "imagen", "forceInput": True}),
                "subcarpeta": ("STRING", {"default": "datasets/preparadas", "tooltip": "Dentro de la carpeta output de ComfyUI."}),
                "fondo": ("STRING", {"default": "#FFFFFF", "tooltip": "Color #RRGGBB para las zonas vacías, o «transparente» para guardar PNG con alfa."}),
                "si_existe": (["Sobrescribir", "Numerar"], {"default": "Sobrescribir"}),
            },
            "optional": {"nota": ("STRING", {"forceInput": True, "tooltip": "Se guarda en los metadatos del PNG (p. ej. el prompt del fondo)."})},
        }

    RETURN_TYPES = ()
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = CATEGORY

    def save(self, imagen, opacidad, nombre, subcarpeta, fondo, si_existe, nota=None):
        import folder_paths

        color = fondo.strip().lower()
        transparent = color == "transparente"
        if not transparent and not re.fullmatch(r"#[0-9a-f]{6}", color):
            raise ValueError("Fondo debe ser #RRGGBB o transparente.")
        parts = [p for p in re.split(r"[\\/]+", subcarpeta.strip()) if p]
        if not parts or any(p in (".", "..") or ":" in p or any(c in p for c in '<>"|?*') for p in parts):
            raise ValueError("Subcarpeta debe ser una ruta relativa dentro de output.")
        name = re.sub(r'[<>:"/\\|?*]', "_", nombre).strip(" .") or "imagen"
        output = Path(folder_paths.get_output_directory()).resolve()
        destination = output.joinpath(*parts).resolve()
        if not destination.is_relative_to(output):
            raise ValueError("Subcarpeta debe quedarse dentro de output.")
        destination.mkdir(parents=True, exist_ok=True)
        metadata = PngInfo()
        if nota:
            metadata.add_text("aihub_fondo", nota)
        results = []
        for index, (rgb, alpha) in enumerate(zip(imagen, opacidad.to(imagen))):
            suffix = f"_{index + 1}" if imagen.shape[0] > 1 else ""
            pixels = rgb[..., :3].clamp(0, 1).mul(255).round().to(torch.uint8).cpu().numpy()
            matte = alpha.clamp(0, 1).mul(255).round().to(torch.uint8).cpu().numpy()
            if transparent:
                picture = Image.fromarray(np.dstack((pixels, matte)), "RGBA")
            else:
                base = Image.new("RGB", (pixels.shape[1], pixels.shape[0]), color)
                picture = Image.composite(Image.fromarray(pixels), base, Image.fromarray(matte))
            path = destination / f"{name}{suffix}.png"
            if si_existe == "Numerar":
                counter = 2
                while path.exists():
                    path = destination / f"{name}{suffix}_{counter}.png"
                    counter += 1
            picture.save(path, pnginfo=metadata, compress_level=4)
            results.append({"filename": path.name, "subfolder": destination.relative_to(output).as_posix(), "type": "output"})
        return {"ui": {"images": results}}


NODE_CLASS_MAPPINGS = {
    "AIHubDatasetSource": AIHubDatasetSource,
    "AIHubDatasetCutout": AIHubDatasetCutout,
    "AIHubDatasetFit": AIHubDatasetFit,
    "AIHubDatasetPromptList": AIHubDatasetPromptList,
    "AIHubDatasetBackgroundSize": AIHubDatasetBackgroundSize,
    "AIHubDatasetBackground": AIHubDatasetBackground,
    "AIHubDatasetSave": AIHubDatasetSave,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "AIHubDatasetSource": "Dataset · Fuente (imagen o carpeta)",
    "AIHubDatasetCutout": "Dataset · Quitar fondo",
    "AIHubDatasetFit": "Dataset · Ajustar medidas",
    "AIHubDatasetPromptList": "Dataset · Lista de prompts",
    "AIHubDatasetBackgroundSize": "Dataset · Tamaño del fondo",
    "AIHubDatasetBackground": "Dataset · Reponer fondo",
    "AIHubDatasetSave": "Dataset · Guardar PNG",
}
