from dataclasses import dataclass


@dataclass
class DemoSettings:
    """The control-panel settings a run takes as Workflow input."""
    max_attempts: int = 5
    approval_threshold: int = 500
    timer_seconds: int = 60
    heartbeats: bool = True
