from dataclasses import dataclass


@dataclass
class DemoSettings:
    """The control-panel settings a run takes as Workflow input."""
    max_attempts: int = 5
    approval_threshold: int = 500
    timer_seconds: int = 60
    timer_mode: str = "window"   # "window", "timeout" or "deadline": how the Timers Lesson bounds its API call
    api_timeout: int = 5         # seconds: the Activity timeout, or the Timer deadline
