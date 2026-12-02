"""Adapter between a selected Fusion sketch frame and an SVG viewport."""

from collections import defaultdict
from dataclasses import dataclass
import math
from pathlib import Path
import tempfile

from . import svg_geometry


@dataclass(frozen=True)
class Frame:
    bounds: tuple
    angle: float = 0.0

    def __iter__(self):
        return iter(self.bounds)


def _xy(point):
    return point.x, point.y


def _rotate(x, y, angle):
    c, s = math.cos(angle), math.sin(angle)
    return c * x - s * y, s * x + c * y


def _rectangle_angle(geometry):
    """Choose the rectangle edge closest to sketch +X as its horizontal axis."""
    if len(geometry) != 4 or any(g.objectType != 'adsk::core::Line3D' for g in geometry):
        return 0.0
    directions = []
    for line in geometry:
        x = line.endPoint.x - line.startPoint.x
        y = line.endPoint.y - line.startPoint.y
        length = math.hypot(x, y)
        if length == 0:
            return 0.0
        directions.append((x / length, y / length))
    dx, dy = directions[0]
    dots = [abs(x * dx + y * dy) for x, y in directions]
    if sum(value < 1e-7 for value in dots) != 2 or sum(1 - value < 1e-7 for value in dots) != 2:
        return 0.0
    # Snap the 45-degree tie consistently, regardless of curve order/direction.
    right_angle = math.pi / 2
    angle = (math.atan2(dy, dx) + right_angle / 2) % right_angle - right_angle / 2
    if abs(angle + right_angle / 2) < 1e-9:
        return right_angle / 2
    return 0.0 if abs(angle) < 1e-12 else angle


def _closed_chain(curves):
    """Check all selected segments form one cycle, including coincident endpoints."""
    if len(curves) == 1 and curves[0].objectType in (
        'adsk::fusion::SketchCircle', 'adsk::fusion::SketchEllipse'
    ):
        return True
    # Bucket sketch-space coordinates and merge endpoints within Fusion's point tolerance.
    tolerance = 1e-6  # cm
    buckets = defaultdict(list)
    nodes = []
    neighbours = defaultdict(list)

    def node(point):
        x, y = _xy(point)
        col, row = math.floor(x / tolerance), math.floor(y / tolerance)
        for i in range(col - 1, col + 2):
            for j in range(row - 1, row + 2):
                for index in buckets.get((i, j), ()):
                    if math.dist((x, y), nodes[index]) <= tolerance:
                        return index
        index = len(nodes)
        nodes.append((x, y))
        buckets[col, row].append(index)
        return index

    for curve in curves:
        ok, first, last = curve.geometry.evaluator.getEndPoints()
        if not ok or first is None or last is None:
            return False
        a, b = node(first), node(last)
        neighbours[a].append(b)
        neighbours[b].append(a)
    if not nodes or any(len(edges) != 2 for edges in neighbours.values()):
        return False
    seen = set()
    pending = [0]
    while pending:
        current = pending.pop()
        if current not in seen:
            seen.add(current)
            pending.extend(neighbours[current])
    return len(seen) == len(nodes)


def _isolated_profile_loop(sketch, seed):
    # Intersecting or coincident sketch edges can define a region even when
    # their endpoints do not share SketchPoint objects.
    result = None
    for profile in sketch.profiles:
        for loop in profile.profileLoops:
            if loop.isOuter and any(edge.sketchEntity == seed for edge in loop.profileCurves):
                if result is not None:
                    raise ValueError('This edge borders several profiles. Select the shaded frame.')
                result = loop
    return result


def frame_bounds(sketch, entities):
    """Return local bounds in mm for a profile or a connected closed contour."""
    import adsk.fusion

    entities = list(entities)
    if not entities:
        raise ValueError('Select a sketch profile or a closed contour.')
    if any(not e.isValid or e.parentSketch != sketch for e in entities):
        raise ValueError('Choose a frame in the active sketch.')
    profile = adsk.fusion.Profile.cast(entities[0])
    if profile:
        if len(entities) != 1:
            raise ValueError('Choose one profile, or only curves from one contour.')
        outer = next(loop for loop in profile.profileLoops if loop.isOuter)
        geometry = [curve.geometry for curve in outer.profileCurves]
        boxes = [profile.boundingBox]
    else:
        curves = [adsk.fusion.SketchCurve.cast(e) for e in entities]
        if not all(curves):
            raise ValueError('Choose a sketch profile or sketch curves.')
        loop = None
        if len(curves) == 1 and not _closed_chain(curves):
            seed = curves[0]
            curves = list(sketch.findConnectedCurves(seed))
            if not _closed_chain(curves):
                loop = _isolated_profile_loop(sketch, seed)
        if loop is not None:
            geometry = [edge.geometry for edge in loop.profileCurves]
            boxes = [edge.boundingBox for edge in loop.profileCurves]
        else:
            if not _closed_chain(curves):
                raise ValueError('Choose one closed contour, or select its shaded profile.')
            geometry = [curve.geometry for curve in curves]
            boxes = [curve.boundingBox for curve in curves]

    angle = _rectangle_angle(geometry)
    if angle:
        points = [_rotate(*_xy(p), -angle) for g in geometry for p in (g.startPoint, g.endPoint)]
    else:
        points = [_xy(p) for box in boxes for p in (box.minPoint, box.maxPoint)]
    x, y = zip(*points)
    bounds = (min(x) * 10, min(y) * 10, max(x) * 10, max(y) * 10)
    if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        raise ValueError('The selected frame has zero width or height.')
    return Frame(bounds, angle)


def import_svg(sketch, doc, target, frame):
    """Create editable native geometry using the same operation for preview and commit."""
    svg = svg_geometry.normalized_svg(doc, target, rotation=frame.angle)
    x0, y0 = target.left_mm, target.bottom_mm
    corners = [_rotate(x, y, frame.angle)
               for x in (x0, x0 + target.width_mm)
               for y in (y0, y0 + target.height_mm)]
    # Fusion inserts at the SVG viewport's upper-left corner, in sketch cm.
    left_cm = min(x for x, _ in corners) / 10
    top_cm = max(y for _, y in corners) / 10
    with tempfile.TemporaryDirectory(prefix='insertto-') as directory:
        path = Path(directory) / 'drawing.svg'
        path.write_text(svg, encoding='utf-8')
        before = sketch.sketchCurves.count
        if not sketch.importSVG(str(path), left_cm, top_cm, 1.0) or sketch.sketchCurves.count <= before:
            raise ValueError('Fusion found no importable sketch curves in the SVG.')
