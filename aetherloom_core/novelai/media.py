"""Source limits are separate from uploaded PNG and generated result limits."""
import math
from pathlib import Path

from PIL import Image, ImageOps

from .catalog import MAX_GENERATION_PIXELS


MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_SOURCE_PIXELS = 40_000_000
MAX_REFERENCE_BYTES = 384 * 1024 * 1024
MAX_VIBE_PIXELS = 4_194_304


def check_bytes(length):
    if length > MAX_SOURCE_BYTES:
        raise ValueError('NovelAI 单张原图超过 128 MiB，请先缩小文件')


def check_references(length):
    if length > MAX_REFERENCE_BYTES:
        raise ValueError('NovelAI 参考图原文件合计超过 384 MiB，请减少参考图')


def check_frame(image):
    if image.width * image.height > MAX_SOURCE_PIXELS or max(image.size) > 65535:
        raise ValueError('NovelAI 原图超过 4000 万像素或单边超过 65535 像素')
    if getattr(image, 'n_frames', 1) != 1:
        raise ValueError('请先导出需要使用的静态图像帧')


def read_source(path, *, dimensions_only=False):
    """Read original geometry before scaling so a mismatched mask never passes."""
    try:
        check_bytes(Path(path).stat().st_size)
        with Image.open(path) as source:
            check_frame(source)
            if source.format not in ('PNG', 'JPEG', 'WEBP', 'BMP'):
                raise ValueError('输入图像格式只支持 PNG、JPEG、WebP、BMP')
            if dimensions_only:
                return source.size[::-1] if source.getexif().get(274) in (5, 6, 7, 8) else source.size
            source.load()
            # Pillow returns an independent image even if no rotation was needed.
            return ImageOps.exif_transpose(source)
    except (OSError, Image.DecompressionBombError):
        raise ValueError('无法读取输入图像，请选择有效的本地图像文件') from None


def fit_upload(size, *, upscale=False):
    """Only unbounded inputs need a limit. Preserve aspect and never enlarge."""
    width, height = size
    pixels = MAX_GENERATION_PIXELS if upscale else MAX_VIBE_PIXELS
    scale = min(1, math.sqrt(pixels / (width * height)), 4096 / max(size))
    return max(1, int(width * scale)), max(1, int(height * scale))
