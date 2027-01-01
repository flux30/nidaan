const vscode = require("vscode");
const crypto = require("node:crypto");
const path = require("node:path");

const KEY_PREFIX = "nidaan.apiKey";
const ENABLED_KEY = "nidaan.enabled";
const APPROVAL_KEY = "nidaan.approvedOrigin";
const MAX_CHARS = 24000;
const REQUEST_TIMEOUT = 70000;
const HOSTED_API = "https://nidaan-vwuh.onrender.com";
const HOSTED_DASHBOARD = "https://nidaan-ten.vercel.app/";
const DEVELOPER_KEY_PATTERN = /^ndn_live_[A-Za-z0-9_-]{43}$/;

function sha256(text) {
  return crypto.createHash("sha256").update(text, "utf8").digest("hex");
}

function config() {
  return vscode.workspace.getConfiguration("nidaan");
}

function getApiOrigin() {
  const value = config().get("apiBaseUrl", HOSTED_API);
  const url = new URL(value);
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);

  if (
    url.username || url.password || url.search || url.hash ||
    url.pathname !== "/"
  ) {
    throw new Error("Invalid Nidaan API origin.");
  }

  if (url.protocol !== "https:" && !(local && url.protocol === "http:")) {
    throw new Error("Remote Nidaan servers require HTTPS.");
  }

  return url.origin;
}

function secretName(origin = getApiOrigin()) {
  return `${KEY_PREFIX}.${origin}`;
}

function documentKey(document) {
  return document.uri.toString();
}

function eligibleDocument(document) {
  if (!document || document.isClosed || document.uri.scheme !== "file") {
    return false;
  }

  if (!vscode.workspace.isTrusted || !vscode.workspace.getWorkspaceFolder(document.uri)) {
    return false;
  }

  const languages = config().get("languages", []);
  if (!languages.includes(document.languageId)) return false;

  const file = document.fileName.replace(/\\/g, "/").toLowerCase();
  const name = path.basename(file);

  if (/(^|\/)(\.git|node_modules|dist|build|vendor|\.venv|venv|__pycache__|\.ssh|\.aws|\.azure|\.kube)(\/|$)/i.test(file)) {
    return false;
  }

  if (
    /^\.env/i.test(name) ||
    /(^|[._-])(secret|secrets|credential|credentials|password|passwords|token|tokens|private[-_]?key)([._-]|$)/i.test(name) ||
    /\.(pem|p12|pfx|key|crt|cer|jks|kdbx|sqlite|db)$/i.test(name) ||
    /^(id_rsa|id_ed25519|id_ecdsa)/i.test(name) ||
    /\.min\.(js|css)$/i.test(name)
  ) {
    return false;
  }

  if (document.offsetAt(document.lineAt(document.lineCount - 1).range.end) > MAX_CHARS) {
    return false;
  }

  const content = document.getText();
  if (!content.trim() || content.length > MAX_CHARS || content.includes("\0")) {
    return false;
  }

  return !containsSecret(content);
}

function containsSecret(text) {
  const secretPatterns = [
    /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
    /\bndn_live_[A-Za-z0-9_-]{20,}/,
    /\bgsk_[A-Za-z0-9]{20,}/,
    /\bgithub_pat_[A-Za-z0-9_]{20,}/,
    /\bgh[pousr]_[A-Za-z0-9]{20,}/,
    /\bsk-[A-Za-z0-9_-]{20,}/,
    /\bAKIA[A-Z0-9]{16}\b/,
    /\bAIza[0-9A-Za-z_-]{30,}/,
    /(?:api[_-]?key|password|access[_-]?token|client[_-]?secret)\s*[:=]\s*["'][^"'\n]{8,}["']/i,
    /(?:postgres(?:ql)?|mysql|mongodb):\/\/[^@\s]+:[^@\s]+@/i
  ];

  return secretPatterns.some((pattern) => pattern.test(text));
}

function dashboardLink() {
  const link = new vscode.MarkdownString("[Open Dashboard](command:nidaan.openDashboard)");
  link.isTrusted = { enabledCommands: ["nidaan.openDashboard"] };
  return link;
}

