Using the file NVDA_ADDON_STRUCTURES.md and folder "d:\code\python\NVDA stuff\nvda" which contains NVDA's source code, figure out how to leverage all of NVDA's capabilities to make an add-on. Create an Add-On that does the following:

Make sure all strings are translator ready prefixing them with the _ fucntion provided by initTranslation
Uncomment the sys.path dependency lines and add .venv\Lib\site-packages (we wil use uv).

# Api Router Add-on

ApiRouter adds a new settings pane in the preferences dialog, API routing
you know how NVDA can get stuff  through the NVDAControllerClient API?
See if we can figure out a way to either:
1. Have checkboxes for each process that is sending stuff to the API and have it a way to silence or desilence (speak or not speak) messages coming through it, without modifying what is returned to the api i.e. it was still a success for them, but we are muting it
2. If per process isn't possible, a general API routing on/off checkbox.

Thanks