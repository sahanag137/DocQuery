import { useCallback, useEffect, useMemo, useState } from "react";
import "./AdminDashboard.css";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ||
  import.meta.env.VITE_API_URL ||
  "http://127.0.0.1:8000";

const NAV_ITEMS = [
  { key: "overview", path: "/admin", label: "Overview" },
  { key: "users", path: "/admin/users", label: "User Management" },
  { key: "documents", path: "/admin/documents", label: "Document Management" },
  { key: "analytics", path: "/admin/analytics", label: "Query Analytics" },
  { key: "monitoring", path: "/admin/monitoring", label: "RAG Monitoring" },
  { key: "feedback", path: "/admin/feedback", label: "Feedback & Quality" },
  { key: "activity", path: "/admin/activity", label: "Activity Logs" },
  { key: "settings", path: "/admin/settings", label: "Settings" },
];

function formatBytes(bytes) {
  const value = Number(bytes || 0);
  if (value <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const idx = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  const num = value / Math.pow(1024, idx);
  return `${num.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function formatDateTime(isoString) {
  if (!isoString) return "-";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatShortDay(dateStr) {
  if (!dateStr) return "";
  const parts = dateStr.split("-");
  if (parts.length !== 3) return dateStr;
  return `${parts[1]}/${parts[2]}`;
}

function formatStatusLabel(status) {
  if (!status) return "Unknown";
  return status
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

function getSectionFromPath(pathname) {
  const clean = (pathname || "/admin").replace(/\/+$/, "") || "/admin";
  const found = NAV_ITEMS.find((item) => item.path === clean);
  return found ? found.key : "overview";
}

function AdminDashboard({ currentPath, onNavigate, adminUser, onLogout }) {
  const activeSection = useMemo(() => getSectionFromPath(currentPath), [currentPath]);

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Section datasets
  const [overview, setOverview] = useState(null);
  const [usersData, setUsersData] = useState({ users: [], total: 0 });
  const [userSearch, setUserSearch] = useState("");
  const [userRoleFilter, setUserRoleFilter] = useState("all");
  const [userStatusFilter, setUserStatusFilter] = useState("all");
  const [busyUserId, setBusyUserId] = useState(null);

  const [docsData, setDocsData] = useState({ documents: [], total: 0 });
  const [docSearch, setDocSearch] = useState("");
  const [docStatusFilter, setDocStatusFilter] = useState("all");
  const [pendingDeleteDoc, setPendingDeleteDoc] = useState(null);
  const [busyDocId, setBusyDocId] = useState(null);

  const [analyticsData, setAnalyticsData] = useState(null);
  const [monitoringData, setMonitoringData] = useState(null);

  const [feedbackData, setFeedbackData] = useState({ summary: {}, items: [] });
  const [feedbackRatingFilter, setFeedbackRatingFilter] = useState("all");
  const [feedbackStatusFilter, setFeedbackStatusFilter] = useState("all");
  const [busyFeedbackId, setBusyFeedbackId] = useState(null);

  const [activityData, setActivityData] = useState({ items: [], total: 0 });
  const [activityRoleFilter, setActivityRoleFilter] = useState("all");
  const [activityActionSearch, setActivityActionSearch] = useState("");

  const [settingsData, setSettingsData] = useState(null);

  const adminFetch = useCallback(async (endpoint, options = {}) => {
    const token = localStorage.getItem("docquery_admin_token");
    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }

    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      ...options,
      headers,
      credentials: "include",
    });

    const data = await res.json().catch(() => ({}));
    if (res.status === 401 || res.status === 403) {
      throw new Error(data.detail || "Administrator authentication expired.");
    }
    if (!res.ok) {
      throw new Error(data.detail || "Request failed.");
    }
    return data;
  }, []);

  const loadSectionData = useCallback(
    async (sectionToLoad = activeSection) => {
      setLoading(true);
      setError("");
      try {
        if (sectionToLoad === "overview") {
          const data = await adminFetch("/admin/overview");
          setOverview(data);
        } else if (sectionToLoad === "users") {
          const params = new URLSearchParams();
          if (userSearch.trim()) params.set("search", userSearch.trim());
          if (userRoleFilter !== "all") params.set("role", userRoleFilter);
          if (userStatusFilter !== "all") params.set("status", userStatusFilter);
          const qs = params.toString() ? `?${params.toString()}` : "";
          const data = await adminFetch(`/admin/users${qs}`);
          setUsersData(data);
        } else if (sectionToLoad === "documents") {
          const params = new URLSearchParams();
          if (docSearch.trim()) params.set("search", docSearch.trim());
          if (docStatusFilter !== "all") params.set("status", docStatusFilter);
          const qs = params.toString() ? `?${params.toString()}` : "";
          const data = await adminFetch(`/admin/documents${qs}`);
          setDocsData(data);
        } else if (sectionToLoad === "analytics") {
          const data = await adminFetch("/admin/analytics");
          setAnalyticsData(data);
        } else if (sectionToLoad === "monitoring") {
          const data = await adminFetch("/admin/monitoring");
          setMonitoringData(data);
        } else if (sectionToLoad === "feedback") {
          const params = new URLSearchParams();
          if (feedbackRatingFilter !== "all") params.set("rating", feedbackRatingFilter);
          if (feedbackStatusFilter !== "all") params.set("status", feedbackStatusFilter);
          const qs = params.toString() ? `?${params.toString()}` : "";
          const data = await adminFetch(`/admin/feedback${qs}`);
          setFeedbackData(data);
        } else if (sectionToLoad === "activity") {
          const params = new URLSearchParams();
          if (activityActionSearch.trim()) params.set("action", activityActionSearch.trim());
          if (activityRoleFilter !== "all") params.set("actor_role", activityRoleFilter);
          const qs = params.toString() ? `?${params.toString()}` : "";
          const data = await adminFetch(`/admin/activity${qs}`);
          setActivityData(data);
        } else if (sectionToLoad === "settings") {
          const data = await adminFetch("/admin/settings");
          setSettingsData(data);
        }
      } catch (err) {
        setError(err.message || "Failed to load administration data.");
      } finally {
        setLoading(false);
      }
    },
    [
      activeSection,
      activityActionSearch,
      activityRoleFilter,
      adminFetch,
      docSearch,
      docStatusFilter,
      feedbackRatingFilter,
      feedbackStatusFilter,
      userRoleFilter,
      userSearch,
      userStatusFilter,
    ]
  );

  useEffect(() => {
    setNotice("");
    loadSectionData(activeSection);
  }, [activeSection, loadSectionData]);

  const handleToggleUserStatus = async (user) => {
    setBusyUserId(user.id);
    setError("");
    setNotice("");
    try {
      await adminFetch(`/admin/users/${user.id}/status`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !user.is_active }),
      });
      setNotice(
        `${user.email} is now ${!user.is_active ? "active" : "inactive"}.`
      );
      await loadSectionData("users");
    } catch (err) {
      setError(err.message || "Unable to update user status.");
    } finally {
      setBusyUserId(null);
    }
  };

  const handleToggleUserRole = async (user) => {
    const nextRole = user.role === "admin" ? "user" : "admin";
    setBusyUserId(user.id);
    setError("");
    setNotice("");
    try {
      await adminFetch(`/admin/users/${user.id}/role`, {
        method: "PATCH",
        body: JSON.stringify({ role: nextRole }),
      });
      setNotice(`Updated role for ${user.email} to ${nextRole}.`);
      await loadSectionData("users");
    } catch (err) {
      setError(err.message || "Unable to update user role.");
    } finally {
      setBusyUserId(null);
    }
  };

  const handleConfirmDeleteDocument = async () => {
    if (!pendingDeleteDoc) return;
    const docRef = pendingDeleteDoc.document_id || pendingDeleteDoc.id;
    setBusyDocId(docRef);
    setError("");
    setNotice("");
    try {
      await adminFetch(`/admin/documents/${encodeURIComponent(docRef)}`, {
        method: "DELETE",
      });
      setNotice(`Deleted "${pendingDeleteDoc.filename}".`);
      setPendingDeleteDoc(null);
      await loadSectionData("documents");
    } catch (err) {
      setError(err.message || "Unable to delete document.");
    } finally {
      setBusyDocId(null);
    }
  };

  const handleUpdateFeedbackStatus = async (feedbackId, nextStatus) => {
    setBusyFeedbackId(feedbackId);
    setError("");
    setNotice("");
    try {
      await adminFetch(`/admin/feedback/${feedbackId}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus }),
      });
      setNotice(`Updated feedback #${feedbackId} to ${nextStatus}.`);
      await loadSectionData("feedback");
    } catch (err) {
      setError(err.message || "Unable to update feedback status.");
    } finally {
      setBusyFeedbackId(null);
    }
  };

  const activeTitle =
    NAV_ITEMS.find((item) => item.key === activeSection)?.label || "Overview";

  const metrics = overview?.metrics || {};
  const trends = overview?.daily_trends || [];
  const maxTrendValue = Math.max(
    1,
    ...trends.map((d) => Math.max(d.queries || 0, d.uploads || 0, d.registrations || 0))
  );

  const dailyQueries = analyticsData?.daily_queries || [];
  const maxDailyQuery = Math.max(1, ...dailyQueries.map((d) => d.count || 0));

  return (
    <div className="admin-shell">
      <aside className={`admin-sidebar ${mobileMenuOpen ? "open" : ""}`}>
        <div className="admin-sidebar-top">
          <div className="admin-brand">
            <div className="admin-logo">D</div>
            <div className="admin-brand-meta">
              <span className="admin-brand-name">DOCQUERY</span>
              <span className="admin-brand-role">ADMIN CONSOLE</span>
            </div>
          </div>

          <nav className="admin-nav" aria-label="Admin sections">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.key}
                type="button"
                className={`admin-nav-item ${activeSection === item.key ? "active" : ""}`}
                onClick={() => {
                  onNavigate(item.path);
                  setMobileMenuOpen(false);
                }}
              >
                <span>{item.label}</span>
              </button>
            ))}
          </nav>
        </div>

        <div className="admin-sidebar-footer">
          <div className="admin-profile-card">
            <div className="admin-avatar">
              {(adminUser?.full_name || adminUser?.email || "A").charAt(0).toUpperCase()}
            </div>
            <div className="admin-profile-info">
              <strong>{adminUser?.full_name || "Administrator"}</strong>
              <span>{adminUser?.email || "Admin session"}</span>
            </div>
          </div>
          <button
            type="button"
            className="admin-logout-btn"
            onClick={onLogout}
          >
            Logout
          </button>
        </div>
      </aside>

      {mobileMenuOpen && (
        <div
          className="admin-mobile-backdrop"
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      <div className="admin-main">
        <header className="admin-topbar">
          <div className="admin-topbar-left">
            <button
              type="button"
              className="admin-mobile-toggle"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-label="Toggle admin menu"
            >
              &#9776;
            </button>
            <div>
              <h1>{activeTitle}</h1>
              <p>DocQuery operational monitoring and platform administration</p>
            </div>
          </div>

          <div className="admin-topbar-actions">
            <button
              type="button"
              className="admin-refresh-btn"
              onClick={() => loadSectionData(activeSection)}
              disabled={loading}
            >
              {loading ? "Refreshing..." : "Refresh"}
            </button>
          </div>
        </header>

        <main className="admin-content">
          {error && (
            <div className="admin-banner admin-banner-error" role="alert">
              {error}
            </div>
          )}
          {notice && (
            <div className="admin-banner admin-banner-success" role="status">
              {notice}
            </div>
          )}

          {activeSection === "overview" && (
            <div className="admin-section-stack">
              <div className="admin-kpi-grid">
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Registered Users</span>
                  <strong className="admin-kpi-value">{metrics.total_users ?? 0}</strong>
                  <span className="admin-kpi-sub">Non-admin accounts</span>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Active Users</span>
                  <strong className="admin-kpi-value">{metrics.active_users ?? 0}</strong>
                  <span className="admin-kpi-sub">{metrics.active_users_7d ?? 0} active in 7d</span>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Uploaded Documents</span>
                  <strong className="admin-kpi-value">{metrics.total_documents ?? 0}</strong>
                  <span className="admin-kpi-sub">All user uploads</span>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Processed vs Failed</span>
                  <strong className="admin-kpi-value">
                    {metrics.processed_documents ?? 0} / {metrics.failed_documents ?? 0}
                  </strong>
                  <span className="admin-kpi-sub">
                    {metrics.pending_documents ?? 0} pending
                  </span>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Questions Asked</span>
                  <strong className="admin-kpi-value">{metrics.total_questions ?? 0}</strong>
                  <span className="admin-kpi-sub">RAG &amp; summary queries</span>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Conversations</span>
                  <strong className="admin-kpi-value">{metrics.total_conversations ?? 0}</strong>
                  <span className="admin-kpi-sub">Persistent workspaces</span>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Storage Used</span>
                  <strong className="admin-kpi-value">
                    {formatBytes(metrics.storage_used_bytes)}
                  </strong>
                  <span className="admin-kpi-sub">Uploaded documents total</span>
                </div>
              </div>

              <div className="admin-two-col">
                <section className="admin-panel">
                  <div className="admin-panel-head">
                    <h2>14-Day Platform Activity</h2>
                    <div className="admin-legend">
                      <span className="legend-dot legend-queries">Queries</span>
                      <span className="legend-dot legend-uploads">Uploads</span>
                      <span className="legend-dot legend-signups">Users</span>
                    </div>
                  </div>
                  <div className="admin-bar-chart" aria-label="14-day platform activity chart">
                    {trends.map((day) => (
                      <div key={day.date} className="bar-group" title={`${day.date}: ${day.queries} queries, ${day.uploads} uploads, ${day.registrations} signups`}>
                        <div className="bar-bars">
                          <div
                            className="bar-col bar-queries"
                            style={{ height: `${Math.max(4, Math.round((day.queries / maxTrendValue) * 100))}%` }}
                          />
                          <div
                            className="bar-col bar-uploads"
                            style={{ height: `${Math.max(4, Math.round((day.uploads / maxTrendValue) * 100))}%` }}
                          />
                          <div
                            className="bar-col bar-signups"
                            style={{ height: `${Math.max(4, Math.round((day.registrations / maxTrendValue) * 100))}%` }}
                          />
                        </div>
                        <span className="bar-label">{formatShortDay(day.date)}</span>
                      </div>
                    ))}
                  </div>
                </section>

                <section className="admin-panel">
                  <div className="admin-panel-head">
                    <h2>Recent System Activity</h2>
                    <button
                      type="button"
                      className="admin-link-btn"
                      onClick={() => onNavigate("/admin/activity")}
                    >
                      View all
                    </button>
                  </div>
                  <div className="admin-activity-list">
                    {(overview?.recent_activity || []).length === 0 ? (
                      <p className="admin-empty-text">No activity recorded yet.</p>
                    ) : (
                      (overview?.recent_activity || []).map((item) => (
                        <div key={item.id} className="admin-activity-row">
                          <div className="activity-main">
                            <span className="activity-action">{item.action}</span>
                            <span className="activity-details">
                              {item.details || `${item.actor_email || "system"}`}
                            </span>
                          </div>
                          <span className="activity-time">{formatDateTime(item.created_at)}</span>
                        </div>
                      ))
                    )}
                  </div>
                </section>
              </div>
            </div>
          )}

          {activeSection === "users" && (
            <section className="admin-panel">
              <div className="admin-toolbar">
                <input
                  type="search"
                  className="admin-input"
                  placeholder="Search users by name or email..."
                  value={userSearch}
                  onChange={(e) => setUserSearch(e.target.value)}
                />
                <select
                  className="admin-select"
                  value={userRoleFilter}
                  onChange={(e) => setUserRoleFilter(e.target.value)}
                >
                  <option value="all">All roles</option>
                  <option value="user">Users</option>
                  <option value="admin">Admins</option>
                </select>
                <select
                  className="admin-select"
                  value={userStatusFilter}
                  onChange={(e) => setUserStatusFilter(e.target.value)}
                >
                  <option value="all">All statuses</option>
                  <option value="active">Active</option>
                  <option value="inactive">Inactive</option>
                </select>
              </div>

              <div className="admin-table-wrap">
                <table className="admin-table">
                  <thead>
                    <tr>
                      <th>User</th>
                      <th>Role</th>
                      <th>Status</th>
                      <th>Docs</th>
                      <th>Chats</th>
                      <th>Queries</th>
                      <th>Joined</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {usersData.users.length === 0 ? (
                      <tr>
                        <td colSpan="8" className="admin-empty-cell">
                          No matching users found.
                        </td>
                      </tr>
                    ) : (
                      usersData.users.map((u) => {
                        const isSelf = adminUser && u.id === adminUser.id;
                        return (
                          <tr key={u.id}>
                            <td>
                              <div className="table-primary">{u.full_name || "-"}</div>
                              <div className="table-secondary">{u.email}</div>
                            </td>
                            <td>
                              <span className={`pill pill-${u.role === "admin" ? "navy" : "teal"}`}>
                                {u.role}
                              </span>
                            </td>
                            <td>
                              <span className={`pill pill-${u.is_active ? "green" : "muted"}`}>
                                {u.is_active ? "Active" : "Inactive"}
                              </span>
                            </td>
                            <td>{u.documents_count}</td>
                            <td>{u.conversations_count}</td>
                            <td>{u.queries_count}</td>
                            <td>{formatDateTime(u.created_at)}</td>
                            <td>
                              <div className="table-actions">
                                <button
                                  type="button"
                                  className="admin-btn-sm"
                                  disabled={busyUserId === u.id || (isSelf && u.is_active)}
                                  title={isSelf ? "Cannot deactivate your own admin account" : ""}
                                  onClick={() => handleToggleUserStatus(u)}
                                >
                                  {u.is_active ? "Deactivate" : "Activate"}
                                </button>
                                <button
                                  type="button"
                                  className="admin-btn-sm admin-btn-outline"
                                  disabled={busyUserId === u.id || (isSelf && u.role === "admin")}
                                  title={isSelf ? "Cannot demote your own admin account" : ""}
                                  onClick={() => handleToggleUserRole(u)}
                                >
                                  {u.role === "admin" ? "Set User" : "Set Admin"}
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {activeSection === "documents" && (
            <section className="admin-panel">
              <div className="admin-toolbar">
                <input
                  type="search"
                  className="admin-input"
                  placeholder="Search documents by filename or owner..."
                  value={docSearch}
                  onChange={(e) => setDocSearch(e.target.value)}
                />
                <select
                  className="admin-select"
                  value={docStatusFilter}
                  onChange={(e) => setDocStatusFilter(e.target.value)}
                >
                  <option value="all">All processing states</option>
                  <option value="processed">Processed</option>
                  <option value="failed">Failed</option>
                  <option value="uploaded">Uploaded</option>
                </select>
              </div>

              {pendingDeleteDoc && (
                <div className="admin-confirm-bar" role="alertdialog">
                  <span>
                    Delete <strong>{pendingDeleteDoc.filename}</strong> owned by{" "}
                    {pendingDeleteDoc.owner?.email}? This also removes its FAISS index entries.
                  </span>
                  <div className="table-actions">
                    <button
                      type="button"
                      className="admin-btn-sm admin-btn-danger"
                      disabled={busyDocId !== null}
                      onClick={handleConfirmDeleteDocument}
                    >
                      {busyDocId ? "Deleting..." : "Confirm Delete"}
                    </button>
                    <button
                      type="button"
                      className="admin-btn-sm admin-btn-outline"
                      onClick={() => setPendingDeleteDoc(null)}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              <div className="admin-table-wrap">
                <table className="admin-table">
                  <thead>
                    <tr>
                      <th>Document</th>
                      <th>Owner</th>
                      <th>Pages</th>
                      <th>Size</th>
                      <th>Status</th>
                      <th>Uploaded</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {docsData.documents.length === 0 ? (
                      <tr>
                        <td colSpan="7" className="admin-empty-cell">
                          No documents match the current filters.
                        </td>
                      </tr>
                    ) : (
                      docsData.documents.map((d) => (
                        <tr key={d.id}>
                          <td>
                            <div className="table-primary">{d.filename}</div>
                            <div className="table-secondary">{d.mime_type}</div>
                          </td>
                          <td>
                            <div className="table-primary">{d.owner?.full_name || "-"}</div>
                            <div className="table-secondary">{d.owner?.email}</div>
                          </td>
                          <td>{d.page_count ?? "-"}</td>
                          <td>{formatBytes(d.file_size)}</td>
                          <td>
                            <span
                              className={`pill pill-${
                                d.processing_status === "processed"
                                  ? "green"
                                  : d.processing_status === "failed"
                                  ? "red"
                                  : "amber"
                              }`}
                            >
                              {d.processing_status}
                            </span>
                          </td>
                          <td>{formatDateTime(d.uploaded_at)}</td>
                          <td>
                            <button
                              type="button"
                              className="admin-btn-sm admin-btn-danger"
                              onClick={() => setPendingDeleteDoc(d)}
                            >
                              Delete
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {activeSection === "analytics" && (
            <div className="admin-section-stack">
              <div className="admin-kpi-grid">
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Total Questions</span>
                  <strong className="admin-kpi-value">
                    {analyticsData?.summary?.total_questions ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Answered Successfully</span>
                  <strong className="admin-kpi-value">
                    {analyticsData?.summary?.success_count ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Abstained / Out-of-scope</span>
                  <strong className="admin-kpi-value">
                    {analyticsData?.summary?.abstained_count ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Failed Queries</span>
                  <strong className="admin-kpi-value">
                    {analyticsData?.summary?.failed_count ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Avg Response Time</span>
                  <strong className="admin-kpi-value">
                    {analyticsData?.summary?.avg_response_time_ms ?? 0} ms
                  </strong>
                </div>
              </div>

              <section className="admin-panel">
                <div className="admin-panel-head">
                  <h2>Daily Question Volume (Last 14 Days)</h2>
                </div>
                <div className="admin-bar-chart">
                  {dailyQueries.map((d) => (
                    <div key={d.date} className="bar-group" title={`${d.date}: ${d.count} queries`}>
                      <div className="bar-bars">
                        <div
                          className="bar-col bar-queries"
                          style={{
                            height: `${Math.max(4, Math.round(((d.count || 0) / maxDailyQuery) * 100))}%`,
                          }}
                        />
                      </div>
                      <span className="bar-label">{formatShortDay(d.date)}</span>
                    </div>
                  ))}
                </div>
              </section>

              <div className="admin-two-col">
                <section className="admin-panel">
                  <div className="admin-panel-head">
                    <h2>Top Active Users</h2>
                  </div>
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>User</th>
                        <th>Queries</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(analyticsData?.top_active_users || []).length === 0 ? (
                        <tr>
                          <td colSpan="2" className="admin-empty-cell">No query activity recorded yet.</td>
                        </tr>
                      ) : (
                        analyticsData.top_active_users.map((u) => (
                          <tr key={u.user_id}>
                            <td>
                              <div className="table-primary">{u.full_name || "-"}</div>
                              <div className="table-secondary">{u.email}</div>
                            </td>
                            <td>{u.query_count}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </section>

                <section className="admin-panel">
                  <div className="admin-panel-head">
                    <h2>Most Referenced Documents</h2>
                  </div>
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>Document</th>
                        <th>Queries</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(analyticsData?.most_referenced_documents || []).length === 0 ? (
                        <tr>
                          <td colSpan="2" className="admin-empty-cell">No document query logs yet.</td>
                        </tr>
                      ) : (
                        analyticsData.most_referenced_documents.map((doc) => (
                          <tr key={doc.document_id}>
                            <td>{doc.filename}</td>
                            <td>{doc.query_count}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </section>
              </div>
            </div>
          )}

          {activeSection === "monitoring" && (
            <div className="admin-section-stack">
              <div className="admin-health-grid">
                {Object.entries(monitoringData?.components || {}).map(([key, comp]) => (
                  <div key={key} className="admin-health-card">
                    <div className="health-head">
                      <h3>{comp.name}</h3>
                      <span
                        className={`pill pill-${
                          comp.status === "operational"
                            ? "green"
                            : comp.status === "configured"
                            ? "teal"
                            : comp.status === "not_initialized" || comp.status === "not_configured"
                            ? "amber"
                            : "red"
                        }`}
                      >
                        {formatStatusLabel(comp.status)}
                      </span>
                    </div>
                    <p>{comp.detail}</p>
                  </div>
                ))}
              </div>

              <section className="admin-panel">
                <div className="admin-panel-head">
                  <h2>Recent Error &amp; Ingestion Failures</h2>
                </div>
                <table className="admin-table">
                  <thead>
                    <tr>
                      <th>Source</th>
                      <th>Details</th>
                      <th>Timestamp</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(monitoringData?.recent_errors || []).length === 0 ? (
                      <tr>
                        <td colSpan="3" className="admin-empty-cell">
                          No recent query or ingestion errors logged.
                        </td>
                      </tr>
                    ) : (
                      monitoringData.recent_errors.map((err, idx) => (
                        <tr key={`${err.source}-${err.id}-${idx}`}>
                          <td>
                            <span className="pill pill-red">{err.source}</span>
                          </td>
                          <td>{err.message}</td>
                          <td>{formatDateTime(err.timestamp)}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </section>
            </div>
          )}

          {activeSection === "feedback" && (
            <div className="admin-section-stack">
              <div className="admin-kpi-grid">
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Total Feedback</span>
                  <strong className="admin-kpi-value">
                    {feedbackData.summary?.total_feedback ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Helpful</span>
                  <strong className="admin-kpi-value">
                    {feedbackData.summary?.helpful_count ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Not Helpful</span>
                  <strong className="admin-kpi-value">
                    {feedbackData.summary?.not_helpful_count ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Open Issues</span>
                  <strong className="admin-kpi-value">
                    {feedbackData.summary?.open_issues_count ?? 0}
                  </strong>
                </div>
                <div className="admin-kpi-card">
                  <span className="admin-kpi-label">Abstained Queries</span>
                  <strong className="admin-kpi-value">
                    {feedbackData.summary?.unanswered_or_low_confidence_count ?? 0}
                  </strong>
                </div>
              </div>

              <section className="admin-panel">
                <div className="admin-toolbar">
                  <select
                    className="admin-select"
                    value={feedbackRatingFilter}
                    onChange={(e) => setFeedbackRatingFilter(e.target.value)}
                  >
                    <option value="all">All ratings</option>
                    <option value="helpful">Helpful</option>
                    <option value="not_helpful">Not helpful</option>
                  </select>
                  <select
                    className="admin-select"
                    value={feedbackStatusFilter}
                    onChange={(e) => setFeedbackStatusFilter(e.target.value)}
                  >
                    <option value="all">All statuses</option>
                    <option value="open">Open</option>
                    <option value="reviewed">Reviewed</option>
                    <option value="resolved">Resolved</option>
                  </select>
                </div>

                <div className="admin-table-wrap">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>User</th>
                        <th>Rating</th>
                        <th>Issue / Comment</th>
                        <th>Status</th>
                        <th>Submitted</th>
                        <th>Triage</th>
                      </tr>
                    </thead>
                    <tbody>
                      {feedbackData.items.length === 0 ? (
                        <tr>
                          <td colSpan="6" className="admin-empty-cell">
                            No feedback entries submitted yet.
                          </td>
                        </tr>
                      ) : (
                        feedbackData.items.map((fb) => (
                          <tr key={fb.id}>
                            <td>
                              <div className="table-primary">{fb.user_name || "-"}</div>
                              <div className="table-secondary">{fb.user_email}</div>
                            </td>
                            <td>
                              <span
                                className={`pill pill-${
                                  fb.rating === "helpful" ? "green" : "red"
                                }`}
                              >
                                {fb.rating === "helpful" ? "Helpful" : "Not helpful"}
                              </span>
                            </td>
                            <td>
                              <div className="table-primary">{fb.issue_type || "-"}</div>
                              <div className="table-secondary">{fb.comment || "No comment"}</div>
                            </td>
                            <td>
                              <span className="pill pill-navy">{fb.status}</span>
                            </td>
                            <td>{formatDateTime(fb.created_at)}</td>
                            <td>
                              <select
                                className="admin-select admin-select-sm"
                                value={fb.status}
                                disabled={busyFeedbackId === fb.id}
                                onChange={(e) =>
                                  handleUpdateFeedbackStatus(fb.id, e.target.value)
                                }
                              >
                                <option value="open">open</option>
                                <option value="reviewed">reviewed</option>
                                <option value="resolved">resolved</option>
                              </select>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {activeSection === "activity" && (
            <section className="admin-panel">
              <div className="admin-toolbar">
                <input
                  type="search"
                  className="admin-input"
                  placeholder="Filter by action (e.g. login, upload, admin)..."
                  value={activityActionSearch}
                  onChange={(e) => setActivityActionSearch(e.target.value)}
                />
                <select
                  className="admin-select"
                  value={activityRoleFilter}
                  onChange={(e) => setActivityRoleFilter(e.target.value)}
                >
                  <option value="all">All actor roles</option>
                  <option value="user">User</option>
                  <option value="admin">Admin</option>
                </select>
              </div>

              <div className="admin-table-wrap">
                <table className="admin-table">
                  <thead>
                    <tr>
                      <th>Time</th>
                      <th>Action</th>
                      <th>Actor</th>
                      <th>Target</th>
                      <th>Details</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activityData.items.length === 0 ? (
                      <tr>
                        <td colSpan="5" className="admin-empty-cell">
                          No matching activity events.
                        </td>
                      </tr>
                    ) : (
                      activityData.items.map((ev) => (
                        <tr key={ev.id}>
                          <td>{formatDateTime(ev.created_at)}</td>
                          <td>
                            <span className="activity-action">{ev.action}</span>
                          </td>
                          <td>
                            <div className="table-primary">{ev.actor_email || "system"}</div>
                            <div className="table-secondary">{ev.actor_role || "-"}</div>
                          </td>
                          <td>
                            {ev.target_type ? `${ev.target_type} #${ev.target_id || "-"}` : "-"}
                          </td>
                          <td>{ev.details || "-"}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {activeSection === "settings" && (
            <section className="admin-panel">
              <div className="admin-panel-head">
                <h2>Runtime Configuration (Read-Only)</h2>
              </div>
              <div className="admin-settings-grid">
                <div className="setting-row">
                  <span>Application Name</span>
                  <strong>{settingsData?.app_name || "DocQuery"}</strong>
                </div>
                <div className="setting-row">
                  <span>LLM Provider</span>
                  <strong>{(settingsData?.llm_provider || "groq").toUpperCase()}</strong>
                </div>
                <div className="setting-row">
                  <span>LLM Model</span>
                  <strong>{settingsData?.llm_model || "-"}</strong>
                </div>
                <div className="setting-row">
                  <span>Embedding Model</span>
                  <strong>{settingsData?.embedding_model || "-"}</strong>
                </div>
                <div className="setting-row">
                  <span>Chunk Size / Overlap</span>
                  <strong>
                    {settingsData?.chunk_size ?? "-"} / {settingsData?.chunk_overlap ?? "-"}
                  </strong>
                </div>
                <div className="setting-row">
                  <span>Max Upload File Size</span>
                  <strong>{settingsData?.max_file_size_mb ?? "-"} MB</strong>
                </div>
                <div className="setting-row">
                  <span>Allowed Extensions</span>
                  <strong>{(settingsData?.allowed_extensions || []).join(", ") || "-"}</strong>
                </div>
                <div className="setting-row">
                  <span>Active LLM API Key</span>
                  <strong>
                    {(settingsData?.llm_api_configured ?? settingsData?.openrouter_configured)
                      ? "Configured"
                      : "Not configured"}
                  </strong>
                </div>
                <div className="setting-row">
                  <span>Predefined Admin Env</span>
                  <strong>
                    {settingsData?.admin_credentials_configured
                      ? "Configured"
                      : "Not configured"}
                  </strong>
                </div>
                <div className="setting-row">
                  <span>Access Token Lifetime</span>
                  <strong>{settingsData?.access_token_expire_minutes ?? "-"} min</strong>
                </div>
              </div>
            </section>
          )}
        </main>
      </div>
    </div>
  );
}

export default AdminDashboard;
