"""Exercise Smart Insert's real command registration against Fusion event stand-ins."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import InsertTo
from InsertTo import config


class Event:
    def __init__(self):
        self.handlers = []

    def add(self, handler):
        self.handlers.append(handler)

    def remove(self, handler):
        self.handlers.remove(handler)

    def fire(self, args=None):
        for handler in self.handlers:
            handler.notify(args)


class SketchContextTests(unittest.TestCase):
    def setUp(self):
        class Sketch:
            isValid = True

            @staticmethod
            def cast(value):
                return value if isinstance(value, Sketch) else None

        self.sketch = Sketch()
        self.app = Mock(activeEditObject=None, activeDocument=object())
        ui = self.app.userInterface
        self.pending = Event()
        self.app.registerCustomEvent.return_value = self.pending
        self.app.fireCustomEvent.return_value = True
        self.app.documentActivated = Event()
        self.app.documentClosed = Event()
        ui.workspaceActivated = Event()
        ui.commandStarting = Event()
        ui.commandCreated = Event()
        ui.commandTerminated = Event()
        self.menu = Mock(isValid=True, isVisible=True)
        workspace = ui.workspaces.itemById.return_value
        panel = workspace.toolbarTabs.itemById.return_value.toolbarPanels.itemById.return_value
        panel.controls.addDropDown.return_value = self.menu
        self.commands = [Mock(isValid=True, commandCreated=Event()) for _ in range(2)]
        ui.commandDefinitions.addButtonDefinition.side_effect = self.commands
        core = SimpleNamespace(Application=SimpleNamespace(get=lambda: self.app))
        for kind in ('Command', 'CommandCreated', 'ApplicationCommand', 'Custom', 'Workspace', 'Document'):
            setattr(core, kind + 'EventHandler', object)
        sdk = SimpleNamespace(core=core, fusion=SimpleNamespace(Sketch=Sketch))
        modules = {'adsk': sdk, 'adsk.core': core, 'adsk.fusion': sdk.fusion}
        self.svg, self.trace = Mock(), Mock()
        from InsertTo import svg_geometry
        # The production subscription helper is SDK-independent and receives the event's handler type.
        with patch.dict(sys.modules, modules):
            from InsertTo import dialog
            spec = importlib.util.spec_from_file_location(
                'InsertTo._registration_under_test', Path(svg_geometry.__file__).with_name('InsertTo.py')
            )
            self.module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.module)
        self.enterContext(patch.object(self.module.dialog, 'attach', self.svg))
        self.enterContext(patch.object(InsertTo, 'trace_dialog', SimpleNamespace(TraceDialog=self.trace), create=True))
        self.enterContext(patch.object(self.module.frame_link, 'install'))
        self.enterContext(patch.object(self.module.frame_link, 'uninstall'))
        self.module.run(None)
        self.addCleanup(self.module.stop, None)

    def assert_available(self, enabled):
        self.assertEqual(self.menu.isVisible, enabled)
        for command in self.commands:
            self.assertEqual(command.controlDefinition.isVisible, enabled)
            self.assertEqual(command.controlDefinition.isEnabled, enabled)

    def test_enters_leaves_and_switches_documents(self):
        self.assert_available(False)
        self.app.activeEditObject = self.sketch
        self.app.userInterface.commandCreated.fire()
        self.app.userInterface.commandTerminated.fire()
        self.app.fireCustomEvent.assert_called_once()
        self.pending.fire()
        self.assert_available(True)
        self.app.activeEditObject = object()
        self.app.documentActivated.fire()
        self.pending.fire()
        self.assert_available(False)
        self.app.activeDocument = None
        self.app.documentClosed.fire()
        self.pending.fire()
        self.assert_available(False)
        self.module.stop(None)
        self.assertFalse(self.app.userInterface.commandStarting.handlers)
        self.assertFalse(self.pending.handlers)
        self.app.unregisterCustomEvent.assert_called_once()

    def test_shortcut_uses_current_context_even_before_deferred_refresh(self):
        self.app.activeEditObject = self.sketch
        self.pending.fire()
        self.app.activeEditObject = object()
        for identifier, definition, attach in zip(
            (config.COMMAND_ID, config.TRACE_COMMAND_ID), self.commands, (self.svg, self.trace)
        ):
            args = SimpleNamespace(commandId=identifier, isCanceled=False)
            self.app.userInterface.commandStarting.fire(args)
            self.assertTrue(args.isCanceled)
            definition.commandCreated.fire(SimpleNamespace(command=Mock()))
            attach.assert_not_called()
        other = SimpleNamespace(commandId='SketchLine', isCanceled=False)
        self.app.userInterface.commandStarting.fire(other)
        self.assertFalse(other.isCanceled)
        self.app.activeEditObject = self.sketch
        for identifier, definition, attach in zip(
            (config.COMMAND_ID, config.TRACE_COMMAND_ID), self.commands, (self.svg, self.trace)
        ):
            args = SimpleNamespace(commandId=identifier, isCanceled=False)
            self.app.userInterface.commandStarting.fire(args)
            self.assertFalse(args.isCanceled)
            command = Mock()
            definition.commandCreated.fire(SimpleNamespace(command=command))
            attach.assert_called_once_with(command)
