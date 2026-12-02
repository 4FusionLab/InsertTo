"""Planar Fusion triad shared by the Transform fields and the on-canvas handles."""

import math

import adsk.core


class TransformControls:
    def __init__(self, inputs, length_units):
        self.group = inputs.addGroupCommandInput('transformGroup', 'Transform')
        children = self.group.children
        real = adsk.core.ValueInput.createByReal
        self.fields = [
            children.addValueInput('offsetX', 'Move X', length_units, real(0)),
            children.addValueInput('offsetY', 'Move Y', length_units, real(0)),
            children.addValueInput('rotateSVG', 'Rotation', 'deg', real(0)),
            children.addValueInput('scaleSVG', 'Scale factor', '', real(1)),
        ]
        self.fields[-1].minimumValue = 0
        self.fields[-1].isMinimumLimited = True
        self.fields[-1].isMinimumInclusive = False
        self._properties = ('xTranslation', 'yTranslation', 'zRotation', 'xYPlaneScaleFactor')
        self._last_values = (0., 0., 0., 1.)
        self.group.isExpanded = True
        self.group.isVisible = False
        self.triad = None
        self._basis = None
        self._updating = False

    def handles(self, input_id):
        return not self._updating and (
            input_id == 'placementTransform' or any(f.id == input_id for f in self.fields)
        )

    def changed(self, input_id):
        if self._updating:
            return False
        for field, prop in zip(self.fields, self._properties):
            if field.id == input_id and field.isValidExpression and self.triad:
                if prop == 'xYPlaneScaleFactor' and field.value <= 0:
                    return False
                self._updating = True
                try:
                    setattr(self.triad, prop, field.value)
                    self._last_values = self._triad_values()
                finally:
                    self._updating = False
                return True
        return self.read_drag()

    def _triad_values(self):
        return tuple(getattr(self.triad, prop) for prop in self._properties)

    def read_drag(self):
        if self._updating or self.triad is None or not self.group.isVisible:
            return False
        values = self._triad_values()
        if all(math.isclose(a, b, abs_tol=1e-10) for a, b in zip(values, self._last_values)):
            return False
        self._updating = True
        try:
            for field, previous, current in zip(self.fields, self._last_values, values):
                if not math.isclose(previous, current, abs_tol=1e-10):
                    field.value = current
            self._last_values = values
        finally:
            self._updating = False
        return True

    def hide(self):
        if self.group.isVisible:
            self.group.isVisible = False

    def values(self):
        if not all(f.isValidExpression for f in self.fields):
            raise ValueError('Enter valid Transform distances, angle and scale.')
        x, y, angle, factor = (field.value for field in self.fields)
        if not all(map(math.isfinite, (x, y, angle, factor))) or factor <= 0:
            raise ValueError('Transform requires a positive scale and finite coordinates.')
        return x * 10, y * 10, angle, factor

    def position(self, sketch, pivot_xy_mm):
        """Keep the original triad basis stable throughout dragging and preview rollback."""
        if sketch.assemblyContext is None:
            occurrence = sketch.parentComponent.parentDesign.activeOccurrence
            if occurrence and occurrence.component == sketch.parentComponent:
                sketch = sketch.createForAssemblyContext(occurrence)
        point = adsk.core.Point3D.create
        x, y = (v / 10 for v in pivot_xy_mm)
        origin = sketch.sketchToModelSpace(point(x, y, 0))
        vx = origin.vectorTo(sketch.sketchToModelSpace(point(x + 1, y, 0)))
        vy = origin.vectorTo(sketch.sketchToModelSpace(point(x, y + 1, 0)))
        basis = (*origin.asArray(), *vx.asArray(), *vy.asArray())
        if self._basis and all(abs(a - b) < 1e-8 for a, b in zip(self._basis, basis)):
            if not self.group.isVisible:
                self.group.isVisible = True
            return

        self._updating = True
        try:
            if self.triad:
                self.triad.deleteMe()
                self.triad = None
                self._basis = None
            initial = adsk.core.Matrix3D.create()
            initial.setWithCoordinateSystem(origin, vx, vy, vx.crossProduct(vy))
            triad = self.group.children.addTriadCommandInput('placementTransform', initial)
            self.triad = triad
            triad.hideAll()
            triad.isXTranslationVisible = True
            triad.isYTranslationVisible = True
            triad.isXYPlaneTranslationVisible = True
            triad.isZRotationVisible = True
            triad.isXYPlaneScalingVisible = True
            for prop, field in zip(self._properties, self.fields):
                setattr(triad, prop, field.value)
            self._last_values = self._triad_values()
            self._basis = basis
            self.group.isVisible = True
            triad.isVisible = True
            triad.isEnabled = True
        finally:
            self._updating = False
