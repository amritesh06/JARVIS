# JARVIS – Voice-Controlled Windows Desktop Assistant

Status: **Phase 6 (integration)** complete. Phase 7 is polish, README/troubleshooting and the PyInstaller build.

## Setup (Windows 10/11, Python 3.11/3.12)
```
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # put your Groq key in .env
python main.py              # standby: say "Hey Jarvis" or press Ctrl+Space
python main.py --demo       # popup animation demo only
```
First run downloads the wake-word model (needs internet once).
Run without a terminal window: `pythonw main.py`. Say "Goodbye Jarvis" to exit.
JARVIS understands commands through Groq tool calling and can only use the registered tools below.
Deleting, shutting down and restarting are confirmed by voice first.

## Voice commands (examples)
- Apps: "Open Chrome", "Open VS Code", "Launch Spotify", "Close Chrome" (apps are listed in `config/applications.json`; add your own there)
- Web: "Open YouTube", "Open github.com", "Search Google for ...", "Search YouTube for Python tutorials"
- Files (Desktop, Documents, Downloads, Pictures, Music, Videos only): "Create a folder named AI Projects on my desktop",
  "Create a file notes in Documents", "Rename my AI Projects folder to Machine Learning", "Move report to Documents",
  "Find files named invoice", "Open my Downloads folder", "Delete the AI Projects folder" (asks first; goes to the Recycle Bin)
- System: "What time is it?", "Take a screenshot" (saved in Pictures/JARVIS Screenshots), "Set volume to 40", "Turn it up", "Mute",
  "Lock the computer", "Shut down" / "Restart" (confirmation + 30 s countdown; say "cancel shutdown" to stop it)

## Safety rules
No shell commands or AI-generated code are ever run. Paths are confined to your personal folders, nothing is overwritten,
programs/scripts can't be created or opened by voice, and only apps in `applications.json` can be launched or closed.
Volume control needs `pycaw` (included in requirements.txt on Windows).

Popup: `Esc` cancels, drag the title bar to move it, `x` closes.

## Tests
`pip install pytest` then `pytest`

## Tuning the wake word
`python main.py --wake-test` shows live mic level and wake-word score for 30 s.
- Clear "Hey Jarvis" should score 0.5+. If mic bars stay tiny, raise `WAKE_GAIN` (e.g. 2.0-4.0) in `.env`
  and/or raise the input volume in Windows Sound settings.
- `WAKE_SENSITIVITY` (0-1): higher triggers more easily (but more false triggers).
- With `DEBUG_MODE=true`, near-miss scores are written to `logs/jarvis.log`.

## Choosing a microphone
`python main.py --list-devices`, then set `AUDIO_INPUT_DEVICE` in `.env` (index or part of the name).
If `--wake-test` shows the mic level dropping to ~0 between words, your driver is applying a noise gate:
turn off "Audio enhancements"/noise suppression for that microphone in Windows Sound settings,
or try another entry for the same mic (different host API).

## Reliability design (Phase 6)
- One interaction at a time; extra wake words / Ctrl+Space presses are ignored while one is running.
- ESC frees JARVIS immediately, even during a slow network call; a cancelled request can't run tools afterwards.
- A watchdog abandons any interaction longer than 150 s (for example a hung audio driver), returns to standby,
  restores wake-word listening and says "Sorry, that took too long."
- A stalled microphone raises a spoken error instead of hanging.
- Conversation context lives only for the current interaction and is discarded at the end.
- `logs/jarvis.log` records per-stage timings (listen / stt / think / speak) but never what you said.
