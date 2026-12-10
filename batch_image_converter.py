#!/usr/bin/env python3
"""Conversor masivo de imagenes: cambia formato y tamano en lote."""

import argparse
import os
import sys
import tempfile
from collections import Counter, namedtuple
from pathlib import Path

try:
    from PIL import Image, ImageColor, ImageOps
except ImportError:
    sys.exit("Falta Pillow. Instalalo con: python -m pip install -r requirements.txt")

__version__ = "1.0.0"

INPUT_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
# Nombre en la CLI -> (formato de Pillow, extension de salida)
OUTPUT_FORMATS = {
    "webp": ("WEBP", ".webp"),
    "jpg": ("JPEG", ".jpg"),
    "png": ("PNG", ".png"),
}
CONVERSION_ERRORS = (OSError, ValueError, SyntaxError, Image.DecompressionBombError)

Options = namedtuple(
    "Options",
    "format quality lossless max_width max_height scale background keep_metadata",
)
Options.__new__.__defaults__ = ("webp", 80, False, None, None, None, "white", False)

Stats = namedtuple("Stats", "converted skipped errors bytes_before bytes_after")


def human_size(num_bytes):
    """Devuelve un tamano legible (1536 -> '1.5 KB')."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def find_images(source, recursive=False, exclude_dir=None):
    """Lista ordenada de imagenes en source, sin enlaces ni la carpeta de salida."""
    if source.is_file():
        return [source] if source.suffix.lower() in INPUT_EXTENSIONS else []

    excluded = exclude_dir.resolve() if exclude_dir else None
    # Si la salida es el propio origen no hay subcarpeta que excluir.
    if excluded == source.resolve():
        excluded = None

    images = []
    for root, dirs, files in os.walk(source):
        root = Path(root)
        if recursive:
            dirs[:] = sorted(d for d in dirs if (root / d).resolve() != excluded)
        else:
            dirs[:] = []
        for name in files:
            path = root / name
            if path.suffix.lower() in INPUT_EXTENSIONS and not path.is_symlink():
                images.append(path)
    return sorted(images)


def plan_outputs(images, base, output_dir, extension):
    """Asigna a cada imagen un destino unico, conservando las subcarpetas.

    Si foto.png y foto.jpg acabarian en el mismo archivo, se guardan como
    foto_png.webp y foto_jpg.webp.
    """
    def key(path):
        # Windows y macOS no distinguen mayusculas en los nombres.
        return str(path).lower()

    wanted = [output_dir / img.relative_to(base).with_suffix(extension) for img in images]
    counts = Counter(key(path) for path in wanted)
    used = {name for name, count in counts.items() if count == 1}

    plan = []
    for image, target in zip(images, wanted):
        if counts[key(target)] > 1:
            stem = f"{image.stem}_{image.suffix[1:].lower()}"
            target = target.with_name(stem + extension)
            number = 2
            while key(target) in used:
                target = target.with_name(f"{stem}_{number}{extension}")
                number += 1
            used.add(key(target))
        plan.append((image, target))
    return plan


def target_size(size, max_width=None, max_height=None, scale=None):
    """Calcula el nuevo tamano manteniendo la proporcion y sin ampliar nunca."""
    width, height = size
    ratio = min(
        1.0,
        scale / 100 if scale else 1.0,
        max_width / width if max_width else 1.0,
        max_height / height if max_height else 1.0,
    )
    return max(1, round(width * ratio)), max(1, round(height * ratio))


def normalize_mode(image):
    """Convierte cualquier modo de color a RGB o RGBA de 8 bits."""
    if image.mode == "F":
        raise ValueError("imagenes en coma flotante no soportadas")
    if image.mode.startswith("I"):
        # 16 bits: convert() recortaria los valores, asi que se escalan antes.
        image = image.convert("I").point(lambda value: value * (1 / 256)).convert("L")
    has_alpha = "A" in image.getbands() or "a" in image.getbands()
    if has_alpha or "transparency" in image.info:
        return image.convert("RGBA")
    return image.convert("RGB")


def flatten(image, background):
    """Sustituye la transparencia por un color de fondo."""
    if image.mode != "RGBA":
        return image
    canvas = Image.new("RGB", image.size, ImageColor.getrgb(background)[:3])
    canvas.paste(image, mask=image.getchannel("A"))
    return canvas


def save_atomically(image, target, pillow_format, params):
    """Guarda en un temporal y lo renombra: nunca deja un destino a medias."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=".tmp_", suffix=target.suffix, dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            image.save(stream, pillow_format, **params)
        if os.name == "posix":
            # mkstemp crea el archivo solo para el propietario; aplica el umask normal.
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(temp_name, 0o666 & ~umask)
        os.replace(temp_name, target)
    except BaseException:
        if os.path.exists(temp_name):
            os.remove(temp_name)
        raise


