# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""Tests for the NVDA-independent routing rules."""

import json
import os
import sys
import tempfile
import threading
import unittest

_PLUGIN_DIR = os.path.join(
	os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
	"addon",
	"globalPlugins",
	"apiRouter",
)
if _PLUGIN_DIR not in sys.path:
	sys.path.insert(0, _PLUGIN_DIR)

from routing import (  # noqa: E402
	AppRegistry,
	Channel,
	RoutingPolicy,
	normalizeAppName,
	normalizeAppNames,
	orderApps,
	toggleMuted,
)


class TestNormalizeAppName(unittest.TestCase):
	def test_fullPathBecomesLowerCaseFileName(self):
		self.assertEqual(normalizeAppName("C:\\Games\\Some Game\\Game.EXE"), "game.exe")

	def test_forwardSlashesAndSurroundingSpaces(self):
		self.assertEqual(normalizeAppName("  C:/Tools/Tolk.exe "), "tolk.exe")

	def test_bareNameIsKept(self):
		self.assertEqual(normalizeAppName("App.exe"), "app.exe")

	def test_unusableNames(self):
		for name in (None, "", "   ", "C:\\Games\\"):
			with self.subTest(name=name):
				self.assertIsNone(normalizeAppName(name))

	def test_normalizeAppNamesDropsUnusableAndDuplicates(self):
		self.assertEqual(
			normalizeAppNames(["A.exe", "a.EXE", "", "c:\\x\\b.exe"]), frozenset({"a.exe", "b.exe"})
		)


class TestToggleMuted(unittest.TestCase):
	def test_mutesAnUnmutedApp(self):
		self.assertEqual(toggleMuted(["b.exe"], "a.exe"), (["a.exe", "b.exe"], True))

	def test_unmutesAMutedApp(self):
		self.assertEqual(toggleMuted(["a.exe", "b.exe"], "a.exe"), (["b.exe"], False))

	def test_matchesStoredNamesRegardlessOfCase(self):
		self.assertEqual(toggleMuted(["Game.EXE"], "game.exe"), ([], False))


class TestOrderApps(unittest.TestCase):
	def test_keepsRecentOrderAndPutsUnknownMutedAppsLast(self):
		self.assertEqual(
			orderApps(["z.exe", "a.exe", "m.exe"], frozenset({"y.exe", "a.exe", "b.exe"})),
			["z.exe", "a.exe", "m.exe", "b.exe", "y.exe"],
		)

	def test_nothingKnown(self):
		self.assertEqual(orderApps([], []), [])
		self.assertEqual(orderApps([], ["b.exe", "a.exe"]), ["a.exe", "b.exe"])


