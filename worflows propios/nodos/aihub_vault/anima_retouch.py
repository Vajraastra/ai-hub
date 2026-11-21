"""Require a saved, localized mask before running the optional Anima retouch."""

import torch


class AIHubAnimaRetouchMask:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "mask": ("MASK",),
                "crop_info": ("PIXAROMA_CROP_INFO",),
            },
        }

    RETURN_TYPES = ("MASK",)
    FUNCTION = "validate"
    CATEGORY = "AI Hub/Anima"

    def validate(self, mask, crop_info):
        # Stitch uses the original-size mask. Its empty/full crop modes fall
        # back to the entire rectangle, so validate both resolutions.
        try:
            original = crop_info["mask"]
            x, y = crop_info["x"], crop_info["y"]
            w, h = crop_info["w"], crop_info["h"]
            region = original[..., y:y + h, x:x + w]
        except (KeyError, TypeError, IndexError) as exc:
            raise ValueError("Conecta la máscara y los datos del mismo editor de retoque.") from exc

        for candidate in (mask, region):
            if (not isinstance(candidate, torch.Tensor) or candidate.ndim != 3
                    or not candidate.numel() or not torch.isfinite(candidate).all()):
                raise ValueError("La máscara de retoque es inválida. Abre el editor y vuelve a guardarla.")

            painted = candidate > 0.5
            if not painted.any():
                raise ValueError(
                    "Abre el editor de retoque, carga una imagen terminada, "
                    "pinta una zona y pulsa Save."
                )
            if painted.all():
                raise ValueError(
                    "La máscara ocupa todo el recorte. Pinta una zona más pequeña "
                    "o aumenta el margen del editor."
                )

        return (mask,)