def convert_image(source, target, options):
    """Convierte una imagen. Devuelve (tamano original, tamano final) en pixeles."""
    pillow_format = OUTPUT_FORMATS[options.format][0]
    with Image.open(source) as opened:
        # Los JPEG de algunos moviles son MPO (varios fotogramas): vale el primero.
        if opened.format != "MPO" and getattr(opened, "n_frames", 1) > 1:
            raise ValueError("imagen animada o con varias paginas, no soportada")
        # Aplica la orientacion EXIF para que no se pierda al quitar metadatos.
        image = ImageOps.exif_transpose(opened)

    original_size = image.size
    original_mode = image.mode
    exif = image.info.get("exif")
    icc_profile = image.info.get("icc_profile")

    image = normalize_mode(image)
    new_size = target_size(
        image.size, options.max_width, options.max_height, options.scale
    )
    if new_size != image.size:
        image = image.resize(new_size, Image.LANCZOS)
    if options.format == "jpg":
        image = flatten(image, options.background)

    # Pillow copia a veces datos de info (comentarios, etc.) al guardar.
    image.info = {}
    params = {}
    # El perfil de color no identifica a nadie y afecta a como se ve la imagen,
    # pero solo es valido si la original ya era RGB (no CMYK ni grises).
    if icc_profile and original_mode in ("RGB", "RGBA", "P"):
        params["icc_profile"] = icc_profile
    if options.keep_metadata and exif:
        params["exif"] = exif
    if options.format == "webp":
        params.update(quality=options.quality, lossless=options.lossless, method=4)
    elif options.format == "jpg":
        params.update(quality=options.quality, optimize=True, progressive=True)
    else:
        params.update(optimize=True)

    save_atomically(image, target, pillow_format, params)
    return original_size, new_size


def run(source, output_dir, options, recursive=False, overwrite=False,
        dry_run=False, log=print):
    """Convierte todas las imagenes de source y devuelve un Stats."""
    images = find_images(source, recursive, output_dir)
    base = source.parent if source.is_file() else source
    plan = plan_outputs(images, base, output_dir, OUTPUT_FORMATS[options.format][1])
    source_paths = {image.resolve() for image in images}

    converted = skipped = errors = bytes_before = bytes_after = 0
    for image, target in plan:
        name = image.relative_to(base)
        if target.resolve() in source_paths:
            log(f"[error] {name}: el destino sobrescribiria una imagen original")
            errors += 1
            continue
        if target.exists() and not overwrite:
            log(f"[omitido] {name}: ya existe {target.name}")
            skipped += 1
            continue
        if dry_run:
            log(f"[simulacion] {name} -> {target}")
            converted += 1
            continue
        try:
            before = image.stat().st_size
            old_size, new_size = convert_image(image, target, options)
            after = target.stat().st_size
        except CONVERSION_ERRORS as error:
            log(f"[error] {name}: {error}")
            errors += 1
            continue
        converted += 1
        bytes_before += before
        bytes_after += after
        resized = ""
        if old_size != new_size:
            resized = f", {old_size[0]}x{old_size[1]} -> {new_size[0]}x{new_size[1]}"
        log(f"[ok] {name} -> {target.name} "
            f"({human_size(before)} -> {human_size(after)}{resized})")
    return Stats(converted, skipped, errors, bytes_before, bytes_after)


