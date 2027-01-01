const BASE_URL = (import.meta.env.DEV
  ? import.meta.env.VITE_API_URL?.trim() || import.meta.env.VITE_API_BASE_URL?.trim() || "/api"
  : "/api"
).replace(/\/+$/, "");

const STORAGE_KEY = "rca_agent_api_key";
const DEVELOPER_KEY_PATTERN = /^ndn_live_[A-Za-z0-9_-]{43}$/;
let pendingProvision;

// ---------------------------------------------------------
// API key management
// ---------------------------------------------------------

export function getApiKey() {
  return localStorage.getItem(STORAGE_KEY) || "";
}

export function saveApiKey(key) {
  if (key.trim()) {
    localStorage.setItem(STORAGE_KEY, key.trim());
  } else {
    localStorage.removeItem(STORAGE_KEY);
  }
}

export function acceptDashboardKey() {
  const url = new URL(window.location.href);
  if (!url.searchParams.has("key")) return;

  const key = url.searchParams.get("key");
  url.searchParams.delete("key");
  window.history.replaceState(window.history.state, "", url);
  if (DEVELOPER_KEY_PATTERN.test(key)) saveApiKey(key);
}

export function provisionApiKey() {
  if (!pendingProvision) {
    pendingProvision = request("/api-keys/auto", { method: "POST", authenticated: false })
      .then(data => {
        if (typeof data?.api_key !== "string" || !DEVELOPER_KEY_PATTERN.test(data.api_key)) {
          throw new Error("The backend returned an invalid dashboard credential.");
        }
        return data.api_key;
      })
      .finally(() => {
        pendingProvision = undefined;
      });
  }
  return pendingProvision;
}

// ---------------------------------------------------------
// Shared HTTP request function
// ---------------------------------------------------------

async function request(
  endpoint,
  {
    method = "GET",
    body,
    authenticated = true,
    timeout = 20000,
    apiKey,
  } = {}
) {
  const headers = {};

  if (authenticated) {
    headers["X-API-Key"] = apiKey ?? getApiKey();
  }

  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let response;

  try {
    response = await fetch(`${BASE_URL}${endpoint}`, {
      method,
      redirect: "error",
      headers,
      body: body === undefined
        ? undefined
        : JSON.stringify(body),
      signal: AbortSignal.timeout(timeout),
    });
  } catch (error) {
    if (error.name === "TimeoutError") {
      throw new Error("The backend request timed out.");
    }

    throw new Error(
      "Cannot connect to the backend. Check Docker and FastAPI."
    );
  }

  const data = await response.json().catch(() => null);

  if (!response.ok) {
    if (response.status === 401) {
      throw new Error(
        "Invalid API key. Update your API key settings."
      );
    }

    if (typeof data?.detail === "string") {
      throw new Error(data.detail);
    }

    throw new Error(`Backend returned HTTP ${response.status}.`);
  }

  return data;
}

// ---------------------------------------------------------
// Backend health
// ---------------------------------------------------------

export function getHealth() {
  return request("/health", {
    authenticated: false,
    timeout: 6000,
  });
}

// ---------------------------------------------------------
// Incident endpoints
// ---------------------------------------------------------

export function getDashboardSummary() {
  return request("/dashboard/summary");
}

export async function getIncidents(apiKey) {
  const response = await request(
    "/incidents?limit=100",
    { apiKey }
  );

  if (Array.isArray(response)) return response;

  if (Array.isArray(response?.value)) return response.value;

  throw new Error("Unexpected incident list response.");
}

export function getIncident(id) {
  return request(
    `/incidents/${encodeURIComponent(id)}`
  );
}

export function createIncident(payload) {
  return request("/webhook/incident", {
    method: "POST",
    body: payload,
  });
}

export function createDraftPR(id) {
  return request(
    `/incidents/${encodeURIComponent(id)}/open-pr`,
    {
      method: "POST",
      timeout: 90000,
    }
  );
}

// ---------------------------------------------------------
// Crash simulation
// ---------------------------------------------------------

export async function simulateCrash(type) {
  const timestamp = new Date().toISOString();

  const scenarios = {
    order: {
      service_name: "order-service",

      timestamp,

      logs: [
        `${timestamp} INFO Receiving order request`,
        `${timestamp} INFO Fetching customer details`,
        `${timestamp} INFO Customer API upgraded to v2`,
        `${timestamp} INFO Response: {"customerId":4821}`,
        `${timestamp} ERROR Failed to create order`,
        `${timestamp} ERROR KeyError: 'customer_id'`,
        "Relevant source file: app/services/orders.py",
        "Source excerpt starting at line 40:",
        "async def create_order(payload):",
        "    # Extract customer information",
        '    customer_id = payload["customer_id"]',
        "    order = await save_order(customer_id)",
        "    return order",
      ].join("\n"),

      stack_trace: [
        "Traceback (most recent call last):",
        '  File "app/routes/orders.py", line 27, in submit_order',
        "    return await create_order(payload)",
        '  File "app/services/orders.py", line 42, in create_order',
        '    customer_id = payload["customer_id"]',
        "KeyError: 'customer_id'",
      ].join("\n"),
    },

    payment: {
      service_name: "payment-service",

      timestamp,

      logs: [
        `${timestamp} INFO Processing payment`,
        `${timestamp} WARNING Active DB connections: 15/15`,
        `${timestamp} WARNING Database pool saturation: 100%`,
        `${timestamp} ERROR Payment gateway unavailable`,
        `${timestamp} ERROR DB connection timeout`,
        `${timestamp} ERROR QueuePool limit of size 5 overflow 10 reached`,
        "Relevant source file: app/services/payments.py",
        "Source excerpt starting at line 55:",
        "async def process_payment(payment):",
        "    session = AsyncSessionLocal()",
        "    await session.execute(select(Account))",
        "    result = await call_payment_gateway(payment)",
        "    await session.commit()",
        "    await session.close()",
        "    return result",
      ].join("\n"),

      stack_trace: [
        "Traceback (most recent call last):",
        '  File "app/services/payments.py", line 57, in process_payment',
        "    await session.execute(select(Account))",
        "sqlalchemy.exc.TimeoutError: QueuePool limit of size 5 overflow 10 reached, connection timed out, timeout 30.00",
      ].join("\n"),
    },
  };

  if (!scenarios[type]) {
    throw new Error("Unknown crash scenario.");
  }

  return createIncident(scenarios[type]);
}
