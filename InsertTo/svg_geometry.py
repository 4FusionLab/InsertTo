"""SVG viewport sizing and placement in sketch coordinates (millimetres, Y up)."""

import copy
from dataclasses import dataclass, field
import math
import re
import xml.etree.ElementTree as ET


SVG = 'http://www.w3.org/2000/svg'
ET.register_namespace('', SVG)
ET.register_namespace('xlink', 'http://www.w3.org/1999/xlink')
MM_PER_PX = 25.4 / 96.0
_UNITS = {
    '': MM_PER_PX, 'px': MM_PER_PX, 'mm': 1.0, 'cm': 10.0, 'q': 0.25,
    'in': 25.4, 'pt': 25.4 / 72.0, 'pc': 25.4 / 6.0,
}
_NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
_LENGTH = re.compile(rf'({_NUMBER})([a-zA-Z]*|%)')
_ANCHORS = {
    'top-left': (0, 1), 'top-center': (.5, 1), 'top-right': (1, 1),
    'center-left': (0, .5), 'center': (.5, .5), 'center-right': (1, .5),
    'bottom-left': (0, 0), 'bottom-center': (.5, 0), 'bottom-right': (1, 0),
}


@dataclass(frozen=True)
class SvgDocument:
    root: ET.Element
    width_mm: float
    height_mm: float
    view_box: tuple
    # Native user coordinates -> original viewport in CSS pixels.
    viewport_transform: tuple


@dataclass(frozen=True)
class Placement:
    left_mm: float
    bottom_mm: float
    width_mm: float
    height_mm: float
    rotation: float = 0.0
    # Artwork extent in the same pre-rotation plane as the placed SVG page.
    artwork_box: tuple = None
    pivot: tuple = field(default=None, compare=False)

    @property
    def selected_box(self):
        if self.artwork_box is not None:
            return self.artwork_box
        return (self.left_mm, self.bottom_mm,
                self.left_mm + self.width_mm, self.bottom_mm + self.height_mm)

    @property
    def outline(self):
        left, bottom, right, top = self.selected_box
        return tuple(_rotate(x, y, self.rotation) for x, y in (
            (left, bottom), (right, bottom), (right, top), (left, top)
        ))


def _rotate(x, y, angle):
    cosine, sine = math.cos(angle), math.sin(angle)
    return cosine * x - sine * y, sine * x + cosine * y


def _positive(value, label):
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f'{label} must be a positive finite number.')
    return value


def _length_mm(value, label):
    if value is None or value.strip().lower() == 'auto':
        return None
    match = _LENGTH.fullmatch(value.strip())
    if not match:
        raise ValueError(f'Unsupported SVG {label}: {value}.')
    number = _positive(float(match[1]), f'SVG {label}')
    unit = match[2].lower()
    if unit == '%':
        # No outer viewport exists for a standalone percentage. Use intrinsic ratio.
        return None
    if unit not in _UNITS:
        raise ValueError(f'Unsupported SVG {label} unit: {unit}.')
    return _positive(number * _UNITS[unit], f'SVG {label}')


def _view_box(value):
    if value is None:
        return None
    parts = re.split(r'\s*,\s*|\s+', value.strip())
    if len(parts) != 4 or any(not re.fullmatch(_NUMBER, p) for p in parts):
        raise ValueError('SVG viewBox must contain four numbers.')
    box = tuple(map(float, parts))
    if not all(map(math.isfinite, box)) or min(box[2:]) <= 0:
        raise ValueError('SVG viewBox must have finite coordinates and positive dimensions.')
    return box


def _viewport_transform(box, pixel_width, pixel_height, aspect):
    x, y, width, height = box
    sx, sy = pixel_width / width, pixel_height / height
    parts = aspect.split()
    if parts[:1] == ['defer']:
        parts = parts[1:]
    align = parts[0] if parts else 'xMidYMid'
    method = parts[1] if len(parts) > 1 else 'meet'
    if len(parts) > 2 or method not in ('meet', 'slice'):
        raise ValueError('Invalid SVG preserveAspectRatio.')
    if align == 'none':
        return sx, sy, -x * sx, -y * sy
    match = re.fullmatch(r'x(Min|Mid|Max)Y(Min|Mid|Max)', align)
    if not match:
        raise ValueError('Invalid SVG preserveAspectRatio alignment.')
    factors = {'Min': 0, 'Mid': .5, 'Max': 1}
    scale = (min if method == 'meet' else max)(sx, sy)
    return (scale, scale,
            (pixel_width - width * scale) * factors[match[1]] - x * scale,
            (pixel_height - height * scale) * factors[match[2]] - y * scale)


