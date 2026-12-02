"""Trace foreground pixel cells into closed, oriented sketch polygons.

Vertices use image coordinates (pixel corners, Y down). Positive rings are
islands, negative rings are holes. The analysis is independent of placement.
"""

from array import array
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cached_property
import heapq
import math
import re

from .image_decode import Raster, load_image


@dataclass(frozen=True)
class Analysis:
    # Each component contains one outer boundary followed by its holes.
    components: tuple
    preserve_corners: bool = True
    # Keep a reference to the existing raster, without copying its alpha plane.
    alpha_field: tuple = field(default=(), compare=False, repr=False)

    photo: bool = False

    @cached_property
    def _alpha_boundaries(self):
        raster, level = self.alpha_field
        references = {}
        # Work scales with selected boundaries, not empty image area. Budget
        # and cache belong to this mask/selection, independently of placement.
        candidates = []
        edges = 0
        for group in self.components:
            for ring in group:
                if len(ring) < 16 or any(x in (0, raster.width) or y in (0, raster.height) for x, y in ring):
                    continue
                count = sum(abs(x - u) + abs(y - v) for (x, y), (u, v) in zip(ring, ring[1:] + ring[:1]))
                if count > 250_000:
                    continue
                edges += count
                if edges > 250_000:
                    return {}
                candidates.append((ring, count))
        for ring, count in candidates:
            reference = _alpha_outline(raster, level, ring, count)
            if reference is not None:
                references[id(ring)] = reference
        return references

    def alpha_measurements(self, ring):
        """Ordered alpha crossings, including the correspondence to mask edges."""
        return self._alpha_boundaries.get(id(ring)) if self.alpha_field else None

    def primitive_reference(self, ring):
        """Raw mask ring, or its measured alpha-level outline when supported."""
        boundary = self.alpha_measurements(ring)
        return boundary.outline if boundary is not None else ring

    def ellipse_reference(self, ring):
        return self.primitive_reference(ring)


@dataclass(frozen=True)
class AlphaBoundary:
    outline: tuple
    # One crossing per original directed unit edge, in original walk order.
    # This permits a local arc to attach to unchanged legacy sketch vertices.
    crossings: tuple


@dataclass(frozen=True)
class TraceResult:
    rings: tuple
    paths: tuple = ()
    sx: float = 1.0
    sy: float = 1.0
    tolerance_mm: float = 0.0

    @cached_property
    def curve_count(self):
        return sum(map(len, self.paths or self.rings))

    @cached_property
    def type_counts(self):
        if not self.paths:
            return self.curve_count, 0, 0, 0
        from .trace_primitives import Arc, Circle, Ellipse, Line
        counts = Counter(type(curve) for path in self.paths for curve in path)
        return counts[Line], counts[Arc], counts[Circle], counts[Ellipse]


@dataclass(frozen=True)
class ArtworkDefaults:
    is_artwork: bool
    mode: str
    threshold: int