def format_summary(stats, dry_run=False):
    label = "Resumen (simulacion)" if dry_run else "Resumen"
    text = (f"{label}: {stats.converted} convertidas, {stats.skipped} omitidas, "
            f"{stats.errors} errores.")
    if stats.bytes_before:
        change = (stats.bytes_after - stats.bytes_before) / stats.bytes_before * 100
        text += (f" {human_size(stats.bytes_before)} -> "
                 f"{human_size(stats.bytes_after)} ({change:+.1f}%).")
    return text


def int_in_range(minimum, maximum=None):
    def parse(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"'{text}' no es un numero entero")
        if value < minimum or (maximum is not None and value > maximum):
            limit = f"entre {minimum} y {maximum}" if maximum else f"mayor o igual que {minimum}"
            raise argparse.ArgumentTypeError(f"debe ser {limit}")
        return value
    return parse


def color(text):
    try:
        ImageColor.getrgb(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"color no valido: '{text}'")
    return text


def build_parser():
    parser = argparse.ArgumentParser(
        prog="batch_image_converter",
        description="Convierte y redimensiona imagenes en lote. Nunca modifica las originales.",
    )
    parser.add_argument("source", type=Path, metavar="ORIGEN",
                        help="carpeta con imagenes, o una sola imagen")
    parser.add_argument("-o", "--output", type=Path, metavar="CARPETA",
                        help="carpeta de salida (por defecto: 'converted' junto a las imagenes)")
    parser.add_argument("-f", "--format", choices=sorted(OUTPUT_FORMATS), default="webp",
                        help="formato de salida (por defecto: webp)")
    parser.add_argument("-q", "--quality", type=int_in_range(1, 100), default=80, metavar="N",
                        help="calidad de 1 a 100 para webp y jpg (por defecto: 80)")
    parser.add_argument("--lossless", action="store_true",
                        help="compresion sin perdida (solo webp)")
    parser.add_argument("--max-width", type=int_in_range(1), metavar="PX",
                        help="ancho maximo; mantiene la proporcion")
    parser.add_argument("--max-height", type=int_in_range(1), metavar="PX",
                        help="alto maximo; mantiene la proporcion")
    parser.add_argument("--scale", type=int_in_range(1, 100), metavar="PORCENTAJE",
                        help="reduce al porcentaje indicado (1-100)")
    parser.add_argument("--background", type=color, default="white", metavar="COLOR",
                        help="fondo para la transparencia al pasar a jpg (por defecto: white)")
    parser.add_argument("-r", "--recursive", action="store_true",
                        help="incluye las subcarpetas")
    parser.add_argument("--keep-metadata", action="store_true",
                        help="conserva los datos EXIF (por defecto se eliminan)")
    parser.add_argument("--overwrite", action="store_true",
                        help="reemplaza los archivos de salida que ya existan")
    parser.add_argument("-n", "--dry-run", action="store_true",
                        help="muestra lo que haria sin escribir nada")
    parser.add_argument("--quiet", action="store_true", help="solo muestra el resumen final")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.lossless and args.format != "webp":
        parser.error("--lossless solo funciona con --format webp")
    if not args.source.exists():
        parser.error(f"no existe: {args.source}")
    if args.source.is_file() and args.source.suffix.lower() not in INPUT_EXTENSIONS:
        parser.error(f"formato de entrada no soportado: {args.source.name}")

    base = args.source.parent if args.source.is_file() else args.source
    output_dir = args.output or base / "converted"
    if output_dir.exists() and not output_dir.is_dir():
        parser.error(f"la salida no es una carpeta: {output_dir}")

    options = Options(
        args.format, args.quality, args.lossless, args.max_width, args.max_height,
        args.scale, args.background, args.keep_metadata,
    )
    log = (lambda message: None) if args.quiet else print
    stats = run(args.source, output_dir, options, args.recursive,
                args.overwrite, args.dry_run, log)
    print(format_summary(stats, args.dry_run))
    return 1 if stats.errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
