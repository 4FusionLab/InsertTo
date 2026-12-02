"""Editable SVG width and height in Fusion document length units."""

import math
from pathlib import Path


_ICONS = Path(__file__).with_name('resources')


class SizeControls:
    def __init__(self, children, length_units):
        import adsk.core

        initial = adsk.core.ValueInput.createByReal
        table = children.addTableCommandInput('svgSizeTable', '', 3, '3:5:2')
        table.isFullWidth = True
        table.minimumVisibleRows = table.maximumVisibleRows = 2
        self.width = children.addValueInput('svgWidth', 'Width', length_units, initial(1.0))
        self.height = children.addValueInput('svgHeight', 'Height', length_units, initial(1.0))
        self.link = children.addBoolValueInput(
            'svgLockAspect', 'Link width and height', True, str(_ICONS / 'aspect-linked'), True
        )
        self.link.tooltip = 'Use the original drawing proportions when editing width or height.'
        self._fields = (self.width, self.height)
        self._reset_ids = ('resetSvgWidth', 'resetSvgHeight')
        for axis, (field, reset_id, name) in enumerate(zip(self._fields, self._reset_ids, ('Width', 'Height'))):
            field.minimumValue = 0
            field.isMinimumLimited = True
            field.isMinimumInclusive = True  # A vertical or horizontal drawing has one zero axis.
            label = children.addTextBoxCommandInput(f'{field.id}Label', '', name, 1, True)
            button = children.addBoolValueInput(reset_id, f'Reset {name}', False, '', False)
            button.text = 'Reset'
            button.tooltip = f'Restore {name.lower()} to the size for the current placement.'
            table.addCommandInput(label, axis, 0)
            table.addCommandInput(field, axis, 1)
            table.addCommandInput(button, axis, 2)
        self._base = None
        self._factors = [1., 1.]
        self._display_mm = (None, None)
        self._last_edited = None
        self._locked = True
        self._syncing = False

    def handles(self, input_id):
        return not self._syncing and input_id in (self.width.id, self.height.id, self.link.id, *self._reset_ids)

    def changed(self, input_id):
        if not self.handles(input_id):
            return False
        if input_id in self._reset_ids:
            self.reset(self._reset_ids.index(input_id))
            return True
        if input_id == self.link.id:
            if self.link.value == self._locked:
                return False
            self._locked = self.link.value
            icon = _ICONS / ('aspect-linked' if self.link.value else 'aspect-unlinked')
            if self.link.resourceFolder != str(icon):
                self._syncing = True
                try:
                    self.link.resourceFolder = str(icon)
                finally:
                    self._syncing = False
            if self.link.value and self._last_edited is None:
                self._last_edited = 0
            return True

        axis = 0 if input_id == self.width.id else 1
        if self._base is None or self._base[axis] == 0:
            return False
        field = self._fields[axis]
        if not field.isValidExpression or not math.isfinite(field.value) or field.value <= 0:
            return True  # Keep the entered expression; update reports the validation error.
        mm = field.value * 10
        if math.isclose(mm, self._display_mm[axis], rel_tol=1e-12, abs_tol=1e-10):
            return False
        self._last_edited = axis
        self._factors[axis] = mm / self._base[axis]
        return True

    def reset(self, axis=None):
        axes = (0, 1) if axis is None or self.link.value else (axis,)
        self._last_edited = None
        self._syncing = True
        try:
            for i in axes:
                self._factors[i] = 1.
                if self._base is not None:
                    self._fields[i].value = self._base[i] / 10
        finally:
            self._syncing = False

    def update(self, base_width_mm, base_height_mm, aspect_of_original_w_over_h):
        """Show pre-scale dimensions and return corrections relative to the current fitted size."""
        base = (base_width_mm, base_height_mm)
        if any(not math.isfinite(length) or length < 0 for length in base):
            raise ValueError('The selected SVG bounds have invalid dimensions.')
        if self._base:
            for field, previous in zip(self._fields, self._base):
                if previous > 0 and (not field.isValidExpression or
                                     not math.isfinite(field.value) or field.value <= 0):
                    raise ValueError('Enter a positive length for Width and Height.')

        self._base = base
        ratio = aspect_of_original_w_over_h
        can_link = min(base) > 0 and ratio is not None and math.isfinite(ratio) and ratio > 0
        axis = self._last_edited
        if self.link.value and axis is not None and base[axis] > 0:
            other = 1 - axis
            if can_link:
                length = base[axis] * self._factors[axis]
                opposite = length / ratio if axis == 0 else length * ratio
                self._factors[other] = opposite / base[other]
            elif base[other] == 0:
                self._factors[other] = self._factors[axis]

        self._display_mm = tuple(length * factor for length, factor in zip(base, self._factors))
        if not all(map(math.isfinite, self._display_mm)):
            raise ValueError('The requested SVG dimensions are too large.')
        self._syncing = True
        try:
            if self.link.isEnabled != can_link:
                self.link.isEnabled = can_link
            for field, length, mm in zip(self._fields, base, self._display_mm):
                if field.isEnabled != (length > 0):
                    field.isEnabled = length > 0
                cm = mm / 10
                if not math.isclose(field.value, cm, rel_tol=1e-12, abs_tol=1e-11):
                    field.value = cm
        finally:
            self._syncing = False
        return tuple(self._factors)
