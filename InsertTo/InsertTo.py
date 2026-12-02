"""Register Smart Insert in the sketch Insert menu."""

import traceback
from pathlib import Path

import adsk.core
import adsk.fusion

from . import config, dialog, frame_link


_RESOURCES = Path(__file__).parent / 'resources'
_MENU_ID = '4FusionLab_InsertTo_SmartInsert'
_menu = None
_definitions = []
_created = []
_sessions = []
_context = None


def _editing_sketch(app):
    sketch = adsk.fusion.Sketch.cast(app.activeEditObject) if app.activeDocument else None
    return bool(sketch and sketch.isValid)


class _SketchContext:
    """Refresh after Fusion finishes switching edit objects, and guard each launch immediately."""

    event_id = _MENU_ID + '_UpdateContext'

    def __init__(self, app):
        self.app = app
        self.listeners = []
        self.pending = False
        self.event = None

    def start(self):
        ui = self.app.userInterface
        self.event = self.app.registerCustomEvent(self.event_id)
        for event, base, callback in (
            (self.event, adsk.core.CustomEventHandler, self.refresh),
            (ui.commandStarting, adsk.core.ApplicationCommandEventHandler, self.starting),
            (ui.commandCreated, adsk.core.ApplicationCommandEventHandler, self.schedule),
            (ui.commandTerminated, adsk.core.ApplicationCommandEventHandler, self.schedule),
            (ui.workspaceActivated, adsk.core.WorkspaceEventHandler, self.schedule),
            (self.app.documentActivated, adsk.core.DocumentEventHandler, self.schedule),
            (self.app.documentClosed, adsk.core.DocumentEventHandler, self.schedule),
        ):
            self.listeners.append((event, dialog._listen(event, base, callback)))
        self.refresh()

    def schedule(self, args):
        if not self.pending:
            self.pending = self.app.fireCustomEvent(self.event_id)

    def starting(self, args):
        if args.commandId in (config.COMMAND_ID, config.TRACE_COMMAND_ID):
            if not _editing_sketch(self.app):
                args.isCanceled = True

    def refresh(self, args=None):
        self.pending = False
        editing = _editing_sketch(self.app)
        if _menu.isVisible != editing:
            _menu.isVisible = editing
        for definition in _definitions:
            control = definition.controlDefinition
            if control.isEnabled != editing:
                control.isEnabled = editing
            if control.isVisible != editing:
                control.isVisible = editing

    def close(self):
        for event, handler in reversed(self.listeners):
            event.remove(handler)
        self.listeners.clear()
        if self.event:
            self.app.unregisterCustomEvent(self.event_id)


class _Destroyed(adsk.core.CommandEventHandler):
    def notify(self, args):
        for session, handler in _sessions:
            if handler is self:
                session.close()
        _sessions[:] = [pair for pair in _sessions if pair[1] is not self]


class _Created(adsk.core.CommandCreatedEventHandler):
    def __init__(self, attach):
        super().__init__()
        self.attach = attach

    def notify(self, args):
        try:
            if not _editing_sketch(adsk.core.Application.get()):
                return
            session = self.attach(args.command)
            destroyed = _Destroyed()
            args.command.destroy.add(destroyed)
            _sessions.append((session, destroyed))
        except Exception:
            app = adsk.core.Application.get()
            app.log(traceback.format_exc())
            app.userInterface.messageBox('Could not open Smart Insert. See the Fusion log for details.')


def run(context):
    global _menu, _context
    if _menu and _menu.isValid:
        return

    app = adsk.core.Application.get()
    ui = app.userInterface
    workspace = ui.workspaces.itemById('FusionSolidEnvironment')
    sketch_tab = workspace.toolbarTabs.itemById('SketchTab') if workspace else None
    panel = sketch_tab.toolbarPanels.itemById('InsertPanel') if sketch_tab else None
    if not panel:
        raise RuntimeError('The sketch Insert panel is unavailable.')

    try:
        from . import trace_dialog

        _menu = panel.controls.addDropDown(
            'Smart Insert', str(_RESOURCES / 'smart-insert'), _MENU_ID, 'SketchImportSVG', False
        )
        for identifier, label, description, resources, attach in (
            (config.COMMAND_ID, 'SVG', config.DESCRIPTION, str(_RESOURCES / 'svg'), dialog.attach),
            (config.TRACE_COMMAND_ID, 'Trace Image', 'Trace a PNG or JPEG as closed sketch curves.',
             '', trace_dialog.TraceDialog),
        ):
            definition = ui.commandDefinitions.addButtonDefinition(identifier, label, description, resources)
            _definitions.append(definition)
            created = _Created(attach)
            _created.append(created)
            definition.commandCreated.add(created)
            _menu.controls.addCommand(definition)
        _context = _SketchContext(app)
        _context.start()
        frame_link.install(app)
    except Exception:
        stop(context)
        raise


def stop(context):
    global _menu, _context
    try:
        if _context is not None:
            _context.close()
            _context = None
        frame_link.uninstall()
        if _menu and _menu.isValid:
            _menu.deleteMe()
        for definition in reversed(_definitions):
            if definition.isValid:
                definition.deleteMe()
    finally:
        _menu = None
        _definitions.clear()
        _created.clear()
        for session, _ in _sessions:
            session.close()
        _sessions.clear()
