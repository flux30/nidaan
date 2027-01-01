import {
  useEffect,
  useRef,
  useState,
} from "react";

import {
  Activity,
  AlertCircle,
  ArrowUpRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Webhook,
  Gauge,
  Code2,
  Copy,
  Database,
  FileCode2,
  FileSearch,
  GitPullRequest,
  Inbox,
  KeyRound,
  Loader2,
  Play,
  RefreshCw,
  ListFilter,
  Search,
  Braces,
  SquareTerminal,
  Wrench,
  X,
} from "lucide-react";

import {
  getApiKey,
  saveApiKey,
  provisionApiKey,
  getHealth,
  getDashboardSummary,
  getIncidents,
  getIncident,
  simulateCrash,
  createDraftPR,
} from "./api.js";


// ---------------------------------------------------------
// Formatting helpers
// ---------------------------------------------------------

function confidence(value) {
  if (
    value === null ||
    value === undefined ||
    !Number.isFinite(Number(value))
  ) {
    return "\u2014";
  }

  return `${Math.round(Number(value) * 100)}%`;
}

function formatDate(value) {
  if (!value) return "—";

  return new Date(value).toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function shortDate(value) {
  return new Date(value).toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}


// ---------------------------------------------------------
// Status badge
// ---------------------------------------------------------

function StatusBadge({ status }) {
  return (
    <span className={`status ${status}`}>
      <span className="dot" />
      {status}
    </span>
  );
}


function IncidentSource({ source }) {
  const editor = source === "vscode";

  return (
    <span className={`source-badge ${editor ? "editor" : "webhook"}`}>
      {editor ? "VS CODE" : "WEBHOOK"}
    </span>
  );
}


// ---------------------------------------------------------
// API key modal
// ---------------------------------------------------------

function SettingsModal({ onClose, onSaved }) {
  const [key, setKey] = useState(getApiKey);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const dialog = useRef(null);

  useEffect(() => {
    const element = dialog.current;

    element.showModal();

    return () => element.close();
  }, []);

  async function handleSubmit(event) {
    event.preventDefault();

    if (!key.trim()) {
      setError("Enter your backend API key.");
      return;
    }

    setSaving(true);
    setError("");

    try {
      // Verify the key before storing it.
      await getIncidents(key.trim());

      saveApiKey(key);

      onSaved(key.trim());

      onClose();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      className="settings-dialog"
      onCancel={onClose}
    >
      <form onSubmit={handleSubmit}>
        <div className="row-between">
          <div className="section-heading">
            <KeyRound size={18} />
            API key settings
          </div>

          <button
            className="icon-btn"
            type="button"
            onClick={onClose}
            aria-label="Close settings"
          >
            <X size={18} />
          </button>
        </div>

        <p className="modal-description">
          Enter your Nidaan developer key (ndn_live_...) or administrator key.
          It will be saved in this browser.
        </p>

        <label className="input-label">
          Nidaan API key
        </label>

        <input
          className="text-input mono"
          type="password"
          placeholder="ndn_live_..."
          autoComplete="off"
          value={key}
          onChange={(event) => setKey(event.target.value)}
        />

        {error && (
          <div className="error-box">
            {error}
          </div>
        )}

        <div className="modal-buttons">
          <button
            className="btn"
            type="button"
            disabled={saving}
            onClick={() => {
              saveApiKey("");
              onSaved("");
              onClose();
            }}
          >
            Clear key
          </button>

          <button
            type="submit"
            className="btn primary"
            disabled={saving}
          >
            {saving && (
              <Loader2 size={15} className="spin" />
            )}

            {saving ? "Verifying..." : "Save API key"}
          </button>
        </div>
      </form>
    </dialog>
  );
}


// ---------------------------------------------------------
// Header
// ---------------------------------------------------------

function Header({
  health,
  onSettings,
  onSimulate,
  simulating,
  canSimulate,
}) {
  const [open, setOpen] = useState(false);
  const menu = useRef(null);

  useEffect(() => {
    function handleClick(event) {
      if (!menu.current?.contains(event.target)) {
        setOpen(false);
      }
    }

    document.addEventListener("pointerdown", handleClick);

    return () =>
      document.removeEventListener("pointerdown", handleClick);
  }, []);

  return (
    <header className="topbar">
      <div className="brand">
        <img className="brand-logo" src="/nidaan-logo.png" alt="" width={36} height={36} />
        <strong lang="hi">निदान</strong>
        <span>Incident Console</span>
      </div>

      <div className="header-actions">
        <div className={`health ${health}`}>
          <span className="dot" />

          {health === "online"
            ? "Backend online"
            : health === "offline"
              ? "Backend offline"
              : "Connecting"}
        </div>

        <button
          className="btn"
          onClick={onSettings}
        >
          <KeyRound size={15} />
          API key
        </button>

        {canSimulate && <div className="dropdown" ref={menu}>
          <button
            className="btn primary"
            onClick={() => setOpen(!open)}
            disabled={simulating}
            aria-expanded={open}
          >
            {simulating
              ? <Loader2 className="spin" size={15} />
              : <Play size={15} />}

            Simulate Crash

            <ChevronDown size={15} />
          </button>

          {open && (
            <div className="dropdown-panel">
              <button
                onClick={() => {
                  setOpen(false);
                  onSimulate("order");
                }}
              >
                <Code2 size={17} />

                <span>
                  <strong>order-service</strong>
                  <small>JSON field KeyError</small>
                </span>
              </button>

              <button
                onClick={() => {
                  setOpen(false);
                  onSimulate("payment");
                }}
              >
                <Database size={17} />

                <span>
                  <strong>payment-service</strong>
                  <small>DB pool exhaustion</small>
                </span>
              </button>
            </div>
          )}
        </div>}
      </div>
    </header>
  );
}


// ---------------------------------------------------------
// Statistics
// ---------------------------------------------------------

function Statistics({ summary, loading }) {
  const metrics = [
    ["Total Analyzed", summary?.analyzed, Activity, "neutral", "Completed incident reports"],
    ["High-Confidence Fixes", summary?.high_confidence, CheckCircle2, "green", "Patches with at least 75% confidence"],
    ["Draft PRs Opened", summary?.draft_prs, GitPullRequest, "purple", "Reports with a draft pull request"],
    ["Remaining Daily Quota", summary?.remaining, Gauge, "amber", "Analysis quota resets at midnight UTC"],
  ];
  return (
    <div className="stats">
      {metrics.map(([label, value, Icon, tone, hint]) => (
        <div className="stat" key={label} title={hint}>
          <div className="stat-label"><Icon size={16} className={tone} />{label}</div>
          <div className={loading ? "skeleton" : "stat-value"}>
            {loading ? null : value ?? (summary && Icon === Gauge ? "Unlimited" : "—")}
            {Icon === Gauge && summary?.daily_limit && <small> / {summary.daily_limit}</small>}
          </div>
        </div>
      ))}
    </div>
  );
}

const filters = [
  ["All", Inbox],
  ["Editor Finding", Code2],
  ["Webhook Crash", Webhook],
  ["PR Opened", GitPullRequest],
];

function matches(item, filter, status, search) {
  if (status && item.status !== status) return false;
  if (filter === "Editor Finding" && item.source !== "vscode") return false;
  if (filter === "Webhook Crash" && item.source !== "webhook") return false;
  if (filter === "PR Opened" && !item.draft_pr_url) return false;
  return [item.id, item.service_name, item.error_signature, item.affected_file]
    .join(" ").toLowerCase().includes(search.trim().toLowerCase());
}

function Skeleton() {
  return <div className="placeholder" aria-label="Loading" role="status">
    <div className="skeleton" /><div className="skeleton" /><div className="skeleton" />
  </div>;
}

function Sidebar({ incidents, selectedId, onSelect, onRefresh, loading }) {
  return (
    <aside className="sidebar panel">
      <div className="row-between sidebar-top">
        <div className="section-heading">Incidents <span className="count-badge">{incidents.length}</span></div>
        <button className="icon-btn" onClick={onRefresh} aria-label="Refresh incidents"><RefreshCw size={15} /></button>
      </div>
      <div className="feed">
        {loading && <Skeleton />}
        {!loading && !incidents.length && <div className="feed-empty">No matching incidents</div>}
        {incidents.map(item => {
          const editor = item.source === "vscode";
          const severity = item.status === "failed" || !editor ? "High" : "Warning";
          return (
            <button key={item.id} onClick={() => onSelect(item.id)}
              aria-current={selectedId === item.id} className="feed-item">
              <div className="row-between">
                <div className="feed-badges">
                  <IncidentSource source={item.source} />
                  {item.draft_pr_url && <GitPullRequest className="purple" size={14} aria-label="PR opened" />}
                </div>
                <time title={formatDate(item.timestamp)}>{shortDate(item.timestamp)}</time>
              </div>
              <div className="feed-title">
                <span className={`dot ${severity === "High" ? "red" : "amber"}`}
                  role="img" aria-label={severity} title={severity} />
                <strong>{item.error_signature || item.service_name}</strong>
              </div>
              <div className="feed-file mono">
                <FileCode2 size={14} />
                <span title={item.affected_file}>{item.affected_file || item.service_name}</span>
                <span>{item.status === "completed" ? confidence(item.confidence_score) : item.status}</span>
              </div>
            </button>
          );
        })}
      </div>
    </aside>
  );
}

// ---------------------------------------------------------
// Evidence viewer
// ---------------------------------------------------------

function Evidence({ items }) {
  return (
    <section className="panel section">
      <div className="section-heading">
        <FileSearch size={17} />
        Primary evidence

        <span className="count-badge mono">
          {items.length}
        </span>
      </div>

      {!items.length && (
        <p className="report-copy">
          No verified evidence references.
        </p>
      )}

      {items.map((item, index) => (
        <details
          key={`${item.evidence_id}-${index}`}
          className="evidence"
        >
          <summary>
            <ChevronRight
              size={15}
              className="evidence-arrow"
            />

            <span className="source-label mono">
              {(item.source || "evidence").toUpperCase()}
            </span>

            <span className="evidence-id mono">
              {item.evidence_id}
            </span>
          </summary>

          <div className="evidence-content">
            <p className="report-copy">
              {item.explanation || item.summary || item.description}
            </p>

            {item.content && (
              <pre className="log-viewer">
                {item.content}
              </pre>
            )}
          </div>
        </details>
      ))}
    </section>
  );
}


// ---------------------------------------------------------
// Git diff viewer
// ---------------------------------------------------------

function diffRows(patch) {
  let oldLine, newLine, oldLeft = 0, newLeft = 0;
  return patch.replace(/\r?\n$/, "").split(/\r?\n/).map(text => {
    const hunk = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(text);
    if (hunk) {
      oldLine = Number(hunk[1]);
      oldLeft = Number(hunk[2] ?? 1);
      newLine = Number(hunk[3]);
      newLeft = Number(hunk[4] ?? 1);
      return { text, kind: "hunk" };
    }
    if ((!oldLeft && !newLeft) || !/^[ +-]/.test(text)) return { text, kind: "file" };
    const row = { text, kind: "context" };
    if (text.startsWith("+")) row.kind = "add";
    if (text.startsWith("-")) row.kind = "remove";
    if (row.kind !== "add") {
      row.before = oldLine++;
      oldLeft--;
    }
    if (row.kind !== "remove") {
      row.after = newLine++;
      newLeft--;
    }
    return row;
  });
}

function DiffViewer({ patch }) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  const rows = patch ? diffRows(patch) : [];
  const additions = rows.filter(row => row.kind === "add").length;
  const removals = rows.filter(row => row.kind === "remove").length;

  async function copyDiff() {
    try {
      await navigator.clipboard.writeText(patch);

      setCopied(true);
      setError("");

      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Clipboard access was denied.");
    }
  }

  return (
    <section className="panel diff-panel">
      <div className="diff-top">
        <div className="section-heading">
          <SquareTerminal size={17} />

          Proposed diff

          {patch && (
            <span className="diff-stats mono">
              <span className="green">+{additions}</span>
              <span className="red">-{removals}</span>
            </span>
          )}
        </div>

        {patch && (
          <button
            className="btn"
            onClick={copyDiff}
          >
            {copied
              ? <Check size={14} />
              : <Copy size={14} />}

            {copied ? "Copied" : "Copy Diff"}
          </button>
        )}
      </div>

      {error && (
        <div className="error-box">{error}</div>
      )}

      <div className="diff-body">
        {patch ? (
          <div className="diff-table mono">
            {rows.map(({ text, kind, before, after }, index) => (
              <div key={index} className={`diff-line diff-${kind}`}>
                <span aria-hidden="true">{before}</span>
                <span aria-hidden="true">{after}</span>
                <code>{text}</code>
              </div>
            ))}
          </div>
        ) : (
          <p className="no-patch">
            No patch was generated for this incident.
          </p>
        )}
      </div>
    </section>
  );
}


// ---------------------------------------------------------
// Main RCA report
// ---------------------------------------------------------

function Report({ incident, onUpdate }) {
  const [creatingPR, setCreatingPR] = useState(false);
  const [prError, setPrError] = useState("");

  const report = incident.report;

  async function handleDraftPR() {
    const approved = window.confirm(
      "Create a draft GitHub pull request containing " +
      "the RCA review note and proposed patch?"
    );

    if (!approved) return;

    setCreatingPR(true);
    setPrError("");

    try {
      const result = await createDraftPR(incident.id);

      onUpdate({
        ...incident,
        report: {
          ...report,
          draft_pr_url: result.draft_pr_url,
        },
      });
    } catch (error) {
      setPrError(error.message);
    } finally {
      setCreatingPR(false);
    }
  }

  return (
    <div className="report">
      <div className="report-header">
        <div className="report-title">
          <h1>{incident.service_name}</h1>

          <StatusBadge status={incident.status} />
          <IncidentSource source={incident.source} />
        </div>

        <div className="report-meta mono">
          <span>{incident.id}</span>
          <span>{formatDate(incident.timestamp)}</span>
        </div>
      </div>

      {["queued", "processing"].includes(incident.status) && (
        <section className="panel loading-panel">
          <Loader2
            className="spin amber"
            size={24}
          />

          <div>
            <strong>
              {incident.status === "queued"
                ? "Waiting for the RCA worker"
                : "Analyzing incident"}
            </strong>

            <p>
              This report updates automatically every two seconds.
            </p>
          </div>
        </section>
      )}

      {incident.status === "failed" && (
        <div className="error-box">
          <AlertCircle size={17} />

          {incident.failure_reason ||
            "Incident analysis failed."}
        </div>
      )}

      {report && (
        <>
          <section className="panel section cause">
            <div className="row-between">
              <div className="section-heading"><Braces size={18} />Root cause</div>
              <span className={`score mono ${report.confidence_score >= .75 ? "green" : "amber"}`}>
                {confidence(report.confidence_score)} confidence
              </span>
            </div>
            <p className="report-copy">{report.root_cause_summary}</p>
            <div className="location mono">
              <FileCode2 size={15} />
              {report.affected_file || "Unknown file"}{report.affected_line && `:${report.affected_line}`}
            </div>
            <div className="fix">
              <div className="section-heading"><Wrench size={15} />Suggested fix</div>
              <p className="report-copy">{report.fix_explanation || "Insufficient evidence to recommend a fix."}</p>
            </div>
          </section>
          <DiffViewer patch={report.patch} />

          {prError && (
            <div className="error-box">
              <AlertCircle size={16} />
              {prError}
            </div>
          )}

          <div className="report-footer">
            <span>
              {report.iteration_count} / 2 correction loops · Review before applying
            </span>

            {incident.source === "webhook" && (
              report.draft_pr_url &&
              /^https:\/\/github\.com\//i.test(report.draft_pr_url) ? (
                <a
                  className="btn"
                  href={report.draft_pr_url}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  <ArrowUpRight size={16} />
                  View draft PR
                </a>
              ) : (
                <button
                  className="btn primary"
                  onClick={handleDraftPR}
                  disabled={creatingPR || !report.patch}
                >
                  {creatingPR
                    ? <Loader2 className="spin" size={15} />
                    : <GitPullRequest size={16} />}

                  {creatingPR
                    ? "Creating draft PR..."
                    : "Create Draft PR"}
                </button>
              )
            )}
          </div>
          <Evidence items={report.primary_evidence || []} />
        </>
      )}
    </div>
  );
}


