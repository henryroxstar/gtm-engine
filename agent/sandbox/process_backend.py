"""The ``process`` sandbox mode: PRD-106's ``gtm-launch`` shape, behind the ES-R5 contract.

This backend launches nothing. In ``process`` mode the tenant CLI runs inside the worker's own
process tree, confined by ``PR_SET_CHILD_SUBREAPER`` + ``pids_limit`` (PRD-106) and by the
per-workspace launcher uid (PRD-078 / PRD-100 HC-R1.2). That machinery already exists and is not
duplicated here; what this module supplies is the *same three verbs* the ephemeral backend has, so
the worker's run path has one shape regardless of which mode the box is in.

It exists for three reasons, and the third is the one that would be missed:

1. **It is the default.** ``GTM_SANDBOX_MODE`` unset means ``process``, so every existing box runs
   this backend, and a worker that branched on the mode inline would branch everywhere.
2. **It is the soak comparator.** ``ES-D4`` keeps ``process`` in code for a 14-day production soak
   alongside ``ephemeral`` before ``gtm-launch`` is deleted. A comparator that has to be resurrected
   from git history is not a comparator.
3. **It is where the two modes' DIFFERENCE is written down.** ``launch`` returns a handle with
   ``container_id=None`` and no renderer mediation, and says so in the handle's own fields rather
   than in a comment a caller has to find: a run in this mode shares the worker's network namespace,
   so ``DECK_RENDERER_URL`` keeps its internal value and there is no lease to renew. Code that
   treats a ``process`` handle like an ``ephemeral`` one — sending a heartbeat, asking the GC sweep
   to remove a container — is answered by these no-ops rather than by an exception, and the no-ops
   are asserted by ES-T8's parity tests so they cannot drift into doing something.

Nothing here touches Docker, a socket, or the network.
"""

from __future__ import annotations

import logging
from pathlib import Path

from agent.sandbox.backend import (
    BROKER_EGRESS_NONE,
    SANDBOX_MODE_PROCESS,
    SandboxHandle,
    SandboxSpec,
    max_wall_seconds,
)

log = logging.getLogger(__name__)

#: The scratch root this mode reports. It is the SAME canonical path ``deploy/sandboxd`` binds
#: (PRD-108 ``EA-16``), so a run's own view of its working directory does not change when the box
#: moves from ``process`` to ``ephemeral`` — the property that keeps ``Confinement`` and
#: ``PreToolUse`` agreeing with what the CLI sees. A compiled-in constant, not an env knob: two
#: roots for one fact is how a run's ``Confinement`` check and the directory it actually writes come
#: apart, and a box that needs a different root is a box that needs a different compose file.
DEFAULT_SCRATCH_ROOT = Path("/var/lib/gtm-scratch")


class ProcessBackend:
    """The ``process`` mode: the run executes in this worker's own process tree.

    Constructed with no arguments in production. ``root`` and ``wall_seconds`` are parameters only so
    a test can point the handle at a directory it can actually create, which is what makes ES-T8's
    parity assertions about real paths rather than about a string constant.
    """

    mode = SANDBOX_MODE_PROCESS

    def __init__(self, *, root: Path | None = None, wall_seconds: int | None = None) -> None:
        self.root = root if root is not None else DEFAULT_SCRATCH_ROOT
        self.wall_seconds = max_wall_seconds() if wall_seconds is None else int(wall_seconds)

    async def launch(self, spec: SandboxSpec) -> SandboxHandle:
        """Report the isolation this run already has, without creating anything.

        The scratch directory is NOT created here. In ``process`` mode the run's own workspace
        preparation owns it, and creating it a second time from the backend would be a second writer
        of a directory whose mode and ownership the launcher is responsible for.
        """
        log.info(
            "run %s: process-mode sandbox (no container; confinement is gtm-launch + pids_limit)",
            spec.run_id,
        )
        return SandboxHandle(
            run_id=spec.run_id,
            mode=self.mode,
            container_id=None,
            # No network namespace is created, so there is no network mode to report. ``none`` here
            # means "not applicable", and the handle's ``mode`` is what a caller checks first.
            network_mode=BROKER_EGRESS_NONE,
            scratch_dir=self.root / spec.run_id,
            relay_dir=None,
            env={},
            max_wall_seconds=self.wall_seconds,
        )

    async def heartbeat(self, handle: SandboxHandle) -> None:
        """No lease exists in this mode, so there is nothing to renew.

        A no-op rather than a refusal: the worker's heartbeat loop runs unconditionally over whatever
        handle it holds, and a mode that raised here would make the loop mode-aware for no benefit.
        """
        return None

    async def stop(self, handle: SandboxHandle) -> None:
        """Nothing to tear down. The launcher reaps its own children (PRD-106 subreaper).

        Deliberately does NOT delete the scratch directory: in ``process`` mode that tree is the
        workspace's own store, not a per-run disposable, and removing it would delete profile data
        the next run expects to find (PRD-107 SS-R8 is what makes a scratch disposable, and it is a
        separate flag).
        """
        log.debug("run %s: process-mode stop is a no-op", handle.run_id)
        return None