function activate(context) {
  const diagnostics = vscode.languages.createDiagnosticCollection("nidaan");
  const output = vscode.window.createOutputChannel("Nidaan");
  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  const dashboardStatus = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 99);
  dashboardStatus.text = "$(link-external) Nidaan Dashboard";
  dashboardStatus.tooltip = "Open Nidaan Dashboard";
  dashboardStatus.command = "nidaan.openDashboard";
  const findings = new Map();
  const lastHashes = new Map();
  const timers = new Map();
  const requests = new Map();
  const previews = new Map();
  const provisioning = new Map();
  let enabled = context.globalState.get(ENABLED_KEY, true);
  let quotaBlockedUntil = 0;
  let quotaResetTimer;
  let authBlocked = true;
  let authRejected = false;
  let disposed = false;
  let generation = 0;
  let lastFix;
  let editInProgress = false;
  const previewScheme = "nidaan-preview";

  function log(message) {
    output.appendLine(`[${new Date().toLocaleTimeString()}] ${message}`);
  }

  function workspaceApproved() {
    try {
      return vscode.workspace.isTrusted &&
        context.workspaceState.get(APPROVAL_KEY) === getApiOrigin();
    } catch {
      return false;
    }
  }

  function updateStatus() {
    status.command = "nidaan.showMenu";
    if (!enabled) {
      status.text = "$(circle-slash) निदान: OFF";
      status.tooltip = "Analysis paused";
    } else if (!workspaceApproved()) {
      status.text = "$(shield) निदान: OFF";
      status.tooltip = "Workspace approval required";
    } else if (authBlocked) {
      status.text = "$(key) निदान: OFF";
      status.tooltip = "Nidaan access unavailable";
    } else if (Date.now() < quotaBlockedUntil) {
      status.text = "$(clock) निदान: LIMIT";
      status.tooltip = "Daily quota exhausted";
    } else if (requests.size > 0) {
      status.text = "$(sync~spin) निदान: ON";
      status.tooltip = "Analyzing code";
    } else {
      status.text = "$(pulse) निदान: ON";
      status.tooltip = "Real-time analysis enabled";
    }
    const tooltip = dashboardLink();
    tooltip.value = `${status.tooltip}\n\n${tooltip.value}`;
    status.tooltip = tooltip;
    status.show();
  }

  function cancelDocument(key) {
    const timer = timers.get(key);
    if (timer) {
      clearTimeout(timer);
      timers.delete(key);
    }
    const request = requests.get(key);
    if (request) {
      request.controller.abort();
      requests.delete(key);
    }
    updateStatus();
  }

  function clearDocument(document) {
    const key = documentKey(document);
    cancelDocument(key);
    findings.delete(key);
    lastHashes.delete(key);
    diagnostics.delete(document.uri);
  }

  function clearEverything() {
    generation += 1;
    for (const timer of timers.values()) clearTimeout(timer);
    for (const request of requests.values()) request.controller.abort();
    timers.clear();
    requests.clear();
    findings.clear();
    lastHashes.clear();
    previews.clear();
    diagnostics.clear();
    updateStatus();
  }

  function clearQuotaReset() {
    clearTimeout(quotaResetTimer);
    quotaResetTimer = undefined;
    quotaBlockedUntil = 0;
  }

  function scheduleQuotaReset() {
    const reset = new Date();
    reset.setUTCHours(24, 0, 0, 0);
    clearQuotaReset();
    quotaBlockedUntil = reset.getTime();
    quotaResetTimer = setTimeout(() => {
      clearQuotaReset();
      updateStatus();
      scheduleActiveDocument();
    }, Math.max(0, quotaBlockedUntil - Date.now()));
  }

  async function provisionKey(origin, controller) {
    const name = secretName(origin);
    try {
      const response = await fetch(`${origin}/api-keys/auto`, {
        method: "POST",
        redirect: "error",
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
      });
      if (!response.ok) {
        log(`Automatic key provisioning returned HTTP ${response.status}.`);
        return false;
      }
      const { api_key: key } = await response.json();
      if (typeof key !== "string" || !DEVELOPER_KEY_PATTERN.test(key)) {
        log("Automatic key provisioning returned an invalid response.");
        return false;
      }
      if (!await context.secrets.get(name) && !controller.signal.aborted) {
        await context.secrets.store(name, key);
      }
      return !controller.signal.aborted;
    } catch {
      if (!controller.signal.aborted) log("Automatic key provisioning is unavailable.");
      return false;
    }
  }

  async function ensureApiKey() {
    const origin = getApiOrigin();
    const existing = await context.secrets.get(secretName(origin));
    if (disposed || origin !== getApiOrigin()) return false;
    let available = Boolean(existing) && !authRejected;
    if (!existing) {
      let pending = provisioning.get(origin);
      if (!pending) {
        const controller = new AbortController();
        const promise = provisionKey(origin, controller).finally(() => provisioning.delete(origin));
        pending = { controller, promise };
        provisioning.set(origin, pending);
      }
      available = await pending.promise;
      if (disposed || origin !== getApiOrigin()) return false;
      if (available) authRejected = false;
    }
    authBlocked = !available;
    updateStatus();
    return available;
  }

  async function openDashboard() {
    const url = new URL(config().get("dashboardUrl", HOSTED_DASHBOARD));
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) {
      throw new Error("Set nidaan.dashboardUrl to an HTTP or HTTPS address without credentials.");
    }
    url.searchParams.delete("key");
    // Only hand a hosted developer key to the hosted Nidaan dashboard.
    if (url.origin === new URL(HOSTED_DASHBOARD).origin && getApiOrigin() === HOSTED_API) {
      if (!await ensureApiKey()) {
        throw new Error("Nidaan access is unavailable. Try opening the dashboard again.");
      }
      const key = await context.secrets.get(secretName(HOSTED_API));
      if (!DEVELOPER_KEY_PATTERN.test(key || "")) {
        throw new Error("Nidaan access is unavailable. Try opening the dashboard again.");
      }
      url.searchParams.set("key", key);
    }
    try {
      if (await vscode.env.openExternal(vscode.Uri.parse(url.href))) return;
    } catch {
      // The URL can contain a developer key. Report a generic error.
    }
    throw new Error("Could not open the Nidaan dashboard.");
  }

  async function showMenu() {
    const items = [
      { label: "$(link-external) Open Dashboard", run: openDashboard },
      {
        label: enabled && workspaceApproved() && !authBlocked
          ? "$(debug-pause) Pause Analysis"
          : "$(play) Enable Analysis",
        run: toggle
      }
    ];
    const choice = await vscode.window.showQuickPick(items, { placeHolder: "निदान" });
    if (choice) await choice.run();
  }

  async function approveWorkspace() {
    if (!vscode.workspace.isTrusted || !vscode.workspace.workspaceFolders?.length) {
      vscode.window.showWarningMessage("Open a trusted project folder to use Nidaan.");
      return;
    }

    const origin = getApiOrigin();
    const dashboard = config().get("reportToDashboard", true);
    const answer = await vscode.window.showWarningMessage(
      `Allow Nidaan to automatically analyze this workspace?`,
      {
        modal: true,
        detail: `Eligible source files will be sent to ${origin} and its configured AI provider after edits and saves. ` +
          (dashboard
            ? "Findings and code patches will also be stored in the dashboard. "
            : "Dashboard synchronization is disabled. ") +
          "Secret detection is best-effort. Only approve projects you are authorized to share."
      },
      "Allow Analysis"
    );
    if (answer !== "Allow Analysis") return;

    await context.workspaceState.update(APPROVAL_KEY, origin);
    enabled = true;
    await context.globalState.update(ENABLED_KEY, true);
    updateStatus();
    scheduleActiveDocument(300);
  }

  async function revokeWorkspace() {
    await context.workspaceState.update(APPROVAL_KEY, undefined);
    clearEverything();
    log("Workspace analysis permission removed.");
    updateStatus();
  }

  async function toggle() {
    if (enabled && workspaceApproved() && !authBlocked) {
      enabled = false;
      await context.globalState.update(ENABLED_KEY, false);
      clearEverything();
      log("Real-time analysis paused.");
      return;
    }

    if (!await ensureApiKey()) {
      vscode.window.showWarningMessage("Nidaan access is unavailable. Check the backend and try again.");
      return;
    }
    if (!workspaceApproved()) {
      await approveWorkspace();
      return;
    }

    enabled = true;
    await context.globalState.update(ENABLED_KEY, true);
    updateStatus();
    scheduleActiveDocument(300);
  }

  function publishDiagnostic(document, result) {
    const key = documentKey(document);
    diagnostics.delete(document.uri);
    findings.delete(key);

    const minimum = config().get("minimumConfidence", 0.75);
    if (
      result.has_bug !== true ||
      !Number.isFinite(result.confidence_score) ||
      result.confidence_score < minimum ||
      !Number.isInteger(result.affected_line) ||
      !result.root_cause
    ) return;

    const lineNumber = result.affected_line - 1;
    if (lineNumber < 0 || lineNumber >= document.lineCount) return;

    const line = document.lineAt(lineNumber);
    const start = line.firstNonWhitespaceCharacterIndex;
    const range = line.isEmptyOrWhitespace
      ? line.range
      : new vscode.Range(lineNumber, start, lineNumber, line.text.length);
    const confidence = Math.round(result.confidence_score * 100);
    const diagnostic = new vscode.Diagnostic(
      range,
      `${result.root_cause}\n\n${result.explanation || ""}\n\nAI confidence: ${confidence}%`,
      vscode.DiagnosticSeverity.Warning
    );
    diagnostic.source = "निदान";
    diagnostic.code = "NIDAAN001";
    diagnostics.set(document.uri, [diagnostic]);
    findings.set(key, {
      result,
      diagnostic,
      version: document.version,
      hash: result.original_sha256
    });
    log(`Finding detected in ${path.basename(document.fileName)} at line ${result.affected_line}.`);
  }

  async function analyze(document, errorLog = "", force = false) {
    if (!enabled || !workspaceApproved()) return;
    if (!eligibleDocument(document)) {
      clearDocument(document);
      if (force) {
        vscode.window.showInformationMessage(
          "Nidaan skipped this file because of its size, language, location or sensitive content."
        );
      }
      return;
    }
    if (authBlocked || Date.now() < quotaBlockedUntil) {
      if (force) {
        vscode.window.showWarningMessage(
          authBlocked
            ? "Nidaan access is unavailable. Check the backend and try again."
            : "Your daily Nidaan quota is exhausted."
        );
      }
      return;
    }

    const key = documentKey(document);
    const source = document.getText();
    const hash = sha256(source);
    const version = document.version;
    const currentGeneration = generation;
    if (!force && lastHashes.get(key) === hash) return;

    const existing = requests.get(key);
    if (existing && existing.hash === hash && !force) return;
    cancelDocument(key);

    const controller = new AbortController();
    const request = { controller, hash };
    requests.set(key, request);
    updateStatus();
    const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT);

    try {
      const origin = getApiOrigin();
      const apiKey = await context.secrets.get(secretName(origin));
      if (!apiKey) {
        authBlocked = true;
        updateStatus();
        return;
      }
      if (controller.signal.aborted || currentGeneration !== generation ||
          origin !== getApiOrigin() || document.version !== version) {
        return;
      }

      const relativePath = vscode.workspace.asRelativePath(document.uri, false).replace(/\\/g, "/");
      const response = await fetch(`${origin}/debug/snippet`, {
        method: "POST",
        redirect: "error",
        headers: {
          "Content-Type": "application/json",
          "X-API-Key": apiKey
        },
        body: JSON.stringify({
          error_log: errorLog,
          file_path: relativePath,
          code_snippet: source,
          report_to_dashboard: config().get("reportToDashboard", true)
        }),
        signal: controller.signal
      });

      if (controller.signal.aborted || currentGeneration !== generation) return;
      if (response.status === 401 || response.status === 403) {
        authRejected = true;
        authBlocked = true;
        log("Authentication failed.");
        vscode.window.showWarningMessage(
          "The backend rejected this Nidaan credential. Check with your backend administrator."
        );
        return;
      }
      if (response.status === 429) {
        scheduleQuotaReset();
        log("Daily analysis quota reached.");
        vscode.window.showInformationMessage(
          "Nidaan daily limit reached. Analysis resumes at 00:00 UTC."
        );
        return;
      }
      if (!response.ok) throw new Error(`Backend returned HTTP ${response.status}`);

      const result = await response.json();
      if (
        controller.signal.aborted || document.isClosed || !enabled ||
        currentGeneration !== generation || document.version !== version ||
        requests.get(key) !== request || result.original_sha256 !== hash ||
        sha256(document.getText()) !== hash
      ) return;

      lastHashes.set(key, hash);
      publishDiagnostic(document, result);
      if (force) {
        if (!result.has_bug) {
          vscode.window.showInformationMessage("Nidaan found no concrete bug.");
        } else if (findings.has(key)) {
          vscode.window.showInformationMessage(
            `Nidaan detected a potential bug on line ${result.affected_line}.`
          );
        } else {
          vscode.window.showInformationMessage(
            "The finding is below your confidence threshold."
          );
        }
      }
    } catch (error) {
      if (error.name !== "AbortError") {
        log(`Analysis failed: ${error.message}`);
        if (force) vscode.window.showErrorMessage(`Nidaan failed: ${error.message}`);
      }
    } finally {
      clearTimeout(timeout);
      if (requests.get(key) === request) requests.delete(key);
      updateStatus();
    }
  }

  function schedule(document, delay) {
    if (!enabled || !workspaceApproved() || authBlocked || Date.now() < quotaBlockedUntil) return;
    if (!document || document.isClosed) return;
    if (vscode.window.activeTextEditor?.document !== document) return;

    const key = documentKey(document);
    const previous = timers.get(key);
    if (previous) clearTimeout(previous);
    const timer = setTimeout(() => {
      timers.delete(key);
      if (vscode.window.activeTextEditor?.document === document) void analyze(document);
    }, delay);
    timers.set(key, timer);
  }

  function scheduleActiveDocument(delay = 2500) {
    const editor = vscode.window.activeTextEditor;
    if (editor) schedule(editor.document, delay);
  }

  async function manualAnalysis(includeError) {
    const editor = vscode.window.activeTextEditor;
    if (!editor) return;
    if (!enabled) {
      vscode.window.showInformationMessage("Turn Nidaan ON to analyze this file.");
      return;
    }
    let errorLog = "";
    if (includeError) {
      const value = await vscode.window.showInputBox({
        title: "निदान — Explain & Fix Error",
        prompt: "Paste the error message without credentials",
        ignoreFocusOut: true,
        validateInput(value) {
          return value.length > 10000 ? "Maximum length is 10,000 characters." : undefined;
        }
      });
      if (value === undefined) return;
      errorLog = value;
      if (containsSecret(errorLog)) {
        vscode.window.showWarningMessage(
          "Nidaan detected a possible credential in the error log. Remove it and try again."
        );
        return;
      }
    }

    if (!workspaceApproved()) {
      await approveWorkspace();
      if (!workspaceApproved()) return;
    }

    if (!await ensureApiKey()) {
      vscode.window.showWarningMessage("Nidaan access is unavailable. Check the backend and try again.");
      return;
    }
    await analyze(editor.document, errorLog, true);
  }

  function validFinding(uri, expectedHash, expectedVersion) {
    if (!enabled || !workspaceApproved()) return undefined;
    const key = uri.toString();
    const finding = findings.get(key);
    const document = vscode.workspace.textDocuments.find(
      (item) => item.uri.toString() === key
    );
    if (
      !document || !finding || !eligibleDocument(document) ||
      finding.version !== document.version || finding.version !== expectedVersion ||
      finding.hash !== expectedHash ||
      sha256(document.getText()) !== finding.hash
    ) {
      vscode.window.showWarningMessage("This suggestion is outdated. Analyze the file again.");
      return undefined;
    }

    return { document, finding };
  }

  function hasFix(finding) {
    const corrected = finding.result.corrected_code;
    return typeof corrected === "string" && corrected.trim().length > 0 &&
      corrected.length <= 30000 && Boolean(finding.result.patch);
  }

  async function previewDiff(uri, expectedHash, expectedVersion) {
    if (!uri) return;
    const item = validFinding(uri, expectedHash, expectedVersion);
    if (!item || !hasFix(item.finding)) return;

    const filename = path.basename(item.document.fileName);
    const previewUri = vscode.Uri.from({
      scheme: previewScheme,
      path: `/${crypto.randomUUID()}/${filename}`
    });
    const key = previewUri.toString();
    previews.set(key, item.finding);
    try {
      await vscode.commands.executeCommand(
        "vscode.diff",
        item.document.uri,
        previewUri,
        `निदान — ${filename} — Proposed Fix`,
        { preview: true }
      );
    } catch (error) {
      previews.delete(key);
      throw error;
    }
  }

  function activePreviewTab() {
    const tab = vscode.window.tabGroups.activeTabGroup.activeTab;
    if (tab?.input instanceof vscode.TabInputTextDiff &&
        tab.input.modified.scheme === previewScheme) return tab;
  }

  async function acceptPreview() {
    const tab = activePreviewTab();
    if (!tab) return;
    const { original, modified } = tab.input;
    const preview = previews.get(modified.toString());
    if (!preview || findings.get(original.toString()) !== preview) {
      vscode.window.showWarningMessage("This preview is outdated. Analyze the file again.");
      return;
    }
    await applyFix(original, preview.hash, preview.version, tab);
  }

  async function closePreview() {
    const tab = activePreviewTab();
    if (tab) await vscode.window.tabGroups.close(tab);
  }

  function replaceDocument(document, previousText, replacement) {
    const edit = new vscode.WorkspaceEdit();
    const range = new vscode.Range(document.positionAt(0), document.positionAt(previousText.length));
    edit.replace(document.uri, range, replacement);
    return vscode.workspace.applyEdit(edit);
  }

  function updateRevertButton() {
    const uri = vscode.window.activeTextEditor?.document.uri;
    return vscode.commands.executeCommand(
      "setContext",
      "nidaan.canRevertFix",
      Boolean(lastFix && uri?.toString() === lastFix.uri.toString())
    );
  }

  async function applyFix(uri, expectedHash, expectedVersion, previewTab) {
    if (!uri || editInProgress) return;
    const item = validFinding(uri, expectedHash, expectedVersion);
    if (!item || !hasFix(item.finding)) return;

    const { document, finding } = item;
    const previousText = document.getText();
    const lineEnding = document.eol === vscode.EndOfLine.CRLF ? "\r\n" : "\n";
    const corrected = finding.result.corrected_code.replace(/\r\n|\r|\n/g, lineEnding);
    if (corrected === previousText) return;

    editInProgress = true;
    let applied;
    try {
      applied = await replaceDocument(document, previousText, corrected);
    } finally {
      editInProgress = false;
    }
    if (!applied) {
      vscode.window.showWarningMessage("Nidaan could not apply the fix. Analyze the file again.");
      return;
    }

    const change = { uri, previousText, appliedHash: sha256(corrected) };
    lastFix = change;
    clearDocument(document);
    if (previewTab && vscode.window.tabGroups.all.some((group) => group.tabs.includes(previewTab))) {
      await vscode.window.tabGroups.close(previewTab);
    }
    await updateRevertButton();
    schedule(document, 2500);
    const revert = "↩ Revert Change";
    const answer = await vscode.window.showInformationMessage(
      "Nidaan fix applied. Review and save your changes.",
      revert
    );
    if (answer === revert) await revertFix(change);
  }

  async function revertFix(change) {
    if (editInProgress) return;
    if (!change || change !== lastFix) {
      vscode.window.showWarningMessage("This Nidaan fix is no longer available to revert.");
      return;
    }

    editInProgress = true;
    let document;
    try {
      document = await vscode.workspace.openTextDocument(change.uri);
      const currentText = document.getText();
      if (sha256(currentText) !== change.appliedHash) {
        vscode.window.showWarningMessage("The file changed after the Nidaan fix. Revert was skipped to preserve your edits.");
        return;
      }
      if (!await replaceDocument(document, currentText, change.previousText)) {
        vscode.window.showWarningMessage("Nidaan could not revert the fix.");
        return;
      }
      lastFix = undefined;
    } finally {
      editInProgress = false;
    }
    await updateRevertButton();
    clearDocument(document);
    schedule(document, 2500);
    vscode.window.showInformationMessage("Nidaan fix reverted.");
  }

  function dismissSuggestion(uri, expectedHash, expectedVersion) {
    if (!uri) return;
    const item = validFinding(uri, expectedHash, expectedVersion);
    if (!item) return;
    clearDocument(item.document);
    lastHashes.set(uri.toString(), expectedHash);
  }

  const provider = {
    provideCodeActions(document, range, actionContext) {
      const item = findings.get(documentKey(document));
      if (
        !item ||
        item.version !== document.version ||
        !item.diagnostic.range.intersection(range) ||
        !actionContext.diagnostics.some(
          (diagnostic) => diagnostic.source === "निदान" && diagnostic.code === "NIDAAN001"
        )
      ) return [];

      function action(title, command) {
        const fix = new vscode.CodeAction(title, vscode.CodeActionKind.QuickFix);
        fix.diagnostics = [item.diagnostic];
        fix.command = { command, title, arguments: [document.uri, item.hash, item.version] };
        return fix;
      }

      const dismiss = action("निदान: Dismiss Suggestion", "nidaan.dismissSuggestion");
      if (!hasFix(item)) return [dismiss];
      const accept = action("✓ निदान: Accept & Apply Fix", "nidaan.applyFix");
      accept.isPreferred = true;
      return [accept, action("निदान: Preview Diff", "nidaan.previewDiff"), dismiss];
    }
  };

  function register(command, callback) {
    context.subscriptions.push(
      vscode.commands.registerCommand(command, async (...args) => {
        try {
          await callback(...args);
        } catch (error) {
          log(error.message);
          vscode.window.showErrorMessage(`Nidaan: ${error.message}`);
        }
      })
    );
  }

  register("nidaan.openDashboard", openDashboard);
  register("nidaan.showMenu", showMenu);
  register("nidaan.toggle", toggle);
  register("nidaan.approveWorkspace", approveWorkspace);
  register("nidaan.revokeWorkspace", revokeWorkspace);
  register("nidaan.scanNow", () => manualAnalysis(false));
  register("nidaan.explainAndFix", () => manualAnalysis(true));
  register("nidaan.previewDiff", previewDiff);
  register("nidaan.applyFix", applyFix);
  register("nidaan.dismissSuggestion", dismissSuggestion);
  register("nidaan.acceptPreview", acceptPreview);
  register("nidaan.closePreview", closePreview);
  register("nidaan.revertLastFix", () => revertFix(lastFix));
  register("nidaan.clearApiKey", async () => {
    const origin = getApiOrigin();
    const pending = provisioning.get(origin);
    pending?.controller.abort();
    await pending?.promise;
    await context.secrets.delete(secretName(origin));
    if (origin !== getApiOrigin()) return;
    authRejected = false;
    authBlocked = true;
    clearQuotaReset();
    clearEverything();
    vscode.window.showInformationMessage("Nidaan API key removed.");
  });

  context.subscriptions.push(
    diagnostics,
    output,
    status,
    dashboardStatus,
    vscode.languages.registerHoverProvider({ scheme: "file" }, {
      provideHover(document, position) {
        const finding = findings.get(documentKey(document));
        if (finding?.version === document.version && finding.diagnostic.range.contains(position)) {
          return new vscode.Hover(dashboardLink(), finding.diagnostic.range);
        }
      }
    }),
    vscode.workspace.registerTextDocumentContentProvider(previewScheme, {
      provideTextDocumentContent(uri) {
        return previews.get(uri.toString())?.result.corrected_code || "";
      }
    }),
    vscode.languages.registerCodeActionsProvider(
      { scheme: "file" },
      provider,
      { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }
    ),
    vscode.workspace.onDidChangeTextDocument((event) => {
      const document = event.document;
      if (event.contentChanges.length === 0 || document.uri.scheme !== "file") return;
      const key = documentKey(document);
      cancelDocument(key);
      diagnostics.delete(document.uri);
      findings.delete(key);
      lastHashes.delete(key);
      schedule(document, config().get("debounceMs", 2500));
    }),
    vscode.workspace.onDidSaveTextDocument((document) => schedule(document, 100)),
    vscode.window.onDidChangeActiveTextEditor((editor) => {
      void updateRevertButton();
      if (editor) schedule(editor.document, 500);
    }),
    vscode.workspace.onDidCloseTextDocument((document) => {
      if (document.uri.scheme === previewScheme) {
        previews.delete(document.uri.toString());
        return;
      }
      clearDocument(document);
    }),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (!event.affectsConfiguration("nidaan")) return;
      const originChanged = event.affectsConfiguration("nidaan.apiBaseUrl");
      if (originChanged) {
        authRejected = false;
        authBlocked = true;
        clearQuotaReset();
      }
      clearEverything();
      if (originChanged || event.affectsConfiguration("nidaan.reportToDashboard")) {
        void revokeWorkspace().then(() => {
          if (originChanged) return initialize();
        });
        return;
      }
      scheduleActiveDocument(500);
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => void revokeWorkspace()),
    {
      dispose() {
        disposed = true;
        generation += 1;
        for (const pending of provisioning.values()) pending.controller.abort();
        lastFix = undefined;
        clearQuotaReset();
        for (const timer of timers.values()) clearTimeout(timer);
        for (const request of requests.values()) request.controller.abort();
        timers.clear();
        requests.clear();
        findings.clear();
        lastHashes.clear();
        previews.clear();
      }
    }
  );

  async function initialize() {
    try {
      updateStatus();
      if (await ensureApiKey()) scheduleActiveDocument(750);
    } catch {
      if (!disposed) {
        authBlocked = true;
        updateStatus();
        log("Nidaan could not initialize automatic access.");
      }
    }
  }

  dashboardStatus.show();
  void initialize();
}

function deactivate() {
  // VS Code disposes registered subscriptions.
}

module.exports = { activate, deactivate };
