"""Assistant states shared by the UI and the controller."""
from enum import Enum


class State(Enum):
    STANDBY = "standby"
    ACTIVATING = "activating"
    LISTENING = "listening"
    THINKING = "thinking"
    EXECUTING = "executing"
    SPEAKING = "speaking"


DEFAULT_STATUS = {
    State.STANDBY: "Standing by",
    State.ACTIVATING: "Initialising...",
    State.LISTENING: "Listening...",
    State.THINKING: "Processing your command...",
    State.EXECUTING: "Executing...",
    State.SPEAKING: "Speaking...",
}
