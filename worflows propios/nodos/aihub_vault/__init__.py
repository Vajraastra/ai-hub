"""Independent ComfyUI nodes for Model Vault and Anima mode selection."""
from pathlib import Path
import folder_paths
from .vault_stack import AIHubVaultLoraStack, register_routes
from .anima_modes import NODE_CLASS_MAPPINGS as MODE_NODES
from .anima_modes import NODE_DISPLAY_NAME_MAPPINGS as MODE_NAMES
from .anima_size import AIHubAnimaImg2ImgSize
from .anima_retouch import AIHubAnimaRetouchMask
from .image_prompt import NODE_CLASS_MAPPINGS as IMAGE_PROMPT_NODES
from .image_prompt import NODE_DISPLAY_NAME_MAPPINGS as IMAGE_PROMPT_NAMES
from .wd_tagger import NODE_CLASS_MAPPINGS as TAGGER_NODES
from .wd_tagger import NODE_DISPLAY_NAME_MAPPINGS as TAGGER_NAMES

from .dataset_caption import NODE_CLASS_MAPPINGS as DATASET_NODES
from .dataset_caption import NODE_DISPLAY_NAME_MAPPINGS as DATASET_NAMES
from .dataset_canvas import AIHubDatasetCanvas

_reference_weights = Path(__file__).resolve().parent.parent / "terceros" / "snapref" / "weights"
if _reference_weights.is_dir():
    folder_paths.add_model_folder_path("loras", str(_reference_weights))

NODE_CLASS_MAPPINGS = {"AIHubVaultLoraStack": AIHubVaultLoraStack, "AIHubAnimaImg2ImgSize": AIHubAnimaImg2ImgSize, "AIHubAnimaRetouchMask": AIHubAnimaRetouchMask, **MODE_NODES, **IMAGE_PROMPT_NODES, **TAGGER_NODES, **DATASET_NODES}
NODE_DISPLAY_NAME_MAPPINGS = {"AIHubVaultLoraStack": "Model Vault · LoRA Stack", "AIHubAnimaImg2ImgSize": "Anima · Tamaño img2img", "AIHubAnimaRetouchMask": "Anima · Comprobar máscara de retoque", **MODE_NAMES, **IMAGE_PROMPT_NAMES, **TAGGER_NAMES, **DATASET_NAMES}
WEB_DIRECTORY = "./web"

NODE_CLASS_MAPPINGS["AIHubDatasetCanvas"] = AIHubDatasetCanvas
NODE_DISPLAY_NAME_MAPPINGS["AIHubDatasetCanvas"] = "Dataset · Ajustar lienzo"

from .dataset_prepare import NODE_CLASS_MAPPINGS as PREPARE_NODES
from .dataset_prepare import NODE_DISPLAY_NAME_MAPPINGS as PREPARE_NAMES
NODE_CLASS_MAPPINGS.update(PREPARE_NODES)
NODE_DISPLAY_NAME_MAPPINGS.update(PREPARE_NAMES)

register_routes()

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
