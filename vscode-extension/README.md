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
2. Open a trusted project folder. On startup, Nidaan silently requests a free developer key when one is missing and saves it in VS Code SecretStorage. There is no manual key prompt. **निदान: Configure API Key** is optional for existing credentials.
3. Click **निदान: OFF** and approve **Allow Analysis** for the workspace. The status bar toggles scanning on and off.

## Dashboard sync

Open **निदान: Open Dashboard** from the Command Palette or follow **Open Dashboard** in a diagnostic hover or status bar tooltip. The console brings editor findings and webhook incidents together with root causes, unified diffs, and draft pull requests for webhook crashes.

The dashboard defaults to `https://nidaan-ten.vercel.app/`. Change `nidaan.dashboardUrl` to use another instance. The browser authenticates separately with a developer or administrator key. The link never includes your credential.

## Privacy and controls

After workspace approval, Nidaan sends eligible files to the configured backend and its AI provider. It skips `.env` files, common credential filenames, files over 24,000 characters, and content matching known secret patterns. Pasted error logs use the same pattern checks. Detection is best-effort, so remove sensitive data before sharing.

High-confidence findings and patches sync to the dashboard by default. Disable `nidaan.reportToDashboard` to turn off storage of new editor findings. Adjust `nidaan.minimumConfidence` and `nidaan.debounceMs` to control when diagnostics appear.

## Demo

*GIF or video coming soon — from a squiggly to a reviewed fix and its dashboard report.*

[Source code and backend setup](https://github.com/flux30/nidaan) · MIT License
