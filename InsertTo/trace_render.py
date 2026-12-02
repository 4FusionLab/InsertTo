"""Render a raster trace on a sketch plane and insert connected editable sketch curves."""

from collections import defaultdict
import math

from .frame_link import batch_edit
from .image_trace import _area
from .trace_primitives import Arc, Circle, Ellipse, Line


def _chord_count(radius, sweep, error):
    # Sagitta = 2 r sin²(step / 4). Cap the angular step so that even a
    # subpixel closed curve has a meaningful filled preview.
    step = min(math.pi / 4, 4 * math.asin(math.sqrt(min(1., error / (2 * radius)))))
    return max(2, math.ceil(abs(sweep) / step))


def _preview_ellipse(ellipse, sx, sy, error):
    center = complex(*ellipse.center)
    major = complex(*ellipse.major) - center
    minor = complex(*ellipse.minor) - center
    # The physical ellipse is a linear image of the unit circle. Its major
    # radius bounds the stretch of every chord error, at every orientation.
    radius = math.hypot(major.real * sx, major.imag * sy)
    per_quadrant = _chord_count(radius, math.pi / 2, error)
    points = []
    for i in range(4 * per_quadrant):
        angle = i * (math.pi / 2) / per_quadrant
        p = center + major * math.cos(angle) + minor * math.sin(angle)
        points.append((p.real, p.imag))
    return points


def _preview_arc(primitive, sx, sy, error):
    """Sample in final millimetres, then map back to the preview's pixel space."""
    if isinstance(primitive, Circle):
        ox, oy = primitive.center
        radius = primitive.radius
        angle, sweep = 0., math.tau
    else:
        ax, ay = primitive.start
        bx = (primitive.mid[0] - ax) * sx
        by = (primitive.mid[1] - ay) * sy
        cx = (primitive.end[0] - ax) * sx
        cy = (primitive.end[1] - ay) * sy
        cross = bx * cy - by * cx
        if cross == 0:
            raise ValueError('The traced arc has collinear points.')
        b2, c2 = bx * bx + by * by, cx * cx + cy * cy
        ux = (b2 * cy - by * c2) / (2 * cross)
        uy = (bx * c2 - b2 * cx) / (2 * cross)
        ox, oy = ax + ux / sx, ay + uy / sy
        radius = math.hypot(ux, uy)
        angle = math.atan2(-uy, -ux)
        end_angle = math.atan2(cy - uy, cx - ux)
        sweep = (end_angle - angle) % math.tau
        if cross < 0:
            sweep -= math.tau

    count = _chord_count(radius, sweep, error)
    samples = [(ox + radius / sx * math.cos(angle + sweep * i / count),
                oy + radius / sy * math.sin(angle + sweep * i / count)) for i in range(count)]
    if isinstance(primitive, Arc):
        samples[0] = primitive.start
    return samples


def _preview_rings(result):
    if not getattr(result, 'paths', ()):
        return result.rings
    pixel = min(result.sx, result.sy)
    error = min(.2 * pixel, result.tolerance_mm / 4) if result.tolerance_mm else .2 * pixel
    rings = []
    for index, path in enumerate(result.paths):
        ring = []
        for primitive in path:
            if isinstance(primitive, Line):
                ring.append(primitive.start)
            elif isinstance(primitive, Ellipse):
                ring.extend(_preview_ellipse(primitive, result.sx, result.sy, error))
            else:
                ring.extend(_preview_arc(primitive, result.sx, result.sy, error))
        if isinstance(path[0], (Circle, Ellipse)) and result.rings:
            if (_area(result.rings[index]) < 0) != (_area(ring) < 0):
                ring.reverse()
        rings.append(tuple(ring))
    return tuple(rings)


def _fill_mesh(rings):
    """Split even-odd polygon interiors into trapezoids between vertex heights."""
    starts = defaultdict(list)
    levels = set()
    for ring in rings:
        for i, (x, y) in enumerate(ring):
            xx, yy = ring[(i + 1) % len(ring)]
            if y == yy:
                continue
            if yy < y:
                x, xx, y, yy = xx, x, yy, y
            starts[y].append((y, yy, x, (xx - x) / (yy - y)))
            levels.update((y, yy))

    points, indices, active = [], [], []
    ordered = sorted(levels)
    for low, high in zip(ordered, ordered[1:]):
        active = [edge for edge in active if edge[1] > low]
        active.extend(starts[low])
        spans = []
        for y, _, x, slope in active:
            a = x + (low - y) * slope
            b = x + (high - y) * slope
            spans.append(((a + b) / 2, a, b))
        spans.sort()
        for (_, al, bl), (_, ar, br) in zip(spans[::2], spans[1::2]):
            base = len(points)
            points.extend(((al, low), (ar, low), (br, high), (bl, high)))
            if ar > al:
                indices.extend((base, base + 2, base + 1))
            if br > bl:
                indices.extend((base, base + 3, base + 2))
    return points, indices


