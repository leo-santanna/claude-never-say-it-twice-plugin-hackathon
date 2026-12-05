**Their words:**

Quick question before giving you the go-ahead: Which CLAUDE.md files are loaded?

**What I did:**

- I checked every folder Claude Code reads CLAUDE.md or CLAUDE.local.md from: the folders above the lab and above the repo, the home folder and ~/.claude.
- In this build session, two load: the workspace CLAUDE.md and this repo's CLAUDE.md. There is no user-level one.
- In harness and try-plugin runs, only the lab project's own CLAUDE.md loads: the one the plugin renders. Nothing exists in nsit-lab/, Proxify/, Developer/ or home. User memory is excluded by `--setting-sources project,local`.

**Files changed:** none (except this entry)

**Where it stands:** answered. Still waiting for the user's go-ahead on the Python 3.9 run, the NSIT_CHILD guard and the license.