def read_svg(path):
    """Read the authored viewport; standalone viewBox-only art uses CSS pixels."""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as error:
        raise ValueError(f'Invalid SVG XML: {error}') from error
    if root.tag not in ('svg', f'{{{SVG}}}svg'):
        raise ValueError('Select an SVG document.')
    box = _view_box(root.get('viewBox'))
    style = {}
    for entry in root.get('style', '').split(';'):
        name, sep, value = entry.partition(':')
        if sep:
            style[name.strip().lower()] = value.strip().removesuffix('!important').strip()
    w = _length_mm(style.get('width', root.get('width')), 'width')
    h = _length_mm(style.get('height', root.get('height')), 'height')
    if box:
        ratio = box[2] / box[3]
        if w is None:
            w = h * ratio if h is not None else box[2] * MM_PER_PX
        if h is None:
            h = w / ratio
    else:
        # CSS default object size for an unsized standalone SVG.
        w = 300 * MM_PER_PX if w is None else w
        h = 150 * MM_PER_PX if h is None else h
    width_px = _positive(w / MM_PER_PX, 'SVG width')
    height_px = _positive(h / MM_PER_PX, 'SVG height')
    if box is None:
        box = (0, 0, width_px, height_px)
    transform = _viewport_transform(box, width_px, height_px, root.get('preserveAspectRatio', ''))
    if not all(map(math.isfinite, transform)):
        raise ValueError('SVG viewport exceeds the supported coordinate range.')
    return SvgDocument(root, w, h, box, transform)


def _source_box(doc, bounds):
    if bounds is None:
        return (0, 0, doc.width_mm, doc.height_mm)
    x0, y0, x1, y1 = bounds
    if not all(map(math.isfinite, bounds)) or x1 < x0 or y1 < y0 or (x0, y0) == (x1, y1):
        raise ValueError('The SVG artwork has no measurable curve extent.')
    return bounds


def _inner_frame(frame, inset_mm):
    if not math.isfinite(inset_mm) or inset_mm < 0:
        raise ValueError('Inset must be a finite, nonnegative distance.')
    if not all(map(math.isfinite, frame)):
        raise ValueError('The selected frame must have finite coordinates.')
    x0, y0, x1, y1 = frame
    w, h = x1 - x0 - 2 * inset_mm, y1 - y0 - 2 * inset_mm
    if w <= 0 or h <= 0:
        raise ValueError('The frame must have positive width and height after applying the inset.')
    return x0 + inset_mm, y0 + inset_mm, w, h


def _fit_scale(w, h, fw, fh):
    # A horizontal or vertical line is a valid drawing, also when fitted.
    return min(fw / w if w else math.inf, fh / h if h else math.inf)


def fit_anchors(doc, frame, *, bounds=None, inset_mm=0):
    """Offer alignment along just the axis with remaining space after fitting."""
    x0, y0, x1, y1 = _source_box(doc, bounds)
    _, _, fw, fh = _inner_frame(frame, inset_mm)
    w, h = x1 - x0, y1 - y0
    factor = _fit_scale(w, h, fw, fh)
    if not math.isclose(factor * w, fw, rel_tol=1e-10, abs_tol=1e-9):
        return ('center-left', 'center', 'center-right')
    if not math.isclose(factor * h, fh, rel_tol=1e-10, abs_tol=1e-9):
        return ('top-center', 'center', 'bottom-center')
    return ('center',)


