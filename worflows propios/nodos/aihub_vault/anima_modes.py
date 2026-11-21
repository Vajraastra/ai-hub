"""Select Anima model, initial latent and denoise as one compatible route."""
import math

MODES = ("txt2img", "img2img", "SnapRef", "img2img + SnapRef")


class AIHubAnimaMode:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model_base": ("MODEL",),
                "mode": (list(MODES), {"default": "txt2img"}),
                "denoise_img2img": ("FLOAT", {
                    "default": 0.30, "min": 0.0, "max": 1.0, "step": 0.01,
                    "tooltip": "Intensidad de img2img. Texto → imagen y SnapRef usan 1.0.",
                }),
            },
            "optional": {
                "model_reference": ("MODEL", {"lazy": True}),
                "latent_img2img": ("LATENT", {"lazy": True}),
                "latent_reference": ("LATENT", {"lazy": True}),
                "txt2img_latent": ("LATENT", {"lazy": True}),
            },
        }

    RETURN_TYPES = ("MODEL", "LATENT", "FLOAT")
    RETURN_NAMES = ("model", "latent", "denoise")
    FUNCTION = "select"
    CATEGORY = "AI Hub/Anima"
    DESCRIPTION = (
        "Texto → imagen parte de ruido sin referencia; img2img parte de su dibujo; "
        "SnapRef parte de ruido usando sus referencias. Modelo, latent y denoise "
        "se seleccionan juntos."
    )

    @staticmethod
    def _requirements(mode):
        if mode not in MODES:
            raise ValueError("Modo Anima no reconocido: " + str(mode))
        latent_name = {
            "txt2img": "txt2img_latent",
            "img2img": "latent_img2img",
            "SnapRef": "latent_reference",
            "img2img + SnapRef": "latent_img2img",
        }[mode]
        return mode in ("SnapRef", "img2img + SnapRef"), latent_name

    def check_lazy_status(self, model_base, mode, denoise_img2img,
                          model_reference=None, latent_img2img=None,
                          latent_reference=None, txt2img_latent=None):
        reference, latent_name = self._requirements(mode)
        missing = []
        if reference and model_reference is None:
            missing.append("model_reference")
        values = {"latent_img2img": latent_img2img,
                  "latent_reference": latent_reference,
                  "txt2img_latent": txt2img_latent}
        if values[latent_name] is None:
            missing.append(latent_name)
        return missing

    def select(self, model_base, mode, denoise_img2img,
               model_reference=None, latent_img2img=None, latent_reference=None,
               txt2img_latent=None):
        reference, latent_name = self._requirements(mode)
        if isinstance(denoise_img2img, bool) or not isinstance(denoise_img2img, (int, float)):
            raise ValueError("Denoise debe ser un número entre 0 y 1.")
        value = float(denoise_img2img)
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError("Denoise debe ser un número entre 0 y 1.")
        model = model_reference if reference else model_base
        latent = {"latent_img2img": latent_img2img,
                  "latent_reference": latent_reference,
                  "txt2img_latent": txt2img_latent}[latent_name]
        if model is None:
            raise ValueError("Conecta el modelo requerido por el modo seleccionado.")
        if latent is None:
            raise ValueError("Conecta el latent requerido por el modo seleccionado: " + latent_name)
        return model, latent, 1.0 if mode in ("txt2img", "SnapRef") else value


class AIHubAnimaOptions:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "pose": ("BOOLEAN", {
                    "default": False,
                    "label_on": "Pose activa",
                    "label_off": "Pose desactivada",
                    "tooltip": "Usa la guía PNG de maniquí sombreado o esqueleto OpenPose, también con SnapRef.",
                }),
                "task": (["generate", "retouch"], {
                    "default": "generate",
                    "tooltip": "Genera una imagen o retoca la zona enmascarada de un PNG guardado.",
                }),
            },
        }

    RETURN_TYPES = ("BOOLEAN",)
    RETURN_NAMES = ("pose",)
    FUNCTION = "options"
    CATEGORY = "AI Hub/Anima"

    def options(self, pose, task):
        return (bool(pose) and task == "generate",)


class AIHubAnimaPose:
    _UNCONNECTED = object()

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "pose": ("BOOLEAN", {"forceInput": True}),
                "model_base": ("MODEL",),
                "filename_prefix": ("STRING", {"default": "propios/anima-modular/personaje"}),
            },
            "optional": {"model_with_pose": ("MODEL", {"lazy": True})},
        }

    RETURN_TYPES = ("MODEL", "STRING")
    RETURN_NAMES = ("modelo", "prefijo PNG")
    FUNCTION = "select"
    CATEGORY = "AI Hub/Anima"

    def check_lazy_status(self, model_base, pose, filename_prefix, model_with_pose=_UNCONNECTED):
        # ComfyUI passes None for a connected lazy input it has not executed yet.
        return ["model_with_pose"] if pose and model_with_pose is None else []

    def select(self, model_base, pose, filename_prefix, model_with_pose=None):
        if not pose:
            return model_base, filename_prefix + "-sin-pose"
        if model_with_pose is None:
            raise ValueError("Pose activa sin control conectado. Carga la guía PNG y comprueba el parche y la conexión del grupo Pose.")
        return model_with_pose, filename_prefix + "-con-pose"


NODE_CLASS_MAPPINGS = {
    "AIHubAnimaMode": AIHubAnimaMode,
    "AIHubAnimaOptions": AIHubAnimaOptions,
    "AIHubAnimaPose": AIHubAnimaPose,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "AIHubAnimaMode": "Anima · modo y denoise (AI Hub)",
    "AIHubAnimaOptions": "Anima · módulos opcionales (AI Hub)",
    "AIHubAnimaPose": "Anima · aplicar pose y nombrar salida (AI Hub)",
}
