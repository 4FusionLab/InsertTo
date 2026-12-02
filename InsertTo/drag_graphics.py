"""Display imported sketch curves using one graphics transform per drag update."""

from .svg_geometry import placement_delta


def _stroke_points(geometry, tolerance_cm):
    if geometry.objectType == 'adsk::core::Line3D':
        return (geometry.startPoint, geometry.endPoint)
    evaluator = geometry.evaluator
    bounded, first, last = evaluator.getParameterExtents()
    if bounded:
        ok, points = evaluator.getStrokes(first, last, tolerance_cm)
        if ok and len(points) >= 2:
            return points
    raise ValueError('Fusion could not draw a preview of an SVG curve.')


def _world_matrix(basis, delta):
    """Compose the sketch-to-model basis with the placement in sketch coordinates."""
    origin, vx, vy, vz = basis
    a, b, c, d, tx, ty = delta
    rows = []
    for o, x, y, z in zip(origin, vx, vy, vz):
        rows.extend((x * a + y * b, x * c + y * d, z, o + (x * tx + y * ty) / 10))
    return rows + [0, 0, 0, 1]


class DragGraphics:
    def __init__(self, root, basis, source, batches, artwork=()):
        self._root = root
        self._basis = basis
        self._source = source
        self._batches = batches
        self._group = None
        self._shown = None
        self._artwork = artwork
        self._bounds = None
        self._outline_bounds = None
        self._outline_lines = None
        self._outline_dirty = False

    @classmethod
    def capture(cls, sketch, curves, target):
        """Cache only the imported curves in sketch coordinates, before rollback."""
        import adsk.core

        design = sketch.parentComponent.parentDesign
        occurrence = design.activeOccurrence
        if not sketch.assemblyContext and occurrence and occurrence.component == sketch.parentComponent:
            sketch = sketch.createForAssemblyContext(occurrence)
        point = adsk.core.Point3D.create
        origin = sketch.sketchToModelSpace(point(0, 0, 0))
        vx = origin.vectorTo(sketch.sketchToModelSpace(point(1, 0, 0)))
        vy = origin.vectorTo(sketch.sketchToModelSpace(point(0, 1, 0)))
        basis = [v.asArray() for v in (origin, vx, vy, vx.crossProduct(vy))]
        # Subdivide once to within 0.01 mm, tighter on small artwork.
        tolerance = min(0.001, max(1e-6, max(target.width_mm, target.height_mm) / 100000))
        batches = {}
        artwork = []
        for curve in curves:
            # Linked placements already have transient Curve3D source geometry.
            geometry = getattr(curve, 'geometry', curve)
            construction = getattr(curve, 'isConstruction', False)
            if not construction:
                artwork.append(geometry)
            coords, indices = batches.setdefault(construction, ([], []))
            points = _stroke_points(geometry, tolerance)
            start = len(coords) // 3
            for index in range(start, start + len(points) - 1):
                indices.extend((index, index + 1))
            for p in points:
                coords.extend(p.asArray())
        if not batches:
            raise ValueError('The SVG has no curves to preview.')
        return cls(design.rootComponent, basis, target, [
            (construction, coords, indices) for construction, (coords, indices) in batches.items()
        ], artwork)

    def artwork_bounds(self):
        """Compute exact source-space extents in mm once, independently of tessellation."""
        import adsk.fusion

        if self._bounds is None:
            wire, _ = adsk.fusion.TemporaryBRepManager.get().createWireFromCurves(self._artwork, True)
            if wire is None:
                raise ValueError('Fusion could not measure the imported artwork.')
            box = wire.preciseBoundingBox
            self._bounds = (box.minPoint.x * 10, box.minPoint.y * 10,
                            box.maxPoint.x * 10, box.maxPoint.y * 10)
            self._artwork = ()
        return self._bounds

    def set_outline(self, bounds):
        """Select source-space bounds in mm for a free-placement construction outline."""
        if bounds != self._outline_bounds:
            self._outline_bounds = bounds
            self._outline_dirty = True

    def _lines(self, coords, indices, construction):
        import adsk.core
        import adsk.fusion

        buffer = adsk.fusion.CustomGraphicsCoordinates.create(coords)
        lines = self._group.addLines(buffer, indices, False)
        lines.isSelectable = False
        if construction:
            lines.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
                adsk.core.Color.create(171, 108, 40, 255)
            )
            lines.weight = 1.5
            lines.lineStylePattern = adsk.fusion.LineStylePatterns.dashedLineStylePattern
            lines.depthPriority = 5
        else:
            # Keep the drawing visible on a coplanar face or selected sketch profile.
            lines.color = adsk.fusion.CustomGraphicsShowThroughColorEffect.create(
                adsk.core.Color.create(132, 81, 184, 255), 1.0
            )
            lines.weight = 3.0
            lines.lineStylePattern = adsk.fusion.LineStylePatterns.continuousLineStylePattern
            lines.depthPriority = 10
        return lines

    def _draw_outline(self):
        if self._outline_lines and self._outline_lines.isValid:
            self._outline_lines.deleteMe()
        self._outline_lines = None
        if self._outline_bounds is not None:
            x0, y0, x1, y1 = [v / 10 for v in self._outline_bounds]
            coords = [x0, y0, 0, x1, y0, 0, x1, y1, 0, x0, y1, 0]
            # A horizontal or vertical drawing has only one outline segment.
            if min(x1 - x0, y1 - y0) > 1e-6:
                indices = [0, 1, 1, 2, 2, 3, 3, 0]
            elif max(x1 - x0, y1 - y0) > 1e-6:
                indices = [0, 2]
            else:
                indices = []
            if indices:
                self._outline_lines = self._lines(coords, indices, True)
        self._outline_dirty = False

    def show(self, target):
        """Reuse the vertex buffers and update their single group transform."""
        import adsk.core

        if self._group is None or not self._group.isValid:
            self._group = self._root.customGraphicsGroups.add()
            self._shown = None
            self._outline_lines = None
            self._outline_dirty = True
            try:
                self._group.isSelectable = False
                for construction, coords, indices in self._batches:
                    self._lines(coords, indices, construction)
            except Exception:
                self.clear()
                raise
        if self._outline_dirty:
            self._draw_outline()
        if self._shown == target:
            return
        transform = adsk.core.Matrix3D.create()
        cells = _world_matrix(self._basis, placement_delta(self._source, target))
        if not transform.setWithArray(cells):
            raise ValueError('Fusion could not position the SVG preview.')
        self._group.transform = transform
        self._shown = target

    def clear(self):
        if self._group and self._group.isValid:
            self._group.deleteMe()
        self._outline_lines = None
        self._group = None
        self._shown = None
