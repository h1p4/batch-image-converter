import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import batch_image_converter as bic  # noqa: E402

ORIENTATION = 0x0112
CAMERA_MODEL = 0x0110


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "in"
        self.source.mkdir()
        self.output = self.root / "out"

    def make(self, name, size=(40, 20), mode="RGB", color="red", **save_args):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new(mode, size, color).save(path, **save_args)
        return path

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = bic.main([str(arg) for arg in args])
            except SystemExit as error:
                code = error.code
        return code, out.getvalue(), err.getvalue()

    def outputs(self):
        if not self.output.exists():
            return []
        return sorted(p.relative_to(self.output).as_posix()
                      for p in self.output.rglob("*") if p.is_file())


class TargetSizeTests(unittest.TestCase):
    def test_keeps_ratio(self):
        self.assertEqual(bic.target_size((400, 200), max_width=100), (100, 50))
        self.assertEqual(bic.target_size((400, 200), max_height=50), (100, 50))
        self.assertEqual(bic.target_size((400, 200), scale=25), (100, 50))

    def test_most_restrictive_limit_wins(self):
        self.assertEqual(bic.target_size((400, 200), 300, 50, 90), (100, 50))

    def test_never_upscales_nor_reaches_zero(self):
        self.assertEqual(bic.target_size((40, 20), max_width=1000), (40, 20))
        self.assertEqual(bic.target_size((1000, 1), max_width=10), (10, 1))


class ConversionTests(TempDirTestCase):
    def convert(self, path, **options):
        options = bic.Options(**options)
        target = self.output / ("result" + bic.OUTPUT_FORMATS[options.format][1])
        bic.convert_image(path, target, options)
        result = Image.open(target)
        self.addCleanup(result.close)
        return result

    def test_every_output_format(self):
        path = self.make("a.png")
        for name, (pillow_format, _) in bic.OUTPUT_FORMATS.items():
            with self.subTest(name):
                result = self.convert(path, format=name)
                self.assertEqual((result.format, result.size), (pillow_format, (40, 20)))

    def test_lossless_webp_keeps_transparency(self):
        path = self.make("a.png", mode="RGBA", color=(10, 200, 30, 128))
        result = self.convert(path, lossless=True)
        self.assertEqual(result.convert("RGBA").getpixel((5, 5)), (10, 200, 30, 128))

    def test_jpg_uses_background_for_transparency(self):
        path = self.make("a.png", mode="RGBA", color=(0, 0, 0, 0))
        red, green, blue = self.convert(path, format="jpg", background="#0000ff").getpixel((5, 5))
        self.assertLess(max(red, green), 10)
        self.assertGreater(blue, 245)

    def test_palette_transparency_is_kept(self):
        path = self.make("a.gif", mode="P", color=0, transparency=0)
        result = self.convert(path, format="png")
        self.assertEqual(result.getpixel((5, 5))[3], 0)

    def test_16_bit_gray_is_scaled_not_clipped(self):
        path = self.make("a.png", mode="I;16", color=32768)
        self.assertEqual(self.convert(path, format="png").getpixel((5, 5)), (128, 128, 128))

    def test_cmyk_input(self):
        path = self.make("a.jpg", mode="CMYK", color=(0, 0, 0, 0))
        self.assertEqual(self.convert(path, format="png").getpixel((5, 5)), (255, 255, 255))

    def test_exif_orientation_applied_and_metadata_removed(self):
        exif = Image.Exif()
        exif[ORIENTATION] = 6
        exif[CAMERA_MODEL] = "TestCam"
        path = self.make("a.jpg", exif=exif, comment=b"private note")
        for name in bic.OUTPUT_FORMATS:
            with self.subTest(name):
                result = self.convert(path, format=name)
                self.assertEqual(result.size, (20, 40))
                self.assertEqual(dict(result.getexif()), {})
                self.assertNotIn("comment", result.info)

    def test_keep_metadata_does_not_rotate_twice(self):
        exif = Image.Exif()
        exif[ORIENTATION] = 6
        exif[CAMERA_MODEL] = "TestCam"
        path = self.make("a.jpg", exif=exif)
        result = self.convert(path, keep_metadata=True)
        self.assertEqual(result.getexif().get(CAMERA_MODEL), "TestCam")
        self.assertIn(result.getexif().get(ORIENTATION), (None, 1))

    def test_animation_is_rejected(self):
        path = self.source / "a.gif"
        frames = [Image.new("RGB", (10, 10), name) for name in ("red", "blue")]
        frames[0].save(path, save_all=True, append_images=frames[1:])
        with self.assertRaises(ValueError):
            self.convert(path)

    def test_failed_save_leaves_no_files(self):
        self.output.mkdir()
        with self.assertRaises(Exception):
            bic.save_atomically(Image.new("RGBA", (5, 5)), self.output / "a.jpg", "JPEG", {})
        self.assertEqual(self.outputs(), [])


