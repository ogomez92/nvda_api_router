# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""Development tool: talk to the running NVDA through nvdaControllerClient.dll.

It sends the calls a real application would and prints what NVDA returned, so
you can check that a muted application stays silent while every call still
reports success. Pass the 64 bit client DLL (nvdaControllerClient64.dll) to a
64 bit Python, or the 32 bit one (nvdaControllerClient.dll) to a 32 bit Python.

NVDA sees this tool as python.exe: in a virtual environment, python.exe only
launches the base interpreter, and that is the process making the calls.

Examples::

	uv run python tools/controllerClient.py path\\to\\nvdaControllerClient64.dll
	uv run python tools/controllerClient.py DLL --text "Hello" --braille "Hello"
	uv run python tools/controllerClient.py DLL --ssml "<speak>One <mark name='a'/> two</speak>" --sync
	uv run python tools/controllerClient.py DLL --cancel
"""

import argparse
import os
import struct
import sys
from ctypes import WINFUNCTYPE, WinDLL, byref, c_bool, c_int, c_long, c_ulong, c_wchar_p

_RESULT_NAMES = {
	0: "success",
	5: "access denied (NVDA is in sleep mode)",
	87: "invalid parameter",
	120: "call not implemented",
	1223: "cancelled",
	1717: "unknown interface (NVDA too old)",
	1722: "RPC server unavailable (NVDA is not running)",
}
_SYMBOL_LEVEL_UNCHANGED = -1
_SPEECH_PRIORITY_NORMAL = 0


def _describe(result: int) -> str:
	return f"{result} ({_RESULT_NAMES.get(result, 'unexpected')})"


def main() -> int:
	parser = argparse.ArgumentParser(description="Send NVDA Controller API calls to the running NVDA.")
	parser.add_argument("dll", help="path to nvdaControllerClient.dll or nvdaControllerClient64.dll")
	parser.add_argument("--text", help="speak this text with speakText")
	parser.add_argument("--ssml", help="speak this SSML with speakSsml")
	parser.add_argument(
		"--sync", action="store_true", help="speak the SSML synchronously, reporting its marks"
	)
	parser.add_argument("--braille", help="show this message on the braille display with brailleMessage")
	parser.add_argument("--cancel", action="store_true", help="cancel speech with cancelSpeech")
	args = parser.parse_args()

	try:
		client = WinDLL(args.dll)
	except OSError as error:
		bits = struct.calcsize("P") * 8
		print(f"Could not load {args.dll} into this {bits} bit Python: {error}", file=sys.stderr)
		return 1
	client.nvdaController_testIfRunning.restype = c_long
	client.nvdaController_speakText.restype = c_long
	client.nvdaController_speakText.argtypes = (c_wchar_p,)
	client.nvdaController_brailleMessage.restype = c_long
	client.nvdaController_brailleMessage.argtypes = (c_wchar_p,)
	client.nvdaController_cancelSpeech.restype = c_long

	print(f"Client process ID: {os.getpid()}")
	print(f"testIfRunning: {_describe(client.nvdaController_testIfRunning())}")
	# Clients built before NVDA 2024.1, still shipped by many games, lack getProcessId and speakSsml.
	isModernClient = hasattr(client, "nvdaController_speakSsml")
	if isModernClient:
		client.nvdaController_getProcessId.restype = c_long
		nvdaPid = c_ulong()
		result = client.nvdaController_getProcessId(byref(nvdaPid))
		print(f"getProcessId: {_describe(result)}, NVDA process ID {nvdaPid.value}")
	else:
		print("This client predates NVDA 2024.1: it has no getProcessId or speakSsml")

	if args.text is not None:
		print(f"speakText: {_describe(client.nvdaController_speakText(args.text))}")
	if args.ssml is not None and not isModernClient:
		print("speakSsml: not available in this client", file=sys.stderr)
	elif args.ssml is not None:
		onMarkReachedFunc = WINFUNCTYPE(c_ulong, c_wchar_p)

		def onMarkReached(name: str) -> int:
			print(f"  mark reached: {name}")
			return 0

		# Keep a reference to the callback until speakSsml has returned.
		onMarkReachedCallback = onMarkReachedFunc(onMarkReached)
		client.nvdaController_setOnSsmlMarkReachedCallback(onMarkReachedCallback)
		client.nvdaController_speakSsml.restype = c_long
		client.nvdaController_speakSsml.argtypes = (c_wchar_p, c_int, c_int, c_bool)
		result = client.nvdaController_speakSsml(
			args.ssml,
			_SYMBOL_LEVEL_UNCHANGED,
			_SPEECH_PRIORITY_NORMAL,
			not args.sync,
		)
		print(f"speakSsml ({'synchronous' if args.sync else 'asynchronous'}): {_describe(result)}")
		client.nvdaController_setOnSsmlMarkReachedCallback(None)
	if args.braille is not None:
		print(f"brailleMessage: {_describe(client.nvdaController_brailleMessage(args.braille))}")
	if args.cancel:
		print(f"cancelSpeech: {_describe(client.nvdaController_cancelSpeech())}")
	return 0


if __name__ == "__main__":
	sys.exit(main())