def _coordinates(points):
    import adsk.fusion

    return adsk.fusion.CustomGraphicsCoordinates.create(
        [v for x, y in points for v in (x, -y, 0)])


def _source_tiles(raster):
    """Sample pixel centres on a continuous, vertex-coloured triangle grid."""
    width, height = raster.width, raster.height
    scale = min(1., (1_000_000 / (width * height)) ** .5, 2048 / max(width, height))

    def axis(size):
        samples = max(1, round(size * scale))
        centers = [(i + .5) * size / samples for i in range(samples)]
        positions = [0., *centers, float(size)]
        pixels = [0, *(int(v) for v in centers), size - 1]
        return positions, pixels

    xs, ix = axis(width)
    ys, iy = axis(height)
    rgba = raster.rgba
    # Tile boundaries share a row/column and keep each native index buffer small.
    for y0 in range(0, len(ys) - 1, 128):
        y1 = min(y0 + 129, len(ys))
        for x0 in range(0, len(xs) - 1, 128):
            x1 = min(x0 + 129, len(xs))
            cols = x1 - x0
            colors = bytearray()
            for row in iy[y0:y1]:
                start = 4 * (row * width)
                if width == len(ix) - 2 and x0 > 0 and x1 < len(ix):
                    colors.extend(rgba[start + 4 * (x0 - 1):start + 4 * (x1 - 1)])
                else:
                    for col in ix[x0:x1]:
                        i = start + 4 * col
                        colors.extend(rgba[i:i + 4])
            if raster.has_alpha and not any(colors[3::4]):
                continue
            coords = [c for y in ys[y0:y1] for x in xs[x0:x1] for c in (x, -y, 0.)]
            indices = []
            for row in range(y1 - y0 - 1):
                for i in range(row * cols, (row + 1) * cols - 1):
                    indices.extend((i, i + cols, i + 1, i + 1, i + cols, i + cols + 1))
            yield coords, indices, colors


def _placed_xy(x, y, target, raster):
    """Map pixel corners from the upper left to sketch centimetres."""
    u = target.left_mm + x * target.width_mm / raster.width
    v = target.bottom_mm + (1 - y / raster.height) * target.height_mm
    c, s = math.cos(target.rotation), math.sin(target.rotation)
    return (u * c - v * s) / 10, (u * s + v * c) / 10


def _insert_path(curves, path, point):
    """Yield each native entity in traversal order, sharing each junction once."""
    if len(path) == 1 and isinstance(path[0], (Circle, Ellipse)):
        primitive = path[0]
        if isinstance(primitive, Ellipse):
            entity = curves.sketchEllipses.add(point(primitive.center), point(primitive.major),
                                                point(primitive.minor))
        else:
            entity = curves.sketchCircles.addByCenterRadius(point(primitive.center), primitive.radius / 10)
        if entity is None:
            raise ValueError(f'Fusion could not create the traced {type(primitive).__name__.lower()}.')
        yield entity
        return

    first = previous = None
    for index, primitive in enumerate(path):
        start = previous if previous is not None else point(primitive.start)
        end = first if index + 1 == len(path) else point(primitive.end)
        reverse = False
        if isinstance(primitive, Arc):
            curve = curves.sketchArcs.addByThreePoints(start, point(primitive.mid), end)
            # Image Y points down. Positive orientation in pixels is clockwise
            # in sketch space, while Fusion stores every arc counterclockwise.
            a, b, c = primitive.start, primitive.mid, primitive.end
            reverse = (b[0] - a[0]) * (c[1] - a[1]) > (b[1] - a[1]) * (c[0] - a[0])
        else:
            curve = curves.sketchLines.addByTwoPoints(start, end)
        if curve is None:
            raise ValueError('Fusion could not create the traced curve.')
        if first is None:
            first = curve.endSketchPoint if reverse else curve.startSketchPoint
        previous = curve.startSketchPoint if reverse else curve.endSketchPoint
        yield curve


def insert_curves(sketch, target, raster, result):
    import adsk.core

    def point(pixel):
        return adsk.core.Point3D.create(*_placed_xy(*pixel, target, raster), 0)

    curves = sketch.sketchCurves
    paths = getattr(result, 'paths', ())
    total = sum(map(len, paths or result.rings))
    if not paths:
        paths = (tuple(Line(start, ring[(i + 1) % len(ring)])
                       for i, start in enumerate(ring)) for ring in result.rings)
    progress = None
    if total >= 200:
        progress = adsk.core.Application.get().userInterface.createProgressDialog()
        progress.isCancelButtonShown = True
        progress.show('Trace Image', 'Creating sketch curves: %v of %m', 0, total, 1)
    try:
        completed = 0
        with batch_edit(sketch):
            for path in paths:
                for _ in _insert_path(curves, path, point):
                    completed += 1
                    if progress and (completed % 50 == 0 or completed == total):
                        progress.progressValue = completed
                        adsk.doEvents()
                        if progress.wasCancelled:
                            raise ValueError('Insertion cancelled.')
            if progress:
                progress.progressValue = total
                progress.message = 'Computing sketch profiles…'
                progress.isCancelButtonShown = False
                adsk.doEvents()
    finally:
        if progress:
            progress.hide()


