"""Fit an image and its foreground mask inside an exact dataset canvas."""

import re

import numpy as np
import torch
from PIL import Image


class AIHubDatasetCanvas:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE",),
                "source_mask": ("MASK", {"tooltip": "Máscara de Cargar imagen: blanco indica transparencia."}),
                "quitar_fondo": ("BOOLEAN", {"default": True, "label_on": "BiRefNet", "label_off": "Conservar"}),
                "ancho": ("INT", {"default": 832, "min": 16, "max": 4096}),
                "alto": ("INT", {"default": 1248, "min": 16, "max": 4096}),
                "margen": ("INT", {"default": 0, "min": 0, "max": 45, "tooltip": "Porcentaje reservado a cada lado del lienzo."}),
                "fondo": ("STRING", {"default": "#FFFFFF", "tooltip": "Color #RRGGBB o transparente para guardar PNG con alfa."}),
            },
            "optional": {"foreground": ("MASK", {"lazy": True})},
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("imagen",)
    FUNCTION = "prepare"
    CATEGORY = "AI Hub/Dataset"

    def check_lazy_status(self, quitar_fondo, foreground=None, **kwargs):
        if quitar_fondo and foreground is None:
            return ["foreground"]
        return []

    def prepare(self, image, source_mask, quitar_fondo, ancho, alto, margen, fondo, foreground=None):
        background = fondo.strip().lower()
        if background != "transparente" and not re.fullmatch(r"#[0-9a-f]{6}", background):
            raise ValueError("Fondo debe ser #RRGGBB o transparente.")
        if quitar_fondo and foreground is None:
            raise ValueError("Conecta la máscara de primer plano de BiRefNet.")

        height, width = image.shape[1:3]
        available_width = ancho - 2 * round(ancho * margen / 100)
        available_height = alto - 2 * round(alto * margen / 100)
        scale = min(available_width / width, available_height / height)
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        offset = ((ancho - size[0]) // 2, (alto - size[1]) // 2)

        # LoadImage returns an empty 64×64 mask when the file has no alpha.
        if source_mask.shape[-2:] == (height, width):
            alpha = 1 - source_mask.to(image)
        else:
            alpha = torch.ones_like(image[..., 0])
        if quitar_fondo:
            alpha = alpha * foreground.to(image)

        rgba = torch.cat((image[..., :3], alpha.unsqueeze(-1)), dim=-1)
        pixels = rgba.clamp(0, 1).mul(255).round().to(torch.uint8).cpu().numpy()
        results = []
        for frame in pixels:
            fitted = Image.fromarray(frame).resize(size, Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0) if background == "transparente" else background)
            canvas.alpha_composite(fitted, dest=offset)
            if background != "transparente":
                canvas = canvas.convert("RGB")
            results.append(np.asarray(canvas, dtype=np.float32) / 255)
        return (torch.from_numpy(np.stack(results)),)
