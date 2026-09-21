# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""The API Routing panel of NVDA's settings dialog."""

import addonHandler
import config
import extensionPoints
import wx
from gui import guiHelper, nvdaControls
from gui.settingsDialogs import SettingsPanel

from .routing import AppRegistry, normalizeAppNames

addonHandler.initTranslation()

#: Configuration section holding the add-on's settings.
CONFIG_SECTION = "apiRouter"

#: Notified on the main thread with ``appName`` when an application uses the API for the first time,
#: so an open settings panel can list it straight away.
appDiscovered = extensionPoints.Action()

#: Notified after the panel saved new settings, so the plugin can reload its routing rules.
settingsSaved = extensionPoints.Action()


class ApiRouterSettingsPanel(SettingsPanel):
	# Translators: Title of the add-on's category in NVDA's settings dialog.
	title = _("API Routing")
	panelDescription = _(
		# Translators: Explanation shown at the top of the API Routing settings panel.
		"Applications can make NVDA speak or show braille messages through the NVDA Controller API. "
		"Muted applications are still told that their messages were delivered.",
	)

	#: The registry of applications seen using the API; set by the global plugin.
	registry: AppRegistry | None = None

	def makeSettings(self, settingsSizer: wx.BoxSizer) -> None:
		sHelper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		conf = config.conf[CONFIG_SECTION]
		sHelper.addItem(wx.StaticText(self, label=self.panelDescription))

		self.speakCheckBox: wx.CheckBox = sHelper.addItem(
			wx.CheckBox(
				self,
				# Translators: Label of a checkbox in the API Routing settings panel.
				# When unchecked, messages from every application are muted.
				label=_("&Speak messages that applications send through the NVDA Controller API"),
			),
		)
		self.speakCheckBox.SetValue(conf["speakApiMessages"])

		muted = normalizeAppNames(conf["mutedApps"])
		known = set(self.registry.apps()) if self.registry else set()
		#: Application names, in the same order as the items of appsList.
		self._apps: list[str] = sorted(known | muted)
		#: Applications removed with the forget button, dropped from the registry on save.
		self._forgotten: set[str] = set()
		self.appsList: nvdaControls.CustomCheckListBox = sHelper.addLabeledControl(
			# Translators: Label of the list of applications in the API Routing settings panel.
			# Checked applications are spoken; unchecked ones are muted.
			_("A&pplications that have used the API (checked applications are spoken):"),
			nvdaControls.CustomCheckListBox,
			choices=self._apps,
		)
		self.appsList.CheckedItems = [index for index, app in enumerate(self._apps) if app not in muted]
		if self._apps:
			self.appsList.Select(0)
		self.appsList.Bind(wx.EVT_LISTBOX, self._onAppSelected)

		self.forgetButton: wx.Button = sHelper.addItem(
			# Translators: Label of a button in the API Routing settings panel that removes
			# the selected application, and its setting, from the list.
			wx.Button(self, label=_("&Forget selected application")),
		)
		self.forgetButton.Bind(wx.EVT_BUTTON, self._onForget)

		self.muteBrailleCheckBox: wx.CheckBox = sHelper.addItem(
			wx.CheckBox(
				self,
				# Translators: Label of a checkbox in the API Routing settings panel.
				label=_("Also mute &braille messages from muted applications"),
			),
		)
		self.muteBrailleCheckBox.SetValue(conf["muteBraille"])

		self.ignoreCancelCheckBox: wx.CheckBox = sHelper.addItem(
			wx.CheckBox(
				self,
				# Translators: Label of a checkbox in the API Routing settings panel.
				# When checked, muted applications can no longer silence what NVDA is saying.
				label=_("&Ignore requests from muted applications to interrupt speech"),
			),
		)
		self.ignoreCancelCheckBox.SetValue(conf["ignoreCancelSpeech"])

		self._updateForgetButton()
		appDiscovered.register(self._onAppDiscovered)
		self.Bind(wx.EVT_WINDOW_DESTROY, self._onDestroy)

	def _updateForgetButton(self) -> None:
		self.forgetButton.Enable(self.appsList.GetSelection() != wx.NOT_FOUND)

	def _onAppSelected(self, evt: wx.CommandEvent) -> None:
		self._updateForgetButton()
		evt.Skip()

	def _onForget(self, evt: wx.CommandEvent) -> None:
		index = self.appsList.GetSelection()
		if index == wx.NOT_FOUND:
			return
		self._forgotten.add(self._apps.pop(index))
		self.appsList.Delete(index)
		if self._apps:
			self.appsList.Select(min(index, len(self._apps) - 1))
		self._updateForgetButton()
		# The button may have just been disabled; never leave focus on it.
		self.appsList.SetFocus()

	def _onAppDiscovered(self, appName: str) -> None:
		# The panel may already be gone while the dialog closes.
		if not self or appName in self._apps:
			return
		# Keep the check marks with their applications while inserting in sorted position.
		checked = {self._apps[index] for index in self.appsList.CheckedItems}
		checked.add(appName)
		self._apps.append(appName)
		self._apps.sort()
		self._forgotten.discard(appName)
		self.appsList.Insert(appName, self._apps.index(appName))
		self.appsList.CheckedItems = [index for index, app in enumerate(self._apps) if app in checked]
		self._updateForgetButton()

	def _onDestroy(self, evt: wx.WindowDestroyEvent) -> None:
		if evt.GetEventObject() is self:
			appDiscovered.unregister(self._onAppDiscovered)
		evt.Skip()

	def onSave(self) -> None:
		conf = config.conf[CONFIG_SECTION]
		conf["speakApiMessages"] = self.speakCheckBox.GetValue()
		checked = set(self.appsList.CheckedItems)
		conf["mutedApps"] = [app for index, app in enumerate(self._apps) if index not in checked]
		conf["muteBraille"] = self.muteBrailleCheckBox.GetValue()
		conf["ignoreCancelSpeech"] = self.ignoreCancelCheckBox.GetValue()
		if self._forgotten and self.registry:
			self.registry.forget(self._forgotten)
			self._forgotten.clear()
		settingsSaved.notify()

	def onDiscard(self) -> None:
		appDiscovered.unregister(self._onAppDiscovered)
