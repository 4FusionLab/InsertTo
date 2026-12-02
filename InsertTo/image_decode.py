"""Decode the first PNG/JPEG frame using the host system's image codecs."""

import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys


@dataclass(frozen=True)
class Raster:
    width: int
    height: int
    rgba: bytes
    has_alpha: bool


_JPEG_START_OF_FRAME = frozenset((0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                                 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF))


def _dimensions(stream, extension):
    if extension == '.png':
        header = stream.read(24)
        if len(header) == 24 and header[:16] == b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR':
            return struct.unpack('>II', header[16:])
    elif stream.read(2) == b'\xff\xd8':
        while stream.read(1) == b'\xff':
            marker = stream.read(1)
            while marker == b'\xff':
                marker = stream.read(1)
            length = stream.read(2)
            if len(length) != 2 or marker in (b'\xda', b'\xd9'):
                break
            size = int.from_bytes(length, 'big')
            if size < 2:
                break
            if marker and marker[0] in _JPEG_START_OF_FRAME:
                frame = stream.read(5)
                if len(frame) == 5:
                    height, width = struct.unpack('>HH', frame[1:])
                    return width, height
                break
            stream.seek(size - 2, os.SEEK_CUR)
    raise ValueError('The selected file is not a valid PNG or JPEG image.')


def _mac_rgba(path, width, height):
    # Core Graphics uses lazy decoding and manages indexed, grayscale and CMYK input.
    cg = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
    ptr, size = ctypes.c_void_p, ctypes.c_size_t

    class Rect(ctypes.Structure):
        _fields_ = [(name, ctypes.c_double) for name in ('x', 'y', 'width', 'height')]

    def bind(name, result, *arguments):
        function = getattr(cg, name)
        function.restype, function.argtypes = result, arguments
        return function

    releases = []

    def own(value, release):
        if not value:
            raise ValueError('macOS could not decode the selected image.')
        releases.append((bind(release, None, ptr), value))
        return value

    try:
        provider = own(bind('CGDataProviderCreateWithFilename', ptr, ctypes.c_char_p)(
            os.fsencode(path)), 'CGDataProviderRelease')
        codec = 'PNG' if path.suffix.lower() == '.png' else 'JPEG'
        create = bind('CGImageCreateWith' + codec + 'DataProvider', ptr, ptr, ptr,
                      ctypes.c_bool, ctypes.c_int)
        image = own(create(provider, None, False, 0), 'CGImageRelease')
        if (bind('CGImageGetWidth', size, ptr)(image),
                bind('CGImageGetHeight', size, ptr)(image)) != (width, height):
            raise ValueError('Image dimensions changed during decoding.')
        color_space = own(bind('CGColorSpaceCreateDeviceRGB', ptr)(), 'CGColorSpaceRelease')
        pixels = bytearray(width * height * 4)
        buf = (ctypes.c_ubyte * len(pixels)).from_buffer(pixels)
        # kCGBitmapByteOrder32Big | kCGImageAlphaPremultipliedLast => RGBA bytes.
        context = own(bind('CGBitmapContextCreate', ptr, ptr, size, size, size, size, ptr,
                           ctypes.c_uint)(buf, width, height, 8, 4 * width, color_space,
                                          0x4001), 'CGContextRelease')
        bind('CGContextDrawImage', None, ptr, Rect, ptr)(context, Rect(0, 0, width, height), image)
        for i, alpha in enumerate(pixels[3::4]):
            if 0 < alpha < 255:
                for j in range(4 * i, 4 * i + 3):
                    pixels[j] = min(255, (pixels[j] * 255 + alpha // 2) // alpha)
        return bytes(pixels)
    finally:
        for release, value in reversed(releases):
            release(value)


_WINDOWS_DECODE = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
$file = [IO.File]::OpenRead($env:INSERTTO_IMAGE_PATH)
try {
    $decoder = [Windows.Media.Imaging.BitmapDecoder]::Create($file, 'PreservePixelFormat', 'OnLoad')
    $frame = $decoder.Frames[0]
    $bitmap = New-Object Windows.Media.Imaging.FormatConvertedBitmap
    $bitmap.BeginInit()
    $bitmap.Source = $frame
    $bitmap.DestinationFormat = [Windows.Media.PixelFormats]::Bgra32
    $bitmap.EndInit()
    $stride = 4 * $bitmap.PixelWidth
    $pixels = New-Object byte[] ($stride * $bitmap.PixelHeight)
    $bitmap.CopyPixels($pixels, $stride, 0)
    [Console]::OpenStandardOutput().Write($pixels, 0, $pixels.Length)
} finally { $file.Dispose() }
"""


def _windows_rgba(path):
    command = Path(os.environ['SystemRoot'], 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    result = subprocess.run([str(command), '-NoProfile', '-NonInteractive', '-Command', _WINDOWS_DECODE],
                            env=dict(os.environ, INSERTTO_IMAGE_PATH=str(path)),
                            capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    data = bytearray(result.stdout)
    data[0::4], data[2::4] = data[2::4], data[0::4]
    return bytes(data)


def _offline_rgba(path):
    # Fusion supports macOS/Windows. Also support ordinary Linux CI runners.
    try:
        from PIL import Image
    except ImportError:
        converter = shutil.which('magick') or shutil.which('convert')
        if not converter:
            raise ValueError('Install Pillow or ImageMagick to decode images on Linux.')
        return subprocess.run([converter, str(path) + '[0]', '-colorspace', 'sRGB', '-alpha',
                               'on', '-depth', '8', 'rgba:-'], check=True, capture_output=True).stdout
    with Image.open(path) as image:
        return image.convert('RGBA').tobytes()


def load_image(path):
    path = Path(path).resolve()
    extension = path.suffix.lower()
    if extension not in ('.png', '.jpeg', '.jpg'):
        raise ValueError('Select a PNG or JPEG file.')
    with path.open('rb') as stream:
        width, height = _dimensions(stream, extension)
    if min(width, height) <= 0 or width * height > 16_777_216:
        raise ValueError('Trace Image supports images up to 16 megapixels.')
    try:
        if sys.platform == 'darwin':
            pixels = _mac_rgba(path, width, height)
        elif sys.platform == 'win32':
            pixels = _windows_rgba(path)
        else:
            pixels = _offline_rgba(path)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError('Could not decode the selected image.') from error
    if len(pixels) != width * height * 4:
        raise ValueError('Incomplete image data.')
    return Raster(width, height, pixels, extension == '.png' and min(pixels[3::4]) < 255)
