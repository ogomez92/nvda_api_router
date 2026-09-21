# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""Tests for controllerHooks against the installed NVDA's nvdaHelperLocal.dll.

The DLL is loaded into the test process, where no RPC server runs. Its exported
function pointers are real, though, so the tests point them at stand-ins for
NVDA's callbacks, let ControllerHooks swap them, and then call through the
pointers exactly as nvdaHelperLocal's RPC entry points do. NVDA's Python modules
are replaced by small stubs.
"""

import enum
import glob
import logging
import os
import struct
import sys
import types
import unittest
from ctypes import CDLL, c_void_p, cast
from xml.etree import ElementTree

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PLUGIN_DIR = os.path.join(_ROOT_DIR, "addon", "globalPlugins", "apiRouter")
_NVDA_DIR = os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "NVDA")
_ARCH_DIR = "x64" if struct.calcsize("P") == 8 else "x86"
_EXPORTS = (
	"_nvdaController_speakText",
	"_nvdaController_speakSsml",
	"_nvdaController_cancelSpeech",
	"_nvdaController_brailleMessage",
)


def _findHelperDll() -> str | None:
	candidates = sorted(glob.glob(os.path.join(_NVDA_DIR, "lib", "*", _ARCH_DIR, "nvdaHelperLocal.dll")))
	return candidates[-1] if candidates else None


class _Focus:
	SLEEP_FULL = "full"

	def __init__(self):
		self.sleepMode = None


class _CallbackCommand:
	def __init__(self, callback, name=None):
		self._callback = callback

	def run(self, *args, **kwargs):
		return self._callback(*args, **kwargs)


class _SsmlParser:
	"""Just enough of NVDA's SsmlParser: marks become CallbackCommands, malformed XML raises."""

	def __init__(self, markCallback=None):
		self._markCallback = markCallback

	def convertFromXml(self, xml):
		sequence = []
		for element in ElementTree.fromstring(xml).iter():
			if element.tag == "mark" and self._markCallback is not None:
				name = element.get("name")
				sequence.append(_CallbackCommand(lambda name=name: self._markCallback(name)))
			elif element.text and element.text.strip():
				sequence.append(element.text.strip())
		return sequence


class _SymbolLevel(enum.IntEnum):
	NONE = 0
	SOME = 100
	MOST = 200
	ALL = 300
	CHAR = 1000
	UNCHANGED = -1


class _SpeechPriority(enum.IntEnum):
	NORMAL = 0
	NEXT = 1
	NOW = 2


class _Log(logging.Logger):
	def debugWarning(self, msg, *args, **kwargs):
		self.debug(msg, *args, **kwargs)


def _module(name: str, **attributes) -> types.ModuleType:
	module = types.ModuleType(name)
	module.__dict__.update(attributes)
	sys.modules[name] = module
	return module


_helperDllPath = _findHelperDll()


