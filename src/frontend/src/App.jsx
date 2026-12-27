
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowDownUp,
  ArrowLeft,
  ArrowRight,
  BarChart3,
  Check,
  CheckCircle2,
  Clock3,
  Download,
  LayoutDashboard,
  LoaderCircle,
  LogOut,
  MapPin,
  MessageCircle,
  Package,
  RefreshCw,
  Save,
  Search,
  Send,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Truck,
  UserRound,
  Users,
  X,
} from "lucide-react";

const API_BASE = "/api";
const PAGE_SIZE = 25;
const AUTH_EXPIRED_EVENT = "shipsaarthi:auth-expired";
let csrfToken = "";

function istToday() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());

  const values = Object.fromEntries(
    parts.map((part) => [part.type, part.value])
  );

  return `${values.year}-${values.month}-${values.day}`;
}

function addDays(value, count) {
  const date = new Date(`${value}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

function formatDate(value) {
  if (!value) return "Time unavailable";

  const date = new Date(value);

  if (Number.isNaN(date.getTime())) return value;

  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Asia/Kolkata",
  }).format(date);
}

async function api(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      ...(options.body && !(options.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
      ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
      ...options.headers,
    },
  });

  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    const endpoint = path.split("?")[0];
    if (
      response.status === 401
      && !["/auth/login", "/auth/setup", "/auth/me", "/auth/status"].includes(endpoint)
    ) {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    }
    throw new Error(data.error || `Request failed (${response.status}).`);
  }

  return data;
}

function App() {
  const [activePage, setActivePage] = useState("Overview");
  const [auth, setAuth] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [setupRequired, setSetupRequired] = useState(false);
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [accountEmail, setAccountEmail] = useState("");
  const [currentAccountPassword, setCurrentAccountPassword] = useState("");
  const [newAccountPassword, setNewAccountPassword] = useState("");
  const [authError, setAuthError] = useState("");
  const [users, setUsers] = useState([]);
  const [newUser, setNewUser] = useState({
    email: "",
    password: "",
    role: "operator",
  });
  const [tmsValidation, setTmsValidation] = useState("");
  const [health, setHealth] = useState(null);
  const [metrics, setMetrics] = useState(null);
  const [intelligence, setIntelligence] = useState(null);
  const [shipments, setShipments] = useState([]);
  const [shipmentTotal, setShipmentTotal] = useState(0);
  const [tracking, setTracking] = useState(null);
  const [trackingLoading, setTrackingLoading] = useState(false);
  const [shipmentPage, setShipmentPage] = useState(1);
  const [shipmentSearch, setShipmentSearch] = useState("");
  const [shipmentStatus, setShipmentStatus] = useState("all");
  const [analytics, setAnalytics] = useState(null);
  const [settings, setSettings] = useState({
    workspace_name: "ShipSaarthi Operations",
    timezone: "Asia/Kolkata",
    notifications: true,
    daily_summary: true,
  });

  const [uploading, setUploading] = useState(false);
  const [uploadMessage, setUploadMessage] = useState("");
  const [uploadError, setUploadError] = useState("");

  const [events, setEvents] = useState([]);
  const [conversations, setConversations] = useState([]);
  const [selectedEvent, setSelectedEvent] = useState(null);
  const [conversation, setConversation] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [status, setStatus] = useState("open");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [nextPage, setNextPage] = useState(null);
  const [messageText, setMessageText] = useState("");
  const [deliveryDate, setDeliveryDate] = useState(istToday);
  const [deliverySlot, setDeliverySlot] = useState("morning");

  const [address, setAddress] = useState({
    line1: "",
    landmark: "",
    city: "",
    pincode: "",
  });

  const loadData = useCallback(async () => {
    setLoading(true);
    setError("");

    try {
      const query = new URLSearchParams({
        status,
        page: String(page),
        per_page: String(PAGE_SIZE),
      });

      if (search) query.set("search", search);

      const [
        healthResult,
        eventsResult,
        conversationsResult,
        metricsResult,
      ] = await Promise.all([
        api("/health"),
        api(`/ndr?${query.toString()}`),
        api("/conversations"),
        api("/metrics"),
      ]);

      setHealth(healthResult);
      setMetrics(metricsResult);
      setEvents(eventsResult.events || []);
      setNextPage(eventsResult.next_page ?? null);
      setConversations(conversationsResult.conversations || []);

      try {
        const intelligenceResult = await api("/intelligence");
        setIntelligence(intelligenceResult);
      } catch {
        setIntelligence(null);
      }
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setLoading(false);
    }
  }, [page, search, status]);

  useEffect(() => {
    let active = true;
    async function checkAuth() {
      try {
        const statusResult = await api("/auth/status");
        const current = await api("/auth/me");
        if (!active) return;
        setSetupRequired(statusResult.setup_required);
        if (current.authenticated) {
          csrfToken = current.csrf_token || "";
          setAuth(current.user);
          setAccountEmail(current.user.email);
        }
      } catch (requestError) {
        if (active) setAuthError(requestError.message);
      } finally {
        if (active) setAuthLoading(false);
      }
    }
    checkAuth();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    function handleAuthExpired() {
      csrfToken = "";
      setAuth(null);
      setSetupRequired(false);
      setAuthError("Your session expired. Please sign in again.");
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
  }, []);

  useEffect(() => {
    if (auth) loadData();
  }, [auth, loadData]);

  useEffect(() => {
    if (!auth) return;
    if (activePage === "Shipments") {
      loadShipments();
    }
    if (activePage === "Analytics") {
      loadAnalytics();
    }
    if (activePage === "Settings") {
      loadSettings();
      if (auth.role === "admin") loadUsers();
    }
  }, [activePage, shipmentPage, shipmentSearch, shipmentStatus, auth]);

  async function submitAuth(event) {
    event.preventDefault();
    setAuthError("");
    try {
      const result = await api(
        setupRequired ? "/auth/setup" : "/auth/login",
        {
          method: "POST",
          body: JSON.stringify({
            email: authEmail,
            password: authPassword,
          }),
        }
      );
      csrfToken = result.csrf_token;
      setAuth(result.user);
      setAccountEmail(result.user.email);
      setSetupRequired(false);
      setAuthPassword("");
    } catch (requestError) {
      if (setupRequired) {
        try {
          const statusResult = await api("/auth/status");
          if (!statusResult.setup_required) {
            setSetupRequired(false);
            setAuthError(
              "Admin setup is already complete. Sign in with your existing account."
            );
            return;
          }
        } catch (statusError) {
          setAuthError(
            `${requestError.message} Could not refresh setup status: ${statusError.message}`
          );
          return;
        }
      }
      setAuthError(requestError.message);
    }
  }

  async function signOut() {
    try {
      await api("/auth/logout", { method: "POST", body: "{}" });
      csrfToken = "";
      setAuth(null);
      setSetupRequired(false);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function loadShipments() {
    try {
      const query = new URLSearchParams({
        page: String(shipmentPage),
        per_page: "25",
        status: shipmentStatus,
      });
      if (shipmentSearch.trim()) query.set("search", shipmentSearch.trim());
      const result = await api(`/shipments?${query}`);
      setShipments(result.shipments || []);
      setShipmentTotal(result.total || 0);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function trackShipment(shipmentId) {
    setTrackingLoading(true);
    setTracking(null);
    try {
      setTracking(await api(
        `/shipments/${encodeURIComponent(shipmentId)}/track`
      ));
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setTrackingLoading(false);
    }
  }

  async function loadAnalytics() {
    try {
      setAnalytics(await api("/analytics"));
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function loadSettings() {
    try {
      const result = await api("/settings");
      setSettings(result.settings);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function loadUsers() {
    try {
      const result = await api("/users");
      setUsers(result.users || []);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function createUser(event) {
    event.preventDefault();
    const result = await runAction(
      () => api("/users", {
        method: "POST",
        body: JSON.stringify(newUser),
      }),
      () => "User account created."
    );
    if (result) {
      setNewUser({ email: "", password: "", role: "operator" });
      await loadUsers();
    }
  }

  async function changeUser(user, updates) {
    await runAction(
      () => api(`/users/${user.id}`, {
        method: "PATCH",
        body: JSON.stringify(updates),
      }),
      () => "User account updated."
    );
    await loadUsers();
  }

  async function resetUserPassword(user) {
    const password = window.prompt(
      `Set a new password for ${user.email} (at least 12 characters):`
    );
    if (password === null) return;
    if (password.length < 12) {
      setError("Password must be at least 12 characters.");
      return;
    }
    await changeUser(user, { password });
  }

  async function deleteUser(user) {
    if (!window.confirm(`Delete the account for ${user.email}?`)) return;
    await runAction(
      () => api(`/users/${user.id}`, { method: "DELETE" }),
      () => "User account deleted."
    );
    await loadUsers();
  }

  async function validateTms() {
    setTmsValidation("");
    await runAction(
      () => api("/tms/validate", { method: "POST", body: "{}" }),
      (result) => {
        setTmsValidation(`Connected to TMS sandbox (${result.sample_count} sample record(s) returned).`);
        return "TMS sandbox credentials validated.";
      }
    );
  }

  async function recordMessagingConsent(optedIn) {
    if (!selectedEvent) return;
    const confirmation = optedIn
      ? "Confirm that this customer explicitly agreed to receive delivery messages."
      : "Revoke messaging consent and stop future outbound messages?";
    if (!window.confirm(confirmation)) return;
    const result = await runAction(
      () => api(`/ndr/${encodeURIComponent(selectedEvent.ndr_id)}/consent`, {
        method: "POST",
        body: JSON.stringify({
          opted_in: optedIn,
          source: optedIn ? "customer-confirmed" : "operator-revoked",
        }),
      }),
      () => optedIn
        ? "Customer consent recorded."
        : "Messaging consent revoked."
    );
    if (result) {
      setSelectedEvent({ ...selectedEvent, messaging_opt_in: optedIn });
      await loadData();
    }
  }

  async function saveSettings(event) {
    event.preventDefault();
    await runAction(
      () => api("/settings", {
        method: "PATCH",
        body: JSON.stringify(settings),
      }),
      (data) => {
        setSettings(data.settings);
        return "Workspace settings saved.";
      }
    );
  }

  async function saveAdminAccount(event) {
    event.preventDefault();
    const email = accountEmail.trim();
    const body = { current_password: currentAccountPassword };
    if (email !== auth.email) body.email = email;
    if (newAccountPassword) body.new_password = newAccountPassword;
    if (email === auth.email && !newAccountPassword) {
      setError("Enter a new email address or password to save.");
      return;
    }

    const result = await runAction(
      async () => {
        const response = await api("/auth/account", {
          method: "PATCH",
          body: JSON.stringify(body),
        });
        csrfToken = response.csrf_token;
        setAuth(response.user);
        return response;
      },
      () => "Admin account details updated. Other signed-in sessions were logged out."
    );
    if (result) {
      setAccountEmail(result.user.email);
      setCurrentAccountPassword("");
      setNewAccountPassword("");
    }
  }

  // Upload CSV or Excel shipment data.
  async function uploadShipments(event) {
    const file = event.target.files?.[0];

    if (!file) return;

    const extension = file.name.split(".").pop()?.toLowerCase();

    if (!["csv", "xlsx"].includes(extension)) {
      setUploadError("Please select a CSV or XLSX file.");
      event.target.value = "";
      return;
    }

    setUploading(true);
    setUploadMessage("");
    setUploadError("");

    try {
      const formData = new FormData();
      formData.append("file", file);

      const result = await api("/upload-shipments", {
        method: "POST",
        body: formData,
      });

      setUploadMessage(
        result.message || "Shipment file uploaded successfully."
      );

      // Refresh dashboard with the newly uploaded shipment data.
      await loadData();
    } catch (uploadRequestError) {
      setUploadError(uploadRequestError.message);
    } finally {
      setUploading(false);
      event.target.value = "";
    }
  }

  const visibleConversation = useMemo(() => {
    if (conversation) return conversation;
    return conversations[0] || null;
  }, [conversation, conversations]);

  async function runAction(action, successMessage) {
    setBusy(true);
    setError("");
    setNotice("");

    try {
      const result = await action();
      setNotice(successMessage(result));
      await loadData();
      return result;
    } catch (requestError) {
      setError(requestError.message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function startConversation(event) {
    const result = await runAction(
      () =>
        api(`/ndr/${encodeURIComponent(event.ndr_id)}/conversation`, {
          method: "POST",
          body: JSON.stringify({}),
        }),
      () => "Conversation opened. Customer contact details remain masked."
    );

    if (result) {
      setConversation(result);
      setActivePage("Conversations");
      setSelectedEvent(null);
    }
  }

  async function refreshConversation(id) {
    const result = await api(`/conversations/${encodeURIComponent(id)}`);
    setConversation(result);
    return result;
  }

  async function sendMessage(event) {
    event.preventDefault();

    if (!visibleConversation || !messageText.trim()) return;

    const text = messageText.trim();

    const route = visibleConversation.human_takeover
      ? `/conversations/${encodeURIComponent(
          visibleConversation.conversation_id
        )}/agent-messages`
      : `/conversations/${encodeURIComponent(
          visibleConversation.conversation_id
        )}/messages`;

    const result = await runAction(
      () => api(route, {
        method: "POST",
        body: JSON.stringify({ text }),
      }),
      () => "Message added to the conversation."
    );

    if (result) {
      setMessageText("");
      setConversation(result);
    }

    async function retryOutboundMessage(messageId) {
      if (!visibleConversation) return;
      const result = await runAction(
        () => api(
          `/conversations/${encodeURIComponent(
            visibleConversation.conversation_id
          )}/messages/${messageId}/retry`,
          { method: "POST", body: "{}" }
        ),
        (data) => `Message retry ${data.delivery_status}.`
      );
      if (result) {
        await refreshConversation(visibleConversation.conversation_id);
      }
    }
  }

  async function takeOver() {
    if (!visibleConversation) return;

    const result = await runAction(
      () =>
        api(
          `/conversations/${encodeURIComponent(
            visibleConversation.conversation_id
          )}/takeover`,
          {
            method: "POST",
            body: JSON.stringify({}),
          }
        ),
      () => "Conversation assigned to the operations desk."
    );

    if (result) setConversation(result);
  }


  async function scheduleReattempt(event) {
    event.preventDefault();

    if (!selectedEvent) return;

    const selectedDate = new Date(`${deliveryDate}T00:00:00Z`);

    if (selectedDate.getUTCDay() === 0) {
      setError("Re-attempts cannot be scheduled on Sunday.");
      return;
    }

    const result = await runAction(
      () =>
        api(`/ndr/${encodeURIComponent(selectedEvent.ndr_id)}/reattempt`, {
          method: "POST",
          body: JSON.stringify({
            date: deliveryDate,
            slot: deliverySlot,
          }),
        }),
      (data) =>
        data.already_booked
          ? `This re-attempt was already booked for ${data.date}, ${data.slot}.`
          : `Re-attempt ${data.status}: ${data.date}, ${data.slot}.`
    );

    if (result) setSelectedEvent(null);
  }

  async function submitAddress(event) {
    event.preventDefault();

    if (!selectedEvent) return;

    const result = await runAction(
      () =>
        api(`/ndr/${encodeURIComponent(selectedEvent.ndr_id)}/address`, {
          method: "POST",
          body: JSON.stringify(address),
        }),
      (data) => `Address update ${data.status}.`
    );

    if (result) {
      setAddress({
        line1: "",
        landmark: "",
        city: "",
        pincode: "",
      });

      setSelectedEvent(null);
    }
  }

  async function optOut(event) {
    if (
      !window.confirm(
        "Opt this customer out of further delivery messages?"
      )
    ) {
      return;
    }

    await runAction(
      () =>
        api(`/ndr/${encodeURIComponent(event.ndr_id)}/opt-out`, {
          method: "POST",
          body: JSON.stringify({}),
        }),
      (data) => `Customer opted out (${data.status}).`
    );

    setSelectedEvent(null);
  }

  async function selectConversation(item) {
    setError("");

    try {
      const result = await refreshConversation(item.conversation_id);
      setConversation(result);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  const today = istToday();

  const navigation = [
    { label: "Overview", icon: LayoutDashboard },
    { label: "Shipments", icon: Truck },
    { label: "Recovery queue", icon: Package },
    {
      label: "Conversations",
      icon: MessageCircle,
      count: conversations.length,
    },
    { label: "Analytics", icon: BarChart3 },
    { label: "Settings", icon: Settings },
  ];

  if (authLoading) {
    return (
      <main className="auth-shell">
        <div className="auth-card">
          <span className="brand-mark">S</span>
          <h1>ShipSaarthi</h1>
          <p>Checking your secure workspace…</p>
        </div>
      </main>
    );
  }

  if (!auth) {
    return (
      <main className="auth-shell">
        <form className="auth-card" onSubmit={submitAuth}>
          <span className="brand-mark">S</span>
          <h1>{setupRequired ? "Set up your workspace" : "Welcome back"}</h1>
          <p>
            {setupRequired
              ? "Create the first administrator account to secure this workspace."
              : "Sign in to your ShipSaarthi operations desk."}
          </p>
          {authError && <div className="alert error-alert" role="alert">{authError}</div>}
          <label>
            Email
            <input
              type="email"
              required
              autoComplete="username"
              value={authEmail}
              onChange={(event) => setAuthEmail(event.target.value)}
            />
          </label>
          <label>
            Password
            <input
              type="password"
              required
              minLength={12}
              autoComplete={setupRequired ? "new-password" : "current-password"}
              value={authPassword}
              onChange={(event) => setAuthPassword(event.target.value)}
            />
          </label>
          {setupRequired && <small>Use at least 12 characters. Keep it private.</small>}
          <button className="button primary-button" type="submit">
            {setupRequired ? "Create admin account" : "Sign in"}
          </button>
        </form>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">S</span>

          <span className="brand-name">
            ShipSaarthi
            <small>NDR RESCUE DESK</small>
          </span>
        </div>

        <div className="workspace-card">
          <span className="workspace-avatar">D</span>

          <span>
            <strong>Dellivery pilot</strong>
            <small>Operations workspace</small>
          </span>

          <ArrowDownUp size={15} />
        </div>

        <p className="nav-caption">WORKSPACE</p>

        <nav className="side-nav" aria-label="Main navigation">
          {navigation.map(({ label, icon: Icon, count }) => (
            <button
              className={`nav-link ${
                activePage === label ? "active" : ""
              }`}
              aria-label={label}
              aria-current={activePage === label ? "page" : undefined}
              key={label}
              title={label}
              onClick={() => {
                setActivePage(label);
                setSelectedEvent(null);
              }}
            >
              <Icon size={18} />
              <span>{label}</span>
              {count > 0 && <span className="nav-count">{count}</span>}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <ShieldCheck size={17} />

          <span>
            <strong>Privacy first</strong>
            <small>No third-party AI calls</small>
          </span>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumb">
            <span>Operations</span>
            <span className="breadcrumb-slash">/</span>
            <strong>{activePage}</strong>
          </div>

          <div className="topbar-right">
            <span
              className={`system-chip ${
                health?.status === "ok" ? "healthy" : ""
              }`}
            >
              <i />
              {health?.status === "ok"
                ? "API connected"
                : "Connecting"}
            </span>

            <span className="mode-chip">
              {health?.mode || "demo"} mode
            </span>

            <span className="signed-in-user">{auth.email}</span>
            <button className="icon-action" onClick={signOut} aria-label="Sign out">
              <LogOut size={16} />
            </button>
          </div>
        </header>

        <div className="page-content">
          {error && (
            <div className="alert error-alert" role="alert">
              <AlertTriangle size={17} />
              <span>{error}</span>

              <button
                onClick={() => setError("")}
                aria-label="Dismiss error"
              >
                <X size={16} />
              </button>
            </div>
          )}

          {notice && (
            <div className="alert success-alert" role="status">
              <CheckCircle2 size={17} />
              <span>{notice}</span>

              <button
                onClick={() => setNotice("")}
                aria-label="Dismiss notice"
              >
                <X size={16} />
              </button>
            </div>
          )}

          {(activePage === "Overview" ||
            activePage === "Recovery queue") && (
            <>
              <section className="page-heading">
                <div>
                  <div className="eyebrow">
                    <span /> LIVE RECOVERY WORKSPACE
                  </div>

                  <h1>
                    {activePage === "Overview"
                      ? "NDR recovery overview"
                      : "Recovery queue"}
                    <i>.</i>
                  </h1>

                  <p>
                    Help customers resolve failed deliveries before they
                    become returns.
                  </p>
                </div>

                <button
                  className="button secondary-button"
                  onClick={loadData}
                  disabled={loading}
                >
                  <RefreshCw
                    size={16}
                    className={loading ? "spin" : ""}
                  />
                  Refresh data
                </button>
              </section>

              <section className="hero-banner">
                <div>
                  <span className="hero-kicker">
                    <Activity size={14} /> DELLIVERY NDR RESCUE PILOT
                  </span>

                  <h2>
                    Every failed delivery
                    <br />
                    deserves a second chance.
                  </h2>

                  <p>
                    Review delivery exceptions, coordinate a safe
                    re-attempt, and keep customers in control.
                  </p>
                </div>

                <div className="hero-stat">
                  <div className="hero-orbit">
                    <MessageCircle size={32} />
                  </div>

                  <span>Operations desk</span>

                  <strong>
                    {metrics?.open_events ?? "—"}{" "}
                    <small>open cases</small>
                  </strong>
                </div>
              </section>

              <section className="metrics-grid" aria-label="Recovery metrics">
                <MetricCard
                  icon={Package}
                  label="NDR events"
                  value={metrics?.total_events}
                  detail="Events in the pilot"
                  tone="blue"
                />

                <MetricCard
                  icon={Clock3}
                  label="Open cases"
                  value={metrics?.open_events}
                  detail="Awaiting resolution"
                  tone="orange"
                />

                <MetricCard
                  icon={CheckCircle2}
                  label="Re-attempts"
                  value={metrics?.scheduled}
                  detail="Booked in this workspace"
                  tone="green"
                />

                <MetricCard
                  icon={Users}
                  label="Desk follow-up"
                  value={metrics?.agent_takeover}
                  detail="Assigned to an agent"
                  tone="purple"
                />
              </section>

              {/* SHIPMENT INTELLIGENCE */}
              {activePage === "Overview" && (
                <section style={{ marginTop: 30 }}>
                  <div style={{ marginBottom: 18 }}>
                    <div className="eyebrow">
                      <span /> AI-ASSISTED SHIPMENT ANALYSIS
                    </div>

                    <h2 style={{ fontSize: 23, margin: "10px 0 5px" }}>
                      Shipment Intelligence
                    </h2>

                    <p style={{ color: "#8b91a3", margin: 0 }}>
                      Delivery performance, risk assessment and
                      recommended actions.
                    </p>
                  </div>

                  {/* SHIPMENT FILE UPLOAD */}
                  <div
                    className="panel"
                    style={{
                      padding: 22,
                      marginBottom: 20,
                    }}
                  >
                    <div className="panel-heading">
                      <div>
                        <h2>Upload shipment data</h2>
                        <p>
                          Import your shipment records to analyse
                          delivery performance and shipment risks.
                        </p>
                      </div>

                      <Package size={22} />
                    </div>

                    <div
                      style={{
                        marginTop: 18,
                        padding: 20,
                        border: "1px dashed #cbd5e1",
                        borderRadius: 12,
                        background: "#f8fafc",
                      }}
                    >
                      <label
                        htmlFor="shipment-file"
                        style={{
                          display: "block",
                          fontWeight: 600,
                          marginBottom: 12,
                        }}
                      >
                        Select CSV or Excel file
                      </label>

                      <input
                        id="shipment-file"
                        type="file"
                        accept=".csv,.xlsx"
                        onChange={uploadShipments}
                        disabled={uploading}
                        style={{
                          display: "block",
                          width: "100%",
                          maxWidth: 450,
                        }}
                      />

                      <p
                        style={{
                          color: "#64748b",
                          fontSize: 13,
                          marginTop: 10,
                        }}
                      >
                        Supported formats: .csv and .xlsx. Maximum
                        upload size: 5 MB.
                      </p>

                      {uploading && (
                        <p
                          style={{
                            color: "#2563eb",
                            display: "flex",
                            alignItems: "center",
                            gap: 8,
                            marginTop: 14,
                          }}
                        >
                          <LoaderCircle
                            size={17}
                            className="spin"
                          />
                          Uploading and analysing shipment data...
                        </p>
                      )}

                      {uploadMessage && (
                        <div
                          role="status"
                          style={{
                            color: "#166534",
                            background: "#dcfce7",
                            padding: 12,
                            borderRadius: 8,
                            marginTop: 14,
                          }}
                        >
                          <CheckCircle2
                            size={16}
                            style={{
                              display: "inline",
                              marginRight: 7,
                              verticalAlign: "middle",
                            }}
                          />
                          {uploadMessage}
                        </div>
                      )}

                      {uploadError && (
                        <div
                          role="alert"
                          style={{
                            color: "#b91c1c",
                            background: "#fee2e2",
                            padding: 12,
                            borderRadius: 8,
                            marginTop: 14,
                          }}
                        >
                          <AlertTriangle
                            size={16}
                            style={{
                              display: "inline",
                              marginRight: 7,
                              verticalAlign: "middle",
                            }}
                          />
                          {uploadError}
                        </div>
                      )}
                    </div>
                  </div>

                  {!intelligence ? (
                    <div className="panel" style={{ padding: 24 }}>
                      <p>
                        Shipment intelligence is currently unavailable.
                      </p>

                      <button
                        className="button secondary-button"
                        onClick={loadData}
                      >
                        <RefreshCw size={15} /> Try again
                      </button>
                    </div>
                  ) : (
                    <>
                      <div className="metrics-grid">
                        <MetricCard
                          icon={Package}
                          label="Total shipments"
                          value={intelligence.total_shipments}
                          detail="Shipments analysed"
                          tone="blue"
                        />

                        <MetricCard
                          icon={AlertTriangle}
                          label="Delayed shipments"
                          value={intelligence.delayed_shipments}
                          detail="Require attention"
                          tone="orange"
                        />

                        <MetricCard
                          icon={Clock3}
                          label="Late deliveries"
                          value={intelligence.late_deliveries}
                          detail="Delivered after expected date"
                          tone="purple"
                        />

                        <MetricCard
                          icon={CheckCircle2}
                          label="On-time delivery"
                          value={`${intelligence.on_time_delivery_rate ?? 0}%`}
                          detail="Delivery performance"
                          tone="green"
                        />
                      </div>

                      <div
                        className="panel"
                        style={{ marginTop: 20, padding: 22 }}
                      >
                        <div className="panel-heading">
                          <div>
                            <h2>Shipment risk predictions</h2>
                            <p>
                              Rule-based shipment risk analysis and
                              recommended actions.
                            </p>
                          </div>

                          <span className="system-chip healthy">
                            Analysis ready
                          </span>
                        </div>

                        <div
                          style={{
                            display: "flex",
                            flexWrap: "wrap",
                            gap: 12,
                            margin: "18px 0",
                          }}
                        >
                          <span className="payment-tag">
                            Duplicate rows:{" "}
                            {intelligence.duplicate_rows ?? 0}
                          </span>

                          <span className="payment-tag">
                            Missing cells:{" "}
                            {intelligence.missing_cells ?? 0}
                          </span>
                        </div>

                        <div className="table-wrap">
                          <table>
                            <thead>
                              <tr>
                                <th>SHIPMENT</th>
                                <th>ROUTE</th>
                                <th>STATUS</th>
                                <th>RISK SCORE</th>
                                <th>RISK LEVEL</th>
                                <th>REASON</th>
                                <th>RECOMMENDED ACTION</th>
                              </tr>
                            </thead>

                            <tbody>
                              {(intelligence.risk_predictions || []).map(
                                (item) => (
                                  <tr key={item.shipment_id}>
                                    <td>
                                      <strong>{item.shipment_id}</strong>
                                    </td>

                                    <td>
                                      {item.origin || "—"} →{" "}
                                      {item.destination || "—"}
                                    </td>

                                    <td>{item.status || "—"}</td>

                                    <td>
                                      <strong>
                                        {item.risk_score ?? 0}/100
                                      </strong>
                                    </td>

                                    <td>
                                      <RiskBadge level={item.risk_level} />
                                    </td>

                                    <td>
                                      {item.reason || "No risk detected"}
                                    </td>

                                    <td>
                                      {item.recommended_action ||
                                        "Continue monitoring"}
                                    </td>
                                  </tr>
                                )
                              )}

                              {(!intelligence.risk_predictions ||
                                intelligence.risk_predictions.length ===
                                  0) && (
                                <tr>
                                  <td
                                    colSpan="7"
                                    className="empty-table"
                                  >
                                    No risk predictions available.
                                  </td>
                                </tr>
                              )}
                            </tbody>
                          </table>
                        </div>
                      </div>

                      <div
                        className="panel"
                        style={{ marginTop: 20, padding: 22 }}
                      >
                        <div className="panel-heading">
                          <div>
                            <h2>Shipment alerts</h2>
                            <p>
                              Shipments that need operational attention.
                            </p>
                          </div>
                        </div>

                        {(intelligence.alerts || []).length === 0 ? (
                          <p>No active shipment alerts.</p>
                        ) : (
                          <div style={{ display: "grid", gap: 12 }}>
                            {intelligence.alerts.map((alert, index) => (
                              <div
                                key={`${alert.shipment_id}-${index}`}
                                style={{
                                  display: "flex",
                                  alignItems: "flex-start",
                                  gap: 12,
                                  padding: 14,
                                  border: "1px solid #e5e7eb",
                                  borderRadius: 10,
                                }}
                              >
                                <AlertTriangle
                                  size={18}
                                  color="#d97706"
                                />

                                <div>
                                  <strong>{alert.shipment_id}</strong>

                                  <p
                                    style={{
                                      margin: "5px 0",
                                      color: "#8b91a3",
                                    }}
                                  >
                                    {alert.reason}
                                  </p>

                                  <RiskBadge level={alert.risk} />
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    </>
                  )}
                </section>
              )}

              {/* ORIGINAL RECOVERY QUEUE */}
              <section
                className="panel queue-panel"
                style={{ marginTop: 25 }}
              >
                <div className="panel-heading">
                  <div>
                    <h2>
                      {activePage === "Overview"
                        ? "Priority recovery queue"
                        : "All recovery cases"}
                    </h2>

                    <p>
                      Customer phone numbers and full addresses are hidden
                      in the queue.
                    </p>
                  </div>

                  <button
                    className="text-button"
                    onClick={() => setActivePage("Recovery queue")}
                  >
                    {activePage === "Overview"
                      ? "Open queue"
                      : `${metrics?.open_events ?? 0} open`}
                    <ArrowRight size={15} />
                  </button>
                </div>

                <div className="queue-toolbar">
                  <form
                    className="search-field"
                    onSubmit={(event) => {
                      event.preventDefault();
                      setPage(1);
                      setSearch(searchInput.trim());
                    }}
                  >
                    <Search size={17} />

                    <input
                      value={searchInput}
                      onChange={(event) =>
                        setSearchInput(event.target.value)
                      }
                      placeholder="Search AWB, brand, or reason"
                      aria-label="Search NDR queue"
                    />

                    <button type="submit">Search</button>
                  </form>

                  <select
                    value={status}
                    onChange={(event) => {
                      setStatus(event.target.value);
                      setPage(1);
                    }}
                    aria-label="Filter cases by status"
                  >
                    <option value="open">Open cases</option>
                    <option value="closed">Closed cases</option>
                  </select>
                </div>

                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>SHIPMENT / BRAND</th>
                        <th>FAILURE REASON</th>
                        <th>ATTEMPT</th>
                        <th>PAYMENT</th>
                        <th>FAILED AT (IST)</th>
                        <th>STATUS</th>
                        <th />
                      </tr>
                    </thead>

                    <tbody>
                      {events.map((event) => (
                        <tr key={event.ndr_id}>
                          <td>
                            <button
                              className="table-link"
                              onClick={() => setSelectedEvent(event)}
                            >
                              {event.awb}
                            </button>

                            <small className="table-sub">
                              {event.brand} · {event.ndr_id}
                            </small>
                          </td>

                          <td>
                            <strong className="reason-name">
                              {formatReason(event.reason_code)}
                            </strong>

                            <small className="table-sub">
                              {event.courier_remark}
                            </small>
                          </td>

                          <td>#{event.attempt_no ?? "—"}</td>

                          <td>
                            <span className="payment-tag">
                              {event.payment_mode || "—"}
                            </span>
                          </td>

                          <td>{formatDate(event.attempted_at)}</td>

                          <td>
                            <StatusBadge status={event.status} />
                          </td>

                          <td>
                            <button
                              className="icon-action"
                              onClick={() => setSelectedEvent(event)}
                              aria-label={`Open ${event.awb}`}
                            >
                              <ArrowRight size={16} />
                            </button>
                          </td>
                        </tr>
                      ))}

                      {!loading && events.length === 0 && (
                        <tr>
                          <td colSpan="7" className="empty-table">
                            No matching events. Try another filter or
                            search.
                          </td>
                        </tr>
                      )}

                      {loading && (
                        <tr>
                          <td colSpan="7" className="empty-table">
                            <LoaderCircle
                              className="spin"
                              size={18}
                            />{" "}
                            Loading recovery queue…
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="pagination">
                  <span>
                    Page {page}
                    {metrics?.total_events
                      ? ` · ${metrics.total_events.toLocaleString()} total events`
                      : ""}
                  </span>

                  <div>
                    <button
                      disabled={page <= 1 || loading}
                      onClick={() =>
                        setPage((current) => current - 1)
                      }
                    >
                      <ArrowLeft size={15} /> Previous
                    </button>

                    <button
                      disabled={!nextPage || loading}
                      onClick={() => setPage(nextPage)}
                    >
                      Next <ArrowRight size={15} />
                    </button>
                  </div>
                </div>
              </section>

              <footer className="page-footer">
                <span>ShipSaarthi NDR Rescue</span>

                <span>
                  {health?.mode === "sandbox"
                    ? "TMS sandbox connected"
                    : "Local demo mode · writes are simulated"}
                </span>
              </footer>
            </>
          )}

          {/* SHIPMENT MANAGEMENT */}
          {activePage === "Shipments" && (
            <section>
              <div className="page-heading">
                <div>
                  <div className="eyebrow"><span /> SHIPMENT OPERATIONS</div>
                  <h1>Shipment management<i>.</i></h1>
                  <p>View, search, filter and track shipment records.</p>
                </div>
                <a className="button secondary-button" href="/api/reports/shipments.csv">
                  <Download size={16} /> Export CSV
                </a>
              </div>

              <section className="panel queue-panel">
                <div className="queue-toolbar">
                  <form
                    className="search-field"
                    onSubmit={(event) => {
                      event.preventDefault();
                      setShipmentPage(1);
                      setShipmentSearch(event.currentTarget.elements.shipmentSearch.value);
                    }}
                  >
                    <Search size={17} />
                    <input
                      name="shipmentSearch"
                      defaultValue={shipmentSearch}
                      placeholder="Search shipment, route or status"
                      aria-label="Search shipments"
                    />
                    <button type="submit">Search</button>
                  </form>
                  <select
                    value={shipmentStatus}
                    onChange={(event) => {
                      setShipmentStatus(event.target.value);
                      setShipmentPage(1);
                    }}
                    aria-label="Filter shipments"
                  >
                    <option value="all">All statuses</option>
                    <option value="delivered">Delivered</option>
                    <option value="delayed">Delayed</option>
                    <option value="in transit">In transit</option>
                  </select>
                </div>

                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>SHIPMENT</th>
                        <th>ORIGIN</th>
                        <th>DESTINATION</th>
                        <th>STATUS</th>
                        <th>EXPECTED</th>
                        <th>ACTUAL</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {shipments.map((shipment, index) => (
                        <tr key={`${shipment.shipment_id}-${index}`}>
                          <td><strong className="table-link">{shipment.shipment_id || "—"}</strong></td>
                          <td>{shipment.origin || "—"}</td>
                          <td>{shipment.destination || "—"}</td>
                          <td><StatusBadge status={shipment.status || "unknown"} /></td>
                          <td>{shipment.expected_delivery || "—"}</td>
                          <td>{shipment.actual_delivery || "—"}</td>
                          <td>
                            <button
                              className="text-button"
                              onClick={() => trackShipment(shipment.shipment_id)}
                            >
                              Track
                            </button>
                          </td>
                        </tr>
                      ))}
                      {!shipments.length && (
                        <tr><td colSpan="7" className="empty-table">No shipments match these filters.</td></tr>
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="pagination">
                  <span>Page {shipmentPage} · {shipmentTotal} shipments</span>
                  <div>
                    <button disabled={shipmentPage <= 1} onClick={() => setShipmentPage((value) => value - 1)}>
                      <ArrowLeft size={15} /> Previous
                    </button>
                    <button disabled={shipmentPage * 25 >= shipmentTotal} onClick={() => setShipmentPage((value) => value + 1)}>
                      Next <ArrowRight size={15} />
                    </button>
                  </div>
                </div>
              </section>
            </section>
          )}

          {/* ANALYTICS AND REPORTS */}
          {activePage === "Analytics" && (
            <section>
              <div className="page-heading">
                <div>
                  <div className="eyebrow"><span /> PERFORMANCE REPORTING</div>
                  <h1>Analytics & reports<i>.</i></h1>
                  <p>Delivery trends, shipment outcomes and operational performance.</p>
                </div>
                <button className="button secondary-button" onClick={loadAnalytics}>
                  <RefreshCw size={16} /> Refresh
                </button>
              </div>

              {analytics ? (
                <>
                  <div className="metrics-grid">
                    <MetricCard icon={Package} label="Shipments" value={analytics.shipment.total_shipments} detail="Records in active dataset" tone="blue" />
                    <MetricCard icon={Clock3} label="Late deliveries" value={analytics.shipment.late_deliveries} detail="Delivered after commitment" tone="purple" />
                    <MetricCard icon={AlertTriangle} label="Delayed" value={analytics.shipment.delayed_shipments} detail="Currently delayed" tone="orange" />
                    <MetricCard icon={CheckCircle2} label="On-time rate" value={`${analytics.shipment.on_time_delivery_rate ?? 0}%`} detail="Delivery performance" tone="green" />
                  </div>

                  <div className="analytics-grid">
                    <section className="panel analytics-panel">
                      <div className="panel-heading">
                        <div><h2>Shipment status</h2><p>Distribution by current status</p></div>
                        <Truck size={20} />
                      </div>
                      <div className="bar-chart">
                        {analytics.status_breakdown.map((item) => (
                          <div className="bar-row" key={item.status}>
                            <span>{item.status}</span>
                            <div><i style={{ width: `${Math.max(8, (item.count / Math.max(...analytics.status_breakdown.map((entry) => entry.count), 1)) * 100)}%` }} /></div>
                            <strong>{item.count}</strong>
                          </div>
                        ))}
                        {!analytics.status_breakdown.length && <p className="list-empty">No status data available.</p>}
                      </div>
                    </section>

                    <section className="panel analytics-panel">
                      <div className="panel-heading">
                        <div><h2>Risk distribution</h2><p>Rule-based shipment risk levels</p></div>
                        <ShieldCheck size={20} />
                      </div>
                      <div className="risk-grid">
                        {analytics.risk_breakdown.map((item) => (
                          <div className={`risk-summary ${item.level.toLowerCase()}`} key={item.level}>
                            <strong>{item.count}</strong>
                            <span>{item.level} risk</span>
                          </div>
                        ))}
                      </div>
                    </section>
                  </div>
                  <section className="panel analytics-panel trend-panel">
                    <div className="panel-heading">
                      <div><h2>Monthly delivery trend</h2><p>Delivered shipments by actual delivery month</p></div>
                      <BarChart3 size={20} />
                    </div>
                    <div className="trend-chart">
                      {(analytics.monthly_delivery_trend || []).map((item) => {
                        const maxDelivered = Math.max(
                          ...(analytics.monthly_delivery_trend || []).map((entry) => entry.delivered),
                          1
                        );
                        return (
                          <div className="trend-column" key={item.month}>
                            <span>{item.delivered}</span>
                            <div className="trend-bar">
                              <i style={{ height: `${Math.max(6, (item.delivered / maxDelivered) * 100)}%` }} />
                            </div>
                            <strong>{item.month}</strong>
                            <small>{item.on_time} on time · {item.late} late</small>
                          </div>
                        );
                      })}
                      {!analytics.monthly_delivery_trend?.length && (
                        <p className="list-empty">Add actual delivery dates to see monthly trends.</p>
                      )}
                    </div>
                    <a className="button secondary-button report-download" href="/api/reports/shipments.csv">
                      <Download size={15} /> Download shipment CSV
                    </a>
                  </section>
                </>
              ) : (
                <div className="panel" style={{ padding: 24 }}>
                  <LoaderCircle className="spin" size={18} /> Loading analytics…
                </div>
              )}
            </section>
          )}

          {/* SETTINGS */}
          {activePage === "Settings" && (
            <section>
              <div className="page-heading">
                <div>
                  <div className="eyebrow"><span /> WORKSPACE CONFIGURATION</div>
                  <h1>Settings & user management<i>.</i></h1>
                  <p>Manage workspace preferences and operational notifications.</p>
                </div>
              </div>

              <form className="panel settings-panel" onSubmit={saveSettings}>
                <div className="panel-heading">
                  <div><h2>Workspace preferences</h2><p>Account and delivery desk settings</p></div>
                  <SlidersHorizontal size={20} />
                </div>

                <label>
                  Workspace name
                  <input
                    value={settings.workspace_name}
                    onChange={(event) => setSettings({ ...settings, workspace_name: event.target.value })}
                  />
                </label>
                <label>
                  Timezone
                  <select
                    value={settings.timezone}
                    onChange={(event) => setSettings({ ...settings, timezone: event.target.value })}
                  >
                    <option value="Asia/Kolkata">Asia/Kolkata (IST)</option>
                    <option value="UTC">UTC</option>
                  </select>
                </label>
                <label className="toggle-row">
                  <span><strong>Delivery notifications</strong><small>Alert the operations desk when shipments need attention.</small></span>
                  <input
                    type="checkbox"
                    checked={settings.notifications}
                    onChange={(event) => setSettings({ ...settings, notifications: event.target.checked })}
                  />
                </label>
                <label className="toggle-row">
                  <span><strong>Daily summary</strong><small>Include NDR and delivery metrics in the daily report.</small></span>
                  <input
                    type="checkbox"
                    checked={settings.daily_summary}
                    onChange={(event) => setSettings({ ...settings, daily_summary: event.target.checked })}
                  />
                </label>

                <button className="button primary-button" type="submit" disabled={busy}>
                  <Save size={16} /> Save settings
                </button>
              </form>

              {auth.role === "admin" && (
                <form
                  className="panel settings-panel account-settings-panel"
                  onSubmit={saveAdminAccount}
                >
                  <div className="panel-heading">
                    <div>
                      <h2>Administrator account</h2>
                      <p>Change the signed-in administrator’s email or password.</p>
                    </div>
                    <ShieldCheck size={20} />
                  </div>
                  <label>
                    Administrator email
                    <input
                      type="email"
                      required
                      autoComplete="username"
                      value={accountEmail}
                      onChange={(event) => setAccountEmail(event.target.value)}
                    />
                  </label>
                  <label>
                    Current password
                    <input
                      type="password"
                      required
                      autoComplete="current-password"
                      value={currentAccountPassword}
                      onChange={(event) =>
                        setCurrentAccountPassword(event.target.value)
                      }
                    />
                  </label>
                  <label>
                    New password <span className="optional-label">optional</span>
                    <input
                      type="password"
                      minLength={12}
                      autoComplete="new-password"
                      value={newAccountPassword}
                      onChange={(event) =>
                        setNewAccountPassword(event.target.value)
                      }
                    />
                  </label>
                  <p className="integration-help">
                    Passwords are securely hashed and cannot be viewed later.
                    Changing credentials signs out other sessions.
                  </p>
                  <button
                    className="button primary-button"
                    type="submit"
                    disabled={busy}
                  >
                    <Save size={16} /> Save account
                  </button>
                </form>
              )}

              {auth.role === "admin" && (
                <section className="panel settings-panel integration-panel">
                <div className="panel-heading">
                  <div><h2>TMS sandbox</h2><p>Validate server-side sandbox credentials without exposing them in the browser.</p></div>
                  <Truck size={20} />
                </div>
                <p className="integration-help">
                  Set <code>SHIPSAARTHI_TMS_MODE=sandbox</code> and <code>TMS_API_KEY</code> in the backend environment, restart the backend, then validate the connection.
                </p>
                <button className="button secondary-button" onClick={validateTms} disabled={busy}>
                  <RefreshCw size={15} /> Validate TMS credentials
                </button>
                {tmsValidation && <p className="integration-success" role="status">{tmsValidation}</p>}
                </section>
              )}

              {auth.role === "admin" && (
                <section className="panel settings-panel users-panel">
                  <div className="panel-heading">
                    <div><h2>Access management</h2><p>Create operator accounts and manage workspace access.</p></div>
                    <Users size={20} />
                  </div>

                  <form className="user-create-form" onSubmit={createUser}>
                    <label>
                      Email
                      <input
                        type="email"
                        required
                        value={newUser.email}
                        onChange={(event) => setNewUser({ ...newUser, email: event.target.value })}
                      />
                    </label>
                    <label>
                      Temporary password
                      <input
                        type="password"
                        required
                        minLength={12}
                        value={newUser.password}
                        onChange={(event) => setNewUser({ ...newUser, password: event.target.value })}
                      />
                    </label>
                    <label>
                      Role
                      <select
                        value={newUser.role}
                        onChange={(event) => setNewUser({ ...newUser, role: event.target.value })}
                      >
                        <option value="operator">Operator</option>
                        <option value="admin">Administrator</option>
                      </select>
                    </label>
                    <button className="button primary-button" type="submit" disabled={busy}>
                      <Users size={15} /> Add user
                    </button>
                  </form>

                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>EMAIL</th><th>ROLE</th><th>STATUS</th><th>ACTIONS</th></tr></thead>
                      <tbody>
                        {users.map((user) => (
                          <tr key={user.id}>
                            <td>{user.email}</td>
                            <td>
                              <select
                                value={user.role}
                                aria-label={`Role for ${user.email}`}
                                disabled={user.id === auth.id}
                                onChange={(event) => changeUser(user, { role: event.target.value })}
                              >
                                <option value="operator">Operator</option>
                                <option value="admin">Administrator</option>
                              </select>
                            </td>
                            <td>{user.active ? "Active" : "Disabled"}</td>
                            <td>
                              <button className="text-button" onClick={() => changeUser(user, { active: !user.active })} disabled={user.id === auth.id}>
                                {user.active ? "Disable" : "Enable"}
                              </button>
                              <button className="text-button" onClick={() => resetUserPassword(user)}>
                                Reset password
                              </button>
                              <button className="text-button danger-text" onClick={() => deleteUser(user)} disabled={user.id === auth.id}>
                                Delete
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
            </section>
          )}

          {/* CONVERSATIONS */}
          {activePage === "Conversations" && (
            <section className="conversation-page">
              <div className="page-heading">
                <div>
                  <div className="eyebrow">
                    <span /> OPERATIONS DESK
                  </div>

                  <h1>
                    Conversations<i>.</i>
                  </h1>

                  <p>
                    Review customer replies or take over a conversation.
                  </p>
                </div>

                <button
                  className="button secondary-button"
                  onClick={loadData}
                  disabled={loading}
                >
                  <RefreshCw
                    size={16}
                    className={loading ? "spin" : ""}
                  />{" "}
                  Refresh
                </button>
              </div>

              <div className="conversation-layout">
                <aside className="conversation-list panel">
                  <div className="list-heading">
                    <h2>Active conversations</h2>
                    <span>{conversations.length}</span>
                  </div>

                  {conversations.length === 0 && (
                    <p className="list-empty">
                      No conversations yet. Start one from the recovery
                      queue.
                    </p>
                  )}

                  {conversations.map((item) => (
                    <button
                      key={item.conversation_id}
                      className={`conversation-item ${
                        visibleConversation?.conversation_id ===
                        item.conversation_id
                          ? "selected"
                          : ""
                      }`}
                      onClick={() => selectConversation(item)}
                    >
                      <span className="customer-avatar">
                        <UserRound size={17} />
                      </span>

                      <span className="conversation-summary">
                        <strong>
                          {item.event?.customer?.name || item.event?.awb}
                        </strong>

                        <small>
                          {item.event?.awb} ·{" "}
                          {formatReason(item.event?.reason_code)}
                        </small>

                        <StatusBadge status={item.status} />
                      </span>
                    </button>
                  ))}
                </aside>

                <section className="conversation-panel panel">
                  {visibleConversation ? (
                    <>
                      <div className="chat-header">
                        <div className="chat-person">
                          <span className="customer-avatar">
                            <UserRound size={18} />
                          </span>

                          <span>
                            <strong>
                              {visibleConversation.event?.customer?.name ||
                                "Customer"}
                            </strong>

                            <small>
                              {visibleConversation.event?.awb} ·{" "}
                              {visibleConversation.event?.customer
                                ?.phone_masked || "Phone hidden"}
                            </small>
                          </span>
                        </div>

                        <div className="chat-actions">
                          <StatusBadge
                            status={visibleConversation.status}
                          />

                          {!visibleConversation.human_takeover &&
                            !visibleConversation.opted_out && (
                              <button
                                className="button secondary-button compact"
                                onClick={takeOver}
                                disabled={busy}
                              >
                                <Users size={15} /> Take over
                              </button>
                            )}
                        </div>
                      </div>

                      <div className="chat-context">
                        <MapPin size={15} />

                        <span>
                          {visibleConversation.event?.address?.city ||
                            "Location unavailable"}
                        </span>

                        <span className="context-separator">·</span>

                        <span>
                          {formatReason(
                            visibleConversation.event?.reason_code
                          )}
                        </span>
                      </div>

                      <div className="message-list">
                        {visibleConversation.messages.map(
                          (message, index) => (
                            <div
                              className={`message-row ${message.role}`}
                              key={`${message.created_at}-${index}`}
                            >
                              <div className="message-bubble">
                                <span>
                                  {message.role === "assistant"
                                    ? "ShipSaarthi"
                                    : message.role === "agent"
                                      ? "Operations agent"
                                      : "Customer"}
                                </span>

                                <p>{message.text}</p>

                                <small>
                                  {formatDate(message.created_at)}
                                  {message.delivery_status
                                    ? ` · ${message.delivery_status}`
                                    : ""}
                                </small>
                                {message.delivery_status &&
                                  ["failed", "undelivered"].includes(
                                    message.delivery_status
                                  ) &&
                                  (
                                    <button
                                      className="text-button"
                                      onClick={() => retryOutboundMessage(message.message_id)}
                                      disabled={busy}
                                    >
                                      Retry delivery
                                    </button>
                                  )}
                              </div>
                            </div>
                          )
                        )}

                        {visibleConversation.opted_out && (
                          <div className="optout-notice">
                            <ShieldCheck size={16} />
                            Customer opted out. Further messages are
                            disabled.
                          </div>
                        )}
                      </div>

                      {!visibleConversation.opted_out &&
                        (health?.messaging_mode !== "twilio" ||
                          visibleConversation.human_takeover) && (
                        <form
                          className="message-composer"
                          onSubmit={sendMessage}
                        >
                          <input
                            value={messageText}
                            onChange={(event) =>
                              setMessageText(event.target.value)
                            }
                            placeholder={
                              visibleConversation.human_takeover
                                ? "Reply as operations agent…"
                                : "Simulate an incoming customer reply…"
                            }
                            aria-label="Conversation message"
                            disabled={busy}
                          />

                          <button
                            className="button primary-button"
                            type="submit"
                            disabled={busy || !messageText.trim()}
                          >
                            <Send size={16} /> Send
                          </button>
                        </form>
                      )}

                      <p className="simulation-note">
                        <ShieldCheck size={14} />
                        {health?.messaging_mode === "twilio"
                          ? "Twilio is connected. Customer replies arrive through the signed webhook."
                          : "Demo inbox: customer replies are simulated here; no message is sent to customers."}
                      </p>
                    </>
                  ) : (
                    <div className="conversation-empty">
                      <MessageCircle size={28} />

                      <h2>No conversation selected</h2>

                      <p>
                        Start a conversation from an NDR case to see the
                        thread here.
                      </p>

                      <button
                        className="button primary-button"
                        onClick={() => setActivePage("Recovery queue")}
                      >
                        Open recovery queue
                      </button>
                    </div>
                  )}
                </section>
              </div>
            </section>
          )}
        </div>
      </main>

      {(tracking || trackingLoading) && (
        <div className="drawer-backdrop" onClick={() => setTracking(null)}>
          <section
            className="tracking-dialog panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="tracking-title"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="drawer-header">
              <div>
                <span className="eyebrow">SHIPMENT TRACKING</span>
                <h2 id="tracking-title">Tracking details</h2>
              </div>
              <button className="icon-action" onClick={() => setTracking(null)} aria-label="Close tracking">
                <X size={18} />
              </button>
            </div>
            {trackingLoading ? (
              <p><LoaderCircle className="spin" size={16} /> Loading tracking information…</p>
            ) : (
              <>
                <p className="tracking-source">
                  {tracking.source === "tms"
                    ? "Live TMS sandbox data"
                    : "Local shipment dataset snapshot"}
                </p>
                {(() => {
                  const shipmentData =
                    tracking.shipment?.shipment || tracking.shipment || {};
                  const timeline =
                    shipmentData.timeline ||
                    shipmentData.events ||
                    tracking.timeline ||
                    [];
                  return (
                    <>
                      <div className="event-facts">
                        <Fact label="Shipment" value={shipmentData.awb || shipmentData.shipment_id} />
                        <Fact label="Status" value={shipmentData.status} />
                        <Fact label="Origin" value={shipmentData.origin} />
                        <Fact label="Destination" value={shipmentData.destination} />
                        <Fact label="Expected delivery" value={shipmentData.expected_delivery} />
                        <Fact label="Actual delivery" value={shipmentData.actual_delivery} />
                      </div>
                      <h3 className="tracking-timeline-title">Timeline</h3>
                      {Array.isArray(timeline) && timeline.length ? (
                        <div className="tracking-timeline">
                          {timeline.map((item, index) => (
                            <div className="tracking-event" key={`${item.timestamp || item.at || item.status || "event"}-${index}`}>
                              <i />
                              <div>
                                <strong>{item.status || item.event || "Shipment update"}</strong>
                                <small>{item.timestamp || item.at || item.created_at || ""}</small>
                                {item.location && <p>{item.location}</p>}
                                {item.description && <p>{item.description}</p>}
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <p className="list-empty">
                          {tracking.source === "tms"
                            ? "The carrier has not provided scan events."
                            : "The local dataset does not contain tracking scan events."}
                        </p>
                      )}
                    </>
                  );
                })()}
              </>
            )}
          </section>
        </div>
      )}

      {/* NDR EVENT DRAWER */}
      {selectedEvent && (
        <div
          className="drawer-backdrop"
          onClick={() => setSelectedEvent(null)}
        >
          <aside
            className="event-drawer"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="drawer-header">
              <div>
                <span className="eyebrow">NDR CASE</span>
                <h2>{selectedEvent.awb}</h2>
              </div>

              <button
                className="icon-action"
                onClick={() => setSelectedEvent(null)}
                aria-label="Close case details"
              >
                <X size={18} />
              </button>
            </div>

            <div className="drawer-customer">
              <span className="customer-avatar">
                <UserRound size={19} />
              </span>

              <span>
                <strong>
                  {selectedEvent.customer?.name || "Customer"}
                </strong>

                <small>
                  {selectedEvent.customer?.phone_masked || "Phone hidden"} ·{" "}
                  {selectedEvent.customer?.preferred_language || "en"}
                </small>
              </span>
            </div>

            <div className="event-facts">
              <Fact label="Brand" value={selectedEvent.brand} />
              <Fact
                label="Failure reason"
                value={formatReason(selectedEvent.reason_code)}
              />
              <Fact
                label="Courier note"
                value={selectedEvent.courier_remark}
              />
              <Fact
                label="Failed at"
                value={formatDate(selectedEvent.attempted_at)}
              />
              <Fact
                label="City"
                value={selectedEvent.address?.city}
              />
              <Fact
                label="Payment"
                value={selectedEvent.payment_mode}
              />

              {selectedEvent.payment_mode === "COD" && (
                <Fact
                  label="COD due"
                  value={`₹${selectedEvent.cod_amount}`}
                />
              )}
            </div>

            <div className="consent-panel">
              <div>
                <strong>Customer messaging consent</strong>
                <small>
                  {selectedEvent.messaging_opt_in
                    ? "Customer has confirmed they agree to delivery messages."
                    : "Required before sending any real SMS or WhatsApp message."}
                </small>
              </div>
              <button
                className="button secondary-button compact"
                onClick={() => recordMessagingConsent(!selectedEvent.messaging_opt_in)}
                disabled={busy || selectedEvent.status === "opted_out"}
              >
                {selectedEvent.messaging_opt_in ? "Revoke consent" : "Record consent"}
              </button>
            </div>

            <button
              className="button primary-button full-button"
              onClick={() => startConversation(selectedEvent)}
              disabled={
                busy ||
                selectedEvent.status === "opted_out" ||
                (health?.messaging_mode === "twilio" &&
                  !selectedEvent.messaging_opt_in)
              }
            >
              <MessageCircle size={16} />
              {health?.messaging_mode === "twilio"
                ? "Send consented message"
                : "Start or open conversation"}
            </button>

            <form
              className="drawer-form"
              onSubmit={scheduleReattempt}
            >
              <h3>
                <Clock3 size={16} /> Schedule a re-attempt
              </h3>

              <p>
                Today through 3 days ahead. Sundays are not available.
              </p>

              <label>
                Delivery date

                <input
                  type="date"
                  value={deliveryDate}
                  min={today}
                  max={addDays(today, 3)}
                  onChange={(event) =>
                    setDeliveryDate(event.target.value)
                  }
                  required
                />
              </label>

              <label>
                Delivery window

                <select
                  value={deliverySlot}
                  onChange={(event) =>
                    setDeliverySlot(event.target.value)
                  }
                >
                  <option value="morning">Morning</option>
                  <option value="afternoon">Afternoon</option>
                  <option value="evening">Evening</option>
                </select>
              </label>

              <button
                className="button secondary-button full-button"
                type="submit"
                disabled={
                  busy || selectedEvent.status === "opted_out"
                }
              >
                <Check size={16} /> Request re-attempt
              </button>
            </form>

            <form
              className="drawer-form"
              onSubmit={submitAddress}
            >
              <h3>
                <MapPin size={16} /> Request address correction
              </h3>

              <label>
                Street address

                <input
                  value={address.line1}
                  onChange={(event) =>
                    setAddress({
                      ...address,
                      line1: event.target.value,
                    })
                  }
                  required
                  maxLength={200}
                />
              </label>

              <label>
                Landmark{" "}
                <span className="optional-label">optional</span>

                <input
                  value={address.landmark}
                  onChange={(event) =>
                    setAddress({
                      ...address,
                      landmark: event.target.value,
                    })
                  }
                  maxLength={120}
                />
              </label>

              <div className="form-row">
                <label>
                  City

                  <input
                    value={address.city}
                    onChange={(event) =>
                      setAddress({
                        ...address,
                        city: event.target.value,
                      })
                    }
                    required
                    maxLength={100}
                  />
                </label>

                <label>
                  PIN code

                  <input
                    value={address.pincode}
                    onChange={(event) =>
                      setAddress({
                        ...address,
                        pincode: event.target.value
                          .replace(/\D/g, "")
                          .slice(0, 6),
                      })
                    }
                    inputMode="numeric"
                    pattern="\d{6}"
                    required
                  />
                </label>
              </div>

              <button
                className="button secondary-button full-button"
                type="submit"
                disabled={
                  busy || selectedEvent.status === "opted_out"
                }
              >
                <MapPin size={16} /> Request address update
              </button>
            </form>

            <button
              className="optout-button"
              onClick={() => optOut(selectedEvent)}
              disabled={
                busy || selectedEvent.status === "opted_out"
              }
            >
              <X size={15} /> Mark customer opted out
            </button>

            <p className="drawer-privacy">
              <ShieldCheck size={14} />
              Customer phone and full address are masked in case lists.
            </p>
          </aside>
        </div>
      )}
    </div>
  );
}

function formatReason(value) {
  return (value || "Unknown reason")
    .toLowerCase()
    .split("_")
    .map(
      (part) => part.charAt(0).toUpperCase() + part.slice(1)
    )
    .join(" ");
}

function MetricCard({ icon: Icon, label, value, detail, tone }) {
  return (
    <div className="metric-card">
      <div className="metric-top">
        <span>{label}</span>
        <span className={`metric-icon ${tone}`}>
          <Icon size={17} />
        </span>
      </div>

      <strong>
        {value === undefined || value === null
          ? "—"
          : typeof value === "number"
            ? value.toLocaleString()
            : value}
      </strong>

      <small>{detail}</small>
    </div>
  );
}

function RiskBadge({ level }) {
  const normalized = (level || "Unknown").toLowerCase();

  const styles = {
    high: {
      background: "#fee2e2",
      color: "#b91c1c",
    },
    medium: {
      background: "#fef3c7",
      color: "#92400e",
    },
    low: {
      background: "#dcfce7",
      color: "#166534",
    },
  };

  return (
    <span
      style={{
        display: "inline-block",
        padding: "5px 10px",
        borderRadius: 20,
        fontSize: 12,
        fontWeight: 700,
        textTransform: "capitalize",
        ...(styles[normalized] || {
          background: "#e5e7eb",
          color: "#374151",
        }),
      }}
    >
      {level || "Unknown"}
    </span>
  );
}

function StatusBadge({ status }) {
  const normalized = (status || "open").replaceAll("_", " ");

  return (
    <span className={`status-badge ${status || "open"}`}>
      <i />
      {normalized}
    </span>
  );
}

function Fact({ label, value }) {
  return (
    <div className="fact">
      <span>{label}</span>
      <strong>{value || "—"}</strong>
    </div>
  );
}

export default App;