def artwork_defaults(raster):
    """Estimate the paper and ink on a bounded sample of the whole sheet."""
    if raster.has_alpha:
        return ArtworkDefaults(True, 'alpha', 128)
    width, height = raster.width, raster.height
    xs = range(0, width, max(1, (width + 159) // 160))
    ys = range(0, height, max(1, (height + 159) // 160))

    def pixel(x, y):
        offset = (y * width + x) * 4
        return raster.rgba[offset:offset + 3]

    border = [pixel(x, y) for x in xs for y in (0, height - 1)]
    border.extend(pixel(x, y) for y in ys for x in (0, width - 1))
    red, green, blue = (sorted(channel)[len(border) // 2] for channel in zip(*border))

    def is_paper(r, g, b):
        # Allow JPEG variation and small changes in the color of scanned paper.
        return max(abs(r - red), abs(g - green), abs(b - blue)) <= 12

    flat_edge = sum(is_paper(*rgb) for rgb in border) >= .78 * len(border)
    histogram = [0] * 256
    paper_samples = 0
    for y in ys:
        for x in xs:
            r, g, b = pixel(x, y)
            histogram[(54 * r + 183 * g + 19 * b + 128) // 256] += 1
            paper_samples += is_paper(r, g, b)
    flat_sheet = flat_edge and paper_samples >= .32 * len(xs) * len(ys)
    paper = (54 * red + 183 * green + 19 * blue + 128) // 256
    # Compare departures from the measured paper. This also handles light
    # markings on mid-gray paper and dark markings on a colored sheet.
    dark = sum((paper - i) * histogram[i] for i in range(max(0, paper - 5)))
    light = sum((i - paper) * histogram[i] for i in range(min(256, paper + 6), 256))
    light_ink = (paper < 128) if dark == light else light > dark
    if not flat_sheet:
        return ArtworkDefaults(False, 'light' if light_ink else 'dark', 128)
    # The median ink tone is insensitive to metallic gradients. Bias toward
    # paper to preserve antialiased fine lettering without including its noise.
    tones = (range(paper + 6, 256) if light_ink else range(paper - 6, -1, -1))
    count = sum(histogram[i] for i in tones)
    ink = 255 if light_ink else 0
    cumulative = 0
    for tone in tones:
        cumulative += histogram[tone]
        if cumulative * 2 >= count and count:
            ink = tone
            break
    threshold = round(paper + (ink - paper) / 3)
    if not light_ink:
        # Light ink uses ">" and dark ink uses "<=" on integer intensities.
        threshold = max(0, threshold - 1)
    return ArtworkDefaults(True, 'light' if light_ink else 'dark', threshold)


def artwork_mode(raster):
    return artwork_defaults(raster).mode


def is_artwork(raster):
    return artwork_defaults(raster).is_artwork


def artwork_threshold(raster):
    return artwork_defaults(raster).threshold


def ink_cutoff(base, coverage, light):
    """Map the center detent to the measured threshold, in either polarity."""
    position = (100 - coverage if light else coverage) / 50
    if position <= 1:
        return round(base * position)
    return round(base + (255 - base) * (position - 1))


def _binary_mask(raster, mode, threshold, invert):
    data = raster.rgba
    if mode == 'alpha':
        if not raster.has_alpha:
            raise ValueError('This image has no transparency.')
        table = bytes(int((value > 0 and value >= threshold) != invert) for value in range(256))
        return data[3::4].translate(table)
    if mode != 'luminance':
        raise ValueError('Unknown image trace mode.')
    # Compare visible brightness against white, including partial transparency.
    limit = threshold * 255
    return bytes(int(((54 * r + 183 * g + 19 * b + 128) // 256 * a +
                      255 * (255 - a) <= limit) != invert)
                 for r, g, b, a in zip(data[::4], data[1::4], data[2::4], data[3::4]))


def _walk(mask, visited, stride, index, direction, corner_budget):
    """Walk with foreground on the right, separating diagonal islands."""
    steps = (1, stride, -1, -stride)
    offsets = ((0, 0), (1, 0), (1, 1), (0, 1))
    start = index, direction
    corners = []
    while True:
        visited[index] |= 1 << direction
        ahead = index + steps[direction]
        diagonal = ahead + steps[(direction - 1) % 4]
        if not mask[ahead]:
            turn, next_index = 1, index
        elif mask[diagonal]:
            turn, next_index = -1, diagonal
        else:
            turn, next_index = 0, ahead
        if turn:
            if len(corners) >= corner_budget:
                raise ValueError('Image has too many edges. Try a smaller image.')
            y, x = divmod(index, stride)
            dx, dy = offsets[(direction + 1) % 4]
            corners.append((x - 1 + dx, y - 1 + dy))
        direction = (direction + turn) % 4
        index = next_index
        if (index, direction) == start:
            return corners


def _simple_rings(corners):
    # A one-pixel neck can make a walk visit a corner twice. Extract both
    # cycles there so Fusion never receives a self-touching polygon.
    path, seen = [], {}
    for vertex in (*corners, corners[0]):
        index = seen.get(vertex)
        if index is None:
            seen[vertex] = len(path)
            path.append(vertex)
        else:
            yield tuple(path[index:])
            for removed in path[index + 1:]:
                del seen[removed]
            del path[index + 1:]


def _area(ring):
    return sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(ring, ring[1:] + ring[:1])) / 2


def _contains(ring, x, y):
    # Input boundaries are axis-aligned. The sample is off the pixel grid.
    return sum(a[0] > x and (a[1] > y) != (b[1] > y)
               for a, b in zip(ring, ring[1:] + ring[:1])) % 2


def _group_rings(rings):
    islands, holes = [], []
    for ring in rings:
        area = _area(ring)
        if area > 0:
            xs, ys = zip(*ring)
            islands.append((area, (min(xs), min(ys), max(xs), max(ys)), [ring]))
        else:
            holes.append(ring)
    # Bucket island bounds at their own scale. A speck and a page-sized
    # outline each occupy at most four buckets, even in a very noisy scan.
    if not holes:
        return tuple(tuple(group) for _, _, group in islands)
    buckets = defaultdict(list)
    scales = set()
    for island in islands:
        left, top, right, bottom = island[1]
        scale = (max(bottom - top, right - left) - 1).bit_length()
        scales.add(scale)
        for row in range(top >> scale, ((bottom - 1) >> scale) + 1):
            for col in range(left >> scale, ((right - 1) >> scale) + 1):
                buckets[scale, col, row].append(island)
    for hole in holes:
        (x1, y1), (x2, y2) = hole[:2]
        # A quarter pixel to the right of any directed boundary is foreground.
        x = (x1 + x2) / 2 - .25 * ((y2 > y1) - (y2 < y1))
        y = (y1 + y2) / 2 + .25 * ((x2 > x1) - (x2 < x1))
        candidates = [island for scale in scales for island in
                      buckets.get((scale, int(x) >> scale, int(y) >> scale), ())]
        for _, (left, top, right, bottom), group in sorted(candidates, key=lambda item: item[0]):
            if left < x < right and top < y < bottom and _contains(group[0], x, y):
                group.append(hole)
                break
        else:
            raise ValueError('Could not resolve a hole in the image.')
    return tuple(tuple(group) for _, _, group in islands)


def _photo_color(r, g, b, alpha):
    # Compare brightness and two color differences independently. A brown
    # subject can have the same brightness as a green or gray background.
    if alpha != 255:
        r, g, b = (255 - (255 - value) * alpha // 255 for value in (r, g, b))
    return (r + 2 * g + b) // 32, (r - g + 2) // 4, (g - b + 2) // 4


def _photo_mask(raster, xs, ys, threshold):
    data = raster.rgba

    def color(x, y):
        i = 4 * (y * raster.width + x)
        return _photo_color(*data[i:i + 4])

    # The border is a sample of the scene behind the subject. Keep its
    # frequent colors rather than treating a single corner as representative.
    border = Counter(color(x, y) for x in xs for y in (ys[0], ys[-1]))
    border.update(color(x, y) for y in ys for x in (xs[0], xs[-1]))
    radius = 1 + 4 * (255 - threshold) / 255
    reach = int(radius)
    neighbors = [(i, j, k) for i in range(-reach, reach + 1)
                 for j in range(-reach, reach + 1) for k in range(-reach, reach + 1)
                 if i * i + j * j + k * k <= radius * radius]
    background = set()
    palette = border.most_common(96)
    min_count = min(palette[0][1], max(1, (len(xs) + len(ys)) // 600))
    for (light, rg, gb), count in palette:
        if count < min_count:
            break
        background.update((light + i, rg + j, gb + k) for i, j, k in neighbors)
    return bytes(color(x, y) not in background for y in ys for x in xs)


def _region_mask(raster, xs, ys, seed, threshold):
    """Grow from the pick using its color and contrast against nearby scenery."""
    width, height = len(xs), len(ys)
    stride = width + 1
    # Summed luminance lets a point near a branch be compared with its own
    # surroundings even when the illumination changes along the tree.
    sums = array('I', [0]) * (stride * (height + 1))
    colors = bytearray(width * height * 3)
    for row, y in enumerate(ys):
        total = 0
        for col, x in enumerate(xs):
            src = (y * raster.width + x) * 4
            r, g, b, a = raster.rgba[src:src + 4]
            if a != 255:
                r, g, b = (255 - (255 - v) * a // 255 for v in (r, g, b))
            index = row * width + col
            colors[3 * index] = r
            colors[3 * index + 1] = g
            colors[3 * index + 2] = b
            total += (r + 2 * g + b) // 4
            dest = (row + 1) * stride + col + 1
            sums[dest] = sums[dest - stride] + total

    def mean(x, y, radius):
        left, right = max(0, x - radius), min(width, x + radius + 1)
        top, bottom = max(0, y - radius), min(height, y + radius + 1)
        value = (sums[bottom * stride + right] - sums[top * stride + right]
                 - sums[bottom * stride + left] + sums[top * stride + left])
        return value / ((right - left) * (bottom - top))

    sx, sy = seed
    denoise = min(2, max(width, height) // 400)
    surround = max(3, max(width, height) // 24)
    light = mean(sx, sy, denoise)
    local_contrast = light - mean(sx, sy, surround)
    pick = 3 * (sy * width + sx)
    r, g, b = colors[pick:pick + 3]
    rg, gb = r - g, g - b
    # Discard weak contrast as a cue when the pick is deep inside a flat
    # subject. A clearly darker/lighter pick must stay on that side of its
    # local background to avoid flooding a similarly colored distant object.
    polarity = 0 if abs(local_contrast) <= 7 else math.copysign(1, local_contrast)
    reach = threshold / 255
    minimum_contrast = min(14, abs(local_contrast) * .45) * (1.45 - reach)
    brightness_range = 6 + 56 * reach
    color_range = 5 + 32 * reach
    mask = bytearray(width * height)
    visited = bytearray(len(mask))
    first = sy * width + sx
    pending = [first]
    visited[first] = 1
    while pending:
        index = pending.pop()
        y, x = divmod(index, width)
        value = mean(x, y, denoise)
        r, g, b = colors[3 * index:3 * index + 3]
        if (abs(value - light) > brightness_range or
                max(abs(r - g - rg), abs(g - b - gb)) > color_range):
            continue
        if polarity and polarity * (value - mean(x, y, surround)) < minimum_contrast:
            continue
        mask[index] = 1
        for neighbor in (index - width, index + width, index - 1 if x else -1,
                         index + 1 if x + 1 < width else -1):
            if 0 <= neighbor < len(mask) and not visited[neighbor]:
                visited[neighbor] = 1
                pending.append(neighbor)
    return mask


def _largest_photo_outline(mask, width, height):
    # Flood each connected foreground component by horizontal runs. Remember
    # only the winning seed, then follow its outer edge on the original mask.
    stride = width + 2
    padded = bytearray(stride * (height + 2))
    for y in range(height):
        offset = (y + 1) * stride + 1
        padded[offset:offset + width] = mask[y * width:(y + 1) * width]
    remaining = padded.copy()
    best_size, best_seed = 0, None
    seed = remaining.find(b'\x01')
    while seed >= 0:
        pending, size = [seed], 0
        while pending:
            index = pending.pop()
            if not remaining[index]:
                continue
            left = remaining.rfind(b'\x00', 0, index) + 1
            right = remaining.find(b'\x00', index)
            remaining[left:right] = bytes(right - left)
            size += right - left
            for shift in (-stride, stride):
                end = right + shift
                start = remaining.find(b'\x01', left + shift, end)
                while start >= 0:
                    pending.append(start)
                    gap = remaining.find(b'\x00', start, end)
                    if gap < 0:
                        break
                    start = remaining.find(b'\x01', gap, end)
        if size > best_size:
            best_size, best_seed = size, seed
        seed = remaining.find(b'\x01', seed + 1)
    if best_seed is None:
        return ()
    path = _walk(padded, bytearray(len(padded)), stride, best_seed, 3, 500_000)
    return max(_simple_rings(path), key=_area)


def _photo_silhouette(raster, threshold, seed):
    # Bound photo preview work even for a 16 MP source. Sample pixel centers
    # and map contour corners back to the original image's coordinate system.
    scale = min(1., 1024 / max(raster.width, raster.height))
    width, height = (max(1, round(length * scale)) for length in (raster.width, raster.height))
    xs = [int((x + .5) * raster.width / width) for x in range(width)]
    ys = [int((y + .5) * raster.height / height) for y in range(height)]
    if seed is None:
        mask = _photo_mask(raster, xs, ys, threshold)
        ring = _largest_photo_outline(mask, width, height)
        groups = ((ring,),) if ring else ()
    else:
        x, y = seed
        if not (0 <= x < raster.width and 0 <= y < raster.height):
            raise ValueError('Choose a point inside the image.')
        sample = int(x * width / raster.width), int(y * height / raster.height)
        mask = _region_mask(raster, xs, ys, sample, threshold)
        # Keep openings between branches. Suppress isolated holes created by
        # sensor noise at the sampling resolution.
        if 0 not in mask:
            return Analysis((), preserve_corners=False, photo=True)
        min_hole = max(3, round(sum(mask) * .001))
        groups = [(outer, *(hole for hole in holes if -_area(hole) >= min_hole))
                  for outer, *holes in _mask_components(mask, width, height)]

    def original_pixels(ring):
        return tuple((round(x * raster.width / width), round(y * raster.height / height))
                     for x, y in ring)

    return Analysis(tuple(tuple(map(original_pixels, group)) for group in groups),
                    preserve_corners=False, photo=True)


def _select_ink_group(groups, seed):
    if not groups:
        return ()
    if seed is None:
        return (max(groups, key=lambda group: sum(map(_area, group))),)
    # Test the original pixel cell before interpolating its threshold crossings.
    # This leaves picks in a counter (for example, the middle of O) empty.
    x, y = (int(value) + .5 for value in seed)
    for group in groups:
        if _contains(group[0], x, y) and not any(_contains(hole, x, y) for hole in group[1:]):
            return (group,)
    return ()


def _threshold_crossings(ring, width, height, data, stride, channel, level):
    """Walk measurements on dual-grid edges, in the mask boundary's order."""
    for (x, y), (end_x, end_y) in zip(ring, ring[1:] + ring[:1]):
        dx, dy = (end_x > x) - (end_x < x), (end_y > y) - (end_y < y)
        while (x, y) != (end_x, end_y):
            first = second = 0
            if dx:
                col = min(x, x + dx)
                py = y
                if 0 < y < height:
                    i = (y * width + col) * stride + channel
                    first, second = data[i - width * stride], data[i]
                    py = y - .5 + (level - first) / (second - first)
                point = (col + .5, py)
            else:
                row = min(y, y + dy)
                px = x
                if 0 < x < width:
                    i = (row * width + x) * stride + channel
                    first, second = data[i - stride], data[i]
                    px = x - .5 + (level - first) / (second - first)
                point = (px, row + .5)
            yield point, first, second
            x, y = x + dx, y + dy


def _append_crossing(points, point):
    if len(points) >= 2 and abs(_cross(points[-2], points[-1], point)) < 1e-10:
        points.pop()
    points.append(point)


def _crossing_outline(crossings):
    points = []
    for point, _, _ in crossings:
        _append_crossing(points, point)
    return tuple(points)


def _alpha_outline(raster, level, ring, count):
    width, data = raster.width, raster.rgba
    # Alternating quadrants around a grid vertex form a saddle. Its alpha
    # interpolation need not have the same connectivity as four-connected ink.
    for x, y in ring:
        i = 4 * (y * width + x) + 3
        nw, ne = data[i - 4*width - 4] > level, data[i - 4*width] > level
        sw, se = data[i - 4] > level, data[i] > level
        if nw == se and ne == sw and nw != ne:
            return None

    points, measurements, levels, sectors = [], [], set(), set()
    supported = 0
    crossings = _threshold_crossings(ring, width, raster.height, data, 4, 3, level)
    for index, (point, first, second) in enumerate(crossings):
        soft = False
        for value in (first, second):
            if 8 <= value <= 247:
                levels.add(value)
                soft = True
        if soft:
            supported += 1
            sectors.add(8 * index // count)
        measurements.append(point)
        _append_crossing(points, point)
    # A two-level translucent mask or a few stray pixels add no reliable edge
    # positions. Require several tones distributed around this particular ring.
    if len(levels) < 3 or supported < max(12, count // 3) or len(sectors) < 6:
        return None
    if len(points) < 3 or _area(points) * _area(ring) <= 0:
        return None
    return AlphaBoundary(tuple(points), tuple(measurements))


def _ink_boundaries(raster, threshold, invert, single_object=False, seed=None):
    """Place ink outlines at the threshold crossing between antialiased pixels."""
    data = raster.rgba
    light = bytes((54 * r + 183 * g + 19 * b + 128) // 256
                  for r, g, b in zip(data[::4], data[1::4], data[2::4]))
    if raster.has_alpha:
        light = bytes((value * a + 255 * (255 - a) + 254) // 255
                      for value, a in zip(light, data[3::4]))
    mask = light.translate(bytes(int((v <= threshold) != invert) for v in range(256)))
    width, height = raster.width, raster.height
    if single_object and 0 not in mask:
        return Analysis((), preserve_corners=False)
    groups = _mask_components(mask, width, height)
    if single_object:
        groups = _select_ink_group(groups, seed)

    def smooth(ring):
        crossings = _threshold_crossings(ring, width, height, light, 1, 0, threshold + .5)
        return _crossing_outline(crossings)

    edge_count = sum(abs(x - u) + abs(y - v) for group in groups for ring in group
                     for (x, y), (u, v) in zip(ring, ring[1:] + ring[:1]))
    if edge_count <= 500_000:
        groups = tuple(tuple(map(smooth, group)) for group in groups)
    return Analysis(groups, preserve_corners=False)


def analyze(raster, mode='alpha', threshold=128, invert=False, seed=None):
    if not isinstance(threshold, int) or not 0 <= threshold <= 255:
        raise ValueError('Threshold must be an integer from 0 to 255.')
    width, height = raster.width, raster.height
    if min(width, height) <= 0 or len(raster.rgba) != 4 * width * height:
        raise ValueError('Incomplete image data.')
    single_object = mode in ('ink_object', 'alpha_object')
    if single_object and seed is not None and not (0 <= seed[0] < width and 0 <= seed[1] < height):
        raise ValueError('Choose a point inside the image.')
    if mode in ('ink', 'ink_object'):
        return _ink_boundaries(raster, threshold, invert, single_object, seed)
    if mode == 'silhouette':
        return _photo_silhouette(raster, threshold, seed)
    binary = _binary_mask(raster, 'alpha' if mode == 'alpha_object' else mode, threshold, invert)
    groups = _mask_components(binary, width, height)
    if single_object:
        groups = _select_ink_group(groups, seed) if 0 in binary else ()
    # Alpha comparison includes its threshold and always excludes zero before
    # inversion. The half-step separates adjacent integer samples consistently.
    alpha_field = (raster, max(1, threshold) - .5) if mode in ('alpha', 'alpha_object') else ()
    return Analysis(groups, alpha_field=alpha_field)


def _mask_components(binary, width, height):
    stride = width + 2
    padded = bytearray(stride * (height + 2))
    visited = bytearray(len(padded))
    rings = []
    corners = 0
    for y in range(height):
        offset = (y + 1) * stride + 1
        padded[offset:offset + width] = binary[y * width:(y + 1) * width]
    # Every boundary includes a vertical edge at an end of a horizontal run.
    # finditer skips solid interiors in C even on a large fully opaque image.
    for run in re.finditer(b'\x01+', padded):
        for index, direction in ((run.start(), 3), (run.end() - 1, 1)):
            if not visited[index] & (1 << direction):
                path = _walk(padded, visited, stride, index, direction, 500_000 - corners)
                corners += len(path)
                rings.extend(_simple_rings(path))
    return _group_rings(rings)


def _cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


class _Vertices:
    """Static point index; removed vertices are marked inactive in the links."""

    def __init__(self, points):
        self.axes = [sorted((p[axis], i) for i, p in enumerate(points)) for axis in (0, 1)]
        self.points = points

    def occupied_triangle(self, left, middle, right, following):
        a, b, c = (self.points[i] for i in (left, middle, right))
        ranges = []
        for axis, entries in enumerate(self.axes):
            coords = a[axis], b[axis], c[axis]
            begin = bisect_left(entries, (min(coords), -1))
            end = bisect_right(entries, (max(coords), len(self.points)))
            ranges.append((end - begin, begin, end, axis))
        _, begin, end, axis = min(ranges)
        for k in range(begin, end):
            i = self.axes[axis][k][1]
            if i in (left, middle, right) or following[i] < 0:
                continue
            p = self.points[i]
            if not all(min(a[j], b[j], c[j]) <= p[j] <= max(a[j], b[j], c[j]) for j in (0, 1)):
                continue
            sides = _cross(a, b, p), _cross(b, c, p), _cross(c, a, p)
            if min(sides) >= 0 or max(sides) <= 0:
                return True
        return False


def _photo_vertices(ring, sx, sy, tolerance):
    # A shortest path through the original vertices. Each permitted shortcut
    # follows the original boundary order and stays inside its physical error
    # corridor. A bounded window keeps noisy megapixel outlines interactive.
    n = len(ring)
    points = tuple((x * sx, y * sy) for x, y in (*ring, ring[0]))
    extrema = {min(range(n), key=lambda i: sign * points[i][axis])
               for axis in (0, 1) for sign in (-1, 1)}
    limit = tolerance * tolerance

    def chord_error(i, j):
        ax, ay = points[i]
        bx, by = points[j]
        dx, dy = bx - ax, by - ay
        span = dx * dx + dy * dy
        if not span:
            return math.inf
        total = 0.
        for k in range(i + 1, j):
            x, y = points[k]
            x, y = x - ax, y - ay
            projection = (x * dx + y * dy) / span
            if projection <= 0:
                squared = x * x + y * y
            elif projection >= 1:
                squared = (x - dx) ** 2 + (y - dy) ** 2
            else:
                squared = (x * dy - y * dx) ** 2 / span
            if squared > limit:
                return math.inf
            total += squared
        return total

    cost = [(n + 1, math.inf)] * (n + 1)
    cost[0] = (0, 0.)
    previous = [0] * (n + 1)
    for i in range(n):
        count, error = cost[i]
        for j in range(i + 1, min(n, i + 40) + 1):
            if count + 1 <= cost[j][0]:
                squared_error = chord_error(i, j)
                if math.isfinite(squared_error):
                    candidate = (count + 1, error + squared_error)
                    if candidate < cost[j]:
                        cost[j], previous[j] = candidate, i
            if j in extrema:
                break
    keep = set()
    j = n
    while j:
        j = previous[j]
        keep.add(j)
    return keep


def _simplify(rings, sx, sy, tolerance, preserve_corners, targets=None):
    # Remove one vertex at a time. An empty swept triangle preserves the
    # topology of all rings, including small holes and nearby islands.
    points = [p for ring in rings for p in ring]
    physical = [(x * sx, y * sy) for x, y in points]
    spatial = _Vertices(points)
    previous, following, original_next, sizes, owners, locked = [], [], [], [], [], []
    queue = []
    offset = 0
    for owner, ring in enumerate(rings):
        n = len(ring)
        sizes.append(n)
        for j, p in enumerate(ring):
            before, after = ring[j - 1], ring[(j + 1) % n]
            # Long horizontal/vertical runs meeting at a corner are artwork
            # corners. Stair-step joins adjacent to one-pixel runs can move.
            locked.append(n <= 4 or (targets is not None and j in targets[owner])
                          or (preserve_corners and math.dist(before, p) >= 2
                              and math.dist(after, p) >= 2))
            previous.append(offset + (j - 1) % n)
            following.append(offset + (j + 1) % n)
            owners.append(owner)
        offset += n
    original_next.extend(following)
    limit = tolerance ** 2

    def enqueue(i):
        if locked[i] or sizes[owners[i]] <= 3:
            return
        left, right = previous[i], following[i]
        ax, ay = physical[left]
        bx, by = physical[right]
        dx, dy = bx - ax, by - ay
        span = dx * dx + dy * dy
        if not span:
            return
        deviation = 0
        # Always measure against the original chain to bound cumulative error.
        j = original_next[left]
        while j != right:
            px, py = physical[j][0] - ax, physical[j][1] - ay
            t = max(0, min(1, (px * dx + py * dy) / span))
            deviation = max(deviation, (px - t * dx) ** 2 + (py - t * dy) ** 2)
            if deviation > limit:
                return
            j = original_next[j]
        heapq.heappush(queue, (deviation, i, left, right))

    for i in range(len(points)):
        enqueue(i)
    while queue:
        _, i, left, right = heapq.heappop(queue)
        if previous[i] != left or following[i] != right or sizes[owners[i]] <= 3:
            continue
        if spatial.occupied_triangle(left, i, right, following):
            continue
        following[i] = -1
        following[left], previous[right] = right, left
        sizes[owners[i]] -= 1
        enqueue(left)
        enqueue(right)

    result, offset = [], 0
    for ring in rings:
        result.append(tuple(p for j, p in enumerate(ring, offset) if following[j] >= 0))
        offset += len(ring)
    return tuple(result)


def trace(analysis, mm_per_px_x, mm_per_px_y, tolerance_mm, min_area_mm2):
    if not all(map(math.isfinite, (mm_per_px_x, mm_per_px_y, tolerance_mm, min_area_mm2))):
        raise ValueError('Image trace settings must be finite.')
    if min(mm_per_px_x, mm_per_px_y) <= 0 or min(tolerance_mm, min_area_mm2) < 0:
        raise ValueError('Image size must be positive and trace settings must be non-negative.')
    pixel_area = mm_per_px_x * mm_per_px_y
    rings = tuple(r for group in analysis.components
                  if sum(map(_area, group)) * pixel_area >= min_area_mm2 for r in group)
    if tolerance_mm > 0 and any(len(r) > 4 for r in rings):
        if analysis.photo and sum(map(len, rings)) <= 12_000:
            targets = [_photo_vertices(r, mm_per_px_x, mm_per_px_y, tolerance_mm)
                       if len(r) > 4 else set(range(len(r))) for r in rings]
            # Test the whole proposed path by removing only unselected points
            # through empty triangles. Intermediate chains may exceed the final
            # tolerance; emit the candidate only when every shortcut succeeds.
            candidate = _simplify(rings, mm_per_px_x, mm_per_px_y, math.inf, False, targets)
            if all(len(r) == len(t) for r, t in zip(candidate, targets)):
                return TraceResult(candidate)
        rings = _simplify(rings, mm_per_px_x, mm_per_px_y, tolerance_mm, analysis.preserve_corners)
    return TraceResult(rings)
