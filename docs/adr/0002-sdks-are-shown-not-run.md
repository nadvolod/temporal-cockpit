# SDKs are shown, not run

The code pane can show every Lesson's code in Python, TypeScript, Go or Java, but a Python Worker does all the work, whatever SDK is chosen. We decided this because the audience needs to see correct code in its own SDK. The event history is the same whichever SDK runs a Workflow, so the highlights can follow it in any SDK's code. Running real Workers in every SDK would need a toolchain, failure knobs and Kill/Restart support for each one, in every Industry, and would make the Docker image much bigger. The screen does not say that a Python Worker is running the code.

To keep the shown code honest, every translation registers the same Activity, Signal, Query and Update names that the Python Worker uses, so the history and the Temporal UI match the code on screen. CI compiles every translation against its real SDK.

## Considered Options

- **A real Worker per SDK.** This is fully faithful, but it multiplies the runtime, the Docker image and the test matrix by four. It was rejected for now. Because the history is the same in every SDK, this option stays open.