def placement(doc, frame, mode='fit', anchor='center', *, bounds=None, inset_mm=0,
              x_mm=0, y_mm=0, rotation=0, width_factor=1, height_factor=1, scale=1,
              free_pivot=None):
    """Place a page or measured drawing, expressed in original page-local Y-up mm.

    A free placement starts with its anchor at the sketch origin and can rotate
    and scale about a separate source-space point. With a frame, rotation follows
    the local frame axes and offsets use the sketch axes.
    """
    if anchor not in _ANCHORS:
        raise ValueError('Select a supported anchor.')
    if not all(map(math.isfinite, (x_mm, y_mm, rotation))):
        raise ValueError('Placement coordinates and angle must be finite.')
    _positive(scale, 'Scale')
    _positive(width_factor, 'Width factor')
    _positive(height_factor, 'Height factor')
    bx, by, right, top = _source_box(doc, bounds)
    w, h = right - bx, top - by
    ax, ay = _ANCHORS[anchor]
    source_x, source_y = bx + ax * w, by + ay * h
    sx = sy = 1
    if frame is None:
        pivot_x, pivot_y = x_mm, y_mm
        if free_pivot is not None:
            cx, cy = free_pivot
            pivot_x += cx - source_x
            pivot_y += cy - source_y
            source_x, source_y = cx, cy
    else:
        xmin, ymin, fw, fh = _inner_frame(frame, inset_mm)
        if mode == 'fit':
            sx = sy = _fit_scale(w, h, fw, fh)
        elif mode == 'stretch':
            if not w or not h:
                raise ValueError('Stretch requires artwork with both width and height.')
            sx, sy = fw / w, fh / h
        elif mode != 'original':
            raise ValueError('Select a supported scale mode.')
        frame_angle = getattr(frame, 'angle', 0)
        pivot_x, pivot_y = _rotate(xmin + ax * fw, ymin + ay * fh, frame_angle)
        pivot_x, pivot_y = pivot_x + x_mm, pivot_y + y_mm
        rotation += frame_angle
    sx = sx * width_factor * scale
    sy = sy * height_factor * scale
    page_width = _positive(doc.width_mm * sx, 'Placed width')
    page_height = _positive(doc.height_mm * sy, 'Placed height')
    local_x, local_y = _rotate(pivot_x, pivot_y, -rotation)
    left = local_x - source_x * sx
    bottom = local_y - source_y * sy
    artwork_box = None if bounds is None else (
        left + bx * sx, bottom + by * sy, left + right * sx, bottom + top * sy
    )
    return Placement(left, bottom, page_width, page_height,
                     rotation, artwork_box, (pivot_x, pivot_y))


def placement_delta(old, new):
    """Map old sketch coordinates to new ones in mm: (a*x+c*y+tx, b*x+d*y+ty).

    Both placements describe the same SVG page. The full page carries the
    artwork offset even when positioning was computed from measured curves.
    """
    sx = new.width_mm / _positive(old.width_mm, 'Previous page width')
    sy = new.height_mm / _positive(old.height_mm, 'Previous page height')
    # Rotate back to the old page axes, resize, then rotate into the new axes.
    co, so = math.cos(old.rotation), math.sin(old.rotation)
    cn, sn = math.cos(new.rotation), math.sin(new.rotation)
    a, c = cn * sx * co + sn * sy * so, cn * sx * so - sn * sy * co
    b, d = sn * sx * co - cn * sy * so, sn * sx * so + cn * sy * co
    tx, ty = _rotate(new.left_mm - sx * old.left_mm,
                     new.bottom_mm - sy * old.bottom_mm, new.rotation)
    return a, b, c, d, tx, ty


def _format(value):
    return format(value, '.15g') if value else '0'


_PATH_COMMANDS = 'MmLlHhVvCcSsQqTtAaZz'
_PATH_NUMBER = re.compile(_NUMBER)
_PATH_SEPARATORS = re.compile(r'[\s,]*')
_PATH_ARITY = {'M': 2, 'L': 2, 'H': 1, 'V': 1, 'C': 6, 'S': 4, 'Q': 4, 'T': 2, 'A': 7}


