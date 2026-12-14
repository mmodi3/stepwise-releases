# Stepwise

Point it at a git repo. Chat about a change, watch the plan grow as a graph, approve each step, and
always keep a version that passes its checks. It runs the Claude Code you already have.

This repository only holds the installers and release notes. **Download the latest from
[Releases](../../releases/latest).**

## Install on a Mac

1. Download `Stepwise-<version>.dmg` from the latest release.
2. Open it and drag **Stepwise** to Applications.
3. The app is not notarized yet. The first time, right-click Stepwise and choose **Open**, or run:

       xattr -dr com.apple.quarantine /Applications/Stepwise.app

Needs Git and Claude Code (signed in).

## Updates

Stepwise never checks for updates by itself. Press **Check for updates** in Settings to look here.

## Problems

Settings → Debugging → **Make a diagnostics file** writes a zip with the log, settings and
versions (no code unless you tick "include the full task history").
