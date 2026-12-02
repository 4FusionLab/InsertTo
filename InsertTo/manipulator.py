"""Planar Transform inputs and root-space sketch coordinates."""

import math

import adsk.core


_DEFAULT_POSE = (0., 0., 0., 1.)


def _sketch_basis(sketch):
    design = sketch.parentComponent.parentDesign
    if sketch.assemblyContext is None:
        occurrence = design.activeOccurrence
        if occurrence and occurrence.component == sketch.parentComponent:
            sketch = sketch.createForAssemblyContext(occurrence)
    point = adsk.core.Point3D.create
    origin = sketch.sketchToModelSpace(point(0, 0, 0))
    vx = origin.vectorTo(sketch.sketchToModelSpace(point(1, 0, 0)))
    vy = origin.vectorTo(sketch.sketchToModelSpace(point(0, 1, 0)))
    basis = tuple(tuple(item.asArray()) for item in (origin, vx, vy, vx.crossProduct(vy)))
    return design.rootComponent, basis


def _transform_group(inputs):
    group = inputs.addGroupCommandInput('transformGroup', 'Transform')
    group.isVisible = False
    group.isExpanded = True
    return group


class TriadControls:
    """Fusion's native planar translation, rotation, and uniform scale."""

    def __init__(self, inputs):
        self.group = _transform_group(inputs)
        self.triad = None
        self._position = None
        self._pending = None
        self._last_values = _DEFAULT_POSE
        self._new_anchor = False
        self._updating = False

    def create_fields(self):
        triad = self.group.children.addTriadCommandInput(
            'placementTransform', adsk.core.Matrix3D.create()
        )
        if triad is None or not triad.hideAll():
            raise ValueError('Fusion could not create the Transform manipulator.')
        triad.isEnabled = False
        triad.isVisible = False
        triad.isXTranslationVisible = True
        triad.isYTranslationVisible = True
        triad.isXYPlaneTranslationVisible = True
        triad.isZRotationVisible = True
        triad.isXYPlaneScalingVisible = True
        triad.tooltip = 'Scale Plane XY is applied after Width and Height.'
        self.triad = triad

    def handles(self, input_id):
        return not self._updating and input_id == self.triad.id

    def changed(self, input_id):
        return self.handles(input_id) and self.read_drag()

    def values(self):
        if self._position is None or not self.group.isVisible or self._pending or self._new_anchor:
            return self._last_values
        return self._native_values(self._last_values[3])

    def _native_values(self, scale):
        if not self.triad.isValidExpressions:
            raise ValueError('Enter valid Transform distances, angle and scale.')
        _, (origin, vx, vy, _), (px, py) = self._position
        pivot, x_axis, _, _ = self.triad.transform.getAsCoordinateSystem()
        # The matrix contains the actual pose, including when a native planar
        # move follows a rotation. Resolve it in the fixed sketch axes.
        displacement = tuple(p - o for p, o in zip(pivot.asArray(), origin))
        x_axis = x_axis.asArray()
        cosine = sum(a * b for a, b in zip(x_axis, vx))
        sine = sum(a * b for a, b in zip(x_axis, vy))
        values = (
            10 * sum(a * b for a, b in zip(displacement, vx)) - px,
            10 * sum(a * b for a, b in zip(displacement, vy)) - py,
            math.atan2(sine, cosine),
            scale,
        )
        if not all(map(math.isfinite, values)) or scale <= 0:
            raise ValueError('Transform requires a positive scale and finite coordinates.')
        return values

    def read_drag(self):
        if self._updating or self._position is None or not self.group.isVisible or self._pending or self._new_anchor:
            return False
        try:
            # Fusion resets the native scale property when a different
            # manipulation starts, so retain the last reported scale.
            scale = self._last_values[3]
            if (self.triad.isXYPlaneScalingVisible
                    and self.triad.lastChangeMade == adsk.core.TriadChanges.TriadChangeXYScale):
                scale = self.triad.xYPlaneScaleFactor
            values = self._native_values(scale)
        except ValueError:
            return False
        if all(math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-10)
               for a, b in zip(self._last_values, values)):
            return False
        self._last_values = values
        return True

    def show_scale(self, visible):
        triad = self.triad
        if triad.isXYPlaneScalingVisible == visible:
            return
        self._updating = True
        try:
            if not visible and self.group.isVisible and not triad.isValidExpressions:
                triad.xYPlaneScaleFactorExpression = str(self._last_values[3])
            triad.isXYPlaneScalingVisible = visible
            if visible and self.group.isVisible:
                triad.xYPlaneScaleFactorExpression = str(self._last_values[3])
        finally:
            self._updating = False

    def start_at_anchor(self):
        self._last_values = _DEFAULT_POSE
        self._pending = None
        self._new_anchor = True

    def position(self, sketch, pivot_xy_mm):
        root, basis = _sketch_basis(sketch)
        position = (root, basis, tuple(pivot_xy_mm))
        if self.group.isVisible and self._position == position and not self._new_anchor:
            self._pending = None
            return False
        queue = self._pending is None
        dx, dy, angle, _ = values = self.values()
        px, py = pivot_xy_mm
        origin, vx, vy, vz = basis
        pivot = adsk.core.Point3D.create(*(
            o + (x * (px + dx) + y * (py + dy)) / 10 for o, x, y in zip(origin, vx, vy)
        ))
        c, s = math.cos(angle), math.sin(angle)
        vector = adsk.core.Vector3D.create
        x_axis = vector(*(c*x + s*y for x, y in zip(vx, vy)))
        y_axis = vector(*(c*y - s*x for x, y in zip(vx, vy)))
        matrix = adsk.core.Matrix3D.create()
        if not matrix.setWithCoordinateSystem(pivot, x_axis, y_axis, vector(*vz)):
            raise ValueError('Fusion could not position the Transform manipulator.')
        self._pending = (position, matrix, values)
        return queue

    def apply_position(self):
        if self._pending is None:
            return False
        position, matrix, values = self._pending
        self._pending = None
        self._updating = True
        try:
            self.group.isVisible = True
            self.triad.isEnabled = True
            self.triad.isVisible = True
            if self._new_anchor:
                self.triad.xTranslationExpression = '0'
                self.triad.yTranslationExpression = '0'
                self.triad.zRotationExpression = '0'
                if self.triad.isXYPlaneScalingVisible:
                    self.triad.xYPlaneScaleFactorExpression = '1'
            self.triad.transform = matrix
            self._position = position
            self._last_values = values
            self._new_anchor = False
        finally:
            self._updating = False
        return True

    def hide(self):
        self._pending = None
        if self.group.isVisible:
            self.triad.isEnabled = False
            self.triad.isVisible = False
            self.group.isVisible = False