class TestRoutingPolicy(unittest.TestCase):
	def test_defaultsSpeakEverything(self):
		policy = RoutingPolicy()
		for channel in Channel:
			with self.subTest(channel=channel):
				self.assertFalse(policy.shouldBlock("game.exe", channel))
				self.assertFalse(policy.shouldBlock(None, channel))

	def test_createNormalizesMutedApps(self):
		policy = RoutingPolicy.create(mutedApps=["C:\\Games\\Game.EXE", ""])
		self.assertEqual(policy.mutedApps, frozenset({"game.exe"}))
		self.assertTrue(policy.isMuted("game.exe"))

	def test_mutedAppSpeechIsBlockedOthersAreNot(self):
		policy = RoutingPolicy.create(mutedApps=["game.exe"])
		self.assertTrue(policy.shouldBlock("game.exe", Channel.SPEECH))
		self.assertFalse(policy.shouldBlock("other.exe", Channel.SPEECH))

	def test_unknownAppIsOnlyMutedWhenEverythingIs(self):
		self.assertFalse(RoutingPolicy.create(mutedApps=["game.exe"]).shouldBlock(None, Channel.SPEECH))
		self.assertTrue(RoutingPolicy.create(speakApiMessages=False).shouldBlock(None, Channel.SPEECH))

	def test_masterSwitchMutesEveryApp(self):
		policy = RoutingPolicy.create(speakApiMessages=False)
		for channel in Channel:
			with self.subTest(channel=channel):
				self.assertTrue(policy.shouldBlock("anything.exe", channel))

	def test_brailleFollowsMuteBraille(self):
		self.assertTrue(RoutingPolicy.create(mutedApps=["game.exe"]).shouldBlock("game.exe", Channel.BRAILLE))
		policy = RoutingPolicy.create(mutedApps=["game.exe"], muteBraille=False)
		self.assertFalse(policy.shouldBlock("game.exe", Channel.BRAILLE))
		self.assertTrue(policy.shouldBlock("game.exe", Channel.SPEECH))

	def test_cancelSpeechFollowsIgnoreCancelSpeech(self):
		policy = RoutingPolicy.create(mutedApps=["game.exe"])
		self.assertTrue(policy.shouldBlock("game.exe", Channel.CANCEL_SPEECH))
		policy = RoutingPolicy.create(mutedApps=["game.exe"], ignoreCancelSpeech=False)
		self.assertFalse(policy.shouldBlock("game.exe", Channel.CANCEL_SPEECH))

	def test_optionsNeverBlockUnmutedApps(self):
		policy = RoutingPolicy.create(mutedApps=["game.exe"], muteBraille=True, ignoreCancelSpeech=True)
		self.assertFalse(policy.shouldBlock("other.exe", Channel.BRAILLE))
		self.assertFalse(policy.shouldBlock("other.exe", Channel.CANCEL_SPEECH))


