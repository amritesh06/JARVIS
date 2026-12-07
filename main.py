"""JARVIS entry point."""
from __future__ import annotations

import functools
import sys
import threading

import config
from core.state import State
from utils import single_instance
from utils.logger import setup_logging


def _demo_cycle(popup) -> None:
    """Visual demo of every popup state (python main.py --demo)."""
    import math
    import time

    popup.show()
    for state, text, secs in [(State.ACTIVATING, None, 1.0), (State.LISTENING, None, 3.0), (State.THINKING, None, 2.0),
                              (State.EXECUTING, "Opening YouTube", 1.5), (State.SPEAKING, "Certainly. Opening YouTube.", 2.0)]:
        popup.set_state(state, text)
        end = time.monotonic() + secs
        while time.monotonic() < end:
            popup.set_level(0.5 + 0.5 * abs(math.sin(time.monotonic() * 5)) if state is State.LISTENING else 0.0)
            if state is State.LISTENING:
                popup.set_transcript("open youtube")
            time.sleep(0.05)
    popup.set_state(State.STANDBY)
    popup.hide()


def _call(holder: dict, method: str, *args):
    """Call an Assistant method if it exists yet (the UI can fire before startup finishes)."""
    target = holder.get("assistant")
    return getattr(target, method)(*args) if target else None


def main() -> int:
    log = setup_logging()
    if not single_instance.acquire():
        print("JARVIS is already running.")
        return 1
    components = {}
    try:
        from core.assistant import Assistant
        from core.brain import Brain
        from core.speech_to_text import Transcriber
        from core.text_to_speech import Speaker
        from core.wake_word import WakeWordDetector
        from interface.popup import JarvisPopup
        from tools import build_default_registry
        from utils.hotkey import GlobalHotkey

        s = config.settings
        if not s.has_api_key:
            log.warning("GROQ_API_KEY is not set - transcription will fail (see .env.example)")

        from utils.audio import list_input_devices, parse_device, record_utterance
        device = parse_device(s.input_device)
        if "--list-devices" in sys.argv:
            print("\n".join(list_input_devices()))
            print("\nSet AUDIO_INPUT_DEVICE in .env to an index or part of a name.")
            return 0
        if "--wake-test" in sys.argv:
            from core.wake_word import run_diagnostic
            run_diagnostic(s.wake_word, s.wake_gain, device=device)
            return 0

        holder: dict = {}
        popup = JarvisPopup(on_cancel=lambda: _call(holder, "cancel"),
                            on_manual_activate=lambda: _call(holder, "activate", "popup-key"))
        if "--demo" in sys.argv:
            threading.Thread(target=_demo_cycle, args=(popup,), daemon=True).start()
            popup.run()
            return 0

        speaker = Speaker(s.voice_name, s.voice_rate)
        detector = WakeWordDetector(on_detect=lambda: _call(holder, "activate", "wake"), wake_word=s.wake_word,
                                    sensitivity=s.wake_sensitivity, gain=s.wake_gain, device=device,
                                    on_error=lambda msg: _call(holder, "notify", msg))
        registry = build_default_registry()
        brain = Brain(s.groq_api_key, s.groq_model, registry,
                      on_execute=lambda msg: _call(holder, "show_executing", msg))
        log.info("Loaded %d tools: %s", len(registry), ", ".join(registry.names()))
        assistant = Assistant(popup, detector, Transcriber(s.groq_api_key), speaker, handler=brain,
                              on_exit=popup.quit, record=functools.partial(record_utterance, device=device))
        holder["assistant"] = assistant
        hotkey = GlobalHotkey(lambda: assistant.activate("hotkey"))
        components.update(assistant=assistant, detector=detector, hotkey=hotkey, speaker=speaker)

        if not hotkey.start():
            log.warning("Global Ctrl+Space unavailable; it only works while the popup has focus")
        detector.start()
        log.info("JARVIS is standing by. Say '%s' or press Ctrl+Space.", s.wake_word)
        popup.run()
    finally:
        for name in ("assistant", "detector", "hotkey"):  # stop the interaction first, then its inputs
            try:
                components[name].shutdown() if name == "assistant" else components[name].stop()
            except Exception:
                pass
        if "speaker" in components:
            components["speaker"].shutdown()
        single_instance.release()
        log.info("JARVIS stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
