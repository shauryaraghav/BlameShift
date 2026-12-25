const state = {
  activeTab: "overview",
  selectedService: "demo-app",
  selectedIncidentId: null,
};

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    state.activeTab = btn.dataset.tab;
    document.getElementById(`tab-${state.activeTab}`).classList.add("active");
    refreshActiveTab();
  });
});

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  return res.json();
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function renderSparkChart(containerId, seriesA, seriesB, labelA, labelB, colorA, colorB, markers = []) {
  const el = document.getElementById(containerId);
  if (!seriesA.length) {
    el.innerHTML = `<p class="muted">Waiting for metric samples...</p>`;
    return;
  }
  const w = 540, h = 190, pad = 26;
  const maxVal = Math.max(10, ...seriesA, ...seriesB) * 1.15;
  const toPoints = (arr) =>
    arr.map((v, i) => {
      const x = pad + (i / Math.max(1, arr.length - 1)) * (w - pad * 2);
      const y = h - pad - (v / maxVal) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(" ");

  el.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" width="100%" height="100%">
      <line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${h - pad}" stroke="#25334d"/>
      <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${h - pad}" stroke="#25334d"/>
      <polyline fill="none" stroke="${colorA}" stroke-width="2.2" points="${toPoints(seriesA)}"/>
      <polyline fill="none" stroke="${colorB}" stroke-width="2" stroke-dasharray="4 3" points="${toPoints(seriesB)}"/>
      <text x="${pad}" y="15" fill="${colorA}" font-size="11">${labelA}: ${seriesA[seriesA.length - 1].toFixed(1)}</text>
      <text x="${pad + 170}" y="15" fill="${colorB}" font-size="11">${labelB}: ${seriesB[seriesB.length - 1].toFixed(1)}</text>
      <text x="${w - pad - 55}" y="15" fill="#8ea1c2" font-size="11">max ${maxVal.toFixed(0)}</text>
      ${markers.map((m) => {
        const x = pad + (m.index / Math.max(1, seriesA.length - 1)) * (w - pad * 2);
        return `<line x1="${x}" y1="${pad}" x2="${x}" y2="${h - pad}" stroke="#f43f5e" stroke-dasharray="2 3"><title>${escapeHtml(m.label)}</title></line>
          <text x="${x + 3}" y="${pad + 8}" fill="#f43f5e" font-size="9">${escapeHtml(m.label.slice(0, 7))}</text>`;
      }).join("")}
    </svg>`;
}

async function refreshGlobal() {
  const [svcData, sloData, metData] = await Promise.all([
    api("/api/services"),
    api(`/api/slo?service=${state.selectedService}`),
    api("/api/metrics"),
  ]);

  const svc = (svcData.services || [])[0];
  if (svc) {
    state.selectedService = svc.slug;
    const dot = document.getElementById("svc-dot");
    dot.className = `status-dot ${svc.status}`;
    document.getElementById("svc-name").textContent = `${svc.name} (${svc.status.toUpperCase()})`;
    document.getElementById("svc-meta").textContent = `PID ${svc.pid || "—"} · ${svc.health_url}`;
  }

  document.getElementById("meta-db").textContent = metData.deploypulse_db?.dialect || "—";
  document.getElementById("meta-api-p95").textContent = `${sloData.monitoring_api_latency?.p95_ms ?? 0} ms`;
  document.getElementById("badge-incidents").textContent = sloData.incidents_open ?? 0;

  document.getElementById("kpi-uptime").textContent = `${sloData.uptime_pct}%`;
  document.getElementById("kpi-slo-target").textContent = `Target ${sloData.slo_target_pct}% · Budget ${sloData.error_budget_remaining_pct}%`;
  const latest = svc?.latest_metric;
  document.getElementById("kpi-latency").textContent = latest ? `${latest.probe_latency_ms} / ${latest.p95_latency_ms} ms` : "—";
  document.getElementById("kpi-db-health").textContent = latest ? `DB: ${latest.db_healthy ? "OK" : "FAIL"} (${latest.db_latency_ms}ms)` : "DB: —";
  document.getElementById("kpi-resources").textContent = latest ? `${latest.process_cpu_pct}% / ${latest.process_memory_mb} MB` : "—";
  const host = metData.host || {};
  document.getElementById("kpi-host").textContent = `Host CPU ${host.host_cpu_pct ?? 0}% · Mem ${host.host_memory_pct ?? 0}% · Disk ${host.host_disk_pct ?? 0}%`;
  document.getElementById("kpi-mttd-mttr").textContent = `${sloData.mttd_median_seconds}s / ${sloData.mttr_median_seconds}s`;
  document.getElementById("kpi-rates").textContent = `Recall ${sloData.detection_recall_pct}% · Recovery ${sloData.recovery_success_pct}%`;

  const tc = sloData.targets_compliance || {};
  const chips = [
    ["Detection Recall >= 95%", `${sloData.detection_recall_pct}%`, tc.detection_recall_ge_95],
    ["API p95 < 200ms", `${sloData.monitoring_api_latency?.p95_ms ?? 0} ms`, tc.api_p95_lt_200ms],
    ["Recovery >= 80%", `${sloData.recovery_success_pct}%`, tc.recovery_success_ge_80],
    ["Median Detection < 30s", `${sloData.mttd_median_seconds}s`, tc.median_detection_lt_30s],
    ["Median Recovery < 60s", `${sloData.mttr_median_seconds}s`, tc.median_recovery_lt_60s],
  ];
  document.getElementById("targets-grid").innerHTML = chips.map(([name, val, ok]) => `
    <div class="target-chip ${ok ? "pass" : "fail"}">
      <div class="muted">${name}</div>
      <div style="font-size:17px;font-weight:700;margin:4px 0;">${val}</div>
      <span class="pill ${ok ? "healthy" : "critical"}">${ok ? "PASS" : "CHECK"}</span>
    </div>`).join("");

  const remData = await api("/api/remediations?status=pending_approval");
  document.getElementById("badge-approvals").textContent = (remData.remediations || []).length;
}

async function refreshOverviewCharts() {
  const hist = await api(`/api/metrics/history?service=${state.selectedService}&limit=45`);
  const samples = hist.samples || [];
  const markers = (hist.deploys || []).map((d) => {
    const index = samples.findIndex((s) => Date.parse(s.timestamp) >= Date.parse(d.deployed_at));
    return { index: index < 0 ? samples.length - 1 : index, label: `${d.sha.slice(0, 7)} ${d.message}` };
  });
  renderSparkChart(
    "chart-latency",
    samples.map((s) => s.probe_latency_ms),
    samples.map((s) => s.p95_latency_ms),
    "Probe ms",
    "p95 ms",
    "#38bdf8",
    "#f59e0b",
    markers
  );
  renderSparkChart(
    "chart-resources",
    samples.map((s) => s.process_cpu_pct),
    samples.map((s) => s.process_memory_mb),
    "CPU %",
    "RSS MB",
    "#22c55e",
    "#a78bfa"
  );
}

async function refreshIncidents() {
  const status = document.getElementById("filter-incident-status").value;
  const data = await api(`/api/incidents?status=${status}`);
  const list = document.getElementById("incident-list");
  const incidents = data.incidents || [];
  if (!incidents.length) {
    list.innerHTML = `<p class="muted">No incidents recorded for this filter.</p>`;
    return;
  }
  list.innerHTML = incidents.map((inc) => `
    <div class="item-row ${inc.id === state.selectedIncidentId ? "selected" : ""}" onclick="selectIncident(${inc.id})">
      <div class="item-top">
        <strong>#${inc.id} · ${escapeHtml(inc.title)}</strong>
        <div>
          <span class="pill ${inc.severity}">${inc.severity}</span>
          <span class="pill ${inc.status}">${inc.status}</span>
        </div>
      </div>
      <div class="muted">${inc.category} · MTTD: ${inc.mttd_seconds ?? "—"}s · MTTR: ${inc.mttr_seconds ?? "—"}s · hits: ${inc.occurrence_count}</div>
    </div>`).join("");
}

window.selectIncident = async function (id) {
  state.selectedIncidentId = id;
  document.getElementById("btn-rediagnose").disabled = false;
  const data = await api(`/api/incidents/${id}`);
  const inc = data.incident;
  const diag = inc.latest_diagnosis;
  const snippetsHtml = (diag?.code_snippets || []).map((s) => {
    const lines = s.excerpt.map((l) => `<span class="${l.is_target ? "code-line-hit" : ""}">${String(l.line).padStart(4, " ")} | ${escapeHtml(l.code)}</span>`).join("\n");
    return `<div class="muted" style="margin:8px 0 4px;">${escapeHtml(s.file_path)} (line ${s.focus_line || "?"})</div><div class="code-block">${lines}</div>`;
  }).join("");

  document.getElementById("incident-detail").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <strong>${escapeHtml(inc.title)}</strong>
      ${inc.status !== "resolved" ? `<button class="btn small success" onclick="resolveIncident(${inc.id})">Mark Resolved</button>` : ""}
    </div>
    <p class="muted">${escapeHtml(inc.summary)}</p>
    ${diag ? `
      <div class="item-row" style="margin-bottom:10px;cursor:default;">
        <div class="item-top">
          <strong>AI Diagnosis (${escapeHtml(diag.engine)} · ${escapeHtml(diag.model_name)})</strong>
          <span class="pill healthy">Confidence ${(diag.confidence * 100).toFixed(0)}%</span>
        </div>
        <p><b>Root Cause:</b> ${escapeHtml(diag.root_cause)}</p>
        <p><b>Explanation:</b> ${escapeHtml(diag.explanation)}</p>
        <p><b>Recommended Fix:</b> ${escapeHtml(diag.recommended_fix)} (Action: <code>${escapeHtml(diag.recommended_action)}</code>)</p>
      </div>
      ${snippetsHtml}
    ` : `<p class="muted">No diagnosis report yet.</p>`}
  `;
  refreshIncidents();
};

window.resolveIncident = async function (id) {
  await api(`/api/incidents/${id}/resolve`, { method: "POST" });
  selectIncident(id);
  refreshGlobal();
};

async function refreshRemediations() {
  const [remData, snapData] = await Promise.all([api("/api/remediations"), api(`/api/snapshots?service=${state.selectedService}`)]);
  const pol = remData.policy || {};
  document.getElementById("policy-summary").textContent = `Auto-Heal: ${pol.auto_heal_enabled ? "ON" : "OFF"} · Risky (Approval Required): ${(pol.risky_actions || []).join(", ")}`;
  const list = document.getElementById("remediation-list");
  const rems = remData.remediations || [];
  list.innerHTML = rems.length ? rems.map((r) => `
    <div class="item-row" style="cursor:default;">
      <div class="item-top">
        <strong>#${r.id} · ${escapeHtml(r.action_type)} (Incident #${r.incident_id})</strong>
        <div>
          <span class="pill ${r.risk_level === "high" ? "critical" : "medium"}">${r.risk_level} risk</span>
          <span class="pill ${r.status}">${r.status}</span>
        </div>
      </div>
      <div class="muted">${escapeHtml(r.reason)} · Verified: ${r.verification_status}</div>
      ${r.execution_log ? `<pre class="code-block" style="margin-top:8px;">${escapeHtml(r.execution_log)}</pre>` : ""}
      ${r.status === "pending_approval" ? `
        <div class="inline-controls" style="margin-top:8px;">
          <button class="btn small success" onclick="approveAction(${r.id})">Approve &amp; Execute</button>
          <button class="btn small danger" onclick="rejectAction(${r.id})">Reject</button>
        </div>` : ""}
    </div>`).join("") : `<p class="muted">No remediation actions recorded yet.</p>`;

  const snaps = snapData.snapshots || [];
  document.getElementById("snapshot-list").innerHTML = snaps.length ? snaps.map((s) => `
    <div class="item-row" style="cursor:default;">
      <div class="item-top">
        <strong>${escapeHtml(s.label)}</strong>
        <button class="btn small" onclick="triggerRollback(${s.id})">Request Rollback</button>
      </div>
      <div class="muted">${escapeHtml(s.snapshot_path)} · sha256: ${escapeHtml((s.db_checksum || "").slice(0, 16))}</div>
    </div>`).join("") : `<p class="muted">No snapshots yet.</p>`;
}

window.approveAction = async (id) => { await api(`/api/remediations/${id}/approve`, { method: "POST", body: "{}" }); refreshRemediations(); refreshGlobal(); };
window.rejectAction = async (id) => { await api(`/api/remediations/${id}/reject`, { method: "POST", body: "{}" }); refreshRemediations(); };
window.triggerRollback = async (id) => { await api(`/api/snapshots/${id}/rollback`, { method: "POST", body: JSON.stringify({ require_approval: true }) }); refreshRemediations(); refreshGlobal(); };

async function refreshVisibility() {
  const v = await api(`/api/services/${state.selectedService}/visibility`);
  const summary = v.codebase_summary || {};
  const tel = v.live_telemetry || {};
  document.getElementById("vis-summary-grid").innerHTML = `
    <div class="kpi-card"><span class="kpi-label">Python Modules</span><strong class="kpi-value">${summary.python_files ?? 0}</strong><span class="kpi-sub">${summary.routers ?? 0} routers · ${summary.services ?? 0} services</span></div>
    <div class="kpi-card"><span class="kpi-label">API Routes</span><strong class="kpi-value">${summary.total_routes ?? 0}</strong><span class="kpi-sub">Active requests: ${tel.active_requests ?? 0}</span></div>
    <div class="kpi-card"><span class="kpi-label">Process Threads</span><strong class="kpi-value">${v.process?.thread_count ?? 0}</strong><span class="kpi-sub">Open sockets: ${v.process?.open_connections ?? 0}</span></div>
    <div class="kpi-card"><span class="kpi-label">DB Health</span><strong class="kpi-value">${v.dependency_health?.database?.status?.toUpperCase() || "UNKNOWN"}</strong><span class="kpi-sub">${v.dependency_health?.database?.latency_ms ?? "—"} ms</span></div>
  `;
  const routes = v.routes || [];
  document.getElementById("vis-routes").innerHTML = `<table><thead><tr><th>Method</th><th>Path</th><th>Handler</th><th>File</th></tr></thead><tbody>${routes.map((r) => `<tr><td><code>${r.method}</code></td><td><code>${escapeHtml(r.path)}</code></td><td>${escapeHtml(r.handler)}</td><td class="muted">${escapeHtml(r.file)}:${r.line}</td></tr>`).join("")}</tbody></table>`;
  document.getElementById("vis-deps").innerHTML = `
    <p><b>Packages:</b> ${(v.dependencies || []).map((d) => `<code>${escapeHtml(d)}</code>`).join(" ") || "—"}</p>
    <p><b>DB Tables:</b> ${escapeHtml(JSON.stringify(v.dependency_health?.database?.tables || {}))}</p>
    <p><b>Active Fault Flags:</b> ${escapeHtml(JSON.stringify(tel.active_faults || {}))}</p>
  `;
  const fails = v.recent_code_failures || [];
  document.getElementById("vis-failures").innerHTML = fails.length ? fails.map((f) => `
    <div class="item-row" style="cursor:default;">
      <div class="item-top"><strong>${escapeHtml(f.message)}</strong><span class="muted">${escapeHtml(f.file_path || "")}:${f.line_number || ""}</span></div>
      ${f.code_snippet ? `<div class="code-block">${f.code_snippet.excerpt.map((l) => `<span class="${l.is_target ? "code-line-hit" : ""}">${l.line} | ${escapeHtml(l.code)}</span>`).join("\n")}</div>` : ""}
    </div>`).join("") : `<p class="muted">No recent code exceptions recorded.</p>`;
}

async function refreshLogs() {
  const q = document.getElementById("log-search").value;
  const level = document.getElementById("log-level").value;
  const data = await api(`/api/logs?service=${state.selectedService}&level=${level}&q=${encodeURIComponent(q)}&limit=120`);
  const logs = data.logs || [];
  document.getElementById("logs-table").innerHTML = logs.map((l) => `
    <div class="log-line">
      <span class="muted">${escapeHtml(l.timestamp)}</span>
      <span class="pill ${l.level}">${l.level}</span>
      <div>${escapeHtml(l.message)} ${l.file_path ? `<span class="muted">(${escapeHtml(l.file_path)}:${l.line_number || ""})</span>` : ""}</div>
    </div>`).join("") || `<p class="muted">No logs matching query.</p>`;
}

async function refreshFaults() {
  const data = await api("/api/faults");
  document.getElementById("fault-cards").innerHTML = (data.available_faults || []).map((f) => `
    <div class="fault-card">
      <div>
        <div class="item-top"><strong>${escapeHtml(f.label)}</strong><span class="pill ${f.risk === "high" ? "critical" : "medium"}">${f.risk}</span></div>
        <p class="muted">${escapeHtml(f.description)}</p>
      </div>
      <button class="btn danger small" onclick="injectFault('${f.type}')">Inject Fault</button>
    </div>`).join("");

  document.getElementById("fault-runs").innerHTML = (data.runs || []).map((r) => `
    <div class="item-row" style="cursor:default;">
      <div class="item-top">
        <strong>${escapeHtml(r.fault_type)}</strong>
        <div>
          <span class="pill ${r.detected ? "healthy" : "high"}">${r.detected ? "Detected" : "Pending"}</span>
          <span class="pill ${r.recovered ? "succeeded" : "open"}">${r.recovered ? "Recovered" : "Active"}</span>
        </div>
      </div>
      <div class="muted">Detection: ${r.detection_seconds ?? "—"}s · Recovery: ${r.recovery_seconds ?? "—"}s · ${escapeHtml(r.notes)}</div>
    </div>`).join("");
}

window.injectFault = async (faultType) => {
  await api("/api/faults/inject", {
    method: "POST",
    body: JSON.stringify({ service_slug: state.selectedService, fault_type: faultType }),
  });
  refreshFaults();
};

document.getElementById("btn-probe-now").addEventListener("click", async () => { await api("/api/probe-now", { method: "POST" }); refreshAll(); });
document.getElementById("btn-snapshot").addEventListener("click", async () => { await api("/api/snapshots", { method: "POST", body: JSON.stringify({ service_slug: state.selectedService }) }); refreshRemediations(); });
document.getElementById("btn-restart-svc").addEventListener("click", async () => { await api(`/api/services/${state.selectedService}/restart`, { method: "POST" }); refreshGlobal(); });
document.getElementById("btn-fault-reset").addEventListener("click", () => injectFault("reset"));
document.getElementById("btn-rediagnose").addEventListener("click", async () => {
  if (!state.selectedIncidentId) return;
  await api(`/api/incidents/${state.selectedIncidentId}/diagnose`, { method: "POST", body: "{}" });
  selectIncident(state.selectedIncidentId);
});
document.getElementById("filter-incident-status").addEventListener("change", refreshIncidents);
document.getElementById("log-search").addEventListener("input", refreshLogs);
document.getElementById("log-level").addEventListener("change", refreshLogs);

async function refreshActiveTab() {
  if (state.activeTab === "overview") return refreshOverviewCharts();
  if (state.activeTab === "incidents") return refreshIncidents();
  if (state.activeTab === "remediation") return refreshRemediations();
  if (state.activeTab === "visibility") return refreshVisibility();
  if (state.activeTab === "logs") return refreshLogs();
  if (state.activeTab === "faults") return refreshFaults();
}

async function refreshAll() {
  await refreshGlobal();
  await refreshActiveTab();
}

refreshAll();
setInterval(refreshAll, 2500);
