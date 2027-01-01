# निदान · Nidaan

**Real-time code diagnostics and incident analysis for VS Code.**

Nidaan underlines likely bugs as you work. Pause while typing or save a file to run a check. Hover over a finding to read the diagnosis, then use the lightbulb to review the proposed change.

## Review a fix in one click

- **Preview Diff** opens the current file and proposed fix side by side. Choose **✓ Accept Fix** to apply the change or **↩ Back / Close** to leave the file untouched.
- **✓ Accept & Apply Fix** applies the suggestion directly from the lightbulb. Review the edited file before saving.
- **↩ Revert Change** in the notification restores the previous contents if the file still matches the applied fix. You can also run **निदान: Revert Last Fix**.
- **Dismiss Suggestion** clears the squiggly for the current version of the file.

For runtime errors, use **निदान: Explain & Fix Error** and paste a sanitized error message.

## Get started

1. Use VS Code 1.95 or later. The extension defaults to the hosted API at `https://nidaan-vwuh.onrender.com`. To use your own [Nidaan backend](https://github.com/flux30/nidaan), set `nidaan.apiBaseUrl` to its HTTPS origin or to `http://127.0.0.1:8000` for local development.
2. Open a trusted project folder. On startup, Nidaan silently requests a free developer key when one is missing and saves it in VS Code SecretStorage.
3. Click **निदान: OFF**, choose **Enable Analysis**, and approve **Allow Analysis** for the workspace. Use the status menu to pause or resume scanning.

## Dashboard sync

Click **Nidaan Dashboard** in the status bar, or use **Open Dashboard** from the Command Palette or a diagnostic hover. The console brings editor findings and webhook incidents together with root causes, unified diffs, and draft pull requests for webhook crashes.

With the hosted API, VS Code passes its developer key to the hosted dashboard at `https://nidaan-ten.vercel.app/` so the browser can show the same findings. The dashboard saves the key and removes it from the address bar. Opening the dashboard directly provisions a browser key automatically. Change `nidaan.dashboardUrl` to open a different dashboard instance.

## Privacy and controls

After workspace approval, Nidaan sends eligible files to the configured backend and its AI provider. It skips `.env` files, common credential filenames, files over 24,000 characters, and content matching known secret patterns. Pasted error logs use the same pattern checks. Detection is best-effort, so remove sensitive data before sharing.

High-confidence findings and patches sync to the dashboard by default. Disable `nidaan.reportToDashboard` to turn off storage of new editor findings. Adjust `nidaan.minimumConfidence` and `nidaan.debounceMs` to control when diagnostics appear.

## Demo

*GIF or video coming soon — from a squiggly to a reviewed fix and its dashboard report.*

[Source code and backend setup](https://github.com/flux30/nidaan) · MIT License
