"""Planar Transform inputs and root-space sketch coordinates."""

import math

import adsk.core


class TransformControls:
    def __init__(self, inputs, length_units, *, native_handles=True):
        self.group = inputs.addGroupCommandInput('transformGroup', 'Transform')
        self.group.isVisible = False
        self.group.isExpanded = True
        self.length_units = length_units
        self.native_handles = native_handles
        self.fields = []
        self.root = self.plane_basis = self._pivot = None
        self._last_values = (0., 0., 0., 1.)
        self._updating = False
        self._angle_origin = None

    def create_fields(self):
        children = self.group.children
        real = adsk.core.ValueInput.createByReal
        if self.native_handles:
            # Fusion draws native manipulators even when their parent group is hidden.
            self.fields = [
                children.addDistanceValueCommandInput('offsetX', 'Move X', real(0)),
                children.addDistanceValueCommandInput('offsetY', 'Move Y', real(0)),
                children.addAngleValueCommandInput('rotateSVG', 'Rotation', real(0)),
            ]
        else:
            self.fields = [
                children.addValueInput('offsetX', 'Move X', self.length_units, real(0)),
                children.addValueInput('offsetY', 'Move Y', self.length_units, real(0)),
                children.addValueInput('rotateSVG', 'Rotation', 'deg', real(0)),
            ]
        self.fields.append(children.addValueInput('scaleSVG', 'Scale factor', '', real(1)))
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
            if self.native_handles:
                self._place_handles(values, previous=self._last_values)
            self._last_values = values
        finally:
            self._updating = False
        return True

    def apply_drag(self, values_mm):
        """Apply a canvas drag in sketch mm, radians and uniform factor."""
        if self._updating or self.plane_basis is None or not self.group.isVisible:
            return False
        x, y, angle, scale = values_mm
        if not all(map(math.isfinite, (x, y, angle, scale))) or scale <= 0:
            return False
        self._updating = True
        try:
            for field, value in zip(self.fields, (x / 10, y / 10, angle, scale)):
                if not math.isclose(field.value, value, rel_tol=1e-12, abs_tol=1e-12):
                    field.value = value
        finally:
            self._updating = False
        return self.read_drag()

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
        pivot = tuple(pivot_xy_mm)
        root = design.rootComponent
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
            if self.native_handles:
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