def _matrix(sketch, target, raster):
    import adsk.core

    def model(x, y):
        return sketch.sketchToModelSpace(
            adsk.core.Point3D.create(*_placed_xy(x, y, target, raster), 0))

    origin = model(0, 0)
    # Graphics store (x, -y), so +Y points up the image.
    vx, vy = origin.vectorTo(model(1, 0)), origin.vectorTo(model(0, -1))
    normal = vx.crossProduct(vy)
    normal.normalize()
    cells = []
    for row in zip(vx.asArray(), vy.asArray(), normal.asArray(), origin.asArray()):
        cells.extend(row)
    matrix = adsk.core.Matrix3D.create()
    if not matrix.setWithArray(cells + [0, 0, 0, 1]):
        raise ValueError('Fusion could not position the image preview.')
    return matrix


class Preview:
    def __init__(self, raster):
        self.raster = raster
        self._group = self._root = self._result = None
        self._source_entity = self._outline = self._fill_entity = None
        self._rings = None

    def clear(self):
        if self._group and self._group.isValid:
            self._group.deleteMe()
        self._group = self._root = None
        self._source_entity = self._outline = self._fill_entity = None

    def close(self):
        self.clear()
        self._rings = self._result = None

    def _create_source(self):
        import adsk.fusion

        self._source_entity = self._group.addGroup()
        self._source_entity.isChildrenSelectable = False
        self._source_entity.isSelectable = True
        effect = adsk.fusion.CustomGraphicsVertexColorEffect.create()
        for xyz, indices, colors in _source_tiles(self.raster):
            coords = adsk.fusion.CustomGraphicsCoordinates.create(xyz)
            coords.colors = list(colors)
            mesh = self._source_entity.addMesh(coords, indices, [], [])
            mesh.color = effect

    def _create_outline(self):
        import adsk.core
        import adsk.fusion

        self._outline = self._group.addGroup()
        self._outline.isSelectable = False
        self._outline.isChildrenSelectable = False
        points = [p for ring in self._rings for p in (*ring, ring[0])]
        lengths = [len(ring) + 1 for ring in self._rings]
        lines = self._outline.addLines(_coordinates(points), [], True, lengths)
        lines.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
            adsk.core.Color.create(225, 28, 114, 255))
        lines.weight = 1.5
        lines.depthPriority = 5
        lines.isSelectable = False

    def _create_fill(self):
        import adsk.core
        import adsk.fusion

        points, indices = _fill_mesh(self._rings)
        self._fill_entity = self._group.addMesh(_coordinates(points), indices, [], [])
        self._fill_entity.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
            adsk.core.Color.create(52, 144, 187, 255))
        self._fill_entity.isSelectable = False

    def draw(self, sketch, target, result, mode):
        design = sketch.parentComponent.parentDesign
        root = design.rootComponent
        occurrence = design.activeOccurrence
        if not sketch.assemblyContext and occurrence and occurrence.component == sketch.parentComponent:
            sketch = sketch.createForAssemblyContext(occurrence)
        try:
            # A Fusion preview transaction can invalidate native graphics handles.
            layers = (self._source_entity, self._outline, self._fill_entity)
            if (self._root != root or not self._group or not self._group.isValid
                    or any(layer is not None and not layer.isValid for layer in layers)):
                self.clear()
                self._group = root.customGraphicsGroups.add()
                self._group.isChildrenSelectable = True
                self._root = root
            if result is not self._result:
                for entity in (self._outline, self._fill_entity):
                    if entity and entity.isValid:
                        entity.deleteMe()
                self._outline = self._fill_entity = self._rings = None
                self._result = result

            if mode != 'filled' and self._source_entity is None:
                self._create_source()
            if mode != 'source':
                if self._rings is None:
                    self._rings = _preview_rings(result)
                if self._rings:
                    if mode == 'filled' and self._fill_entity is None:
                        self._create_fill()
                    if self._outline is None:
                        self._create_outline()
            if self._source_entity:
                self._source_entity.isVisible = mode != 'filled'
            if self._fill_entity:
                self._fill_entity.isVisible = mode == 'filled'
            if self._outline:
                self._outline.isVisible = mode != 'source'
            self._group.transform = _matrix(sketch, target, self.raster)
        except Exception:
            self.clear()
            raise
