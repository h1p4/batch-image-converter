# batch-image-converter

Conversor masivo de imágenes para la terminal: pasa carpetas enteras a **WebP, JPG o PNG** y, si quieres, las redimensiona en la misma pasada. Las imágenes originales nunca se modifican.

## Características

- Entrada: PNG, JPG, WebP, BMP, GIF y TIFF. Salida: WebP (por defecto), JPG o PNG.
- Redimensionado con `--max-width`, `--max-height` o `--scale`, manteniendo la proporción y sin ampliar nunca.
- Elimina los metadatos EXIF (ubicación GPS, modelo de cámara...) salvo que uses `--keep-metadata`. La orientación de la foto se aplica antes, así que no sale girada.
- Conserva la transparencia en WebP y PNG; en JPG la rellena con el color de `--background`.
- Con `-r` recorre las subcarpetas y replica su estructura en la salida.
- Si `foto.png` y `foto.jpg` chocan, se guardan como `foto_png.webp` y `foto_jpg.webp`.
- Un archivo dañado no detiene el lote: se informa y se sigue con el resto.

## Instalación

Requiere Python 3.8 o superior y [Pillow](https://python-pillow.org/).

```bash
git clone https://github.com/h1p4/batch-image-converter.git
cd batch-image-converter
python -m pip install -r requirements.txt
python batch_image_converter.py --help
```

## Uso

```bash
python batch_image_converter.py ORIGEN [opciones]
```

`ORIGEN` puede ser una carpeta o una sola imagen.

| Opción | Descripción |
| --- | --- |
| `-o`, `--output CARPETA` | Carpeta de salida (por defecto, `converted` junto a las imágenes) |
| `-f`, `--format` | `webp` (por defecto), `jpg` o `png` |
| `-q`, `--quality N` | Calidad de 1 a 100 para WebP y JPG (por defecto, 80) |
| `--lossless` | Compresión sin pérdida (solo WebP) |
| `--max-width PX`, `--max-height PX` | Tamaño máximo en píxeles |
| `--scale PORCENTAJE` | Reduce al porcentaje indicado (1-100) |
| `--background COLOR` | Fondo para la transparencia al pasar a JPG (por defecto, `white`) |
| `-r`, `--recursive` | Incluye las subcarpetas |
| `--keep-metadata` | Conserva los datos EXIF |
| `--overwrite` | Reemplaza los archivos de salida que ya existan |
| `-n`, `--dry-run` | Muestra lo que haría sin escribir nada |
| `--quiet` | Solo muestra el resumen final |
| `--version` | Muestra la versión |

### Ejemplos

Pasar una carpeta a WebP con un ancho máximo de 1600 píxeles:

```bash
python batch_image_converter.py ./fotos --max-width 1600
```

Ver antes qué archivos se crearían, incluyendo subcarpetas:

```bash
python batch_image_converter.py ./fotos -r -o ./web --dry-run
```

Convertir logos con transparencia a JPG sobre fondo gris:

```bash
python batch_image_converter.py ./logos -f jpg -q 90 --background "#eeeeee"
```

Reducir una sola imagen a la mitad:

```bash
python batch_image_converter.py portada.png --scale 50
```

### Códigos de salida

- `0`: todo correcto.
- `1`: terminó, pero alguna imagen dio error.
- `2`: argumentos no válidos.

## Limitaciones

- Las imágenes animadas y los TIFF de varias páginas se rechazan con un aviso, para no perder fotogramas en silencio.
- La salida es siempre de 8 bits por canal, en RGB o RGBA.

## Tests

Los tests generan sus propias imágenes en directorios temporales; no tocan tus carpetas ni la red:

```bash
python -m unittest discover -s tests -v
```

## Licencia

[MIT](LICENSE)
