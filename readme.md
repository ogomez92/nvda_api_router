# API Router

Choose which applications may speak through NVDA's Controller API.

Many applications and games talk to NVDA directly through the NVDA Controller API (`nvdaControllerClient.dll`, often through libraries such as Tolk) rather than letting NVDA read their interface. API Router lets you mute them one by one, or all at once, without the applications noticing: every muted call still reports success to the application, exactly as if NVDA had spoken it.

## The API Routing settings panel

Open the NVDA menu, then Preferences, Settings, and choose the API Routing category.

* **Speak messages that applications send through the NVDA Controller API**: uncheck it to mute every application at once. Checked by default.
* **Applications that have used the API**: every application that has sent something through the API appears here, named after its executable, for example `game.exe`. Checked applications are spoken; uncheck an application to mute it. Applications appear the first time they use the API, even while the settings dialog is open, and they stay listed across NVDA restarts, so you can mute an application before it next speaks. The one that used the API most recently comes first. The order is worked out when you open the panel: after that only applications using the API for the first time are added, at the top, so nothing moves while you go through the list.
* **Forget selected application**: removes the selected application, and its setting, from the list. It comes back, spoken, the next time it uses the API.
* **Forget all applications**: does the same for every application in the list, so none of them stays muted. As with every other change here, nothing happens until you press OK or Apply, and Cancel keeps the list as it was.
* **Also mute braille messages from muted applications**: when checked, the default, muted applications cannot flash messages on your braille display either.
* **Ignore requests from muted applications to interrupt speech**: when checked, the default, a muted application can no longer cut off what NVDA is saying. Many applications interrupt speech before every message, so without this a muted application would keep silencing everything else.

Like any NVDA setting, these follow configuration profiles, so a profile can mute an application only while it is active.

## Commands

None of these commands has a gesture by default. Assign them in NVDA's Input gestures dialog, under the API Routing category.

* Mute or unmute messages from all applications.
* Mute or unmute the application that most recently sent a message through the API. Handy when something you cannot identify starts talking.
* Mute or unmute the application in the foreground.
* Show the API Routing settings.

## What muting does exactly

* Speech sent with `speakText` or `speakSsml` is dropped. The application gets the same result it would get if NVDA had spoken: success for valid calls, and the usual "invalid parameter" error for an invalid priority, symbol level or SSML.
* An application waiting for synchronous SSML to finish gets every SSML mark it asked for, in order, straight away, and then success.
* While NVDA is in sleep mode, NVDA answers every call itself, muted or not, so applications see no difference.
* Braille messages and speech interruptions from muted applications follow the two options above.
* Applications are identified by the process calling the API. If a process cannot be identified, it is only muted when every application is.

Muting only affects the NVDA Controller API. It does not change how NVDA reads an application's windows, and it does not change what other applications send.

## Notes for developers

The list of known applications is stored in `apiRouter.json` in NVDA's configuration directory; the mute settings live in NVDA's configuration, in the `apiRouter` section.

`tools/controllerClient.py` in the source repository sends Controller API calls to the running NVDA and prints what each one returned, which is the easiest way to check that muted calls still succeed:

```
uv run python tools/controllerClient.py path\to\nvdaControllerClient64.dll --text "Hello" --braille "Hello"
```

NVDA sees it as `python.exe`. Tests run outside NVDA with `uv run python -m unittest discover -s tests`.
