"use strict";
const $ = (s) => document.querySelector(s);
const main = $("#main"),
  dialog = $("dialog"),
  editor = $("#editor");
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const url = encodeURIComponent;
const fmt = (s) =>
  ({
    kyc: "KYC",
    upi_id: "UPI ID",
    pan: "PAN",
    ifsc: "IFSC",
    loan_id: "Loan ID",
    doc_type: "Document type",
    account_number: "Account no.",
  })[s] || (s || "").replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const paths = {
  review: "M9 5H5v16h14V5h-4M9 3h6v4H9z M8 14l3 3 5-6",
  files: "M2 6a2 2 0 0 1 2-2h5l3 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z M2 10h20",
  chat: "M21 13v3a3 3 0 0 1-3 3H9l-6 3V8a3 3 0 0 1 3-3h5 M18 2v8m-4-4h8 M8 11h5m-5 4h8",
  dashboard: "M4 20v-8h3v8z M11 20V4h3v16z M18 20V9h3v11z",
  upload: "M3 14v6h18v-6M12 15V3m-5 5 5-5 5 5",
  audit: "M2 11a10 10 0 1 1 3 8M2 5v6h6m4-4v6l4 2",
  prev: "m15 6-6 6 6 6",
  next: "m9 6 6 6-6 6",
  minus: "M5 12h14",
  plus: "M5 12h14M12 5v14",
  branch: "M2 9l10-6 10 6z M5 12v6m7-6v6m7-6v6M3 21h18",
  doc: "M5 2h9l5 5v15H5z M14 2v6h5M9 12h6m-6 4h6",
  shield: "M12 2 4 5v6q0 7 8 11 8-4 8-11V5z M9 12l2 2 4-4",
  alert: "M12 3 1 21h22zM12 10v4m0 3v.2",
  check: "m4 12 5 5L20 6",
  edit: "m4 16 13-13 4 4L8 20l-5 1zM14 6l4 4",
  eye: "M2 12Q12-3 22 12 12 27 2 12zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  send: "M4 13 12 5l8 8M12 5v15",
  close: "M5 5l14 14M5 19 19 5",
  admin: "M4 5h16v14H4zM9 5v14",
};
const icon = (k) =>
  `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[k]}"/></svg>`;
const btn = (action, text, style = "", disabled = false, title = "") =>
  `<button type="button" data-act="${action}" class="${style}" ${disabled ? "disabled" : ""} ${title ? `aria-label="${esc(title)}" title="${esc(title)}"` : ""}>${text}</button>`;
const control = (a, k, title, disabled) => btn(a, icon(k), "icon", disabled, title);
const divider = '<span class="divider"></span>';
const roles = {
  analyst: "Credit analyst",
  officer: "Branch officer",
  auditor: "Compliance auditor",
  admin: "Administrator",
};
const tabs = {
  review: "Review queue",
  files: "Loan files",
  upload: "Upload",
  chat: "Ask agent",
  dashboard: "Overview",
  audit: "Audit log",
  admin: "Administration",
};
const rights = {
  review: "review",
  files: "view",
  upload: "upload",
  chat: "query",
  dashboard: "view",
  audit: "audit",
  admin: "admin",
};
const can = (permission) => me.permissions.includes(permission);
const report = (d) => ["checklist", "inventory"].includes(d.doc_type);
const queued = () =>
  docs.filter((d) => d.status === "pending" && !report(d)).sort((a, b) => a.loan_id.localeCompare(b.loan_id));
const item = () => docs.find((d) => d.document_id === currentId);
const selected = (d) =>
  index === -1
    ? {
        field_name: "doc_type",
        value: d.doc_type,
        status: d.classification_status,
        page: 1,
        confidence: d.confidence,
      }
    : [...d.fields, ...(d.passages || [])][index];
const pending = (d) =>
  Number(d.classification_status === "pending") + d.fields.filter((f) => f.status === "pending").length;