def _arc_cubics(start, end, values):
    """SVG endpoint arc -> cubic Béziers, following SVG 2 Appendix B.2."""
    rx, ry = abs(values[0]), abs(values[1])
    if start == end:
        return []
    if not rx or not ry:
        return ['L' + ' '.join(map(_format, end))]
    phi = math.radians(values[2] % 360)
    c, s = math.cos(phi), math.sin(phi)
    dx, dy = (start[0] - end[0]) / 2, (start[1] - end[1]) / 2
    x, y = (c * dx + s * dy) / rx, (-s * dx + c * dy) / ry
    radius = math.hypot(x, y)
    if radius > 1:
        rx, ry = rx * radius, ry * radius
        x, y = x / radius, y / radius
        radius = 1
    # Midpoint-relative centre expressed in ellipse unit-circle coordinates.
    distance = math.sqrt(max(0, 1 - radius * radius))
    sign = -1 if values[3] == values[4] else 1
    cx, cy = sign * (y / radius) * distance, -sign * (x / radius) * distance
    world_x = (start[0] + end[0]) / 2 + c * rx * cx - s * ry * cy
    world_y = (start[1] + end[1]) / 2 + s * rx * cx + c * ry * cy
    u, v = x - cx, y - cy
    a, b = -x - cx, -y - cy
    angle = math.atan2(v, u)
    sweep = math.atan2(u * b - v * a, u * a + v * b)
    if values[4] and sweep < 0:
        sweep += math.tau
    elif not values[4] and sweep > 0:
        sweep -= math.tau

    def project(x, y):
        return world_x + c * rx * x - s * ry * y, world_y + s * rx * x + c * ry * y

    # At most 22.5 degrees per segment keeps the relative radial error below 1e-7.
    count = max(1, math.ceil(abs(sweep) / (math.pi / 8)))
    step = sweep / count
    handle = 4 / 3 * math.tan(step / 4)
    commands = []
    for index in range(count):
        p, q = math.cos(angle), math.sin(angle)
        angle += step
        a, b = math.cos(angle), math.sin(angle)
        first = project(p - handle * q, q + handle * p)
        second = project(a + handle * b, b - handle * a)
        endpoint = end if index == count - 1 else project(a, b)
        commands.append('C' + ' '.join(map(_format, (*first, *second, *endpoint))))
    return commands


def path_commands(data):
    """Yield explicit SVG path commands, expanding implicit groups after moveto."""
    cursor = 0
    command = ''
    while True:
        cursor = _PATH_SEPARATORS.match(data, cursor).end()
        if cursor == len(data):
            return
        if data[cursor] in _PATH_COMMANDS:
            command = data[cursor]
            cursor += 1
        if not command:
            raise ValueError('Invalid SVG path command.')
        op = command.upper()
        if op == 'Z':
            yield command, []
            command = ''
            continue
        values = []
        for index in range(_PATH_ARITY[op]):
            cursor = _PATH_SEPARATORS.match(data, cursor).end()
            # Consecutive flags and the next coordinate may share a token (e.g. 0110).
            if op == 'A' and index in (3, 4):
                if cursor >= len(data) or data[cursor] not in '01':
                    raise ValueError('Invalid SVG arc flag.')
                values.append(int(data[cursor]))
                cursor += 1
            else:
                number = _PATH_NUMBER.match(data, cursor)
                if number is None:
                    raise ValueError('Invalid SVG path coordinate.')
                values.append(float(number[0]))
                cursor = number.end()
        yield command, values
        if op == 'M':
            command = 'l' if command.islower() else 'L'


def _expand_arcs(data):
    """Expand only arcs, preserving SVG implicit commands and shorthand semantics."""
    current = origin = (0, 0)
    previous = ''
    output = []
    for command, values in path_commands(data):
        op = command.upper()
        if op == 'Z':
            output.append('Z')
            current, previous = origin, 'Z'
            continue
        relative = command.islower()
        x, y = current
        if op == 'H':
            end = (values[0] + (x if relative else 0), y)
        elif op == 'V':
            end = (x, values[0] + (y if relative else 0))
        else:
            end = (values[-2] + (x if relative else 0), values[-1] + (y if relative else 0))
        if op == 'A':
            output.extend(_arc_cubics(current, end, values))
        elif op == 'S' and previous == 'A':
            # Following a real arc, SVG's reflected control point equals the endpoint.
            first = (0, 0) if relative else current
            output.append(('c' if relative else 'C') + ' '.join(map(_format, (*first, *values))))
        else:
            output.append(command + ' '.join(map(_format, values)))
        if op == 'M':
            origin = end
        current, previous = end, op
    return ' '.join(output)


