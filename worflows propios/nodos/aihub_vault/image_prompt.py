"""Editable text from an explicitly requested image analysis.

This node deliberately has no image/model input or output-node side effect. Its
buttons enqueue separate analysis prompts, then keep the reviewed text here.
"""
class AIHubImagePrompt:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"text": ("STRING", {
            "default": "", "multiline": True,
            "tooltip": "Resultado editable. Describir/etiquetar es manual; Usar en prompt lo copia al positivo.",
        })}}

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("texto",)
    FUNCTION = "keep_text"
    CATEGORY = "AI Hub/Anima"
    DESCRIPTION = "Describe una imagen guardada o extrae tags sólo al pulsar sus botones. Revisa el texto antes de usarlo en el prompt. No exige referencias para generar."

    def keep_text(self, text):
        return (text,)

NODE_CLASS_MAPPINGS = {"AIHubImagePrompt": AIHubImagePrompt}
NODE_DISPLAY_NAME_MAPPINGS = {"AIHubImagePrompt": "Imagen → prompt editable (AI Hub)"}