class TestAppRegistry(unittest.TestCase):
	def setUp(self):
		self._tempDir = tempfile.TemporaryDirectory()
		self.path = os.path.join(self._tempDir.name, "apiRouter.json")

	def tearDown(self):
		self._tempDir.cleanup()

	def test_noteSenderReportsFirstSightingOnly(self):
		registry = AppRegistry()
		self.assertTrue(registry.noteSender("game.exe"))
		self.assertFalse(registry.noteSender("game.exe"))
		self.assertEqual(registry.apps(), ["game.exe"])

	def test_lastSenderTracksMostRecentCall(self):
		registry = AppRegistry()
		self.assertIsNone(registry.lastSender)
		registry.noteSender("a.exe")
		registry.noteSender("b.exe")
		registry.noteSender("a.exe")
		self.assertEqual(registry.lastSender, "a.exe")

	def test_appsAreListedMostRecentFirst(self):
		registry = AppRegistry()
		for name in ("zeta.exe", "alpha.exe", "mid.exe"):
			registry.noteSender(name)
		self.assertEqual(registry.apps(), ["mid.exe", "alpha.exe", "zeta.exe"])
		# Using the API again moves an application back to the top.
		registry.noteSender("zeta.exe")
		self.assertEqual(registry.apps(), ["zeta.exe", "mid.exe", "alpha.exe"])

	def test_recentOrderSurvivesARestart(self):
		registry = AppRegistry(self.path)
		for name in ("b.exe", "c.exe", "a.exe", "b.exe"):
			registry.noteSender(name)
		registry.save()
		reloaded = AppRegistry(self.path)
		reloaded.load()
		self.assertEqual(reloaded.apps(), ["b.exe", "a.exe", "c.exe"])
		reloaded.noteSender("c.exe")
		self.assertEqual(reloaded.apps(), ["c.exe", "b.exe", "a.exe"])

	def test_loadedAppsAreOlderThanThoseOfThisSession(self):
		with open(self.path, "w", encoding="utf-8") as registryFile:
			json.dump({"knownApps": ["x.exe", "now.exe", "y.exe", "X.EXE"]}, registryFile)
		registry = AppRegistry(self.path)
		registry.noteSender("now.exe")
		registry.load()
		self.assertEqual(registry.apps(), ["now.exe", "x.exe", "y.exe"])

	def test_saveAndLoadRoundTrip(self):
		registry = AppRegistry(self.path)
		registry.noteSender("b.exe")
		registry.noteSender("a.exe")
		registry.save()
		self.assertFalse(os.path.exists(self.path + ".tmp"))
		with open(self.path, encoding="utf-8") as registryFile:
			self.assertEqual(json.load(registryFile), {"version": 1, "knownApps": ["a.exe", "b.exe"]})
		reloaded = AppRegistry(self.path)
		reloaded.load()
		self.assertEqual(reloaded.apps(), ["a.exe", "b.exe"])
		# Loaded applications are known, but none has called during this session.
		self.assertFalse(reloaded.noteSender("a.exe"))
		self.assertIsNone(AppRegistry(self.path).lastSender)

	def test_loadMissingFileIsEmpty(self):
		registry = AppRegistry(self.path)
		registry.load()
		self.assertEqual(registry.apps(), [])

	def test_loadNormalizesAndSkipsJunk(self):
		with open(self.path, "w", encoding="utf-8") as registryFile:
			json.dump({"knownApps": ["C:\\X\\Game.EXE", 42, None, "", "tool.exe"]}, registryFile)
		registry = AppRegistry(self.path)
		registry.load()
		self.assertEqual(registry.apps(), ["game.exe", "tool.exe"])

	def test_loadIgnoresUnexpectedShape(self):
		with open(self.path, "w", encoding="utf-8") as registryFile:
			json.dump(["game.exe"], registryFile)
		registry = AppRegistry(self.path)
		registry.load()
		self.assertEqual(registry.apps(), [])

	def test_loadInvalidJsonRaisesValueError(self):
		with open(self.path, "w", encoding="utf-8") as registryFile:
			registryFile.write("{not json")
		with self.assertRaises(ValueError):
			AppRegistry(self.path).load()

	def test_inMemoryRegistryNeverTouchesDisk(self):
		registry = AppRegistry()
		registry.noteSender("a.exe")
		registry.save()
		registry.load()
		self.assertEqual(registry.apps(), ["a.exe"])

	def test_forgetRemovesAppsAndLastSender(self):
		registry = AppRegistry()
		registry.noteSender("a.exe")
		registry.noteSender("b.exe")
		registry.forget(["B.EXE"])
		self.assertEqual(registry.apps(), ["a.exe"])
		self.assertIsNone(registry.lastSender)
		# A forgotten application is new again the next time it calls.
		self.assertTrue(registry.noteSender("b.exe"))

	def test_forgetEverything(self):
		registry = AppRegistry(self.path)
		registry.noteSender("a.exe")
		registry.noteSender("b.exe")
		registry.forget(registry.apps())
		registry.save()
		self.assertEqual(registry.apps(), [])
		self.assertIsNone(registry.lastSender)
		with open(self.path, encoding="utf-8") as registryFile:
			self.assertEqual(json.load(registryFile)["knownApps"], [])

	def test_forgetKeepsUnrelatedLastSender(self):
		registry = AppRegistry()
		registry.noteSender("b.exe")
		registry.noteSender("a.exe")
		registry.forget(["b.exe"])
		self.assertEqual(registry.lastSender, "a.exe")

	def test_concurrentSendersAreEachDiscoveredOnce(self):
		registry = AppRegistry()
		discoveries: list[str] = []
		discoveriesLock = threading.Lock()
		barrier = threading.Barrier(8)

		def sendMany():
			barrier.wait()
			for index in range(200):
				name = f"app{index % 20}.exe"
				if registry.noteSender(name):
					with discoveriesLock:
						discoveries.append(name)

		threads = [threading.Thread(target=sendMany) for _ in range(8)]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join()
		self.assertEqual(sorted(discoveries), sorted(f"app{index}.exe" for index in range(20)))
		self.assertEqual(len(registry.apps()), 20)


if __name__ == "__main__":
	unittest.main()