@unittest.skipUnless(_helperDllPath, "The installed NVDA's nvdaHelperLocal.dll was not found")
class TestControllerHooks(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		os.add_dll_directory(_NVDA_DIR)
		cls.dll = CDLL(_helperDllPath)
		cls.focus = _Focus()
		cls.reachedMarks: list[str] = []
		cls._savedModules = {
			name: sys.modules.get(name)
			for name in (
				"api",
				"NVDAHelper",
				"characterProcessing",
				"logHandler",
				"speech",
				"speech.commands",
				"speech.priorities",
				"speechXml",
				"apiRouter",
				"apiRouter.routing",
				"apiRouter.controllerHooks",
			)
		}
		_module("api", getFocusObject=lambda: cls.focus)
		localLib = types.SimpleNamespace(
			dll=cls.dll, nvdaController_onSsmlMarkReached=cls.reachedMarks.append
		)
		cls.nvdaHelper = _module("NVDAHelper", localLib=localLib)
		_module("characterProcessing", SymbolLevel=_SymbolLevel)
		_module("logHandler", log=_Log("apiRouterTest", logging.CRITICAL))
		_module("speech", __path__=[])
		_module("speech.commands", CallbackCommand=_CallbackCommand)
		_module("speech.priorities", SpeechPriority=_SpeechPriority)
		_module("speechXml", SsmlParser=_SsmlParser)
		# A bare package, so the plugin's relative imports work without running its __init__.
		_module("apiRouter", __path__=[_PLUGIN_DIR])
		from apiRouter import controllerHooks, routing

		cls.hooksModule = controllerHooks
		cls.Channel = routing.Channel

	@classmethod
	def tearDownClass(cls):
		for name, module in cls._savedModules.items():
			if module is None:
				sys.modules.pop(name, None)
			else:
				sys.modules[name] = module

	def setUp(self):
		hooksModule = self.hooksModule
		self.slots = {name: c_void_p.in_dll(self.dll, name) for name in _EXPORTS}
		self._initialAddresses = {name: slot.value for name, slot in self.slots.items()}
		self.originalCalls: list[tuple] = []
		self.focus.sleepMode = None
		self.reachedMarks.clear()

		def original(name, result):
			def handler(*args):
				self.originalCalls.append((name, *args))
				return result

			return handler

		# Stand-ins for NVDAHelper's callbacks, with distinctive results to check they come back unchanged.
		self.originals = {
			"_nvdaController_speakText": hooksModule._SpeakTextFunc(original("speakText", 1001)),
			"_nvdaController_speakSsml": hooksModule._SpeakSsmlFunc(original("speakSsml", 1002)),
			"_nvdaController_cancelSpeech": hooksModule._CancelSpeechFunc(original("cancelSpeech", 1003)),
			"_nvdaController_brailleMessage": hooksModule._BrailleMessageFunc(
				original("brailleMessage", 1004)
			),
		}
		for name, callback in self.originals.items():
			self.slots[name].value = self._address(callback)
		self.decisions: list[tuple] = []
		self.block = False
		self.hooks = hooksModule.ControllerHooks(self._decide)
		self.hooks.install()

	def tearDown(self):
		self.hooks.uninstall()
		for name, address in self._initialAddresses.items():
			self.slots[name].value = address

	def _decide(self, channel, processId):
		self.decisions.append((channel, processId))
		if isinstance(self.block, Exception):
			raise self.block
		return self.block

	@staticmethod
	def _address(callback) -> int:
		return cast(callback, c_void_p).value

	def _viaDll(self, name: str):
		"""Calls through the exported pointer, as nvdaHelperLocal's RPC entry point does."""
		prototype = {
			"_nvdaController_speakText": self.hooksModule._SpeakTextFunc,
			"_nvdaController_speakSsml": self.hooksModule._SpeakSsmlFunc,
			"_nvdaController_cancelSpeech": self.hooksModule._CancelSpeechFunc,
			"_nvdaController_brailleMessage": self.hooksModule._BrailleMessageFunc,
		}[name]
		return prototype(self.slots[name].value)

	def test_installReplacesEveryPointer(self):
		for name in _EXPORTS:
			with self.subTest(name=name):
				self.assertNotEqual(self.slots[name].value, self._address(self.originals[name]))

	def test_allowedCallsReachNvdaWithArgumentsAndResultUnchanged(self):
		self.assertEqual(self._viaDll("_nvdaController_speakText")("héllo"), 1001)
		self.assertEqual(self._viaDll("_nvdaController_speakSsml")("<speak>x</speak>", -1, 2, True), 1002)
		self.assertEqual(self._viaDll("_nvdaController_cancelSpeech")(), 1003)
		self.assertEqual(self._viaDll("_nvdaController_brailleMessage")("dots"), 1004)
		self.assertEqual(
			self.originalCalls,
			[
				("speakText", "héllo"),
				("speakSsml", "<speak>x</speak>", -1, 2, True),
				("cancelSpeech",),
				("brailleMessage", "dots"),
			],
		)

	def test_eachCallIsDecidedOnItsChannel(self):
		self._viaDll("_nvdaController_speakText")("a")
		self._viaDll("_nvdaController_speakSsml")("<speak>a</speak>", -1, 0, True)
		self._viaDll("_nvdaController_cancelSpeech")()
		self._viaDll("_nvdaController_brailleMessage")("a")
		Channel = self.Channel
		self.assertEqual(
			[channel for channel, _processId in self.decisions],
			[Channel.SPEECH, Channel.SPEECH, Channel.CANCEL_SPEECH, Channel.BRAILLE],
		)
		# Outside an RPC call there is no client process to report.
		self.assertEqual({processId for _channel, processId in self.decisions}, {None})

	def test_blockedCallsSucceedWithoutReachingNvda(self):
		self.block = True
		self.assertEqual(self._viaDll("_nvdaController_speakText")("secret"), 0)
		self.assertEqual(self._viaDll("_nvdaController_speakSsml")("<speak>x</speak>", -1, 0, True), 0)
		self.assertEqual(self._viaDll("_nvdaController_cancelSpeech")(), 0)
		self.assertEqual(self._viaDll("_nvdaController_brailleMessage")("secret"), 0)
		self.assertEqual(self.originalCalls, [])

	def test_blockedCallsInSleepModeGetNvdasOwnAnswer(self):
		self.block = True
		self.focus.sleepMode = _Focus.SLEEP_FULL
		self.assertEqual(self._viaDll("_nvdaController_speakText")("x"), 1001)
		self.assertEqual(self.originalCalls, [("speakText", "x")])

	def test_decisionErrorsLetTheCallThrough(self):
		self.block = RuntimeError("boom")
		self.assertEqual(self._viaDll("_nvdaController_speakText")("x"), 1001)

	def test_mutedSynchronousSsmlReportsEveryMarkInOrder(self):
		self.block = True
		ssml = '<speak>One <mark name="first"/> two <mark name="second"/> three</speak>'
		self.assertEqual(self._viaDll("_nvdaController_speakSsml")(ssml, -1, 0, False), 0)
		self.assertEqual(self.reachedMarks, ["first", "second"])
		self.assertEqual(self.originalCalls, [])

	def test_mutedAsynchronousSsmlReportsNoMarks(self):
		self.block = True
		ssml = '<speak>One <mark name="first"/></speak>'
		self.assertEqual(self._viaDll("_nvdaController_speakSsml")(ssml, -1, 0, True), 0)
		self.assertEqual(self.reachedMarks, [])

	def test_mutedSsmlKeepsNvdasValidationErrors(self):
		self.block = True
		speakSsml = self._viaDll("_nvdaController_speakSsml")
		invalidParameter = self.hooksModule.ERROR_INVALID_PARAMETER
		self.assertEqual(speakSsml("<speak>unclosed", -1, 0, True), invalidParameter)
		self.assertEqual(speakSsml("<speak>x</speak>", 12345, 0, True), invalidParameter)
		self.assertEqual(speakSsml("<speak>x</speak>", -1, 99, True), invalidParameter)
		self.assertEqual(self.originalCalls, [])

	def test_uninstallRestoresNvdasPointers(self):
		self.hooks.uninstall()
		for name in _EXPORTS:
			with self.subTest(name=name):
				self.assertEqual(self.slots[name].value, self._address(self.originals[name]))

	def test_uninstallUnderAnotherHookLeavesItAndPassesThrough(self):
		slot = self.slots["_nvdaController_speakText"]
		ourAddress = slot.value
		ours = self._viaDll("_nvdaController_speakText")

		def laterHook(text):
			return ours(text)

		later = self.hooksModule._SpeakTextFunc(laterHook)
		slot.value = self._address(later)
		self.block = True
		self.hooks.uninstall()
		self.assertEqual(slot.value, self._address(later))
		# Still chained under the other hook, the old hook now lets everything through.
		self.assertEqual(self._viaDll("_nvdaController_speakText")("x"), 1001)
		self.assertEqual(self.decisions, [])
		slot.value = ourAddress

	def test_callbacksAreKeptAliveOnNvdaHelper(self):
		keptAlive = getattr(self.nvdaHelper, self.hooksModule._KEEP_ALIVE_ATTR)
		addresses = {self._address(callback) for callback in keptAlive}
		for name in _EXPORTS:
			with self.subTest(name=name):
				self.assertIn(self.slots[name].value, addresses)

	def test_processExecutableOfThisProcess(self):
		executable = self.hooksModule.getProcessExecutable(os.getpid())
		# A virtual environment's python.exe only launches the base interpreter, which is this process.
		self.assertTrue(os.path.isfile(executable), executable)
		self.assertTrue(os.path.basename(executable).lower().startswith("python"), executable)

	def test_processExecutableOfMissingProcess(self):
		# Process IDs are multiples of four, so this one never exists.
		self.assertIsNone(self.hooksModule.getProcessExecutable(0xFFFFFFF1))


if __name__ == "__main__":
	unittest.main()
