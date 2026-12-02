"""Screen-sized SVG move and scale handles projected onto the sketch plane."""

import math
from pathlib import Path


_ICONS = Path(__file__).with_name('resources') / 'canvas-grips'
_HIT_RADIUS = 12.0  # Viewport pixels.


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _minus(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _model_point(basis, sketch_mm):
    origin, vx, vy, _ = basis
    x, y = sketch_mm
    return tuple(o + (x * i + y * j) / 10 for o, i, j in zip(origin, vx, vy))


def _intersect(basis, start, direction):
    origin, vx, vy, normal = basis
    denominator = _dot(direction, normal)
    if abs(denominator) <= 1e-10 * math.hypot(*direction):
        return None
    depth = _dot(_minus(origin, start), normal) / denominator
    relative = tuple(p + depth * d - o for p, d, o in zip(start, direction, origin))
    return (10 * _dot(relative, vx), 10 * _dot(relative, vy))


class CanvasGrips:
    def __init__(self, viewport):
        self.viewport = viewport
        self._root = self._basis = self._group = None
        self._points = ()
        self._handles = ()
        self._gesture = None

    def show(self, root_component, basis, target):
        import adsk.fusion

        if root_component != self._root or self._basis != basis:
            self.clear()
            self._root = root_component
            self._basis = basis
        outline = target.outline
        pivot = target.pivot
        if pivot is None:
            pivot = tuple((a + b) / 2 for a, b in zip(outline[0], outline[2]))
        # Prefer the upper right for a centered drawing, including after a rotation.
        corner = outline[2]
        distance = math.dist(pivot, corner)
        for candidate in outline:
            d = math.dist(pivot, candidate)
            if d > distance and not math.isclose(d, distance, rel_tol=1e-12):
                corner, distance = candidate, d
        handles = (pivot, corner)
        if self._group and self._group.isValid and handles == self._handles:
            return

        coordinates = [adsk.fusion.CustomGraphicsCoordinates.create(
            list(_model_point(basis, pt))) for pt in handles]
        if self._group and self._group.isValid:
            for marker, coord in zip(self._points, coordinates):
                marker.coordinates = coord
        else:
            group = root_component.customGraphicsGroups.add()
            try:
                group.isSelectable = False
                kind = adsk.fusion.CustomGraphicsPointTypes.UserDefinedCustomGraphicsPointType
                markers = []
                for coord, icon in zip(coordinates, ('move.png', 'scale.png')):
                    marker = group.addPointSet(coord, [], kind, str(_ICONS / icon))
                    marker.isSelectable = False
                    marker.depthPriority = 20
                    markers.append(marker)
            except Exception:
                group.deleteMe()
                raise
            self._group, self._points = group, markers
        self._handles = handles

    def _screen(self, sketch_mm):
        import adsk.core

        world = adsk.core.Point3D.create(*_model_point(self._basis, sketch_mm))
        projected = self.viewport.modelToViewSpace(world)
        return projected.x, projected.y

    def _on_plane(self, view_point):
        import adsk.core

        near = self.viewport.viewToModelSpace(view_point)
        if near is None:
            return None
        camera = self.viewport.camera
        eye, target, sample = camera.eye.asArray(), camera.target.asArray(), near.asArray()
        types = adsk.core.CameraTypes
        if camera.cameraType == types.OrthographicCameraType:
            return _intersect(self._basis, sample, _minus(target, eye))
        perspective = _intersect(self._basis, eye, _minus(sample, eye))
        if camera.cameraType == types.PerspectiveCameraType:
            return perspective
        # The hybrid camera switches projection as it snaps to an orthogonal face.
        # Test both rays against Fusion's current screen projection.
        ortho = _intersect(self._basis, sample, _minus(target, eye))
        candidates = [p for p in (perspective, ortho) if p is not None]
        mouse = view_point.x, view_point.y
        return min(candidates, key=lambda p: math.dist(self._screen(p), mouse), default=None)

    @property
    def dragging(self):
        return self._gesture is not None

    def dragBegin(self, args, current_values_mm):
        import adsk.core

        self.end()
        mouse = args.viewportPosition
        if (mouse is None or not self._handles or not self._group or not self._group.isValid
                or not (args.button & adsk.core.MouseButtons.LeftMouseButton)):
            return False
        xy = (mouse.x, mouse.y)
        distances = [math.dist(self._screen(pt), xy) for pt in self._handles]
        hit = distances.index(min(distances))
        if distances[hit] > _HIT_RADIUS:
            return False
        start = self._on_plane(mouse)
        if start is None:
            return False
        radius = _minus(self._handles[1], self._handles[0])
        if hit == 1 and _dot(radius, radius) < 1e-12:
            return False
        self._gesture = (hit, start, radius, tuple(current_values_mm))
        return True

    def drag(self, args):
        if self._gesture is None or args.viewportPosition is None:
            return None
        current = self._on_plane(args.viewportPosition)
        if current is None:
            return None
        hit, start, radius, (dx, dy, angle, scale) = self._gesture
        delta = _minus(current, start)
        if hit == 0:
            return dx + delta[0], dy + delta[1], angle, scale
        ratio = 1 + _dot(delta, radius) / _dot(radius, radius)
        return dx, dy, angle, scale * max(ratio, 1e-4)

    def end(self):
        self._gesture = None

    def clear(self):
        self.end()
        if self._group and self._group.isValid:
            self._group.deleteMe()
        self._root = self._basis = self._group = None
        self._points = self._handles = ()
