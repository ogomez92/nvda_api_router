# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""Choose which applications may speak through the NVDA Controller API.

Applications using nvdaControllerClient.dll, directly or through libraries
such as Tolk, can make NVDA speak and show braille messages. This add-on adds
an "API Routing" panel to NVDA's settings listing every application that has
used the API, where each one can be muted. Muting is invisible to the
application: its calls still return exactly what they would have returned.
"""

import os
import sys

import addonHandler
import api
import config
import globalPluginHandler
import globalVars
import gui
import queueHandler
import ui
import wx
from gui.settingsDialogs import NVDASettingsDialog
from logHandler import log
from scriptHandler import script

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_ADDON_DIR = "\\".join(ADDON_DIR.split(os.sep)[:-2])
# uv keeps this project's third party packages in .venv\Lib\site-packages at the repository root.
UV_PACKAGES_DIR = os.path.join(os.path.dirname(ROOT_ADDON_DIR), ".venv", "Lib", "site-packages")
sys.path.insert(0, UV_PACKAGES_DIR)
# Import any third party dependencies installed with uv here,
# while .venv\Lib\site-packages is on sys.path. None are needed at the moment.
sys.path.remove(UV_PACKAGES_DIR)

addonHandler.initTranslation()

from .controllerHooks import ControllerHooks, getProcessExecutable  # noqa: E402
from .routing import AppRegistry, Channel, RoutingPolicy, normalizeAppName, toggleMuted  # noqa: E402
from .settingsPanel import (  # noqa: E402
	CONFIG_SECTION,
	ApiRouterSettingsPanel,
	appDiscovered,
	settingsSaved,
)

try:
	ADDON_INFO = addonHandler.Addon(ROOT_ADDON_DIR).manifest
except Exception:
	# The manifest only exists once the add-on has been built or installed.
	ADDON_INFO = None

#: File, inside NVDA's configuration directory, listing the applications seen using the API.
REGISTRY_FILE = "apiRouter.json"

config.conf.spec[CONFIG_SECTION] = {
	# When False, messages from every application are muted.
	"speakApiMessages": "boolean(default=True)",
	# Executable names (e.g. game.exe) whose messages are muted.
	"mutedApps": "string_list(default=list())",
	"muteBraille": "boolean(default=True)",
	"ignoreCancelSpeech": "boolean(default=True)",
}


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	# Translators: Category of the add-on's commands in NVDA's input gestures dialog.
	scriptCategory = _("API Routing")

	def __init__(self):
		super().__init__()
		self._registry = AppRegistry(os.path.join(globalVars.appArgs.configPath, REGISTRY_FILE))
		try:
			self._registry.load()
		except (OSError, ValueError):
			log.error("Could not load the applications known to the API Router", exc_info=True)
		#: The rules applied on RPC threads; replaced, never mutated, when settings change.
		self._policy = RoutingPolicy()
		self._loadPolicy()
		config.post_configProfileSwitch.register(self._loadPolicy)
		config.post_configReset.register(self._loadPolicy)
		settingsSaved.register(self._onSettingsSaved)
		ApiRouterSettingsPanel.registry = self._registry
		NVDASettingsDialog.categoryClasses.append(ApiRouterSettingsPanel)
		self._hooks: ControllerHooks | None = None
		try:
			self._hooks = ControllerHooks(self._shouldBlock)
			self._hooks.install()
		except Exception:
			self._hooks = None
			log.error("Could not hook the NVDA Controller API; no messages will be muted", exc_info=True)

	def terminate(self):
		if self._hooks:
			self._hooks.uninstall()
			self._hooks = None
		config.post_configProfileSwitch.unregister(self._loadPolicy)
		config.post_configReset.unregister(self._loadPolicy)
		settingsSaved.unregister(self._onSettingsSaved)
		try:
			NVDASettingsDialog.categoryClasses.remove(ApiRouterSettingsPanel)
		except ValueError:
			pass
		ApiRouterSettingsPanel.registry = None
		self._saveRegistry()
		super().terminate()

	def _loadPolicy(self) -> None:
		"""Rebuilds the routing rules from the configuration, e.g. after a profile switch."""
		conf = config.conf[CONFIG_SECTION]
		self._policy = RoutingPolicy.create(
			speakApiMessages=conf["speakApiMessages"],
			mutedApps=conf["mutedApps"],
			muteBraille=conf["muteBraille"],
			ignoreCancelSpeech=conf["ignoreCancelSpeech"],
		)

	def _onSettingsSaved(self) -> None:
		self._loadPolicy()
		# The panel may have forgotten applications.
		self._saveRegistry()

	def _saveRegistry(self) -> None:
		try:
			self._registry.save()
		except OSError:
			log.error("Could not save the applications known to the API Router", exc_info=True)

	def _shouldBlock(self, channel: Channel, processId: int | None) -> bool:
		"""Decides whether an API call must be swallowed. Runs on an RPC thread."""
		appName = normalizeAppName(getProcessExecutable(processId)) if processId else None
		if appName and self._registry.noteSender(appName):
			queueHandler.queueFunction(queueHandler.eventQueue, self._onAppDiscovered, appName)
		blocked = self._policy.shouldBlock(appName, channel)
		if blocked:
			log.debug(f"Muted a {channel.value} call from {appName or f'process {processId}'}")
		return blocked

	def _onAppDiscovered(self, appName: str) -> None:
		log.debug(f"{appName} used the NVDA Controller API for the first time")
		self._saveRegistry()
		appDiscovered.notify(appName=appName)

	def _toggleApp(self, appName: str) -> None:
		conf = config.conf[CONFIG_SECTION]
		mutedApps, isMuted = toggleMuted(conf["mutedApps"], appName)
		conf["mutedApps"] = mutedApps
		self._loadPolicy()
		if isMuted:
			# Translators: Reported when an application's NVDA Controller API messages are muted.
			# {app} is the application's executable, e.g. game.exe.
			ui.message(_("{app} muted").format(app=appName))
		elif not conf["speakApiMessages"]:
			# Translators: Reported when an application is unmuted while messages from all applications
			# are muted, so it still stays silent. {app} is the application's executable, e.g. game.exe.
			ui.message(_("{app} unmuted, but messages from all applications are muted").format(app=appName))
		else:
			# Translators: Reported when an application's NVDA Controller API messages are spoken again.
			# {app} is the application's executable, e.g. game.exe.
			ui.message(_("{app} unmuted").format(app=appName))

	@script(
		# Translators: Description of a command in NVDA's input gestures dialog.
		description=_("Mutes or unmutes messages sent through the NVDA Controller API by all applications"),
		speakOnDemand=True,
	)
	def script_toggleAllApps(self, gesture):
		conf = config.conf[CONFIG_SECTION]
		speak = not conf["speakApiMessages"]
		conf["speakApiMessages"] = speak
		self._loadPolicy()
		if speak:
			# Translators: Reported when NVDA Controller API messages are spoken again,
			# except those from individually muted applications.
			ui.message(_("API messages spoken"))
		else:
			# Translators: Reported when NVDA Controller API messages from all applications are muted.
			ui.message(_("All API messages muted"))

	@script(
		# Translators: Description of a command in NVDA's input gestures dialog.
		description=_(
			"Mutes or unmutes the application that most recently sent a message through the NVDA Controller API",
		),
		speakOnDemand=True,
	)
	def script_toggleLastSender(self, gesture):
		appName = self._registry.lastSender
		if not appName:
			# Translators: Reported when asked to mute the last application that used the NVDA Controller API,
			# but none has used it since NVDA started.
			ui.message(_("No application has used the NVDA Controller API since NVDA started"))
			return
		self._toggleApp(appName)

	@script(
		# Translators: Description of a command in NVDA's input gestures dialog.
		description=_("Mutes or unmutes NVDA Controller API messages from the application in the foreground"),
		speakOnDemand=True,
	)
	def script_toggleForegroundApp(self, gesture):
		foreground = api.getForegroundObject()
		executable = getProcessExecutable(foreground.processID) if foreground else None
		appName = normalizeAppName(executable)
		if not appName:
			# Translators: Reported when the executable of the application in the foreground cannot be found.
			ui.message(_("Cannot identify the application in the foreground"))
			return
		self._toggleApp(appName)

	@script(
		# Translators: Description of a command in NVDA's input gestures dialog.
		description=_("Shows the API Routing settings"),
	)
	def script_showSettings(self, gesture):
		wx.CallAfter(gui.mainFrame.popupSettingsDialog, NVDASettingsDialog, ApiRouterSettingsPanel)
