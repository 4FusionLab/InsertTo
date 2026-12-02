"""Register Smart Insert in the sketch Insert menu."""

import traceback
from pathlib import Path

import adsk.core

from . import config, dialog, frame_link


_RESOURCES = Path(__file__).parent / 'resources'
_MENU_ID = '4FusionLab_InsertTo_SmartInsert'
_menu = None
_definition = None
_created = None
_sessions = []


class _Destroyed(adsk.core.CommandEventHandler):
    def notify(self, args):
        with open("/tmp/insertto-drag-detailed.log","a") as out: print("InsertTo.py/notify",file=out)
        for session, handler in _sessions:
            if handler is self:
                session.close()
        _sessions[:] = [pair for pair in _sessions if pair[1] is not self]


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        with open("/tmp/insertto-drag-detailed.log","a") as out: print("InsertTo.py/notify",file=out)
        try:
            session = dialog.attach(args.command)
            destroyed = _Destroyed()
            args.command.destroy.add(destroyed)
            _sessions.append((session, destroyed))
        except Exception:
            app = adsk.core.Application.get()
            app.log(traceback.format_exc())
            app.userInterface.messageBox('Could not open Smart Insert. See the Fusion log for details.')


def run(context):
    with open("/tmp/insertto-drag-detailed.log","a") as out: print("InsertTo.py/run",file=out)
    global _menu, _created, _definition
    if _menu and _menu.isValid:
        return

    ui = adsk.core.Application.get().userInterface
    workspace = ui.workspaces.itemById('FusionSolidEnvironment')
    sketch_tab = workspace.toolbarTabs.itemById('SketchTab') if workspace else None
    panel = sketch_tab.toolbarPanels.itemById('InsertPanel') if sketch_tab else None
    if not panel:
        raise RuntimeError('The sketch Insert panel is unavailable.')

    try:
        _definition = ui.commandDefinitions.addButtonDefinition(
            config.COMMAND_ID, 'SVG', config.DESCRIPTION, str(_RESOURCES / 'svg')
        )
        _created = _Created()
        _definition.commandCreated.add(_created)
        _menu = panel.controls.addDropDown(
            'Smart Insert', str(_RESOURCES / 'smart-insert'), _MENU_ID, 'SketchImportSVG', False
        )
        _menu.controls.addCommand(_definition)
        frame_link.install(adsk.core.Application.get())
    except Exception:
        stop(context)
        raise


def stop(context):
    with open("/tmp/insertto-drag-detailed.log","a") as out: print("InsertTo.py/stop",file=out)
    global _menu, _created, _definition
    try:
        frame_link.uninstall()
        if _menu and _menu.isValid:
            _menu.deleteMe()
        if _definition and _definition.isValid:
            _definition.deleteMe()
    finally:
        _menu = _created = _definition = None
        for session, _ in _sessions:
            session.close()
        _sessions.clear()
