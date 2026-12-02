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


def resolve_frame_axis(curves, axis):
    """Recover a linked rectangle from its original, directed horizontal edge."""
    if axis is None or len(curves) != 4:
        return None
    geometry = [curve.geometry for curve in curves]
    if any(line.objectType != 'adsk::core::Line3D' for line in geometry):
        return None
    edge = geometry[axis['index']]
    dx = (edge.endPoint.x - edge.startPoint.x) * axis['sign']
    dy = (edge.endPoint.y - edge.startPoint.y) * axis['sign']
    angle = math.atan2(dy, dx)
    sides = [(_rotate(*_xy(line.startPoint), -angle), _rotate(*_xy(line.endPoint), -angle))
             for line in geometry]
    xs, ys = zip(*(point for side in sides for point in side))
    left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
    tol = 1e-6  # Fusion point tolerance, cm
    if right - left <= tol or top - bottom <= tol:
        return None
    corners = ((left, bottom), (right, bottom), (right, top), (left, top))
    edges = set()
    for side in sides:
        indices = []
        for point in side:
            index = min(range(4), key=lambda i: math.dist(point, corners[i]))
            if math.dist(point, corners[index]) > tol:
                return None
            indices.append(index)
        edges.add(tuple(sorted(indices)))
    if edges != {(0, 1), (1, 2), (2, 3), (0, 3)}:
        return None
    return Frame((left * 10, bottom * 10, right * 10, top * 10), angle)


def capture_frame_axis(curves, frame):
    """Persist an edge index in the link's ordered token list and its sense."""
    if len(curves) != 4:
        return None
    co, si = math.cos(frame.angle), math.sin(frame.angle)
    for index, curve in enumerate(curves):
        line = curve.geometry
        if line.objectType != 'adsk::core::Line3D':
            return None
        dx, dy = line.endPoint.x - line.startPoint.x, line.endPoint.y - line.startPoint.y
        length = math.hypot(dx, dy)
        if length and abs(co * dy - si * dx) <= 1e-7 * length:
            axis = {'index': index, 'sign': 1 if dx * co + dy * si >= 0 else -1}
            return axis if resolve_frame_axis(curves, axis) is not None else None
    return None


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
        else:
            if not _closed_chain(curves):
                raise ValueError('Choose one closed contour, or select its shaded profile.')
            geometry = [curve.geometry for curve in curves]

    angle = _rectangle_angle(geometry)
    if all(g.objectType == 'adsk::core::Line3D' for g in geometry):
        points = [_rotate(*_xy(p), -angle) for g in geometry for p in (g.startPoint, g.endPoint)]
    else:
        # Fusion can expose the previous display boundingBox after loading a
        # changed sketch. Its current transient curve geometry is authoritative.
        wire, _ = adsk.fusion.TemporaryBRepManager.get().createWireFromCurves(geometry, True)
        if not wire:
            raise ValueError('Fusion could not measure the selected frame.')
        box = wire.preciseBoundingBox
        points = [_xy(box.minPoint), _xy(box.maxPoint)]
    x, y = zip(*points)
    bounds = (min(x) * 10, min(y) * 10, max(x) * 10, max(y) * 10)
    if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        raise ValueError('The selected frame has zero width or height.')
    return Frame(bounds, angle)


def validate_plane(plane_or_face):
    """Validate the command selection without changing the model."""
    import adsk.core
    import adsk.fusion

    if plane_or_face and plane_or_face.isValid:
        if adsk.fusion.ConstructionPlane.cast(plane_or_face):
            return
        face = adsk.fusion.BRepFace.cast(plane_or_face)
        if face and adsk.core.Plane.cast(face.geometry):
            return
    raise ValueError('Select a construction plane or a planar face.')


def sketch_for_target(design, active_sketch, plane_or_face):
    """Resolve the destination inside a preview or execute transaction."""
    if active_sketch is not None:
        if not active_sketch.isValid:
            raise ValueError('The destination sketch is no longer available.')
        return active_sketch
    validate_plane(plane_or_face)
    sketches = design.activeComponent.sketches
    occurrence = design.activeOccurrence
    if occurrence:
        sketch = sketches.addWithoutEdges(plane_or_face, occurrence)
    else:
        sketch = sketches.addWithoutEdges(plane_or_face)
    if sketch is None:
        raise ValueError('Fusion could not create a sketch on the selected plane.')
    sketch.name = 'Smart Insert SVG'
    return sketch


def _insert_curves(sketch, doc, target):
    svg = svg_geometry.normalized_svg(doc, target, rotation=target.rotation)
    x0, y0 = target.left_mm, target.bottom_mm
    corners = [_rotate(x, y, target.rotation)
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


def source_curves(sketch, doc):
    """Import once at physical size and return independent page-local curves."""
    component = sketch.parentComponent
    scratch = component.sketches.addWithoutEdges(component.xYConstructionPlane)
    try:
        page = svg_geometry.Placement(0, 0, doc.width_mm, doc.height_mm)
        _insert_curves(scratch, doc, page)
        return [curve.geometry for curve in scratch.sketchCurves if not curve.isConstruction]
    finally:
        scratch.deleteMe()


def measure_artwork(sketch, doc):
    """Measure only imported paths at 1:1, in mm relative to the SVG page."""
    import adsk.fusion

    component = sketch.parentComponent
    scratch = component.sketches.addWithoutEdges(component.xYConstructionPlane)
    try:
        _insert_curves(scratch, doc, svg_geometry.Placement(0, 0, doc.width_mm, doc.height_mm))
        # A fresh sketch excludes existing geometry and projected face edges.
        # Curve.geometry is in sketch space. Kernel extrema also handle splines
        # whose control hull extends beyond the artwork itself.
        manager = adsk.fusion.TemporaryBRepManager.get()
        curves = [curve.geometry for curve in scratch.sketchCurves if not curve.isConstruction]
        if not curves:
            raise ValueError('The SVG contains no measurable curves.')
        wire, _ = manager.createWireFromCurves(curves, True)
        if wire is None:
            raise ValueError('Fusion could not measure the imported artwork.')
        box = wire.preciseBoundingBox
        return (box.minPoint.x * 10, box.minPoint.y * 10,
                box.maxPoint.x * 10, box.maxPoint.y * 10)
    finally:
        scratch.deleteMe()


def _add_outline(sketch, outline):
    import adsk.core

    points = [adsk.core.Point3D.create(x / 10, y / 10, 0) for x, y in outline]
    lines = sketch.sketchCurves.sketchLines
    # In page-local coordinates, line artwork collapses one pair of sides.
    # Rotation preserves edge lengths. Use Fusion's point tolerance in mm.
    tolerance_mm = 1e-5
    if min(math.dist(outline[0], outline[i]) for i in (1, 3)) <= tolerance_mm:
        if math.dist(outline[0], outline[2]) > tolerance_mm:
            lines.addByTwoPoints(points[0], points[2]).isConstruction = True
        return
    first = lines.addByTwoPoints(points[0], points[1])
    first.isConstruction = True
    previous = first.endSketchPoint
    for end in (points[2], points[3], first.startSketchPoint):
        line = lines.addByTwoPoints(previous, end)
        line.isConstruction = True
        previous = line.endSketchPoint


def import_svg(sketch, doc, target, frame):
    """Draw the same sketch entities for native preview and commit."""
    _insert_curves(sketch, doc, target)
    if frame is None:
        _add_outline(sketch, target.outline)