def _resolve_shape_lengths(element, viewport, nonuniform):
    """Keep absolute and percentage lengths in the original coordinate system."""
    shape = element.tag.rsplit('}', 1)[-1]
    if shape == 'svg':  # A nested SVG establishes its own viewport.
        return
    nonuniform = nonuniform or bool(element.get('transform'))
    dimensions = {
        'rect': ('x', 'y', 'width', 'height', 'rx', 'ry'),
        'line': ('x1', 'x2', 'y1', 'y2'), 'circle': ('cx', 'cy', 'r'),
        'ellipse': ('cx', 'cy', 'rx', 'ry'), 'use': ('x', 'y'),
    }
    for name in dimensions.get(shape, ()):
        match = _LENGTH.fullmatch(element.get(name, '').strip())
        if not match or not match[2]:
            continue
        value, unit = float(match[1]), match[2].lower()
        if unit == '%':
            if name == 'r':
                extent = math.hypot(*viewport) / math.sqrt(2)
            else:
                vertical = name in ('y', 'y1', 'y2', 'ry', 'cy', 'height')
                extent = viewport[int(vertical)]
            value = value * extent / 100
        elif unit in _UNITS:
            value = value * _UNITS[unit] / MM_PER_PX
        else:
            continue
        element.set(name, _format(value))
    # Fusion scales a native circle uniformly even inside a nonuniform SVG group.
    # An equal-radii SVG ellipse goes through Fusion's exact ellipse importer.
    if nonuniform and shape == 'circle' and element.get('r') is not None:
        element.tag = element.tag[:-6] + 'ellipse'
        radius = element.attrib.pop('r')
        element.set('rx', radius)
        element.set('ry', radius)
    if shape == 'path' and nonuniform:
        data = element.get('d', '')
        if 'A' in data or 'a' in data:
            element.set('d', _expand_arcs(data))
    for child in element:
        _resolve_shape_lengths(child, viewport, nonuniform)


def normalized_svg(doc, target, rotation=0.0):
    """Rotate CCW in sketch radians and enclose the viewport in a local 96 dpi SVG."""
    w, h = target.width_mm / MM_PER_PX, target.height_mm / MM_PER_PX
    cosine, sine = math.cos(rotation), math.sin(rotation)
    # SVG's Y axis points down, reversing the sign of a sketch rotation.
    # Translate the rotated viewport's minimum X/Y back to the new origin.
    left = min(0, cosine * w) + min(0, sine * h)
    top = min(0, -sine * w) + min(0, cosine * h)
    width = _format(abs(cosine) * w + abs(sine) * h)
    height = _format(abs(sine) * w + abs(cosine) * h)
    root = copy.deepcopy(doc.root)
    # The source root becomes the inner group, retaining inherited styles, IDs
    # and any user-authored root transform apart from viewport sizing.
    for attr in ('x', 'y', 'width', 'height', 'viewBox', 'preserveAspectRatio', 'version'):
        root.attrib.pop(attr, None)
    if 'style' in root.attrib:
        root.set('style', ';'.join(
            entry for entry in root.get('style').split(';')
            if entry.partition(':')[0].strip().lower() not in ('width', 'height')
        ))
    root.tag = f'{{{SVG}}}g'
    outer = ET.Element(f'{{{SVG}}}svg', {
        'width': width, 'height': height, 'viewBox': f'0 0 {width} {height}',
    })
    sx, sy, tx, ty = doc.viewport_transform
    rx, ry = target.width_mm / doc.width_mm, target.height_mm / doc.height_mm
    nonuniform = not math.isclose(sx * rx, sy * ry, rel_tol=1e-10)
    _resolve_shape_lengths(root, doc.view_box[2:], nonuniform)
    matrix = (
        cosine * sx * rx, -sine * sx * rx, sine * sy * ry, cosine * sy * ry,
        cosine * tx * rx + sine * ty * ry - left,
        -sine * tx * rx + cosine * ty * ry - top,
    )
    group = ET.SubElement(outer, f'{{{SVG}}}g', {
        'transform': 'matrix(' + ' '.join(map(_format, matrix)) + ')',
    })
    group.append(root)
    return ET.tostring(outer, encoding='unicode')
