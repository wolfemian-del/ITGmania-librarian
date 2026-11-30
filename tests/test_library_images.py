"""Tests for the shared image layer (Proposal 0025, stage 3).

The decode and resize run against real Pillow (the layer is Tk-free,
so no display is needed); the cache's PhotoImage construction is a
Mock, so the cache tests never touch Tk. Test images are written with
Pillow into a temp dir, so no fixture files are needed.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from itgmania_library import library_images as images


def write_image(path, size=(100, 50), fmt="PNG", color=(200, 30, 30)):
    """Write a solid-colour image in the given format."""
    Image.new("RGB", size, color).save(path, format=fmt)
    return Path(path)


class DecodeImageTests(unittest.TestCase):
    def test_all_five_formats_decode(self):
        with tempfile.TemporaryDirectory() as directory:
            for fmt, suffix in (("PNG", ".png"), ("JPEG", ".jpg"),
                                ("JPEG", ".jpeg"), ("GIF", ".gif"),
                                ("BMP", ".bmp")):
                path = write_image(Path(directory) / f"img{suffix}",
                                   fmt=fmt)
                decoded = images.decode_image(path)
                self.assertIsNotNone(decoded, fmt)
                self.assertEqual(decoded.size, (100, 50))
                self.assertEqual(decoded.mode, "RGBA")

    def test_a_missing_file_returns_none(self):
        self.assertIsNone(images.decode_image("/nonexistent/nope.png"))

    def test_none_returns_none(self):
        self.assertIsNone(images.decode_image(None))

    def test_a_non_image_file_returns_none(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "text.png"
            path.write_text("this is not an image", encoding="utf-8")
            self.assertIsNone(images.decode_image(path))

    def test_a_corrupt_image_returns_none(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "img.png")
            # Truncate the file mid-stream: a valid header, a corrupt body.
            data = path.read_bytes()
            path.write_bytes(data[: len(data) // 2])
            self.assertIsNone(images.decode_image(path))

    def test_a_paletted_png_decodes_to_rgba(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pal.png"
            Image.new("P", (10, 10)).save(path, format="PNG")
            decoded = images.decode_image(path)
            self.assertIsNotNone(decoded)
            self.assertEqual(decoded.mode, "RGBA")


class ResizeToFitTests(unittest.TestCase):
    def test_a_wide_image_shrinks_to_fit_preserving_aspect(self):
        image = Image.new("RGB", (1000, 200))
        resized = images.resize_to_fit(image, 700, 700)
        self.assertEqual(resized.size, (700, 140))

    def test_a_tall_image_shrinks_to_fit(self):
        image = Image.new("RGB", (200, 1000))
        resized = images.resize_to_fit(image, 700, 700)
        self.assertEqual(resized.size, (140, 700))

    def test_a_small_image_is_never_enlarged(self):
        image = Image.new("RGB", (100, 50))
        resized = images.resize_to_fit(image, 700, 700)
        self.assertIs(resized, image)
        self.assertEqual(resized.size, (100, 50))

    def test_an_image_exactly_at_the_box_is_unchanged(self):
        image = Image.new("RGB", (700, 700))
        self.assertIs(images.resize_to_fit(image, 700, 700), image)


class ImageCacheKeyTests(unittest.TestCase):
    def test_the_same_file_and_box_give_the_same_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "img.png")
            self.assertEqual(images.image_cache_key(path, (700, 700)),
                             images.image_cache_key(path, (700, 700)))

    def test_a_different_box_gives_a_different_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "img.png")
            self.assertNotEqual(images.image_cache_key(path, (700, 700)),
                                images.image_cache_key(path, (220, 220)))

    def test_an_edited_file_gives_a_different_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "img.png")
            before = images.image_cache_key(path, (700, 700))
            time.sleep(0.01)
            write_image(path, size=(200, 100))
            after = images.image_cache_key(path, (700, 700))
            self.assertNotEqual(before, after)

    def test_a_missing_file_gives_no_key(self):
        self.assertIsNone(images.image_cache_key("/nonexistent/nope.png",
                                                 (700, 700)))

    def test_none_gives_no_key(self):
        self.assertIsNone(images.image_cache_key(None, (700, 700)))


class ImageCacheTests(unittest.TestCase):
    def _cache(self, budget=None):
        maker = Mock(side_effect=lambda image: f"photo-{image.size}")
        kwargs = {} if budget is None else {"budget_bytes": budget}
        return images.ImageCache(maker, **kwargs), maker

    def test_a_second_get_for_the_same_file_does_not_redecode(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "img.png")
            cache, maker = self._cache()
            first = cache.get(path, (700, 700))
            second = cache.get(path, (700, 700))
            self.assertEqual(first, second)
            self.assertEqual(maker.call_count, 1)

    def test_a_different_box_decodes_again(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "img.png")
            cache, maker = self._cache()
            cache.get(path, (700, 700))
            cache.get(path, (220, 220))
            self.assertEqual(maker.call_count, 2)

    def test_a_corrupt_file_returns_none_and_is_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.png"
            path.write_text("not an image", encoding="utf-8")
            cache, maker = self._cache()
            self.assertIsNone(cache.get(path, (700, 700)))
            self.assertIsNone(cache.get(path, (700, 700)))
            maker.assert_not_called()

    def test_the_budget_evicts_the_least_recently_used_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            first = write_image(Path(directory) / "first.png",
                                size=(100, 50))
            second = write_image(Path(directory) / "second.png",
                                 size=(100, 50))
            third = write_image(Path(directory) / "third.png",
                                size=(100, 50))
            # Each 100x50 RGBA entry is 20,000 bytes; a 40,000-byte
            # budget holds two.
            cache, maker = self._cache(budget=40000)
            cache.get(first, (700, 700))
            cache.get(second, (700, 700))
            cache.get(first, (700, 700))  # first is now most recent
            cache.get(third, (700, 700))  # evicts second, not first
            self.assertEqual(len(cache), 2)
            cache.get(second, (700, 700))  # a miss: second was evicted
            self.assertEqual(maker.call_count, 4)

    def test_an_entry_larger_than_the_budget_is_cached_alone(self):
        with tempfile.TemporaryDirectory() as directory:
            big = write_image(Path(directory) / "big.png",
                              size=(1000, 1000))
            small = write_image(Path(directory) / "small.png",
                                size=(10, 10))
            # The big entry is 4,000,000 bytes; the budget is smaller.
            cache, maker = self._cache(budget=1000)
            cache.get(small, (2000, 2000))
            cache.get(big, (2000, 2000))
            self.assertEqual(len(cache), 1)
            self.assertIsNotNone(cache.get(big, (2000, 2000)))
            self.assertEqual(maker.call_count, 2)

    def test_put_discards_pixels_for_a_file_replaced_after_the_key(self):
        # Greptile on library_images.py:175: put() re-keyed at put
        # time, so a banner replaced between the worker decode and
        # the UI put was cached under the new file's key. The key
        # captured before the decode is passed through, and put
        # discards the pixels when the file changed in the meantime.
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "img.png",
                               color=(200, 30, 30))
            cache, maker = self._cache()
            key = images.image_cache_key(path, (700, 700))
            red = Image.open(path).convert("RGBA")
            time.sleep(0.01)
            write_image(path, size=(200, 100), color=(30, 30, 200))
            self.assertIsNone(cache.put(path, (700, 700), red, key))
            self.assertIsNone(cache.peek(path, (700, 700)))
            # The blue file decodes fresh: the only photo made is
            # from blue pixels, never the discarded red ones.
            cache.get(path, (700, 700))
            self.assertEqual(maker.call_count, 1)
            self.assertEqual(
                maker.call_args[0][0].getpixel((0, 0)),
                (30, 30, 200, 255))


if __name__ == "__main__":
    unittest.main()
