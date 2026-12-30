# Temporal Cloud is optional, and only the Nexus access Lesson reaches it

Tempo runs on a Dev server. The Nexus access Lesson can also run on Temporal Cloud, because the Endpoint allowlist, mTLS between Namespaces and account-wide Endpoint names exist only there, and the allowlist rejection is worth watching happen for real. Cloud is optional: without three env-config profiles (`tempo-orders`, `tempo-partner`, `tempo-outside`) and a Cloud Ops API key, the switch is greyed out with what is missing, and Tempo still starts with nothing but `temporal server start-dev` or the Docker image.

The Temporal Service is chosen inside the Lesson, not by the process. The instructor calls the Endpoint from the Outside team on the Dev server (it goes through), flips to Temporal Cloud and calls again (it is refused), on one page. Every other Lesson stays on the Dev server, and leaving the Lesson switches back.

On Cloud the Lesson runs in Auto only. Step and Slow motion pace the Worker through Tempo's local gRPC proxy, which would need TLS and an API key upstream to reach Cloud, and every other Lesson's guarantees rest on that proxy. Bulk runs are refused too: they cost Actions on a real account. The Cloud Workers run in one process (`tempo/cloud_worker.py`) that connects to Cloud directly.

Endpoints are called `tempo-shipping`, `tempo-clearing` and `tempo-airline` on both Services, so the caller's Workflow code is the same line on each. On Cloud the name is unique across the whole Account, and the Account an instructor uses may be shared; the prefix keeps Tempo off the generic names. If the name is taken by an Endpoint that targets another Namespace (say, a colleague's Tempo), Tempo refuses and says names are unique account-wide, rather than touch it.

## Considered Options

- **The process chooses.** Start Tempo on Cloud or on the Dev server. Simpler, but seeing the difference needs two Tempos side by side, and every Lesson would have to work on Cloud.
- **Cloud required for this Lesson.** Breaks the "nothing to install" promise for a Lesson most instructors could still teach from the comparison.
- **Plain names (`shipping`).** Read best in the code, but claim generic names for everyone in a shared Account.
- **A prefix on Cloud only.** The Workflow would name a different Endpoint on each Service, which undoes "the code doesn't change, the Temporal Service does".