let me,
  docs = [],
  tab,
  loan,
  currentId,
  index = 0,
  page = 1,
  zoom = 100,
  chat = [],
  timer,
  version = 0,
  source,
  noticeTimer,
  hideTimer;
let uploadResults = [];
function notice(message) {
  clearTimeout(noticeTimer);
  $("#notice").textContent = message;
  noticeTimer = setTimeout(() => ($("#notice").textContent = ""), 5000);
}
async function api(path, data) {
  const options = { cache: "no-store" };
  if (data !== undefined) {
    options.method = "POST";
    if (data instanceof FormData) options.body = data;
    else {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(data);
    }
  }
  const response = await fetch(path, options);
  const json = await response.json().catch(() => null);
  if (response.status === 401) {
    $("#top").replaceChildren();
    main.innerHTML =
      '<div class="card empty"><h2>Sign in to Rack</h2><a class="btn primary" href="/login">Continue with bank sign-in</a></div>';
    dialog.close();
    throw Error("Sign in to continue.");
  }
  if (!response.ok)
    throw Error(typeof json?.detail === "string" ? json.detail : "Request failed. Check access or retry.");
  return json;
}
function nav() {
  const profile = me.demo
    ? `<select id="role" aria-label="Demo role">${Object.entries(roles)
        .map(([k, v]) => `<option value="${k}" ${me.role === k ? "selected" : ""}>${v}</option>`)
        .join("")}</select>`
    : esc(roles[me.role]);
  $("#top").innerHTML = `<div class="navwrap"><div class="brand">
    <svg viewBox="0 0 36 36" aria-hidden="true" fill="currentColor"><path d="M2 9 18 2 34 9 18 16zM2 13l16 7 16-7v6l-16 7L2 19zM2 23l16 7 16-7v5l-16 7-16-7z"/></svg>Rack</div>
    <nav aria-label="Workspace">${Object.entries(tabs)
      .filter(([k]) => can(rights[k]))
      .map(
        ([k, v]) =>
          `<button data-act="nav:${k}" ${k === tab ? 'aria-current="page"' : ""}>${icon(k)}${v}</button>`,
      )
      .join("")}</nav>
    <div class="account"><span class="avatar">${roles[me.role]
      .split(" ")
      .map((s) => s[0])
      .join("")
      .toUpperCase()}</span>
    <div><div>${profile}</div><div class="micro">Synthetic ${me.demo ? "sandbox" : "data only"}</div></div>${me.demo ? "" : btn("logout", "Sign out")}</div></div>`;
}
function heading(title, actions = "", subtitle = "") {
  return `<div class="heading between"><div class="row"><h1>${esc(title)}</h1>${divider}<span class="quiet">${icon("branch")} Branch ${esc(me.branch)}</span>${subtitle}</div><div class="row">${actions}</div></div>`;
}
function choose(d, i) {
  currentId = d?.document_id;
  if (!d) return;
  index =
    i ??
    (d.classification_status === "pending"
      ? -1
      : Math.max(
          0,
          d.fields.findIndex((f) => f.status === "pending"),
        ));
  page = selected(d)?.page || 1;
  zoom = 100;
}
const fileCount = (n) => (n === 1 ? "1 file" : n + " files");
function queue() {
  const list = queued();
  if (!list.length)
    return (
      heading(tabs.review) +
      `<div class="card empty">${icon("review")}<h2>No files waiting</h2><p class="quiet">All assigned fields have been reviewed.</p>${btn("nav:files", "Browse loan files")}</div>`
    );
  if (!list.includes(item())) choose(list[0]);
  const pos = list.indexOf(item());
  return (
    heading(
      tabs.review,
      `<div class="row"><span class="quiet">File ${pos + 1} of ${list.length}</span>${btn("previous", icon("prev"), "", pos === 0, "Previous file")}${btn("following", icon("next"), "", pos + 1 === list.length, "Next file")}</div>`,
      `<span class="quiet">${fileCount(list.length)} waiting</span>`,
    ) + documentView(item())
  );
}
function display(f) {
  if (f.field_name.endsWith("_amount") && /^\d+(\.\d+)?$/.test(f.value))
    return "₹ " + Number(f.value).toLocaleString("en-IN", { maximumFractionDigits: 2 });
  return esc(f.value);
}
function fieldRow(f, i) {
  const review = f.status === "pending";
  const reveal = can("reveal") && /^\*{4}/.test(f.value);
  return `<div class="field ${review ? "pending" : ""} ${i === index ? "selected" : ""}">
    <button class="pick" data-act="field:${i}" aria-pressed="${i === index}">${esc(fmt(f.field_name))}</button>
    <div class="value"><span>${display(f)}</span>${reveal ? btn("show:" + i, icon("eye") + " Show full", "reveal") : ""}${f.status === "rejected" ? " <small>Rejected</small>" : ""}</div>
    <div class="score">${review ? '<span aria-label="Needs review" role="img">' + icon("alert") + "</span> " : ""}${f.confidence != null ? Number(f.confidence).toFixed(2) : "—"}</div></div>`;
}
function documentView(d) {
  const count = pending(d),
    f = selected(d);
  const editable = can("review") && !report(d) && f?.status === "pending";
  const high = d.fields.filter(
    (f) => f.status === "accepted" && f.confidence >= 0.85 && !f.reviewed_at,
  ).length;
  const label = esc(fmt(f?.field_name));
  const actionLabel = label.replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase());
  const customer = d.fields.find((f) => f.field_name === "full_name")?.value;
  const name = esc(fmt(d.doc_type)) + (customer ? ", " + esc(customer) : "");
  const entries = [...d.fields, ...(d.passages || [])].map((f, i) => ({ f, i }));
  // Pin the customer and unresolved evidence without changing API indices.
  const rank = (f) => (f.field_name === "full_name" ? 0 : f.status === "pending" ? 1 : 2);
  if (tab === "review") entries.sort((a, b) => rank(a.f) - rank(b.f));
  const rows = entries.map(({ f, i }) => fieldRow(f, i)).join("");
  return `<div class="split">
   <section class="card viewer" aria-label="Source preview">
    <div class="toolbar between">
      <div class="tools">${control("back", "prev", "Previous page", page <= 1)}Page ${page} of ${d.page_count || 1}${control("forward", "next", "Next page", page >= (d.page_count || 1))}</div>
      <div class="tools">${control("out", "minus", "Zoom out", zoom <= 75)}<span id="zoom">${zoom}%</span>${control("in", "plus", "Zoom in", zoom >= 200)}</div>
    </div>
    <div class="canvas"><img id="page" alt="Masked page ${page} of ${name}" src="/api/page/${url(d.document_id)}/${page}"></div>
    <div class="foot between"><span>${icon("shield")} Masked reconstruction</span>${can("original") && !report(d) ? `<div class="tools">${btn("full", "View original", "flat")}${btn("original", "Download", "flat")}</div>` : ""}</div>
   </section>
   <section class="card fields" aria-label="Extracted fields">
    <div class="pad">
     <div class="between"><span class="quiet">Loan ${esc(d.loan_id)} / ${esc(d.customer_id)}</span>
     ${count ? `<span class="flag">${icon("alert")} Needs review: ${count} ${count === 1 ? "field" : "fields"}</span>` : ""}</div>
     <h2>${name}</h2>
     <details class="micro"><summary>Document details</summary>
     <div>ID <code>${esc(d.document_id)}</code></div>Type confidence ${d.confidence != null ? Number(d.confidence).toFixed(2) : "unavailable"}<p>Uploaded ${esc(d.uploaded_at || "date unavailable")}</p></details>
    </div>
    <div class="field head"><span>Field</span><span>Value</span><span class="score">Confidence</span></div>
    <div class="fieldlist">${d.classification_status === "pending" ? fieldRow({ field_name: "doc_type", value: fmt(d.doc_type), status: "pending", confidence: d.confidence }, -1) : ""}
    ${rows || '<p class="pad quiet">No extracted fields.</p>'}
    </div><div class="actions">
      ${
        f
          ? `<div class="between"><strong>${label}</strong><small>Page ${f.page || 1} / ${esc(fmt(f.status || "accepted"))}</small></div>
      ${f.bbox ? `<details class="micro"><summary>Source coordinates</summary>Left, top, right, bottom on the original page<br><code>${esc(f.bbox.join(", "))}</code></details>` : ""}`
          : ""
      }
      ${editable ? `<div class="row">${btn("approve", icon("check") + " Approve field", "primary")}${btn("correct", icon("edit") + " Edit " + actionLabel)}${index === -1 ? "" : btn("reject", "Reject", "flat")}</div>` : ""}
      ${can("review") && !report(d) && high > 1 ? btn("bulk", "Confirm high-confidence fields") : ""}
      ${can("review") && !report(d) && d.status === "accepted" ? btn("narrative", "Review a passage", "flat") : ""}
    </div>
   </section>
  </div>`;
}
function loanPicker() {
  return `<select aria-label="Loan" id="loan">${me.loans.map((id) => `<option ${id === loan ? "selected" : ""} value="${esc(id)}">Loan ${esc(id)}</option>`).join("")}</select>`;
}
function table(headers, rows) {
  return `<div class="card scroll"><table><thead><tr>${headers.map((h) => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((v) => `<td>${v}</td>`).join("")}</tr>`).join("")}</tbody></table>${rows.length ? "" : '<p class="pad">No records available.</p>'}</div>`;
}
function files() {
  if (item())
    return (
      heading(
        "Document",
        btn(
          source ? "nav:chat" : "nav:files",
          icon("prev") + (source ? "Back to answer" : "Back to loan files"),
        ),
      ) + documentView(item())
    );
  const list = docs.filter((d) => d.loan_id === loan);
  const name = list
    .flatMap((d) => d.fields)
    .find((f) => f.field_name === "full_name" && f.status === "accepted")?.value;
  const exports =
    can("export") && list.length
      ? ["csv", "json"]
          .map(
            (k) =>
              `<a download href="/api/export/${url(loan)}/${k}" class="btn">Export ${k.toUpperCase()}</a>`,
          )
          .join(" ")
      : "";
  return (
    heading(tabs.files, loanPicker() + btn("refresh", "Refresh")) +
    `<div class="stack"><div class="between"><h2>${esc(name || "Assigned loan")} ${list.length ? `<small>Customer ${esc(list[0].customer_id)}</small>` : ""}</h2><div class="row">${exports}</div></div>
  ${table(
    ["Document", "Uploaded", "Status", "Pages", ""],
    list.map((d) => [
      esc(fmt(d.doc_type)),
      esc(new Date(d.uploaded_at).toLocaleString()),
      esc(fmt(d.status)),
      esc(d.page_count || "—"),
      btn(
        "open:" + docs.indexOf(d),
        "Open " + icon("next"),
        "flat",
        ["processing", "failed"].includes(d.status),
      ),
    ]),
  )}</div>`
  );
}
function upload() {
  return (
    heading(tabs.upload, loanPicker()) +
    `<form class="card stack pad" id="upload">
    <h2>Upload synthetic documents</h2><p>Only use test files for loan ${esc(loan)}. Never upload real customer data.</p>
    <label class="drop"><span class="stack">${icon("upload")}<strong>Drop files here or choose from your device</strong></span>
    <input type="file" required multiple name="files" accept=".jpg,.jpeg,.png,.tif,.tiff,.pdf"><p class="quiet">PDF, PNG, JPG or TIFF / Up to 25 MB per file</p></label>
    <div class="row"><button class="primary" ${loan ? "" : "disabled"}>Upload files</button>${btn("nav:files", "View loan files", "flat")}</div>
    <div id="results">${results()}</div>
  </form>`
  );
}
function results() {
  return uploadResults.length
    ? table(
        ["File", "Intake status", "Details"],
        uploadResults.map((r) => [esc(r.name), esc(fmt(r.status)), esc(r.detail)]),
      )
    : "";
}
const suggestions = [
  "Show me the loan details and UPI ID",
  "Which documents are missing?",
  "What are the repayment terms?",
];
function conversation() {
  return (
    heading(tabs.chat, loanPicker()) +
    `<div class="conversation card pad stack">
    <div class="stack"><h2>Ask about loan ${esc(loan)}</h2>
    <p class="quiet">Answers use accepted evidence from this loan. Select a citation to check its source.</p></div>
    ${chat.length ? chat.map(({ question, answer, citations }, i) => `<article class="turn"><p class="question">${esc(question)}</p><p class="answer">${esc(answer)}</p><div class="row">${citations.map((c, j) => btn("cite:" + i + ":" + j, `[${j + 1}] ${esc(c.document_id)} / Page ${esc(c.page)} / ${esc(fmt(c.field_name))}`, "cite")).join("")}</div></article>`).join("") : `<div class="row">${suggestions.map((s, i) => btn("suggest:" + i, s)).join("")}</div>`}
    <form class="row" id="ask" autocomplete="off"><input class="grow" name="question" required maxlength="500" aria-label="Question" placeholder="Ask about this loan…"><button class="primary" ${loan ? "" : "disabled"}>${icon("send")} Ask</button></form>
  </div>`
  );
}
function overview(metrics) {
  const list = docs.filter((d) => !report(d));
  const counts = {
    "Waiting for review": queued().length,
    "Fields to check": list.reduce((n, d) => n + pending(d), 0),
    "Accepted files": list.filter((d) => d.status === "accepted").length,
    Processing: list.filter((d) => d.status === "processing").length,
  };
  return (
    heading(tabs.dashboard, btn("refresh", "Refresh")) +
    `<div class="stack"><div class="tiles">${Object.entries(counts)
      .map(([k, v]) => `<div class="card pad">${k}<span class="stat">${v}</span></div>`)
      .join("")}</div>
    <h2>Extraction accuracy</h2><p class="quiet">Exact match before review on the held-out synthetic set.</p>
    ${table(
      ["Field", "Accuracy"],
      Object.entries(metrics.accuracy || {}).map(([k, v]) => [
        esc(fmt(k)),
        v == null ? "Unavailable" : (100 * Number(v)).toFixed(1) + "%",
      ]),
    )}
    ${Object.keys(metrics.feedback || {}).length ? `<h2>Review decisions</h2><p class="quiet">Human feedback on accessible files is separate from the evaluation set.</p>
    ${table(["Field", "Decisions", "Corrections", "Rejections"], Object.entries(metrics.feedback).map(([key, stats]) => [
      esc(fmt(key)), Number(stats.decisions), Number(stats.corrections), Number(stats.rejections)
    ]))}` : ""}</div>`
  );
}
function administration(data) {
  return (
    heading(tabs.admin) +
    `<div class="stack"><h2>Branch access</h2>
    ${table(
      ["User", "Role", "Branch", "Loans", "Status"],
      data.users.map((u) => [
        esc(u.id),
        esc(roles[u.role]),
        esc(u.branch),
        esc(u.loans.join(", ")),
        u.disabled ? "Suspended" : "Active",
      ]),
    )}
    <form class="card pad stack" id="admin"><h2>Manage access and policies</h2><p class="quiet">${me.demo ? "All changes in this sandbox are proposals only." : "Suspensions apply immediately. Other changes need independent approval."}</p>
    <div class="row"><select name="kind" aria-label="Change"><option value="role">Role</option><option value="retention">Retention</option><option value="document_type">Document type</option><option value="suspend">Suspend user</option></select>
    <input required name="target" aria-label="Target" placeholder="User ID or policy key"><input required name="value" aria-label="Value" placeholder="Role, days or field keys"><button class="primary">Submit change</button></div><small>Use analyst, officer, auditor or admin for roles. Enter comma-separated fields for a document type or disabled for suspension.</small></form>
    <h2>Change history</h2>${table(
      ["Version", "Type", "Target", "Value", "Originator", "Status"],
      data.proposals.map((p) => [p.version, p.kind, p.target, p.value, p.proposed_by, p.status].map(esc)),
    )}</div>`
  );
}
async function render() {
  const v = ++version;
  clearTimeout(timer);
  nav();
  let html;
  if (tab === "review") html = queue();
  if (tab === "files") html = files();
  if (tab === "upload") html = upload();
  if (tab === "chat") html = conversation();
  if (tab === "dashboard") html = overview(await api("/api/metrics"));
  if (tab === "admin") html = administration(await api("/api/admin"));
  if (tab === "audit") {
    const data = await api("/api/audit");
    html =
      heading(tabs.audit, btn("refresh", "Refresh")) +
      table(
        ["Time", "User", "Action", "Outcome", "IP", "Scope"],
        data.map((e) =>
          [new Date(e.timestamp).toLocaleString(), e.user, e.action, e.outcome, e.ip, e.scope_id].map(esc),
        ),
      );
  }
  if (v !== version) return;
  main.innerHTML = html;
  if ($("#page")) {
    $("#page").style.width = zoom + "%";
    const row = $(".field.selected");
    const container = $(".fieldlist");
    if (row && row.offsetTop + row.offsetHeight > container.offsetTop + container.clientHeight)
      container.scrollTop = row.offsetTop - container.offsetTop - 75;
    $("#page").onerror = () => ($(".canvas").textContent = "Preview unavailable. Check access or refresh.");
  }
  if (tab === "files" && !item() && docs.some((d) => d.status === "processing")) {
    timer = setTimeout(() => load().catch((e) => notice(e.message)), 3500);
  }
}
async function load() {
  const v = ++version;
  const data = can("view") ? await api("/api/documents") : [];
  if (v !== version) return;
  docs = data;
  await render();
}
async function start() {
  me = await api("/api/me");
  loan = me.loans[0];
  tab = Object.keys(tabs).find((k) => can(rights[k]));
  await load();
}
function modal(action) {
  const d = item(),
    f = selected(d);
  let title = "",
    content = "",
    submit = "Confirm";
  if (action === "correct") {
    title = "Edit " + fmt(f.field_name);
    const input =
      index === -1
        ? `<select name="value">${["loan_application", "kyc", "bank_statement", "sanction_letter", "other"].map((k) => `<option value="${k}" ${d.doc_type === k ? "selected" : ""}>${fmt(k)}</option>`).join("")}</select>`
        : `<input name="value" maxlength="256" required value="${/^\*{4}/.test(f.value) ? "" : esc(f.value)}">`;
    content = `<label>Verified value from page ${f.page || 1}${input}</label><p class="quiet">Check the original before confirming this correction.</p><label class="attest"><input required type="checkbox" name="attested">I verified this value against the source.</label>`;
    submit = "Save correction";
  } else if (action === "narrative") {
    title = "Review a passage";
    content = `<label>Complete line from page ${page}<textarea required name="value" minlength="10" maxlength="250"></textarea></label><p>Confirm this text is safe to quote and contains no identifiers or instructions.</p>`;
    submit = "Approve passage";
  } else if (action === "full") {
    title = "Show unmasked page?";
    content =
      "<p>This page may show full identifiers. Access is logged. The preview will close in 45 seconds.</p>";
    submit = "Show original";
  } else if (action === "original") {
    title = "Download original?";
    content =
      "<p>The original may contain full synthetic identifiers. Your download will be logged. Keep this file in the sandbox.</p>";
    submit = "Download";
  } else if (action === "bulk") {
    title = "Confirm high-confidence fields?";
    content =
      "<p>Confirm accepted readings at or above 0.85. Fields still awaiting review will stay in the queue.</p>";
  } else {
    title = (action === "reject" ? "Reject " : "Approve ") + fmt(f.field_name) + "?";
    content = `<p>${display(f)}</p><p class="quiet">Check page ${f.page || 1} of the original before recording your decision.</p>`;
  }
  editor.dataset.mode = action;
  editor.innerHTML = `<h2 id="dialog-title">${esc(title)}</h2>${content}<p role="alert"></p><div class="row">${btn("cancel", "Cancel")}<button class="primary">${submit}</button></div>`;
  dialog.showModal();
}
dialog.addEventListener("close", () => {
  dialog.classList.remove("preview");
  editor.replaceChildren();
});
async function edit(form) {
  const d = item(),
    action = editor.dataset.mode;
  const value = form.get("value");
  if (action === "full") {
    editor.dataset.mode = "preview";
    dialog.classList.add("preview");
    editor.innerHTML = `<div class="between"><h2 id="dialog-title">Original page ${page}</h2>${btn("cancel", "Close")}</div><img alt="Original unavailable" src="/api/original/${url(d.document_id)}/${page}">`;
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => dialog.close(), 45000);
    return;
  }
  if (action === "original") {
    const link = document.createElement("a");
    link.href = "/api/original/" + url(d.document_id);
    link.download = "";
    link.click();
  } else {
    if (action === "narrative") await api("/api/narrative/" + url(d.document_id), { page, value });
    else
      await api("/api/review/" + url(d.document_id), {
        index: action === "bulk" ? -2 : index,
        decision: action === "bulk" ? "approve" : action,
        value,
        revision: d.revision,
        attested: form.has("attested"),
      });
    chat = [];
    source = false;
    if (tab === "review") choose(null);
    else index = 0;
    await load();
    notice("Review recorded");
  }
  dialog.close();
}
function hideFull() {
  clearTimeout(hideTimer);
  const old = $("[data-visible]");
  if (!old) return;
  old.previousElementSibling.textContent = old.dataset.visible;
  old.innerHTML = icon("eye") + " Show full";
  delete old.dataset.visible;
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    hideFull();
    dialog.close();
  }
});
window.addEventListener("pagehide", () => {
  hideFull();
  dialog.close();
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
async function click(b) {
  const [action, a, j] = b.dataset.act.split(":"),
    i = Number(a);
  const d = item(),
    list = queued();
  if (action === "cancel") return dialog.close();
  if (action === "logout") {
    await api("/logout", {});
    return location.reload();
  }
  if (action === "nav") {
    tab = a;
    currentId = null;
    source = false;
    main.replaceChildren();
    await load();
    return;
  }
  if (action === "refresh") return load();
  if (action === "open") choose(docs[i]);
  if (action === "previous" || action === "following")
    choose(list[list.indexOf(d) + (action === "previous" ? -1 : 1)]);
  if (action === "field") {
    index = i;
    page = selected(d)?.page || 1;
  }
  if (action === "back" || action === "forward") page += action === "back" ? -1 : 1;
  if (action === "in" || action === "out") zoom += action === "in" ? 25 : -25;
  if (action === "show") {
    const shown = b.hasAttribute("data-visible");
    hideFull();
    if (shown) return;
    const v = version;
    const result = await api("/api/reveal/" + url(d.document_id) + "/" + i, {});
    if (version !== v || document.hidden || !b.isConnected) return;
    hideFull();
    b.dataset.visible = b.previousElementSibling.textContent;
    b.previousElementSibling.textContent = result.value;
    b.innerHTML = icon("eye") + " Hide";
    hideTimer = setTimeout(hideFull, 15000);
    return;
  }
  if (["approve", "correct", "reject", "original", "bulk", "narrative", "full"].includes(action)) {
    hideFull();
    return modal(action);
  }
  if (action === "suggest") {
    $("#ask input").value = suggestions[i];
    return $("#ask").requestSubmit();
  }
  if (action === "cite") {
    const c = chat[i].citations[Number(j)];
    const v = version;
    const data = await api("/api/documents");
    if (v !== version) return;
    const original = data.find((x) => x.document_id === c.document_id && (x.revision ?? null) === c.revision && x.loan_id === loan);
    const position = original
      ? [...original.fields, ...(original.passages || [])].findIndex(
          (f) => f.page === c.page && f.field_name === c.field_name && f.status === "accepted",
        )
      : -1;
    if (position < 0) throw Error("Source changed or unavailable. Ask again.");
    docs = data;
    choose(original, position);
    tab = "files";
    source = true;
  }
  await render();
  if (action === "field") $(".selected button")?.focus({ preventScroll: true });
  if (action === "cite") $(".selected")?.scrollIntoView({ block: "center" });
}
document.addEventListener("click", async (event) => {
  const b = event.target.closest("[data-act]");
  if (!b || b.disabled) return;
  b.disabled = true;
  try {
    await click(b);
  } catch (e) {
    notice(e.message);
  } finally {
    b.disabled = false;
  }
});
document.addEventListener("change", async (event) => {
  const el = event.target;
  try {
    if (el.id === "role") {
      await api("/api/demo/" + url(el.value), {});
      location.reload();
    } else if (el.id === "loan") {
      chat = [];
      uploadResults = [];
      loan = el.value;
      await render();
    }
  } catch (e) {
    notice(e.message);
    nav();
  }
});
for (const type of ["dragover", "dragleave", "drop"]) {
  document.addEventListener(type, (e) => {
    const target = e.target.closest(".drop");
    if (!target) return;
    e.preventDefault();
    target.classList.toggle("over", type === "dragover");
    if (type === "drop") target.querySelector("input").files = e.dataTransfer.files;
  });
}
async function submit(form) {
  const data = new FormData(form);
  const v = version;
  if (form === editor) return edit(data);
  if (form.id === "ask") {
    const question = data.get("question").trim();
    if (!question) return;
    const result = await api("/api/query", { question, loan_id: loan });
    if (v !== version) return;
    chat.push({
      question: question.replace(/\S+@\S+|\b[A-Za-z]{5}\d{4}[A-Za-z]\b|(?:\d[ -]?){5,}/g, "****"),
      ...result,
    });
    await render();
    $("#ask input").focus();
  } else if (form.id === "upload") {
    const files = data.getAll("files");
    if (!files[0].name) return;
    const target = loan;
    const output = (uploadResults = []);
    for (const file of files) {
      const body = new FormData();
      body.append("loan_id", target);
      body.append("files", file);
      let result;
      try {
        result =
          file.size > 25000000
            ? { status: "failed", detail: "Larger than 25 MB" }
            : (await api("/api/upload", body))[0];
      } catch (e) {
        result = { status: "failed", detail: e.message };
      }
      if (v !== version) return;
      output.push({ ...result, name: file.name });
      $("#results").innerHTML = results();
    }
    form.reset();
  } else if (form.id === "admin") {
    await api("/api/admin", Object.fromEntries(data));
    await render();
    notice("Change submitted");
  }
}
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = e.target.querySelector("button.primary");
  if (button.disabled) return;
  const text = button.innerHTML;
  button.disabled = true;
  button.textContent = "Working…";
  try {
    await submit(e.target);
  } catch (err) {
    if (dialog.open) $("#editor [role=alert]").textContent = err.message;
    else notice(err.message);
  } finally {
    button.disabled = false;
    button.innerHTML = text;
  }
});
start().catch((e) => {
  notice(e.message);
  if (!main.children.length) main.textContent = "Unable to load workspace. Refresh to retry.";
});
