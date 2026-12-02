"""Register Smart Insert in the sketch Insert menu."""

import traceback
from pathlib import Path

import adsk.core

from . import config, dialog, frame_link


_RESOURCES = Path(__file__).parent / 'resources'
_MENU_ID = '4FusionLab_InsertTo_SmartInsert'
_menu = None
_definitions = []
_created = []
_sessions = []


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
            session = self.attach(args.command)
            destroyed = _Destroyed()
            args.command.destroy.add(destroyed)
            _sessions.append((session, destroyed))
        except Exception:
            app = adsk.core.Application.get()
            app.log(traceback.format_exc())
            app.userInterface.messageBox('Could not open Smart Insert. See the Fusion log for details.')


def run(context):
    global _menu
    if _menu and _menu.isValid:
        return

    ui = adsk.core.Application.get().userInterface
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
        frame_link.install(adsk.core.Application.get())
    except Exception:
        stop(context)
        raise


def stop(context):
    global _menu
    try:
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
