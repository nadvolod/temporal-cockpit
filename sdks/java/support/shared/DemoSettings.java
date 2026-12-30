package io.temporal.tempo;

/** The control-panel settings a run takes as Workflow input. */
public record DemoSettings(int maxAttempts, int approvalThreshold, boolean heartbeats) {
}
