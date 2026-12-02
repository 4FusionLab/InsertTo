"""Render a raster trace on a sketch plane and insert connected editable lines."""

from collections import defaultdict
import math

from .frame_link import batch_edit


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


def insert_curves(sketch, target, raster, result):
    import adsk.core

    lines = sketch.sketchCurves.sketchLines
    total = sum(map(len, result.rings))
    progress = None
    if total >= 200:
        progress = adsk.core.Application.get().userInterface.createProgressDialog()
        progress.isCancelButtonShown = True
        progress.show('Trace Image', 'Creating sketch lines: %v of %m', 0, total, 1)
    try:
        completed = 0
        with batch_edit(sketch):
            for ring in result.rings:
                first = previous = None
                for index in range(len(ring)):
                    if previous is None:
                        previous = adsk.core.Point3D.create(*_placed_xy(*ring[0], target, raster), 0)
                    end = first if index + 1 == len(ring) else adsk.core.Point3D.create(
                        *_placed_xy(*ring[index + 1], target, raster), 0)
                    line = lines.addByTwoPoints(previous, end)
                    if first is None:
                        first = line.startSketchPoint
                    previous = line.endSketchPoint
                    completed += 1
                    if progress and completed % 50 == 0:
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
        self._source_entity = None
        self._result = None
        self._fill = self._edges = None
        self._group = None
        self._outline = None
        self._mode = None
        self._root = None

    def clear(self):
        if self._group and self._group.isValid:
            self._group.deleteMe()
        self._group = self._mode = self._root = self._outline = self._source_entity = None

    def close(self):
        self.clear()
        self._result = self._fill = self._edges = None

    def draw(self, sketch, target, result, mode):
        import adsk.core
        import adsk.fusion

        design = sketch.parentComponent.parentDesign
        root = design.rootComponent
        occurrence = design.activeOccurrence
        if not sketch.assemblyContext and occurrence and occurrence.component == sketch.parentComponent:
            sketch = sketch.createForAssemblyContext(occurrence)
        changed = result is not self._result
        if changed:
            self._result = result
            self._fill = self._edges = None
        if self._mode != mode or self._root != root or (changed and mode == 'filled'):
            self.clear()
        try:
            rebuild = not self._group or not self._group.isValid
            if rebuild:
                self._outline = None
                self._group = root.customGraphicsGroups.add()
                self._group.isChildrenSelectable = True
                self._mode, self._root = mode, root
                if mode in ('source', 'overlay'):
                    self._source_entity = self._group.addGroup()
                    self._source_entity.isChildrenSelectable = False
                    self._source_entity.isSelectable = True
                    effect = adsk.fusion.CustomGraphicsVertexColorEffect.create()
                    for xyz, indices, colors in _source_tiles(self.raster):
                        coords = adsk.fusion.CustomGraphicsCoordinates.create(xyz)
                        coords.colors = list(colors)
                        mesh = self._source_entity.addMesh(coords, indices, [], [])
                        mesh.color = effect
                elif mode == 'filled' and result.rings:
                    if self._fill is None:
                        self._fill = _fill_mesh(result.rings)
                    points, indices = self._fill
                    mesh = self._group.addMesh(_coordinates(points), indices, [], [])
                    mesh.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
                        adsk.core.Color.create(52, 144, 187, 255))
                    mesh.isSelectable = False
            # A slider move only replaces the outline on top of the source photo.
            if changed and self._outline and self._outline.isValid:
                self._outline.deleteMe()
                self._outline = None
            if (changed or rebuild) and mode in ('overlay', 'filled') and result.rings:
                if self._edges is None:
                    # A strip ends at the starting vertex of its own ring. Never
                    # connect the last point of one contour to the next contour.
                    points = [p for ring in result.rings for p in (*ring, ring[0])]
                    self._edges = points, [len(ring) + 1 for ring in result.rings]
                points, lengths = self._edges
                self._outline = self._group.addGroup()
                self._outline.isSelectable = False
                self._outline.isChildrenSelectable = False
                coords = _coordinates(points)
                lines = self._outline.addLines(coords, [], True, lengths)
                lines.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
                    adsk.core.Color.create(225, 28, 114, 255))
                lines.weight = 1.5
                lines.depthPriority = 5
                lines.isSelectable = False
            self._group.transform = _matrix(sketch, target, self.raster)
        except Exception:
            self.clear()
            raise
