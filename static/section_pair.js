"use strict";
/* NotchFolio dual-axis Section pair panel.
 * Drives /api/workspaces/<id>/section-order/* and /api/section-orders/<id>/*.
 * The numerical protocol lives in notchfolio.dual_scale; this file only
 * collects the JSON observation spec and renders the persisted decision.
 */
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "—")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");

  async function api(path, options) {
    const response = await fetch(path, options || {});
    let data = null;
    try { data = await response.json(); } catch { /* non-json */ }
    if (!response.ok) throw new Error(data?.error || `Request failed (${response.status})`);
    return data;
  }
  const jsonBody = body => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  function note(message, error = false) {
    const node = $("sp-status");
    if (!node) return;
    node.textContent = message || "";
    node.classList.toggle("error", !!error);
  }

  function cell(value) {
    if (value === null || value === undefined || value === "") return "—";
    if (typeof value === "boolean") return value ? "yes" : "no";
    if (typeof value === "object") {
      const text = JSON.stringify(value);
      return text.length > 90 ? text.slice(0, 87) + "…" : text;
    }
    return String(value);
  }

  function table(rows, preferred) {
    if (!Array.isArray(rows) || !rows.length || typeof rows[0] !== "object" || Array.isArray(rows[0])) return "";
    let columns = preferred && preferred.length ? preferred : [];
    for (const row of rows.slice(0, 200)) {
      for (const key of Object.keys(row)) if (!columns.includes(key)) columns.push(key);
    }
    columns = columns.filter(key => !key.startsWith("_"));
    const head = columns.map(key => `<th>${esc(key.replaceAll("_", " "))}</th>`).join("");
    const body = rows.slice(0, 80).map(row =>
      "<tr>" + columns.map(key => `<td>${esc(cell(row[key]))}</td>`).join("") + "</tr>").join("");
    return `<div class="sp-table-scroll"><table class="sp-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  }

  function statusBadge(status) {
    const map = {
      assignment_committed: ["committed", "已派量承诺"],
      verified_signed: ["verified", "回尺核验通过 · 已签"],
      verified_range_only: ["verified", "回尺支持原换算 · 仅列范围"],
      contradiction: ["bad", "矛盾 · 不出单"],
      incomplete_evidence: ["bad", "证据不全"],
      awaiting_original_observations: ["wait", "待原图与点读"],
      awaiting_supplement: ["wait", "缺端 · 待补"],
      wrong_positions: ["bad", "非派量原位 · 拒收"],
      return_incompatible: ["bad", "回尺不支持原换算"],
      no_eligible_clamp: ["bad", "无合格夹尺对"],
      no_assignment: ["bad", "无派量记录"],
      scale_ready_no_targets: ["wait", "换算可行 · 无目标"],
    };
    const [cls, text] = map[status] || ["wait", status || "—"];
    return `<span class="sp-badge ${cls}">${esc(text)}</span>`;
  }

  function chosenCard(report) {
    const a = report.assignment || {};
    const chosen = a.chosen;
    if (!chosen) {
      return `<div class="sp-card-note"><strong>未选出夹尺对：</strong>${esc(a.reason || report.decision?.reason || "—")}</div>`;
    }
    const promise = (a.promise || []).map(axis =>
      `<span class="sp-chip">${axis === "horizontal" ? "横向 H" : "竖向 V"}</span>`).join("");
    return `<div class="sp-chosen">
      <div class="sp-chosen-head"><strong>实派夹尺对：${esc(chosen.candidate_id)} · ${esc(chosen.label)}</strong>${promise}</div>
      <div class="sp-grid2">
        <div><small>原位端点 (px)</small><code>${esc(JSON.stringify(chosen.points))}</code></div>
        <div><small>夹尺像素长度 / 回尺可能区间</small><code>${esc(chosen.clamp_pixel_length)} px · ${esc(JSON.stringify(chosen.possible_return_length_mm))} mm</code></div>
      </div>
      <p class="sp-instruction">${esc(chosen.instruction)}</p>
      <p class="sp-reason">${esc(a.reason)}</p>
    </div>`;
  }

  function renderAnalysis(report, target) {
    if (!report) { target.innerHTML = ""; return; }
    const tables = [
      ["ruler_rows", "斜尺约束"],
      ["target_rows", "孔距可能区间与闸门"],
      ["candidate_rows", "黑色原位候选评估"],
      ["commitment_rows", "承诺与缺口"],
      ["pair_compatibility", "两两换算相容性"],
      ["excluded_rulers", "未采用斜尺"],
    ];
    let html = `<div class="sp-report-head">${statusBadge(report.status)}
      <span class="sp-title">${esc(report.title || "")}</span></div>`;
    if (report.contradiction) {
      html += `<div class="sp-contradiction"><strong>保留矛盾，不出单：</strong>${esc(report.contradiction.message)}
        <br>最小冲突斜尺：${esc((report.contradiction.minimal_conflicting_rulers || []).join(", "))}</div>`;
    }
    if (report.feasible_pairs && report.feasible_pairs.retained) {
      const fp = report.feasible_pairs;
      html += `<div class="sp-pairs"><strong>留住的同一对换算：</strong>
        sx ∈ ${esc(JSON.stringify(fp.sx_range_mm_per_px))} mm/px，
        sy ∈ ${esc(JSON.stringify(fp.sy_range_mm_per_px))} mm/px
        （联合多边形 ${(fp.polygon_uv || []).length} 个顶点，采样对 ${fp.pair_count_sampled} 个；
        两个区间是边缘极值，不是可独立组合的范围）。</div>`;
    }
    html += chosenCard(report);
    for (const [key, heading] of tables) {
      const rows = report[key];
      if (Array.isArray(rows) && rows.length) {
        html += `<details class="sp-block" open><summary>${esc(heading)} · ${rows.length}</summary>${table(rows)}</details>`;
      }
    }
    if (report.decision?.reason) html += `<p class="sp-decision-reason">${esc(report.decision.reason)}</p>`;
    target.innerHTML = html;
  }

  // ---------------------------------------------------------------- survey
  async function loadSurveys(preferId) {
    const data = await api("/api/workspaces");
    const select = $("sp-survey");
    const header = $("survey-select");
    const current = preferId || select.value || header?.value || "";
    select.replaceChildren(...data.workspaces.map(w => {
      const opt = document.createElement("option");
      opt.value = w.id; opt.textContent = `${w.title} (${w.id.slice(0, 8)})`;
      return opt;
    }));
    if (data.workspaces.some(w => w.id === current)) select.value = current;
    if (header && header.value !== select.value && data.workspaces.some(w => w.id === select.value)) {
      header.value = select.value;
    }
    await loadCaptures();
    await loadOrders();
  }

  async function loadCaptures() {
    const wid = $("sp-survey").value;
    const select = $("sp-capture");
    select.replaceChildren();
    if (!wid) { select.add(new Option("Choose a survey first", "")); return; }
    const data = await api(`/api/workspaces/${wid}`);
    select.add(new Option("No capture (order record / analysis only)", ""));
    for (const c of data.captures) {
      select.add(new Option(`${c.measurement.name} · ${c.width}×${c.height} · ${c.measurement.mm_per_pixel} mm/px`, c.id));
    }
    const last = JSON.parse(localStorage.getItem("notchfolio-last") || "{}");
    if (last.capture && data.captures.some(c => c.id === last.capture)) select.value = last.capture;
    $("sp-context-note").textContent = `${data.captures.length} capture(s) in survey`;
  }

  async function loadOrders() {
    const wid = $("sp-survey").value;
    const box = $("sp-orders");
    if (!wid) { box.innerHTML = ""; return; }
    const data = await api(`/api/workspaces/${wid}/section-orders`);
    if (!data.orders.length) { box.innerHTML = `<p class="sp-hint">No section pair order saved in this survey yet.</p>`; return; }
    box.replaceChildren(...data.orders.map(order => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sp-order-button";
      btn.dataset.id = order.id;
      btn.innerHTML = `${esc(order.title || order.code || order.id.slice(0, 8))} ${statusBadge(order.phase)}
        <small>${esc(order.code || order.id.slice(0, 8))} · ${esc((order.created_at || "").replace("T", " ").slice(0, 16))}</small>`;
      btn.addEventListener("click", () => openOrder(order.id).catch(err => note(err.message, true)));
      return btn;
    }));
  }

  // ------------------------------------------------------------- order detail
  function returnForm(order) {
    const chosenId = order.analysis?.assignment?.chosen_candidate_id;
    if (!chosenId) {
      const inputs = order.analysis?.required_inputs || order.analysis?.decision?.reason;
      if (Array.isArray(inputs)) {
        return `<div class="sp-missing"><strong>尚缺原证，待补：</strong><ul>${inputs.map(i => `<li>${esc(i)}</li>`).join("")}</ul></div>`;
      }
      return "";
    }
    const existing = order.return_input || {};
    const w0 = existing.end_witness?.["0"] ?? existing.end_witness?.[0] ?? false;
    const w1 = existing.end_witness?.["1"] ?? existing.end_witness?.[1] ?? false;
    return `<form id="sp-return-form" class="sp-return-form">
      <h3>3 · 外测回尺登记（只认派量原位 ${esc(chosenId)} 的两端）</h3>
      <div class="sp-return-grid">
        <label>工卡一口报数实长 (mm)<input id="sp-return-length" type="number" step="any" min="0.02" max="6000" required value="${esc(existing.length_mm ?? "")}"></label>
        <label class="sp-check"><input id="sp-witness-0" type="checkbox" ${w0 ? "checked" : ""}> 端 1 回照见证（${esc(JSON.stringify(order.analysis.assignment.chosen.points[0]))}）</label>
        <label class="sp-check"><input id="sp-witness-1" type="checkbox" ${w1 ? "checked" : ""}> 端 2 回照见证（${esc(JSON.stringify(order.analysis.assignment.chosen.points[1]))}）</label>
        <label>端 1 夹尺回照照片<input id="sp-return-photo-0" type="file" accept="image/*"></label>
        <label>端 2 夹尺回照照片<input id="sp-return-photo-1" type="file" accept="image/*"></label>
      </div>
      <div class="sp-actions"><button type="submit" class="primary">Verify return &amp; save</button></div>
      <p class="sp-hint">未勾两端回照 → 状态 awaiting_supplement，缺端待补且不进入换算；报其它原位或同长位置 → wrong_positions 拒收。</p>
    </form>`;
  }

  function renderReturnReport(report) {
    if (!report) return "";
    let html = `<div class="sp-return-report"><h3>回尺核验结果 ${statusBadge(report.status)}</h3>`;
    if (report.actual_ruler) {
      html += `<div class="sp-grid2">
        <div><small>实尺（一口报数）</small><code>${esc(report.actual_ruler.reported_length_mm)} mm</code></div>
        <div><small>派量原位</small><code>${esc(report.actual_ruler.candidate_id)} ${esc(JSON.stringify(report.actual_ruler.points))}</code></div></div>`;
    }
    if (Array.isArray(report.witness_rows)) {
      html += table(report.witness_rows.map(w => ({ end: w.end + 1, position: JSON.stringify(w.position), witnessed: w.witnessed, photo: w.return_photo ? JSON.stringify(w.return_photo) : null })),
        ["end", "position", "witnessed", "photo"]);
    }
    if (Array.isArray(report.axis_rows) && report.axis_rows.length) {
      html += table(report.axis_rows.map(a => ({
        target: a.target_id, axis: a.axis,
        credible_range_mm: JSON.stringify(a.credible_range_mm), width_mm: a.interval_width_mm,
        gate_mm: a.gate_mm, promised: a.promised, signed: a.fulfilled_signature ? JSON.stringify(a.signed) : null,
        note: a.note,
      })), ["target", "axis", "credible_range_mm", "width_mm", "gate_mm", "promised", "signed", "note"]);
    }
    if (Array.isArray(report.missing_evidence) && report.missing_evidence.length) {
      html += `<div class="sp-missing"><strong>缺证待补：</strong>${esc(report.missing_evidence.join("；"))}</div>`;
    }
    if (report.decision?.reason) html += `<p class="sp-decision-reason">${esc(report.decision.reason)}</p>`;
    return html + "</div>";
  }

  async function openOrder(orderId) {
    const data = await api(`/api/section-orders/${orderId}`);
    const order = data.order;
    const detail = $("sp-order-detail");
    detail.dataset.orderId = order.id;
    let html = `<article class="sp-order-detail">
      <div class="sp-order-head"><h3>${esc(order.title || order.code)}</h3>${statusBadge(order.phase)}
        <small>${esc(order.id.slice(0, 8))} · updated ${esc((order.updated_at || "").replace("T", " ").slice(0, 19))}${order.result_id ? ` · finding ${esc(order.result_id.slice(0, 8))}` : ""}</small></div>`;
    html += `<div id="sp-order-analysis"></div>`;
    if (order.return_report) html += `<div id="sp-order-return"></div>`;
    html += returnForm(order);
    html += `</article>`;
    detail.innerHTML = html;
    renderAnalysis(order.analysis, $("sp-order-analysis"));
    if (order.return_report) $("sp-order-return").innerHTML = renderReturnReport(order.return_report);
    const form = $("sp-return-form");
    if (form) form.addEventListener("submit", ev => submitReturn(ev, order.id));
    detail.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  async function submitReturn(event, orderId) {
    event.preventDefault();
    const length = Number($("sp-return-length").value);
    const endWitness = { "0": $("sp-witness-0").checked, "1": $("sp-witness-1").checked };
    const chosenId = $("sp-order-detail").querySelector(".sp-chosen-head strong")?.textContent?.match(/实派夹尺对：([^ ·]+)/)?.[1];
    const payload = { length_mm: length, candidate_id: chosenId || undefined, end_witness: endWitness, note: "Section pair panel return entry" };
    const form = new FormData();
    form.append("payload", JSON.stringify(payload));
    const f0 = $("sp-return-photo-0").files[0];
    const f1 = $("sp-return-photo-1").files[0];
    if (f0) form.append("end_0_photo", f0);
    if (f1) form.append("end_1_photo", f1);
    note("Submitting return verification…");
    try {
      const data = await api(`/api/section-orders/${orderId}/return`, { method: "POST", body: form });
      note(`Return recorded: ${data.order.phase}`);
      if (window.listFindings) await window.listFindings();
      await loadOrders();
      await openOrder(orderId);
    } catch (err) {
      note(err.message, true);
    }
  }

  // ---------------------------------------------------------------- actions
  function readSpec() {
    const text = $("sp-spec").value.trim();
    if (!text) throw new Error("Paste the order specification JSON first (or load the verified example).");
    let spec;
    try { spec = JSON.parse(text); } catch (err) { throw new Error(`Invalid JSON: ${err.message}`); }
    if (!spec || typeof spec !== "object" || Array.isArray(spec)) throw new Error("Specification must be a JSON object.");
    return spec;
  }

  async function evaluate() {
    const spec = readSpec();
    const captureId = $("sp-capture").value || null;
    note("Evaluating all feasible (sx, sy) pairs…");
    try {
      const data = await api(`/api/workspaces/${$("sp-survey").value}/section-order/analyze`,
        jsonBody({ spec, capture_id: captureId }));
      renderAnalysis(data.report, $("sp-analysis"));
      note(`Evaluation complete: ${data.report.status}`);
    } catch (err) { note(err.message, true); }
  }

  async function saveFinding() {
    const spec = readSpec();
    const captureId = $("sp-capture").value || null;
    note("Saving Section pair finding…");
    try {
      const data = await api(`/api/workspaces/${$("sp-survey").value}/section-order/save`,
        jsonBody({ spec, capture_id: captureId }));
      note(`Saved order ${data.order.id.slice(0, 8)}${data.finding ? ` and finding ${data.finding.id.slice(0, 8)}` : " (analysis record only: choose a capture to bind a Save-finding evidence record)"}.`);
      $("sp-spec").value = JSON.stringify(spec, null, 2);
      if (window.listFindings) await window.listFindings();
      await loadOrders();
      await openOrder(data.order.id);
    } catch (err) { note(err.message, true); }
  }

  // ------------------------------------------------------------------ tabs
  function showSectionTab() {
    for (const key of ["measure", "results", "exchange"]) {
      const panel = $(`${key}-panel`);
      if (panel) panel.hidden = true;
      const tab = $(`${key}-tab`);
      if (tab) tab.removeAttribute("aria-current");
    }
    $("section-panel").hidden = false;
    $("section-tab").setAttribute("aria-current", "page");
  }
  function hideSectionTab() {
    $("section-panel").hidden = true;
    $("section-tab").removeAttribute("aria-current");
  }

  // ------------------------------------------------------------------- boot
  document.addEventListener("DOMContentLoaded", () => {
    $("sp-analyze").addEventListener("click", () => evaluate().catch(err => note(err.message, true)));
    $("sp-save").addEventListener("click", () => saveFinding().catch(err => note(err.message, true)));
    $("sp-refresh").addEventListener("click", () => loadSurveys().catch(err => note(err.message, true)));
    $("sp-survey").addEventListener("change", async () => {
      const header = $("survey-select");
      if (header) { header.value = $("sp-survey").value; header.dispatchEvent(new Event("change")); }
      await loadCaptures();
      await loadOrders();
    });
    const headerSurvey = $("survey-select");
    if (headerSurvey) headerSurvey.addEventListener("change", () => {
      const sp = $("sp-survey");
      if (sp && sp.value !== headerSurvey.value && Array.from(sp.options).some(o => o.value === headerSurvey.value)) {
        sp.value = headerSurvey.value;
        loadCaptures().catch(() => {});
        loadOrders().catch(() => {});
      }
    });
    $("sp-example").addEventListener("click", async () => {
      try {
        const spec = await api("/assets/section-example.json");
        $("sp-spec").value = JSON.stringify(spec, null, 2);
        note("Verified synthetic example loaded (3 rulers, 2 targets, 4 clamp candidates incl. one old-end trap).");
      } catch (err) { note(err.message, true); }
    });
    $("section-tab").addEventListener("click", () => {
      showSectionTab();
      loadSurveys().catch(err => note(err.message, true));
    });
    for (const key of ["measure", "results", "exchange"]) {
      const tab = $(`${key}-tab`);
      if (tab) tab.addEventListener("click", hideSectionTab);
    }
    // Pre-populate the survey list so the panel is usable immediately.
    loadSurveys().catch(() => {});
  });
})();
