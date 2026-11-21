"""Shared limits for generated canvases and saved project formats."""


def validate_dimensions(width, height):
    if (type(width) is not int or type(height) is not int
            or min(width, height) < 128 or max(width, height) > 2048
            or width % 16 or height % 16 or width * height > 3_145_728):
        raise ValueError("Usa dimensiones múltiplo de 16, de 128 a 2048 y hasta 3 megapíxeles")
