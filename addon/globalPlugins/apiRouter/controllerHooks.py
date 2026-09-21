# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""Interception of the NVDA Controller API.

Applications talk to NVDA through nvdaControllerClient.dll, which makes local
RPC calls into nvdaHelperLocal.dll inside NVDA. For every public call,
nvdaHelperLocal forwards to an exported function pointer
(``_nvdaController_speakText`` and friends) that NVDAHelper points at a Python
callback when NVDA starts. This module swaps those pointers for its own
callbacks. Each one asks a decision function whether the call must be
swallowed, and otherwise chains to whatever the pointer held before, normally
NVDA's own implementation.

The callbacks run on RPC worker threads, inside the RPC call itself, which is
what lets I_RpcBindingInqLocalClientPID tell which process made the call.
NVDAHelper's own requestRegistration relies on the same thing.
"""

from collections.abc import Callable
from ctypes import (
	CDLL,
	POINTER,
	WINFUNCTYPE,
	WinDLL,
	byref,
	c_bool,
	c_int,
	c_long,
	c_ulong,
	c_void_p,
	c_wchar_p,
	cast,
	create_unicode_buffer,
)
from ctypes.wintypes import BOOL, DWORD, HANDLE, LPWSTR
from typing import Any

import api
import NVDAHelper
from characterProcessing import SymbolLevel
from logHandler import log
from speech.commands import CallbackCommand
from speech.priorities import SpeechPriority
from speechXml import SsmlParser

from .routing import Channel

ERROR_SUCCESS = 0
ERROR_INVALID_PARAMETER = 0x57
ERROR_CALL_NOT_IMPLEMENTED = 0x78
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
#: Longest path QueryFullProcessImageName can return, in characters.
_MAX_PATH_CHARS = 32768
#: Attribute of the NVDAHelper module holding every callback ever handed to nvdaHelperLocal.
_KEEP_ALIVE_ATTR = "_apiRouterCallbacks"

# Private WinDLL instances, so these argtypes never clash with other users of ctypes.windll.
_kernel32 = WinDLL("kernel32")
_OpenProcess = _kernel32.OpenProcess
_OpenProcess.argtypes = (DWORD, BOOL, DWORD)
_OpenProcess.restype = HANDLE
_QueryFullProcessImageName = _kernel32.QueryFullProcessImageNameW
_QueryFullProcessImageName.argtypes = (HANDLE, DWORD, LPWSTR, POINTER(DWORD))
_QueryFullProcessImageName.restype = BOOL
_CloseHandle = _kernel32.CloseHandle
_CloseHandle.argtypes = (HANDLE,)
_CloseHandle.restype = BOOL
_rpcrt4 = WinDLL("rpcrt4")
_I_RpcBindingInqLocalClientPID = _rpcrt4.I_RpcBindingInqLocalClientPID
_I_RpcBindingInqLocalClientPID.argtypes = (c_void_p, POINTER(c_ulong))
_I_RpcBindingInqLocalClientPID.restype = c_long

# Signatures of the exported pointers, matching NVDAHelper's own callbacks.
_SpeakTextFunc = WINFUNCTYPE(c_long, c_wchar_p)
_SpeakSsmlFunc = WINFUNCTYPE(c_long, c_wchar_p, c_int, c_int, c_bool)
_CancelSpeechFunc = WINFUNCTYPE(c_long)
_BrailleMessageFunc = WINFUNCTYPE(c_long, c_wchar_p)

#: Decides whether an API call must be swallowed. Called on RPC threads with the
#: kind of call and the calling process ID, or None when it could not be determined.
DecisionFunc = Callable[[Channel, int | None], bool]


def getCallerProcessId() -> int | None:
	"""The ID of the process that made the RPC call being served on this thread, if any."""
	pid = c_ulong()
	if _I_RpcBindingInqLocalClientPID(None, byref(pid)) != 0 or not pid.value:
		return None
	return pid.value


def getProcessExecutable(processId: int) -> str | None:
	"""The full path of the executable running as processId, or None when it cannot be queried.

	Cheap enough to call on every API call (a handle open and one query), which
	avoids caching by process ID and misattributing messages when an ID is reused.
	"""
	handle = _OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, processId)
	if not handle:
		return None
	try:
		size = DWORD(_MAX_PATH_CHARS)
		buffer = create_unicode_buffer(size.value)
		if not _QueryFullProcessImageName(handle, 0, buffer, byref(size)):
			return None
		return buffer.value
	finally:
		_CloseHandle(handle)


def _getLocalDll() -> CDLL:
	"""nvdaHelperLocal.dll as loaded by NVDA.

	Since NVDA 2026.1 NVDAHelper.localLib is a module wrapping the DLL;
	before that it was the DLL itself.
	"""
	localLib = NVDAHelper.localLib
	return getattr(localLib, "dll", localLib)


def _keepAlive(callback: Any) -> None:
	"""Keeps a ctypes callback alive for as long as NVDA runs.

	Once its address has been written into nvdaHelperLocal, a callback must never
	be freed: an RPC thread may be running it while we unhook, and another add-on
	that hooked after us calls it as its "previous" function. Reloading plugins
	deletes this module, so the references live on NVDAHelper, which lasts as long as NVDA.
	"""
	callbacks: list[Any] | None = getattr(NVDAHelper, _KEEP_ALIVE_ATTR, None)
	if callbacks is None:
		callbacks = []
		setattr(NVDAHelper, _KEEP_ALIVE_ATTR, callbacks)
	callbacks.append(callback)


def _swallowSsml(ssml: str, symbolLevel: int, priority: int, asynchronous: bool) -> int:
	"""Answers a muted speakSsml call as NVDA would have, without speaking anything.

	NVDA validates the symbol level, the priority and the SSML itself before
	speaking, so invalid calls get the same error as usual. A synchronous call only
	returns once speech is done, having reported every SSML mark on the way, so
	every mark is reported straight away, in document order, before succeeding.
	"""
	try:
		SymbolLevel(symbolLevel)
		SpeechPriority(priority)
	except ValueError:
		return ERROR_INVALID_PARAMETER
	reachedMarks: list[str] = []
	try:
		sequence = SsmlParser(reachedMarks.append).convertFromXml(ssml) if ssml is not None else []
	except Exception:
		log.debugWarning("Invalid SSML from a muted application", exc_info=True)
		return ERROR_INVALID_PARAMETER
	if asynchronous:
		return ERROR_SUCCESS
	try:
		# SsmlParser only emits CallbackCommands for marks; running one records its name.
		for item in sequence:
			if isinstance(item, CallbackCommand):
				item.run()
		onSsmlMarkReached = NVDAHelper.localLib.nvdaController_onSsmlMarkReached
		for name in reachedMarks:
			onSsmlMarkReached(name)
	except Exception:
		log.error("Could not report SSML marks to a muted application", exc_info=True)
	return ERROR_SUCCESS


class _PointerHook:
	"""Replaces one exported function pointer of nvdaHelperLocal, remembering what it held."""

	def __init__(self, dll: CDLL, exportName: str, prototype: Any, handler: Callable[..., int]):
		"""
		:raises ValueError: The DLL does not export exportName (older NVDA versions).
		"""
		self.exportName = exportName
		self._slot = c_void_p.in_dll(dll, exportName)
		self._prototype = prototype
		self._callback = prototype(handler)
		_keepAlive(self._callback)
		self._address: int | None = cast(self._callback, c_void_p).value
		self._previousAddress: int | None = None
		#: The function this hook chains to, normally NVDA's own implementation.
		self.previous: Any = None

	def install(self) -> None:
		self._previousAddress = self._slot.value
		if self._previousAddress:
			self.previous = self._prototype(self._previousAddress)
		self._slot.value = self._address

	def uninstall(self) -> bool:
		"""Restores the previous pointer.

		:returns: False when something hooked this pointer after us; our callback is then left in the chain.
		"""
		if self._slot.value != self._address:
			return False
		self._slot.value = self._previousAddress
		return True


class ControllerHooks:
	"""Routes the public NVDA Controller API calls through a decision function."""

	def __init__(self, decide: DecisionFunc):
		self._decide: DecisionFunc | None = decide
		self._active = False
		dll = _getLocalDll()
		self._hooks: dict[str, _PointerHook] = {}
		for exportName, prototype, handler in (
			("_nvdaController_speakText", _SpeakTextFunc, self._speakText),
			("_nvdaController_speakSsml", _SpeakSsmlFunc, self._speakSsml),
			("_nvdaController_cancelSpeech", _CancelSpeechFunc, self._cancelSpeech),
			("_nvdaController_brailleMessage", _BrailleMessageFunc, self._brailleMessage),
		):
			try:
				self._hooks[exportName] = _PointerHook(dll, exportName, prototype, handler)
			except ValueError:
				log.debugWarning(
					f"{exportName} is not exported by this version of NVDA; it will not be routed"
				)

	def install(self) -> None:
		for hook in self._hooks.values():
			hook.install()
		self._active = True
		log.debug(f"API Router hooked {', '.join(self._hooks)}")

	def uninstall(self) -> None:
		self._active = False
		self._decide = None
		for hook in self._hooks.values():
			if not hook.uninstall():
				log.warning(
					f"{hook.exportName} was hooked again after the API Router; "
					"leaving the API Router's hook in place, passing every call through",
				)

	def _shouldBlock(self, channel: Channel) -> bool:
		"""Whether the call being served on this RPC thread must be swallowed. Never raises."""
		decide = self._decide
		if not self._active or decide is None:
			return False
		try:
			if not decide(channel, getCallerProcessId()):
				return False
			# In sleep mode NVDA refuses controller calls with an error code.
			# Let NVDA answer those itself, so a muted call gets exactly the result an unmuted one would.
			focus = api.getFocusObject()
			return focus.sleepMode != focus.SLEEP_FULL
		except Exception:
			log.error("Error routing an NVDA Controller API call; letting it through", exc_info=True)
			return False

	def _callPrevious(self, exportName: str, *args: Any) -> int:
		previous = self._hooks[exportName].previous
		if previous is None:
			return ERROR_CALL_NOT_IMPLEMENTED
		return previous(*args)

	def _speakText(self, text: str) -> int:
		if self._shouldBlock(Channel.SPEECH):
			return ERROR_SUCCESS
		return self._callPrevious("_nvdaController_speakText", text)

	def _speakSsml(self, ssml: str, symbolLevel: int, priority: int, asynchronous: bool) -> int:
		if self._shouldBlock(Channel.SPEECH):
			return _swallowSsml(ssml, symbolLevel, priority, asynchronous)
		return self._callPrevious("_nvdaController_speakSsml", ssml, symbolLevel, priority, asynchronous)

	def _cancelSpeech(self) -> int:
		if self._shouldBlock(Channel.CANCEL_SPEECH):
			return ERROR_SUCCESS
		return self._callPrevious("_nvdaController_cancelSpeech")

	def _brailleMessage(self, text: str) -> int:
		if self._shouldBlock(Channel.BRAILLE):
			return ERROR_SUCCESS
		return self._callPrevious("_nvdaController_brailleMessage", text)
