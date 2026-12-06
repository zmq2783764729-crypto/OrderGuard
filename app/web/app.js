/* Same-origin UI. Business facts and confirmation authority remain on the server. */
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const STORAGE_KEY = "orderguard.ui.v1";
  const toolLabels = { get_order: "查询订单信息", get_logistics: "读取最新物流", get_case: "核实异常证据", list_cases: "查找异常记录", get_operation_policy: "读取运营政策", get_latest_plan: "读取处理计划" };
  const intentLabels = { QUERY_ORDER: "订单查询", QUERY_LOGISTICS: "物流追踪", EXPLAIN_CASE: "异常解释", INVESTIGATE_CASE: "处理建议", SET_PREFERENCE: "表达偏好", CLARIFY: "补充信息", OUT_OF_SCOPE: "业务范围说明" };
  const sourceLabels = { order: "订单", logistics: "物流事件", case: "异常 Case", policy: "运营政策", plan: "处理计划" };
  const actionLabels = { CREATE_OPERATION_TASK: "创建运营任务", SEND_CUSTOMER_NOTIFICATION: "通知客户", ESCALATE_TO_HUMAN: "转人工处理", NO_ACTION: "无需动作" };
  let cache = {};
  try { cache = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}"); } catch { /* Storage is optional. */ }
  if (!cache || typeof cache !== "object" || Array.isArray(cache)) cache = {};
  const state = { id: null, sessions: [], titles: cache.titles && typeof cache.titles === "object" ? cache.titles : {}, busy: false, latest: null, context: {}, pending: null, online: false, loadVersion: 0 };
  let toastTimer;

  function node(tag, className = "", text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = String(text);
    return element;
  }
  function icon(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", `#i-${name}`);
    svg.append(use);
    return svg;
  }
  function persist() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ activeId: state.id, titles: state.titles })); } catch { /* Private browsing may disable storage. */ }
  }
  function toast(message) {
    $("toast").textContent = message;
    $("toast").hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $("toast").hidden = true; }, 3000);
  }
  function showError(error) {
    $("request-error").querySelector("span").textContent = error.message || String(error);
    $("request-error").hidden = false;
  }
  function clearError() { $("request-error").hidden = true; }
  async function api(path, options = {}) {
    const { timeout = 20000, ...request } = options;
    let response;
    try {
      response = await fetch(`/api/v1${path}`, { ...request, headers: { "Content-Type": "application/json", ...request.headers }, signal: AbortSignal.timeout(timeout) });
    } catch (error) {
      if (error.name === "TimeoutError" || error.name === "AbortError") throw new Error("请求超时。结果可能已保存，请重新打开会话核对后再操作。");
      throw new Error("无法连接服务，请确认后端已启动，再点击顶部连接状态重试。");
    }
    const data = response.status === 204 ? null : await response.json().catch(() => null);
    if (!response.ok) {
      const detail = Array.isArray(data?.detail) ? data.detail.map((item) => item.msg).join("；") : data?.detail;
      const error = new Error(typeof detail === "string" ? detail : `请求未完成（${response.status}），请稍后重试。`);
      error.status = response.status;
      throw error;
    }
    return data;
  }
  function setBusy(busy, label = "") {
    state.busy = busy;
    ["new-chat", "restore-chat", "preferences-button", "copy-conversation", "delete-conversation", "message-input"].forEach((id) => { $(id).disabled = busy || (["copy-conversation", "delete-conversation"].includes(id) && !state.id); });
    document.querySelectorAll(".session-item, .quick-card, [data-follow], [data-order]").forEach((button) => { button.disabled = busy; });
    document.querySelectorAll(".confirmation-open").forEach((button) => { button.disabled = busy || button.dataset.expired === "true"; });
    $("thinking").hidden = !busy || !label;
    if (label) $("thinking-label").textContent = label;
    updateInput();
  }
  function updateInput() {
    $("send-button").disabled = state.busy || !$("message-input").value.trim();
    $("character-count").textContent = `${$("message-input").value.length} / 2000`;
  }
  function scrollToEnd() { requestAnimationFrame(() => { $("chat-scroll").scrollTop = $("chat-scroll").scrollHeight; }); }
  function closeDrawer() { $("sidebar").classList.remove("open"); $("drawer-scrim").classList.remove("open"); }
  function closeDialog(id) { $(id).close(); }
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); toast("已复制"); }
    catch { toast("浏览器未允许复制，可选中文本后手动复制。"); }
  }
  function copyButton(text, label = "复制") {
    const button = node("button", "icon-button");
    button.type = "button";
    button.title = label;
    button.setAttribute("aria-label", label);
    button.append(icon("copy"));
    button.addEventListener("click", () => copy(text));
    return button;
  }
  function appendInline(parent, text) {
    for (const part of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)) {
      if (part.startsWith("**") && part.endsWith("**")) parent.append(node("strong", "", part.slice(2, -2)));
      else if (part.startsWith("`") && part.endsWith("`")) parent.append(node("code", "", part.slice(1, -1)));
      else parent.append(document.createTextNode(part));
    }
  }
  function formattedText(text) {
    const fragment = document.createDocumentFragment();
    let paragraph = null, list = null, code = null;
    for (const line of String(text || "").split("\n")) {
      if (line.trim().startsWith("```")) {
        if (code) code = null;
        else { const pre = node("pre"); code = node("code"); pre.append(code); fragment.append(pre); }
        paragraph = null; list = null; continue;
      }
      if (code) { code.append(document.createTextNode(line + "\n")); continue; }
      if (!line.trim()) { paragraph = null; list = null; continue; }
      const item = line.match(/^\s*(?:[-*]|\d+[.)、])\s+(.+)$/);
      if (item) {
        if (!list) { list = node("ul"); fragment.append(list); }
        const li = node("li"); appendInline(li, item[1]); list.append(li); paragraph = null;
      } else {
        list = null;
        if (!paragraph) { paragraph = node("p"); fragment.append(paragraph); }
        else paragraph.append(document.createElement("br"));
        appendInline(paragraph, line.replace(/^#{1,4}\s+/, ""));
      }
    }
    return fragment;
  }
  function planCard(plan, saved = false) {
    const outer = node("section", "plan-card");
    outer.append(node("h3", "", saved ? "处理建议已保存" : "已有处理建议"));
    outer.append(node("span", "plan-badge", `版本 ${plan.version ?? "—"}`));
    outer.append(node("span", "plan-badge", plan.is_valid ? "通过业务校验" : "需核对业务校验"));
    const content = plan.content || plan.plan || {};
    if (content.diagnosis) outer.append(node("p", "", content.diagnosis));
    if (Array.isArray(content.actions) && content.actions.length) {
      const list = node("ul");
      for (const action of content.actions) list.append(node("li", "", `${actionLabels[action.action_type] || action.action_type}：${action.reason || "请查看计划依据"}`));
      outer.append(list);
    }
    if (Array.isArray(plan.validation_errors) && plan.validation_errors.length) outer.append(node("p", "plan-errors", plan.validation_errors.join("；")));
    outer.append(node("p", "confirmation-note", plan.requires_approval ? "该计划仍需人工审批，尚未执行。" : "已保存计划，本页面不会直接执行处置动作。"));
    if (plan.plan_id || plan.id) outer.append(node("code", "", plan.plan_id || plan.id));
    return outer;
  }
  function invalidateConfirmations() {
    state.pending = null;
    document.querySelectorAll(".confirmation-open").forEach((button) => { button.dataset.expired = "true"; button.disabled = true; button.textContent = "请以最新请求为准"; });
  }
  function renderMessage(role, content, response = null, plan = null) {
    $("welcome").hidden = true;
    const article = node("article", `message ${role} ${response?.reply_type || ""}`);
    if (role !== "user") { const avatar = node("span", "assistant-avatar"); avatar.append(icon("shield")); article.append(avatar); }
    const main = node("div", "message-main");
    if (role !== "user") {
      const label = node("div", "message-label"); label.append(node("strong", "", "OrderGuard"));
      if (response) label.append(node("span", "", intentLabels[response.intent] || "运营助手"));
      main.append(label);
    }
    const bubble = node("div", "message-bubble");
    let existing = null;
    if (role !== "user" && content.startsWith("已有处理计划，未重新生成：\n")) {
      try { existing = JSON.parse(content.slice(content.indexOf("\n") + 1)); } catch { /* Display safely as text. */ }
    }
    if (plan) bubble.append(planCard(plan, true));
    else if (existing) bubble.append(planCard(existing));
    else if (role === "user") bubble.textContent = content;
    else bubble.append(formattedText(content));
    if (response?.requires_confirmation && response.confirmation_token && response.target?.case_id) {
      const card = node("section", "confirmation-card");
      card.append(node("h3", "", "需要你的确认"), node("p", "", `为 ${response.target.order_no} 生成处理建议。确认有效期为 5 分钟。`));
      const button = node("button", "button primary confirmation-open", "核对对象并确认");
      button.type = "button";
      button.addEventListener("click", () => openInvestigation(response));
      card.append(button); bubble.append(card);
    }
    main.append(bubble);
    if (role !== "user") {
      const footer = node("div", "message-footer");
      for (const source of (response?.sources || []).slice(0, 5)) {
        const chip = node("button", "source-chip");
        chip.type = "button"; chip.append(icon("file"), document.createTextNode(sourceLabels[source.type] || source.type));
        chip.title = source.id;
        chip.addEventListener("click", () => { renderSources(response.sources); $("context-panel").classList.add("open"); });
        footer.append(chip);
      }
      const copyText = copyButton(content, "复制这条回答"); copyText.classList.add("copy-message"); footer.append(copyText); main.append(footer);
    }
    article.append(main); $("messages").append(article);
    return article;
  }
  function renderSources(sources = []) {
    $("source-count").textContent = sources.length;
    const target = $("source-list"); target.replaceChildren();
    if (!sources.length) {
      const empty = node("div", "sources-empty"); empty.append(icon("file"), node("p", "", "让每个结论都有出处"), node("small", "", "本轮尚无可展示的业务来源。")); target.append(empty); return;
    }
    for (const source of sources) {
      const row = node("div", "source-item"), text = node("div");
      row.append(icon(source.type === "order" ? "box" : source.type === "logistics" ? "truck" : "file"));
      text.append(node("strong", "", sourceLabels[source.type] || source.type), node("code", "", source.id));
      row.append(text, copyButton(source.id, "复制来源编号")); target.append(row);
    }
  }
  function renderActivity(items = []) {
    $("activity-count").textContent = items.length;
    const target = $("activity-list"); target.replaceChildren();
    if (!items.length) { target.append(node("p", "muted-empty", state.latest ? "本轮暂无可展示的查询记录。" : "查询发生后，在这里查看执行记录。")); return; }
    for (const item of items) {
      const row = node("div", "activity-item"), symbol = node("span", "activity-symbol"), text = node("div");
      symbol.append(icon(item.status === "success" ? "check" : "info"));
      text.append(node("strong", "", toolLabels[item.tool] || item.tool), node("code", "", item.tool));
      row.append(symbol, text, node("span", `activity-status ${item.status}`, { success: "已完成", not_found: "未找到", error: "失败" }[item.status] || "已结束")); target.append(row);
    }
  }
  function renderContext() {
    const target = $("order-context"), order = state.context.active_order_no;
    target.replaceChildren(); target.classList.toggle("selected", Boolean(order));
    if (!order) {
      const symbol = node("div", "context-empty-icon"); symbol.append(icon("box"));
      target.append(symbol, node("strong", "", "还没有选择订单"), node("p", "", "提供订单号后，这里会显示当前会话关联的业务对象。"));
    } else {
      const label = node("div", "object-label"); label.append(icon("shield"), document.createTextNode("已核验的会话对象"));
      const number = node("div", "object-copy"); number.append(node("strong", "object-number", order), copyButton(order, "复制订单号"));
      target.append(label, number);
      const meta = node("div", "object-meta"); meta.append(node("label", "", "关联 Case"));
      if (state.context.active_case_id) meta.append(node("code", "", state.context.active_case_id), copyButton(state.context.active_case_id, "复制 Case 编号"));
      else meta.append(node("p", "", "尚未选择具体异常记录"));
      target.append(meta);
    }
    $("composer-context").classList.toggle("has-order", Boolean(order));
    $("composer-context").querySelector("span").textContent = order ? `当前订单 ${order}` : "开始一段新的业务对话";
    $("follow-ups").hidden = !order;
    renderSources(state.latest?.sources || []);
  }
  function renderSessions() {
    const target = $("session-list"), query = $("session-search").value.trim().toLowerCase(); target.replaceChildren();
    $("session-count").textContent = state.sessions.length;
    let rows = state.sessions;
    if (query) rows = rows.filter((session) => `${state.titles[session.conversation_id] || "新会话"} ${session.conversation_id}`.toLowerCase().includes(query));
    if (!rows.length) { target.append(node("p", "sidebar-empty", query ? "没有匹配的会话" : "还没有会话。可以直接提问，或点击上方新建会话。")); return; }
    for (const session of rows) {
      const id = session.conversation_id, button = node("button", `session-item ${id === state.id ? "active" : ""}`), text = node("div");
      button.type = "button"; button.disabled = state.busy; button.title = state.titles[id] || id;
      if (id === state.id) button.setAttribute("aria-current", "true");
      button.append(icon("chat")); text.append(node("strong", "", state.titles[id] || "新会话"));
      const date = session.updated_at ? new Date(session.updated_at) : null;
      text.append(node("small", "", date && !Number.isNaN(date.valueOf()) ? `${date.toLocaleDateString("zh-CN", { month: "short", day: "numeric" })} · ${id.slice(-6)}` : `会话 ${id.slice(-6)}`));
      button.append(text); button.addEventListener("click", () => openSession(id)); target.append(button);
    }
  }
  async function refreshSessions() {
    const result = await api("/conversations"); state.sessions = result.conversations || [];
    if (state.id && !state.sessions.some((item) => item.conversation_id === state.id)) state.sessions.unshift({ conversation_id: state.id });
    renderSessions();
  }
  function applySnapshot(snapshot, renderHistory = true) {
    state.context = snapshot;
    const visible = snapshot.messages || [], last = visible[visible.length - 1];
    state.latest = last?.role === "assistant" && snapshot.latest_response?.answer === last.content ? snapshot.latest_response : null;
    if (renderHistory) {
      $("messages").replaceChildren();
      $("welcome").hidden = visible.length > 0;
      for (let index = 0; index < visible.length; index++) renderMessage(visible[index].role, visible[index].content, index === visible.length - 1 ? state.latest : visible[index].response);
      const firstUser = visible.find((message) => message.role === "user");
      if (firstUser && !state.titles[state.id]) state.titles[state.id] = firstUser.content.slice(0, 24);
    }
    $("summary-notice").hidden = !snapshot.summary;
    renderContext(); renderActivity(snapshot.activity || []); renderSessions(); persist();
  }
  async function openSession(id) {
    if (state.busy) return;
    const version = ++state.loadVersion;
    setBusy(true); clearError(); closeDrawer();
    try {
      const snapshot = await api(`/conversations/${encodeURIComponent(id)}`);
      if (version !== state.loadVersion) return;
      state.id = id; state.pending = null; $("request-duration").hidden = true;
      applySnapshot(snapshot); await refreshSessions(); scrollToEnd();
    } catch (error) {
      if (error.status === 404 && state.id === id) { state.id = null; persist(); }
      showError(error);
    } finally { if (version === state.loadVersion) setBusy(false); }
  }
  async function newSession() {
    if (state.busy) return;
    setBusy(true); clearError(); closeDrawer();
    try {
      const result = await api("/conversations", { method: "POST" });
      state.id = result.conversation_id; state.latest = null; state.context = {}; state.pending = null;
      $("messages").replaceChildren(); $("welcome").hidden = false; $("summary-notice").hidden = true; $("request-duration").hidden = true;
      $("chat-scroll").scrollTop = 0;
      renderContext(); renderActivity(); persist(); await refreshSessions();
    } catch (error) { showError(error); }
    finally { setBusy(false); $("message-input").focus(); }
  }
  async function send(message) {
    const text = message.trim(); if (!text || state.busy) return;
    if (text.length > 2000) { showError(new Error("问题最长为 2000 字，请分次提问。")); return; }
    clearError(); invalidateConfirmations(); setBusy(true, "正在查询并整理业务信息");
    state.latest = null; renderSources(); renderActivity(); $("request-duration").hidden = true;
    const started = performance.now();
    try {
      if (!state.id) { const created = await api("/conversations", { method: "POST" }); state.id = created.conversation_id; }
      const id = state.id;
      if (!state.titles[id]) state.titles[id] = text.slice(0, 24);
      $("message-input").value = ""; updateInput(); renderMessage("user", text); renderSessions(); scrollToEnd(); persist();
      const response = await api(`/conversations/${encodeURIComponent(id)}/messages`, { method: "POST", body: JSON.stringify({ message: text }), timeout: 180000 });
      state.latest = response; renderMessage("assistant", response.answer, response);
      $("request-duration").textContent = `本轮请求耗时 ${((performance.now() - started) / 1000).toFixed(1)} 秒`; $("request-duration").hidden = false;
      try { const snapshot = await api(`/conversations/${encodeURIComponent(id)}`); applySnapshot(snapshot, false); await refreshSessions(); }
      catch (error) { renderContext(); showError(new Error(`回答已返回，但会话状态刷新失败：${error.message}`)); }
    } catch (error) {
      showError(error); $("message-input").value = text;
      if (error.status === 404) { state.id = null; persist(); }
    } finally { setBusy(false); scrollToEnd(); $("message-input").focus(); }
  }
  function openInvestigation(response) {
    if (state.busy || !state.latest?.requires_confirmation || response.confirmation_token !== state.latest.confirmation_token || response.target?.case_id !== state.context.active_case_id) { toast("当前对象或请求已变化，请重新提出生成建议的请求。"); return; }
    state.pending = { response, conversationId: state.id };
    const target = $("investigation-target"); target.replaceChildren(node("strong", "", response.target.order_no), node("p", "", "异常 Case"), node("code", "", response.target.case_id));
    $("investigation-dialog").showModal();
  }
  async function confirmInvestigation() {
    const pending = state.pending;
    if (!pending || state.busy || state.id !== pending.conversationId || state.latest?.confirmation_token !== pending.response.confirmation_token) return;
    closeDialog("investigation-dialog"); setBusy(true, "正在调查并生成处理建议"); clearError();
    const started = performance.now(); $("request-duration").hidden = true;
    try {
      const result = await api(`/cases/${encodeURIComponent(pending.response.target.case_id)}/investigate`, { method: "POST", timeout: 150000, body: JSON.stringify({ conversation_id: pending.conversationId, confirmation_token: pending.response.confirmation_token, confirmed: true }) });
      $("request-duration").textContent = `调查请求耗时 ${((performance.now() - started) / 1000).toFixed(1)} 秒`; $("request-duration").hidden = false;
      invalidateConfirmations(); renderMessage("assistant", result.plan?.diagnosis || "处理建议已保存。", null, result);
      const snapshot = await api(`/conversations/${encodeURIComponent(state.id)}`); applySnapshot(snapshot, false);
      toast("处理建议已保存");
    } catch (error) { invalidateConfirmations(); showError(error); }
    finally { setBusy(false); scrollToEnd(); }
  }
  async function deleteSession() {
    if (!state.id || state.busy) return;
    const id = state.id; closeDialog("delete-dialog"); setBusy(true); clearError();
    try {
      await api(`/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
      delete state.titles[id]; state.id = null; state.context = {}; state.latest = null; state.pending = null; persist();
      $("messages").replaceChildren(); $("welcome").hidden = false; $("summary-notice").hidden = true; $("request-duration").hidden = true;
      $("chat-scroll").scrollTop = 0;
      renderContext(); renderActivity(); await refreshSessions(); toast("会话已删除，业务记录保留");
    } catch (error) { showError(error); }
    finally { setBusy(false); }
  }
  async function loadPreferences() {
    const value = await api("/me/preferences"), style = value.response_style || "default";
    const radio = document.querySelector(`input[name="response-style"][value="${["concise", "detailed"].includes(style) ? style : "default"}"]`);
    radio.checked = true; $("preference-label").textContent = { concise: "简洁", detailed: "详细", default: "默认" }[style] || "默认";
  }
  async function savePreferences() {
    const selected = document.querySelector('input[name="response-style"]:checked').value;
    $("save-preferences").disabled = true;
    try {
      await api("/me/preferences", selected === "default" ? { method: "DELETE" } : { method: "PUT", body: JSON.stringify({ response_style: selected }) });
      await loadPreferences(); closeDialog("preferences-dialog"); toast("回答偏好已更新");
    } catch (error) { showError(error); }
    finally { $("save-preferences").disabled = false; }
  }
  async function checkConnection() {
    $("connection-label").textContent = "连接中";
    try {
      const status = await api("/assistant/status"); state.online = true;
      $("connection").className = "connection online"; $("connection-label").textContent = "服务已连接";
      $("clock-label").textContent = status.demo_clock ? "演示时钟 · UTC" : "业务查询时间 · UTC";
      const date = new Date(status.current_time);
      $("clock-value").textContent = Number.isNaN(date.valueOf()) ? "时间暂不可用" : date.toISOString().replace("T", " ").slice(0, 16);
    } catch (error) { state.online = false; $("connection").className = "connection offline"; $("connection-label").textContent = "连接失败"; throw error; }
  }
  $("message-form").addEventListener("submit", (event) => { event.preventDefault(); send($("message-input").value); });
  $("message-input").addEventListener("input", updateInput);
  $("message-input").addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !state.busy) { event.preventDefault(); send($("message-input").value); } });
  $("new-chat").addEventListener("click", newSession);
  $("session-search").addEventListener("input", renderSessions);
  $("copy-conversation").addEventListener("click", () => state.id && copy(state.id));
  $("delete-conversation").addEventListener("click", () => state.id && $("delete-dialog").showModal());
  $("confirm-delete").addEventListener("click", deleteSession);
  $("dismiss-error").addEventListener("click", clearError);
  $("restore-chat").addEventListener("click", () => { $("restore-error").textContent = ""; $("restore-dialog").showModal(); $("restore-id").focus(); });
  $("restore-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const id = $("restore-id").value.trim();
    if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) { $("restore-error").textContent = "请填写完整的会话 UUID。"; return; }
    closeDialog("restore-dialog"); await openSession(id.toLowerCase());
  });
  $("preferences-button").addEventListener("click", async () => { try { await loadPreferences(); $("preferences-dialog").showModal(); } catch (error) { showError(error); } });
  $("save-preferences").addEventListener("click", savePreferences);
  $("confirm-investigation").addEventListener("click", confirmInvestigation);
  $("connection").addEventListener("click", async () => { clearError(); try { await checkConnection(); await refreshSessions(); await loadPreferences(); if (state.id && !state.busy) await openSession(state.id); } catch (error) { showError(error); } });
  $("menu-button").addEventListener("click", () => { $("sidebar").classList.add("open"); $("drawer-scrim").classList.add("open"); });
  $("drawer-scrim").addEventListener("click", closeDrawer);
  $("context-button").addEventListener("click", () => $("context-panel").classList.toggle("open"));
  $("close-context").addEventListener("click", () => $("context-panel").classList.remove("open"));
  document.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", () => closeDialog(button.dataset.close)));
  document.querySelectorAll("[data-prompt]").forEach((button) => button.addEventListener("click", () => send(button.dataset.prompt)));
  document.querySelectorAll("[data-follow]").forEach((button) => button.addEventListener("click", () => send(button.dataset.follow)));
  document.querySelectorAll("[data-order]").forEach((button) => button.addEventListener("click", () => { $("message-input").value = `查一下 ${button.dataset.order} 的订单状态`; updateInput(); $("message-input").focus(); }));
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") { closeDrawer(); $("context-panel").classList.remove("open"); } });

  async function initialize() {
    try {
      await checkConnection(); await Promise.all([refreshSessions(), loadPreferences()]);
      if (typeof cache.activeId === "string" && /^[0-9a-f-]{36}$/i.test(cache.activeId)) await openSession(cache.activeId);
    } catch (error) { showError(error); }
    updateInput();
  }
  initialize();
})();
