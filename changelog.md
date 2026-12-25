# Version 1.1.0

* The API Routing panel lists the application that used the API most recently first, instead of sorting them by name. The order is kept when NVDA restarts.
* New button in the API Routing panel to forget all applications at once.
* Forgetting an application no longer causes errors in NVDA's log.

# Version 1.0.0

Initial release.

* New API Routing panel in NVDA's settings, listing every application that has used the NVDA Controller API. Uncheck an application to mute it; its calls still succeed, so the application never notices.
* A single checkbox mutes every application at once.
* Optionally mute braille messages from muted applications, and ignore their requests to interrupt speech (both on by default).
* Muted synchronous SSML still reports its marks, and invalid calls still get NVDA's usual errors.
* Assignable commands to mute or unmute all applications, the application that spoke last, or the application in the foreground, and to open the settings.
