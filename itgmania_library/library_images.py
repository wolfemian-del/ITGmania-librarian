"""The shared image layer (Proposal 0025, stage 3).

Pillow decodes and resizes; the UI layer turns the result into a Tk
image (ImageTk.PhotoImage). This module is Tk-free: it never imports
tkinter or ImageTk, so the decode, the resize, and the cache key are
testable headlessly, and the cache holds the PhotoImage the UI layer
constructs (through a callable the UI layer supplies) rather than the
PIL image, since Tk keeps its own copy of every PhotoImage.

The layer serves both the pack/series tree's banner detail strip and
the song page, so a JPEG banner displays on the song page with the
same code that serves the strip (the song page's PNG-only gap is
closed). Images are resized to their display size before being handed
to Tk, and are kept in a bounded LRU cache keyed by canonical path,
modification time, file size, and target box. Scaling is
contain/letterbox: never stretch, never crop, and never enlarge (a
small image stays small). Missing, unsupported, or corrupt files
return None and take the existing placeholder path; corrupt files are
caught by Pillow's exception set, not only the old TclError.

Tests: tests/test_library_images.py.
"""

from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

__all__ = [
    "decode_image",
    "resize_to_fit",
    "image_cache_key",
    "ImageCache",
]

# The cache budget: display-sized images, one strip image at a time
# (plus the song page's four), far under the 40-60 MB starting budget
# the proposal sizes from (Proposal 0025 §4). The largest pack banner
# decodes to 18.2 MB, so a single entry can be large; the budget is in
# bytes of decoded RGBA data, and the entry count is unbounded — the
# bytes are the binding constraint.
_DEFAULT_CACHE_BUDGET_BYTES = 64 * 1024 * 1024


def decode_image(path):
    """The image at `path` as a PIL image, or None.

    The image is converted to RGBA so the UI layer's PhotoImage has
    one pixel format whatever the file's mode (a paletted PNG, a
    grayscale JPEG, a BMP). None means there is nothing to show: the
    path is missing, the file is not an image Pillow recognises, or
    it is corrupt — caught by Pillow's exception set
    (UnidentifiedImageError, OSError, DecompressionBombError), not
    only the old TclError. A DecompressionBombWarning is a warning,
    not an error, so it does not stop the load.
    """
    if path is None:
        return None
    try:
        with Image.open(path) as image:
            image.load()
            return image.convert("RGBA")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return None


def resize_to_fit(image, max_width, max_height):
    """The image scaled to fit inside the box, or itself.

    Contain/letterbox scaling: the aspect ratio is preserved, so the
    image is never stretched and never cropped, and it is only ever
    shrunk — a small image is returned unchanged, never enlarged to
    fill the box (the song page's old fit rule, which subsampled only
    when wider than the cap).
    """
    if image.width <= max_width and image.height <= max_height:
        return image
    return ImageOps.contain(image, (max_width, max_height))


def image_cache_key(path, box):
    """The cache key for a file and a target box, or None.

    The key is the canonical path (so the same file reached by two
    spellings is one entry), the modification time, and the file size
    (so an edited file is a new entry), plus the target box (so the
    same file at two display sizes is two entries). None when the
    file cannot be stat'd — there is nothing to cache.
    """
    if path is None:
        return None
    try:
        resolved = Path(path).resolve()
        stat = resolved.stat()
    except OSError:
        return None
    return (str(resolved), stat.st_mtime_ns, stat.st_size, box)


class ImageCache:
    """A bounded LRU cache of display-sized Tk images.

    make_photo_image: the callable the UI layer supplies to turn a
        resized PIL image into a Tk image (ImageTk.PhotoImage). The
        cache never imports tkinter itself, so it stays Tk-free.
    budget_bytes: the total decoded RGBA bytes the cache holds; the
        least-recently-used entries are evicted when a new entry
        would exceed it. An entry larger than the whole budget is
        still cached alone (it is the image the UI is showing), and
        evicts everything else.

    get(path, box) returns the cached Tk image for the file at the
    target box, decoding and resizing it on a miss (through
    decode_image and resize_to_fit) and constructing the Tk image
    through make_photo_image. It returns None where there is nothing
    to show (a missing, unsupported, or corrupt file), and nothing is
    cached for that path. The caller keeps the returned image
    referenced while it is displayed — the strip's current image must
    stay referenced, and the cache is not a substitute for that.
    """

    def __init__(self, make_photo_image, budget_bytes=_DEFAULT_CACHE_BUDGET_BYTES):
        self._make_photo_image = make_photo_image
        self._budget_bytes = budget_bytes
        self._entries = OrderedDict()
        self._bytes = 0

    def get(self, path, box):
        """The Tk image for `path` at the target `box` (width, height).

        Decodes and resizes on a miss, synchronously — the path the
        song page takes, whose images are display-sized and small.
        The banner strip takes the off-thread path instead (peek, then
        a background decode, then put), so a large banner never blocks
        the UI thread.
        """
        key = image_cache_key(path, box)
        if key is None:
            return None
        entry = self._entries.get(key)
        if entry is not None:
            self._entries.move_to_end(key)
            return entry[0]
        image = decode_image(path)
        if image is None:
            return None
        return self.put(path, box, resize_to_fit(image, box[0], box[1]),
                        key)

    def peek(self, path, box):
        """The cached Tk image for `path` at `box`, or None.

        Never decodes: the strip's check before it submits a
        background decode, so a hit displays at once and a miss costs
        nothing on the UI thread.
        """
        key = image_cache_key(path, box)
        if key is None:
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        self._entries.move_to_end(key)
        return entry[0]

    def put(self, path, box, resized_image, key=None):
        """Cache the Tk image for an already-resized PIL image.

        The strip's background decode hands back a resized PIL image;
        put constructs the Tk image for it on the UI thread and stores
        it, so the cache holds the PhotoImage (not the PIL image).
        Returns the Tk image, or None when the file cannot be keyed.

        key is the cache key captured before the image was decoded
        (the strip's worker path): the file is re-keyed here, and
        when it changed in the meantime the pixels are for the old
        file, so they are discarded instead of being cached under
        the new file's key. None means key the file now (direct
        callers).
        """
        if key is None:
            key = image_cache_key(path, box)
            if key is None:
                return None
        elif key != image_cache_key(path, box):
            return None
        entry = self._entries.get(key)
        if entry is not None:
            self._entries.move_to_end(key)
            return entry[0]
        photo = self._make_photo_image(resized_image)
        size = resized_image.width * resized_image.height * 4
        self._entries[key] = (photo, size)
        self._bytes += size
        self._evict()
        return photo

    def _evict(self):
        """Drop the least-recently-used entries until within budget."""
        while self._bytes > self._budget_bytes and len(self._entries) > 1:
            _, (_, size) = self._entries.popitem(last=False)
            self._bytes -= size

    def __len__(self):
        return len(self._entries)
