# Version 1.0.0

Initial release.

* New API Routing panel in NVDA's settings, listing every application that has used the NVDA Controller API. Uncheck an application to mute it; its calls still succeed, so the application never notices.
* A single checkbox mutes every application at once.
* Optionally mute braille messages from muted applications, and ignore their requests to interrupt speech (both on by default).
* Muted synchronous SSML still reports its marks, and invalid calls still get NVDA's usual errors.
* Assignable commands to mute or unmute all applications, the application that spoke last, or the application in the foreground, and to open the settings.
