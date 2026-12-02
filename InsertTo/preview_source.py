"""Transient preview geometry for plain SVG primitives in page-local sketch cm."""

import math
import re

from . import svg_geometry


_ATTRIBUTES = {
    'g': set(), 'path': {'d'},
    'line': {'x1', 'y1', 'x2', 'y2'},
    'polyline': {'points'}, 'polygon': {'points'},
    'rect': {'x', 'y', 'width', 'height'},
    'circle': {'cx', 'cy', 'r'}, 'ellipse': {'cx', 'cy', 'rx', 'ry'},
}
_NUMBER = re.compile(svg_geometry._NUMBER)


def _number(text):
    if not _NUMBER.fullmatch(text.strip()):
        raise ValueError
    value = float(text)
    if not math.isfinite(value):
        raise ValueError
    return value


def _path_segments(data):
    """Yield lines and polynomial Bézier control polygons in SVG user space."""
    if re.search(r'[a-zA-Z]\s*,|,\s*(?:[,a-zA-Z]|$)', data):
        raise ValueError
    current = origin = (0., 0.)
    previous = ''
    control = None
    for command, values in svg_geometry.path_commands(data):
        op = command.upper()
        if op == 'A' or (not previous and op != 'M') or not all(map(math.isfinite, values)):
            raise ValueError
        x, y = current
        dx, dy = current if command.islower() else (0., 0.)
        points = [(a + dx, b + dy) for a, b in zip(values[::2], values[1::2])]
        if op == 'M':
            origin = points[0]
        elif op == 'Z':
            if current != origin:
                yield [current, origin]
            points = [origin]
        else:
            if op == 'H':
                points = [(values[0] + dx, y)]
            elif op == 'V':
                points = [(x, values[0] + dy)]
            elif op in ('S', 'T'):
                related = ('C', 'S') if op == 'S' else ('Q', 'T')
                reflected = (2 * x - control[0], 2 * y - control[1]) if previous in related else current
                points.insert(0, reflected)
            yield [current, *points]
        if op in ('C', 'S', 'Q', 'T'):
            control = points[-2]
        current, previous = points[-1], op


def simple_curves(doc):
    """Return transient Curve3Ds, or None when Fusion must interpret the source."""
    import adsk.core as core

    root = doc.root
    if root.attrib.keys() - {'id', 'width', 'height', 'viewBox', 'version', 'preserveAspectRatio'}:
        return None
    if ' '.join(root.get('preserveAspectRatio', '').split()) not in ('', 'xMidYMid', 'xMidYMid meet'):
        return None
    if (root.text or '').strip() or any(
        root.get(key, '').strip().endswith('%') or root.get(key, '').strip() == 'auto'
        for key in ('width', 'height')
    ):
        return None

    sx, sy, tx, ty = doc.viewport_transform
    cm = svg_geometry.MM_PER_PX / 10
    height = doc.height_mm / 10
    width = doc.width_mm / 10
    prefix = root.tag[:-3]  # Match only elements in the SVG root's own namespace.
    curves = []

    def coordinates(x, y):
        px, py = (x * sx + tx) * cm, height - (y * sy + ty) * cm
        # Paths crossing the page edge can depend on the importer's clipping behavior.
        if not (-1e-10 <= px <= width + 1e-10 and -1e-10 <= py <= height + 1e-10):
            raise ValueError
        return px, py

    def point(x, y):
        return core.Point3D.create(*coordinates(x, y), 0)

    try:
        for element in root.iter():
            if element is root:
                continue
            tag = element.tag.removeprefix(prefix) if prefix else element.tag
            if (tag not in _ATTRIBUTES or element.tag != prefix + tag
                    or element.attrib.keys() - _ATTRIBUTES[tag] - {'id'}
                    or (element.text or '').strip() or (element.tail or '').strip()):
                return None
            if tag == 'g':
                continue
            if len(element):
                return None

            def value(attr):
                return _number(element.get(attr, '0'))

            if tag == 'path':
                for vertices in _path_segments(element.get('d', '')):
                    points = [point(x, y) for x, y in vertices]
                    count = len(points)
                    if count == 2:
                        (x1, y1), (x2, y2) = vertices
                        if math.hypot((x2 - x1) * sx, (y2 - y1) * sy) * cm <= 1e-6:
                            return None
                        curves.append(core.Line3D.create(*points))
                    else:
                        knots = [0.] * count + [1.] * count
                        curves.append(core.NurbsCurve3D.createNonRational(points, count - 1, knots, False))
                continue

            if tag in ('circle', 'ellipse'):
                cx, cy = value('cx'), value('cy')
                rx, ry = (value('r'),) * 2 if tag == 'circle' else (value('rx'), value('ry'))
                if min(rx, ry) <= 0:
                    return None
                coordinates(cx - rx, cy - ry)
                coordinates(cx + rx, cy + ry)
                center = point(cx, cy)
                normal = core.Vector3D.create(0, 0, 1)
                rx, ry = rx * sx * cm, ry * sy * cm
                if min(rx, ry) <= 1e-6:
                    return None
                if rx == ry:
                    curve = core.Circle3D.createByCenter(center, normal, rx)
                else:
                    axis = core.Vector3D.create(1, 0, 0) if rx > ry else core.Vector3D.create(0, 1, 0)
                    curve = core.Ellipse3D.create(center, normal, axis, max(rx, ry), min(rx, ry))
                curves.append(curve)
                continue

            if tag == 'line':
                vertices = [(value('x1'), value('y1')), (value('x2'), value('y2'))]
            elif tag == 'rect':
                x, y, w, h = map(value, ('x', 'y', 'width', 'height'))
                if min(w, h) <= 0:
                    return None
                vertices = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
            else:
                numbers = [_number(v) for v in re.split(r'\s*,\s*|\s+', element.get('points', '').strip())]
                if len(numbers) % 2 or len(numbers) < (6 if tag == 'polygon' else 4):
                    return None
                vertices = list(zip(numbers[::2], numbers[1::2]))
            if tag in ('rect', 'polygon') and vertices[0] != vertices[-1]:
                vertices.append(vertices[0])
            if any(math.hypot((x2 - x1) * sx, (y2 - y1) * sy) * cm <= 1e-6
                   for (x1, y1), (x2, y2) in zip(vertices, vertices[1:])):
                # The native importer decides which sub-tolerance segments survive.
                return None
            points = [point(x, y) for x, y in vertices]
            for start, end in zip(points, points[1:]):
                curves.append(core.Line3D.create(start, end))
    except (ValueError, OverflowError, RuntimeError):
        return None
    return curves if curves and all(curves) else None