class TransformControls:
    def __init__(self, inputs, _length_units):
        self.group = _transform_group(inputs)
        self.fields = []
        self.root = self.plane_basis = self._pivot = None
        self._last_values = (0., 0., 0., 1.)
        self._updating = False
        self._angle_origin = None

    def create_fields(self):
        children = self.group.children
        real = adsk.core.ValueInput.createByReal
        # Fusion draws native manipulators even when their parent group is hidden.
        self.fields = [
            children.addDistanceValueCommandInput('offsetX', 'Move X', real(0)),
            children.addDistanceValueCommandInput('offsetY', 'Move Y', real(0)),
            children.addAngleValueCommandInput('rotateSVG', 'Rotation', real(0)),
            children.addValueInput('scaleSVG', 'Scale factor', '', real(1)),
        ]
        self.fields[2].tooltip = 'Drag the rotation handle to rotate about the pivot.'
        self.fields[-1].tooltip = ('Drag the corner handle to scale about the anchor. '
                                   'Scale is applied after Width and Height.')
        self.fields[-1].minimumValue = 0
        self.fields[-1].isMinimumLimited = True
        self.fields[-1].isMinimumInclusive = False

    def handles(self, input_id):
        return not self._updating and any(field.id == input_id for field in self.fields)

    def values(self):
        if not self.fields:
            return self._last_values
        if not all(f.isValidExpression for f in self.fields):
            raise ValueError('Enter valid Transform distances, angle and scale.')
        x, y, angle, scale = (f.value for f in self.fields)
        if not all(map(math.isfinite, (x, y, angle, scale))) or scale <= 0:
            raise ValueError('Transform requires a positive scale and finite coordinates.')
        return x * 10, y * 10, angle, scale

    def changed(self, input_id):
        return self.handles(input_id) and self.read_drag()

    def read_drag(self):
        """Both a native drag and an expression edit change the same Fusion field."""
        if self._updating or self.plane_basis is None or not self.group.isVisible:
            return False
        try:
            values = self.values()
        except ValueError:
            return False
        if values == self._last_values:
            return False
        self._updating = True
        try:
            self._place_handles(values, previous=self._last_values)
            self._last_values = values
        finally:
            self._updating = False
        return True

    def _place_handles(self, values, previous=None):
        origin, vx, vy, _ = self.plane_basis
        px, py = self._pivot
        dx, dy, _, _ = values
        point = adsk.core.Point3D.create
        vector = adsk.core.Vector3D.create

        def world(x_mm, y_mm):
            return point(*(o + ax * x_mm / 10 + ay * y_mm / 10 for o, ax, ay in zip(origin, vx, vy)))

        # Fusion offsets a distance arrow from its manipulator origin by the
        # input value. Only move its perpendicular base when the other axis changes.
        if previous is None or dy != previous[1]:
            if not self.fields[0].setManipulator(world(px, py + dy), vector(*vx)):
                raise ValueError('Fusion could not position the X handle.')
        if previous is None or dx != previous[0]:
            if not self.fields[1].setManipulator(world(px + dx, py), vector(*vy)):
                raise ValueError('Fusion could not position the Y handle.')
        if previous is None or (dx, dy) != previous[:2]:
            self._angle_origin = world(px + dx, py + dy)
            if not self.fields[2].setManipulator(self._angle_origin, vector(*vx), vector(*vy)):
                raise ValueError('Fusion could not position the rotation handle.')

    def position(self, sketch, pivot_xy_mm):
        """Place all handles in root component coordinates, including occurrence sketches."""
        root, basis = _sketch_basis(sketch)
        pivot = tuple(pivot_xy_mm)
        if self.group.isVisible and self.root == root and self.plane_basis == basis and self._pivot == pivot:
            return
        self._updating = True
        try:
            self.root, self.plane_basis, self._pivot = root, basis, pivot
            if not self.fields:
                self.create_fields()
            values = self.values()
            self.group.isVisible = True
            for field in self.fields[:3]:
                field.isVisible = True
                field.isEnabled = True
            self._place_handles(values)
            self._last_values = values
        finally:
            self._updating = False

    def check_angle_origin(self, _args=None):
        # Fusion can initialize the angle glyph at the global origin after the
        # first preview. Restore it once the native control has been displayed.
        expected = self._angle_origin
        if expected is None or self._updating or not self.group.isVisible:
            return
        angle = self.fields[2]
        actual = angle.manipulatorOrigin
        if actual is not None and actual.distanceTo(expected) < 1e-8:
            self._angle_origin = None
            return
        _, vx, vy, _ = self.plane_basis
        vector = adsk.core.Vector3D.create
        self._updating = True
        try:
            angle.setManipulator(expected, vector(*vx), vector(*vy))
        finally:
            self._updating = False

    def hide(self):
        if self.group.isVisible:
            for field in self.fields[:3]:
                field.isEnabled = False
                field.isVisible = False
            self.group.isVisible = False
