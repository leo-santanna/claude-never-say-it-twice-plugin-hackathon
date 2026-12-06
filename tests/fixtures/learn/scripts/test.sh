#!/bin/sh
# Starts the in-process fake payments API, then runs the unit tests against it.
NSIT_FAKE_API=1 exec node "$(dirname "$0")/../test/run.js" "$@"