// ---------------------------------------------------------
// Main application
// ---------------------------------------------------------

export default function App() {
  const [apiKey, setApiKey] = useState(getApiKey);
  const [connectionError, setConnectionError] = useState("");

  const [health, setHealth] = useState("checking");

  const [incidents, setIncidents] = useState([]);

  const [requestedId, setSelectedId] = useState(null);
  const [summary, setSummary] = useState(null);
  const [filter, setFilter] = useState("All");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const visible = incidents.filter(item => matches(item, filter, status, search));
  const selectedId = visible.some(item => item.id === requestedId) ? requestedId : visible[0]?.id;

  const [incident, setIncident] = useState(null);

  const [settingsOpen, setSettingsOpen] = useState(false);

  const [simulating, setSimulating] = useState(false);

  const [refresh, setRefresh] = useState(0);

  const [feedError, setFeedError] = useState("");

  const [detailError, setDetailError] = useState("");

  const [actionError, setActionError] = useState("");

  const [loadingFeed, setLoadingFeed] = useState(Boolean(apiKey));

  useEffect(() => {
    if (apiKey) return;

    let cancelled = false;
    provisionApiKey().then(key => {
      if (cancelled) return;
      const credential = getApiKey() || key;
      saveApiKey(credential);
      setLoadingFeed(true);
      setApiKey(credential);
    }).catch(error => {
      if (!cancelled) setConnectionError(error.message);
    });
    return () => { cancelled = true; };
  }, [apiKey, refresh]);

  const selectedIncident =
    incident?.id === selectedId ? incident : null;


  // -------------------------------------------------------
  // Backend health polling
  // -------------------------------------------------------

  useEffect(() => {
    let cancelled = false;
    let timer;

    async function checkHealth() {
      try {
        const result = await getHealth();

        if (!cancelled) {
          setHealth(
            result?.status === "healthy"
              ? "online"
              : "offline"
          );
        }
      } catch {
        if (!cancelled) setHealth("offline");
      } finally {
        if (!cancelled) {
          timer = setTimeout(checkHealth, 10000);
        }
      }
    }

    checkHealth();

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, []);


  // -------------------------------------------------------
  // Incident feed polling
  // -------------------------------------------------------

  useEffect(() => {
    if (!apiKey) return;

    let cancelled = false;
    let timer;

    async function refreshFeed() {
      try {
        const [rows, totals] = await Promise.all([
          getIncidents(),
          getDashboardSummary().catch(() => null),
        ]);

        if (cancelled) return;

        setIncidents(rows);
        setSummary(totals);
        setFeedError("");

        setSelectedId(
          (previous) => previous || rows[0]?.id || null
        );

      } catch (error) {
        if (!cancelled) {
          setSummary(null);
          setFeedError(error.message);
        }
      } finally {
        if (!cancelled) {
          setLoadingFeed(false);
          timer = setTimeout(refreshFeed, 5000);
        }
      }
    }

    refreshFeed();

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };

  }, [apiKey, refresh]);


  // -------------------------------------------------------
  // Selected incident polling
  // -------------------------------------------------------

  useEffect(() => {
    if (!selectedId || !apiKey) return;

    let cancelled = false;
    let timer;

    async function refreshIncident() {
      try {
        const result = await getIncident(selectedId);

        if (cancelled) return;

        setIncident(result);
        setDetailError("");

        setIncidents((previous) =>
          previous.map((item) =>
            item.id === result.id
              ? {
                  ...item,
                  status: result.status,
                  error_signature: result.error_signature,
                  confidence_score:
                    result.report?.confidence_score ?? null,
                }
              : item
          )
        );

        if (
          ["queued", "processing"].includes(result.status)
        ) {
          timer = setTimeout(refreshIncident, 2000);
        }

      } catch (error) {
        if (!cancelled) {
          setDetailError(error.message);
          timer = setTimeout(refreshIncident, 5000);
        }
      }
    }

    refreshIncident();

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };

  }, [selectedId, apiKey, refresh]);


  function handleKeyChange(key) {
    setApiKey(key);
    setConnectionError("");
    setSummary(null);
    setIncident(null);
    setIncidents([]);
    setSelectedId(null);
    setFeedError("");
    setDetailError("");
    setActionError("");
    setLoadingFeed(Boolean(key));
    setRefresh((value) => value + 1);
  }


  async function handleSimulation(type) {
    setSimulating(true);
    setActionError("");

    try {
      const result = await simulateCrash(type);

      setIncident(null);
      setFilter("All");
      setSearch("");
      setStatus("");
      setSelectedId(result.incident_id);
      setDetailError("");

      setRefresh((value) => value + 1);

    } catch (error) {
      setActionError(error.message);
    } finally {
      setSimulating(false);
    }
  }


  function selectIncident(id) {
    if (id !== selectedId) {
      setIncident(null);
    }

    setDetailError("");
    setActionError("");
    setSelectedId(id);
  }


  const error = actionError || feedError || detailError;
  // The authenticated summary only returns both quota fields as null for admins.
  const canSimulate = Boolean(apiKey) && summary?.daily_limit === null && summary?.remaining === null;


  return (
    <div className="app-shell">
      <Header
        health={health}
        onSettings={() => setSettingsOpen(true)}
        onSimulate={handleSimulation}
        simulating={simulating}
        canSimulate={canSimulate}
      />

      <Statistics summary={summary} loading={loadingFeed} />
      <div className="toolbar">
        <div className="filters">
          {filters.map(([label, Icon]) => (
            <button key={label} aria-pressed={filter === label} onClick={() => setFilter(label)}>
              <Icon size={15} />{label}
            </button>
          ))}
        </div>
        <div className="tools">
          <label className="search-box">
            <Search size={16} />
            <input type="search" aria-label="Search incidents" placeholder="Search incidents or files…"
              value={search} onChange={event => setSearch(event.target.value)} />
          </label>
          <label className="filter-select">
            <ListFilter size={15} />
            <select aria-label="Filter incident status" value={status} onChange={event => setStatus(event.target.value)}>
              <option value="">All statuses</option>
              <option value="completed">Completed</option>
              <option value="queued">Queued</option>
              <option value="processing">Processing</option>
              <option value="failed">Failed</option>
            </select>
          </label>
        </div>
      </div>
      <div className="workspace">
        <Sidebar
          incidents={visible}
          loading={loadingFeed}
          selectedId={selectedId}
          onSelect={selectIncident}
          onRefresh={() => {
            setRefresh((value) => value + 1);
          }}
        />

        <main className="main-pane">
          <div className="main-content">


            {error && (
              <div className="error-box" role="alert">
                <AlertCircle size={17} />
                {error}
              </div>
            )}

            {!apiKey ? (
              connectionError ? (
                <div className="error-box" role="alert">
                  <AlertCircle size={17} />
                  {connectionError}
                  <button className="btn" onClick={() => {
                    setConnectionError("");
                    setRefresh(value => value + 1);
                  }}>Retry connection</button>
                </div>
              ) : <Skeleton />

            ) : selectedIncident ? (

              <Report
                key={selectedIncident.id}
                incident={selectedIncident}
                onUpdate={(updated) => {
                  setRefresh(value => value + 1);
                  setIncident((current) =>
                    current?.id === updated.id
                      ? updated
                      : current
                  );
                }}
              />

            ) : (loadingFeed || selectedId) && !error ? (

              <Skeleton />
            ) : (

              <div className="empty-state">
                <Inbox size={32} />

                <h2>{incidents.length ? "No matching incidents" : "No incidents yet"}</h2>

                <p>
                  {incidents.length ? "Try another search or filter." : "Analyze a file in VS Code or simulate a crash."}
                </p>
              </div>

            )}
          </div>
        </main>
      </div>

      {settingsOpen && (
        <SettingsModal
          onClose={() => setSettingsOpen(false)}
          onSaved={handleKeyChange}
        />
      )}
    </div>
  );
}
