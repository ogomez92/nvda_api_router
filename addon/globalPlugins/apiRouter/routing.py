# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""Routing rules for the API Router add-on.

This module is intentionally free of NVDA imports so that it can be unit
tested outside of a running NVDA instance. All user visible strings live in
the plugin package (`__init__.py` and `settingsPanel.py`), never here.

NVDA Controller API calls arrive on NVDA's RPC worker threads, not on the
main thread, so everything here that those threads touch is either immutable
(`RoutingPolicy`) or guarded by a lock (`AppRegistry`).
"""

from __future__ import annotations

import enum
import json
import ntpath
import os
import threading
from collections.abc import Iterable
from dataclasses import dataclass

#: Version of the JSON file written by AppRegistry.
_REGISTRY_FORMAT_VERSION = 1


class Channel(enum.Enum):
	"""The kinds of NVDA Controller API call that can be routed."""

	#: speakText and speakSsml.
	SPEECH = "speech"
	#: brailleMessage.
	BRAILLE = "braille"
	#: cancelSpeech.
	CANCEL_SPEECH = "cancelSpeech"


def normalizeAppName(executable: str | None) -> str | None:
	"""Turns an executable path or name into the key used by per application rules.

	The key is the lower case file name, e.g. ``C:\\Games\\Game.EXE`` becomes ``game.exe``.
	Returns None when there is no usable name.
	"""
	if not executable:
		return None
	name = ntpath.basename(executable.strip()).lower()
	return name or None


def normalizeAppNames(executables: Iterable[str]) -> frozenset[str]:
	"""Normalizes several names at once, dropping the unusable ones."""
	return frozenset(name for name in map(normalizeAppName, executables) if name)


def toggleMuted(mutedApps: Iterable[str], appName: str) -> tuple[list[str], bool]:
	"""Mutes appName if it is not muted, or unmutes it if it is.

	:returns: The new sorted list of muted applications, and whether appName is now muted.
	"""
	muted = set(normalizeAppNames(mutedApps))
	if appName in muted:
		muted.discard(appName)
		isMuted = False
	else:
		muted.add(appName)
		isMuted = True
	return sorted(muted), isMuted


def orderApps(recentApps: Iterable[str], mutedApps: Iterable[str]) -> list[str]:
	"""The applications to list in the settings panel, in order.

	:param recentApps: Known applications, the most recent one first. This order is kept.
	:param mutedApps: Muted applications. Those that are not known go last, sorted by name,
		since there is no telling when they last used the API.
	"""
	recent = list(dict.fromkeys(recentApps))
	return recent + sorted(set(mutedApps).difference(recent))


@dataclass(frozen=True)
class RoutingPolicy:
	"""An immutable snapshot of the user's routing settings.

	The plugin swaps in a new snapshot whenever the configuration changes, so RPC
	threads always see a consistent set of rules without taking a lock.
	"""

	#: When False, messages from every application are muted.
	speakApiMessages: bool = True
	#: Normalized names of the applications whose messages are muted.
	mutedApps: frozenset[str] = frozenset()
	#: Whether muted applications also lose access to brailleMessage.
	muteBraille: bool = True
	#: Whether cancelSpeech calls from muted applications are ignored,
	#: so a muted application cannot keep cutting off everything else NVDA says.
	ignoreCancelSpeech: bool = True

	@classmethod
	def create(
		cls,
		speakApiMessages: bool = True,
		mutedApps: Iterable[str] = (),
		muteBraille: bool = True,
		ignoreCancelSpeech: bool = True,
	) -> RoutingPolicy:
		"""Builds a policy from raw settings, normalizing application names."""
		return cls(
			speakApiMessages=bool(speakApiMessages),
			mutedApps=normalizeAppNames(mutedApps),
			muteBraille=bool(muteBraille),
			ignoreCancelSpeech=bool(ignoreCancelSpeech),
		)

	def isMuted(self, appName: str | None) -> bool:
		"""Whether messages from appName are muted.

		An application whose name could not be determined (None) is only muted
		when every application is.
		"""
		if not self.speakApiMessages:
			return True
		return appName is not None and appName in self.mutedApps

	def shouldBlock(self, appName: str | None, channel: Channel) -> bool:
		"""Whether a call on channel from appName must be swallowed instead of reaching NVDA."""
		if not self.isMuted(appName):
			return False
		match channel:
			case Channel.BRAILLE:
				return self.muteBraille
			case Channel.CANCEL_SPEECH:
				return self.ignoreCancelSpeech
			case Channel.SPEECH:
				return True


class AppRegistry:
	"""Thread safe record of the applications that have used the NVDA Controller API.

	Known applications persist in a JSON file, so they are listed in the settings
	panel, and can be muted, before they send anything after NVDA restarts.
	The file lists them from the most to the least recent one. Version 1.0.0 of the
	add-on sorted them by name instead; such a file loads fine, and its order fixes
	itself as applications use the API.
	This list is kept out of NVDA's configuration on purpose: it is a record of
	what happened, not a preference, and must not follow configuration profiles.
	"""

	def __init__(self, path: str | None = None):
		"""
		:param path: The JSON file to load from and save to; None keeps the registry in memory only.
		"""
		self._path = path
		self._lock = threading.Lock()
		#: Used as an ordered set: the application that used the API most recently is the last one.
		self._known: dict[str, None] = {}
		self._lastSender: str | None = None

	def load(self) -> None:
		"""Adds the applications stored in the registry file, if there is one.

		:raises OSError: The file exists but could not be read.
		:raises ValueError: The file is not valid JSON.
		"""
		if not self._path or not os.path.isfile(self._path):
			return
		with open(self._path, encoding="utf-8") as registryFile:
			data = json.load(registryFile)
		apps = data.get("knownApps", []) if isinstance(data, dict) else []
		names = [normalizeAppName(app) for app in apps if isinstance(app, str)]
		stored = list(dict.fromkeys(name for name in names if name))
		with self._lock:
			# Whatever has already used the API during this session is more recent than the file.
			current = self._known
			self._known = {name: None for name in reversed(stored) if name not in current}
			self._known.update(current)

	def save(self) -> None:
		"""Writes the known applications to the registry file, replacing it atomically.

		:raises OSError: The file could not be written.
		"""
		if not self._path:
			return
		data = {"version": _REGISTRY_FORMAT_VERSION, "knownApps": self.apps()}
		tempPath = self._path + ".tmp"
		with open(tempPath, "w", encoding="utf-8") as registryFile:
			json.dump(data, registryFile, indent="\t")
		os.replace(tempPath, self._path)

	def noteSender(self, appName: str) -> bool:
		"""Records that appName just called the API, making it the most recent application.

		:returns: True the first time this application is seen, False afterwards.
		"""
		with self._lock:
			self._lastSender = appName
			isNew = appName not in self._known
			# Assigning to an existing key would keep its old position.
			self._known.pop(appName, None)
			self._known[appName] = None
			return isNew

	def forget(self, appNames: Iterable[str]) -> None:
		"""Removes applications from the registry. They come back the next time they use the API."""
		names = normalizeAppNames(appNames)
		with self._lock:
			for name in names:
				self._known.pop(name, None)
			if self._lastSender in names:
				self._lastSender = None

	@property
	def lastSender(self) -> str | None:
		"""The application that most recently called the API, if any did during this session."""
		with self._lock:
			return self._lastSender

	def apps(self) -> list[str]:
		"""The known applications, the one that used the API most recently first."""
		with self._lock:
			return list(reversed(self._known))