class CliTests(TempDirTestCase):
    def test_batch_with_resize(self):
        original = self.make("a.png", size=(400, 200)).read_bytes()
        self.make("B.JPG")
        (self.source / "notes.txt").write_text("x")
        code, out, _ = self.cli(self.source, "-o", self.output, "--max-width", 100)
        self.assertEqual(code, 0)
        self.assertEqual(self.outputs(), ["B.webp", "a.webp"])
        self.assertIn("2 convertidas", out)
        with Image.open(self.output / "a.webp") as image:
            self.assertEqual(image.size, (100, 50))
        self.assertEqual((self.source / "a.png").read_bytes(), original)

    def test_recursive_keeps_structure(self):
        self.make("a.png")
        self.make("sub/b.png")
        self.cli(self.source, "-o", self.output)
        self.assertEqual(self.outputs(), ["a.webp"])
        self.cli(self.source, "-o", self.output, "-r")
        self.assertEqual(self.outputs(), ["a.webp", "sub/b.webp"])

    def test_default_output_is_not_reprocessed(self):
        self.make("a.png")
        self.cli(self.source, "-r")
        code, out, _ = self.cli(self.source, "-r")
        self.assertEqual(code, 0)
        self.assertIn("0 convertidas, 1 omitidas", out)
        self.assertEqual([p.name for p in (self.source / "converted").iterdir()], ["a.webp"])

    def test_same_stem_does_not_collide(self):
        self.make("a.png")
        self.make("a.jpg")
        self.make("a_png.bmp")
        self.cli(self.source, "-o", self.output)
        self.assertEqual(self.outputs(), ["a_jpg.webp", "a_png.webp", "a_png_2.webp"])

    def test_existing_output_needs_overwrite(self):
        self.make("a.png")
        self.output.mkdir()
        existing = self.output / "a.webp"
        existing.write_bytes(b"old")
        self.cli(self.source, "-o", self.output)
        self.assertEqual(existing.read_bytes(), b"old")
        self.cli(self.source, "-o", self.output, "--overwrite")
        self.assertNotEqual(existing.read_bytes(), b"old")

    def test_never_overwrites_originals(self):
        path = self.make("a.png")
        before = path.read_bytes()
        code, out, _ = self.cli(self.source, "-o", self.source, "-f", "png",
                                "--scale", 50, "--overwrite")
        self.assertEqual(code, 1)
        self.assertIn("original", out)
        self.assertEqual(path.read_bytes(), before)

    def test_dry_run_writes_nothing(self):
        self.make("a.png")
        code, out, _ = self.cli(self.source, "-o", self.output, "-n")
        self.assertEqual(code, 0)
        self.assertIn("simulacion", out)
        self.assertFalse(self.output.exists())

    def test_corrupt_file_does_not_stop_the_batch(self):
        (self.source / "a.png").write_bytes(b"not an image")
        self.make("b.png")
        code, out, _ = self.cli(self.source, "-o", self.output)
        self.assertEqual(code, 1)
        self.assertIn("1 convertidas, 0 omitidas, 1 errores", out)
        self.assertEqual(self.outputs(), ["b.webp"])

    def test_single_file(self):
        path = self.make("a.png")
        self.make("b.png")
        self.assertEqual(self.cli(path, "-o", self.output, "-f", "jpg")[0], 0)
        self.assertEqual(self.outputs(), ["a.jpg"])

    def test_invalid_arguments(self):
        self.make("a.png")
        for args in (["--quality", 0], ["--scale", 101], ["--max-width", "x"],
                     ["--background", "nocolor"], ["--lossless", "-f", "jpg"]):
            with self.subTest(args):
                self.assertEqual(self.cli(self.source, *args)[0], 2)
        self.assertEqual(self.cli(self.root / "missing")[0], 2)


if __name__ == "__main__":
    unittest.main()
