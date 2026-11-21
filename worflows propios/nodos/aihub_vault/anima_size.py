"""Size the img2img composition before VAE encoding."""

import nodes
from comfy_extras.nodes_post_processing import ImageScaleToTotalPixels


PROPORTIONAL = "Proporcional (~1 MP)"
EXACT = "Exacto (recorte centrado)"


class AIHubAnimaImg2ImgSize:
    @classmethod
    def INPUT_TYPES(cls):
        bounds = {"min": 16, "max": nodes.MAX_RESOLUTION, "step": 16}
        return {
            "required": {
                "image": ("IMAGE",),
                "format": ([PROPORTIONAL, EXACT], {
                    "tooltip": "Proporcional conserva el encuadre. Exacto recorta al centro si cambia la relación de aspecto.",
                }),
                "width": ("INT", {**bounds, "default": 832, "tooltip": "Ancho en píxeles en modo Exacto."}),
                "height": ("INT", {**bounds, "default": 1248, "tooltip": "Alto en píxeles en modo Exacto."}),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "resize"
    CATEGORY = "AI Hub/Anima"

    def resize(self, image, format, width, height):
        if format == PROPORTIONAL:
            return (ImageScaleToTotalPixels.execute(image, "lanczos", 1.0, 16)[0],)

        if format != EXACT:
            raise ValueError("Elige Proporcional o Exacto para el tamaño de img2img.")
        if any(size < 16 or size > nodes.MAX_RESOLUTION or size % 16 for size in (width, height)):
            raise ValueError("El ancho y el alto de img2img deben ser múltiplos de 16 dentro del rango permitido.")
        return nodes.ImageScale().upscale(image, "lanczos", width, height, "center")
