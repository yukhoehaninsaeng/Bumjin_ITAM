(() => {
  "use strict";
  const main = document.getElementById("workspace"),
    dialog = document.getElementById("editor");
  const portal = document.body.dataset.portal === "true",
    area = portal ? "portal" : "admin";
  const esc = (s) =>
    String(s ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  const uuid4 = () => {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
    if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
      const b = crypto.getRandomValues(new Uint8Array(16));
      b[6] = (b[6] & 0x0f) | 0x40;
      b[8] = (b[8] & 0x3f) | 0x80;
      const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
      return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
    }
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
      const r = (Math.random() * 16) | 0;
      return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
    });
  };
  const date = (s) =>
    s
      ? new Date(s).toLocaleString("ko-KR", {
          timeZone: me?.time_zone || "Asia/Seoul",
          dateStyle: "short",
          timeStyle: "short",
        })
      : "—";
  const params = new URLSearchParams(location.search);
  let me = null,
    currentTicket = null,
    composer = null,
    chatComposer = null;
  const defaultTicketCategories = [
    { code: "SW", name: "소프트웨어", active: true },
    { code: "HW", name: "하드웨어", active: true },
    { code: "NW", name: "네트워크", active: true },
    { code: "GW", name: "그룹웨어", active: true },
    { code: "SAP", name: "SAP", active: true },
    { code: "DOC", name: "문서중앙화", active: true },
    { code: "VPN", name: "VPN", active: true },
    { code: "ETC", name: "그 외 기타 문의", active: true },
  ];
  const defaultTicketTypes = [
    { code: "INCIDENT", name: "장애", active: true },
    { code: "REQUEST", name: "서비스 요청", active: true },
    { code: "QUESTION", name: "문의", active: true },
  ];
  const defaultTicketPriorities = [
    { code: "URGENT", name: "긴급", active: true },
    { code: "HIGH", name: "높음", active: true },
    { code: "NORMAL", name: "보통", active: true },
    { code: "LOW", name: "낮음", active: true },
  ];
  const defaultTicketNumbering = {
    separator: "-",
    date_format: "YYYYMMDD",
    seq_digits: 3,
  };
  function activeTicketCategories() {
    return me?.ticket_categories?.length
      ? me.ticket_categories
      : defaultTicketCategories;
  }
  function activeTicketTypes() {
    return me?.ticket_types?.length ? me.ticket_types : defaultTicketTypes;
  }
  function activeTicketPriorities() {
    return me?.ticket_priorities?.length
      ? me.ticket_priorities
      : defaultTicketPriorities;
  }
  function activeTicketNumbering() {
    return me?.ticket_numbering || defaultTicketNumbering;
  }
  function formatTicketPreview(code, numbering = activeTicketNumbering()) {
    const sep = numbering?.separator || "-";
    const df = numbering?.date_format || "YYYYMMDD";
    const digits = Number(numbering?.seq_digits || 3);
    const iso = new Date().toISOString().slice(0, 10).replace(/-/g, "");
    const datePart =
      df === "YYYYMMDD"
        ? iso
        : df === "YYMMDD"
          ? iso.slice(2)
          : df === "YYYYMM"
            ? iso.slice(0, 6)
            : "";
    const seq = "1".padStart(digits, "0");
    return datePart
      ? `${(code || "CODE").toUpperCase()}${sep}${datePart}${sep}${seq}`
      : `${(code || "CODE").toUpperCase()}${sep}${seq}`;
  }
  const states = {
    NEW: "접수",
    IN_PROGRESS: "처리 중",
    WAITING_REQUESTER: "요청자 답변 대기",
    WAITING_VENDOR: "외부 업체 대기",
    RESOLVED: "해결",
    CLOSED: "종료",
    CANCELLED: "취소",
  };
  const help = {
    NEW: "지원팀이 요청을 확인하고 있어요.",
    IN_PROGRESS: "담당자가 요청을 처리하고 있어요.",
    WAITING_REQUESTER:
      "담당자가 추가 정보를 요청했어요. 아래에서 답변해주세요.",
    WAITING_VENDOR: "외부 업체의 확인을 기다리고 있어요.",
    RESOLVED:
      "해결 내용을 확인해주세요. 문제가 남았다면 다시 요청할 수 있어요.",
    CLOSED: "확인이 완료된 요청입니다.",
    CANCELLED: "취소된 요청입니다.",
  };
  const pill = (text, code = "") =>
    `<span class="pill ${code.includes("WAITING") ? "wait" : code === "IN_PROGRESS" ? "progress" : code === "HIGH" || code === "URGENT" ? "danger" : ""}">${esc(text)}</span>`;
  async function call(path, options = {}) {
    const headers = {
      "X-CSRFToken": document.querySelector('meta[name="csrf-token"]').content,
      ...options.headers,
    };
    let body = options.body;
    if (body !== undefined && !(body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    const response = await fetch("/api/v1" + path, {
      ...options,
      headers,
      body,
      credentials: "same-origin",
    });
    if (response.status === 401) {
      location.href =
        "/login?next=" +
        encodeURIComponent(location.pathname + location.search);
      throw Error("다시 로그인해주세요.");
    }
    if (response.status === 204) return {};
    const result = await response.json().catch(() => ({
      error: { message: "서버 응답을 확인하지 못했습니다." },
    }));
    if (!response.ok) {
      const fields = result.error?.fields;
      let message = result.error?.message || "처리하지 못했습니다.";
      if (fields && Object.keys(fields).length)
        message = Object.values(fields).flat().join(" ");
      const error = Error(message);
      error.status = response.status;
      throw error;
    }
    return result;
  }
  function toast(message) {
    const node = document.getElementById("toast");
    node.textContent = message;
    node.style.display = "block";
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => (node.style.display = "none"), 4000);
  }
  function heading(title, description, action = "") {
    return `<div class="heading"><div><h1>${esc(title)}</h1><p>${esc(description)}</p></div>${action}</div>`;
  }
  function errorPanel(error) {
    return `<div class="notice error" role="alert">${esc(error.message)} <button class="secondary" data-reload>다시 시도</button></div>`;
  }
  function ticketPath(id) {
    return `/${portal ? "portal/requests" : "admin/tickets"}?ticket=${encodeURIComponent(id)}`;
  }
  function rows(tickets) {
    return `<div class="tablewrap ticketTable"><table><thead><tr><th>티켓 번호 · 문의 내용</th><th>문의 종류</th><th>요청자</th><th>상태</th><th>우선순위</th><th>담당자</th><th>접수</th></tr></thead><tbody>${tickets.map((t) => `<tr data-id="${t.id}"><td data-label="요청 내용"><a href="${ticketPath(t.id)}"><b>${esc(t.title)}</b></a><div class="muted"><span class="ticketKeyBadge">${esc(t.number)}</span></div></td><td data-label="문의 종류"><span class="pill categoryPill">${esc(t.category_label || t.category || "일반")}</span></td><td data-label="요청자">${esc(t.requester.name)}<div class="muted">${esc(t.requester.organization)}</div></td><td data-label="상태">${pill(t.status_label, t.status)} ${t.overdue ? pill("기한 초과", "HIGH") : ""}</td><td data-label="우선순위">${pill(t.priority_label, t.priority)}</td><td data-label="담당자">${esc(t.assignee)}</td><td data-label="접수">${date(t.created_at)}</td></tr>`).join("") || '<tr><td colspan="7"><div class="emptyState">표시할 요청이 없습니다. 필요한 지원이 있으면 새 요청을 남겨주세요.</div></td></tr>'}</tbody></table></div>`;
  }
  async function dashboard() {
    const d = (await call("/admin/dashboard")).data;
    main.innerHTML =
      heading(
        "통합 운영 대시보드",
        `${me.name}님, 오늘 처리할 요청과 자산 업무를 확인하세요.`,
        me.roles.includes("support_agent")
          ? "<button data-new-ticket>＋ 티켓 등록</button>"
          : "",
      ) +
      `<div class="cards">${[
        ["진행 중 티켓", d.counts.open, "open"],
        ["미배정 티켓", d.counts.unassigned, "unassigned"],
        ["기한 초과", d.counts.overdue, "overdue"],
        ["답변 대기", d.counts.waiting, "waiting"],
      ]
        .map(
          ([l, n, q]) =>
            `<button class="card" data-href="/admin/tickets?queue=${q}"><span>${l} ↗</span><strong>${n}<small class="muted"> 건</small></strong></button>`,
        )
        .join(
          "",
        )}</div><div class="demoOverviewGrid"><section class="insightCard"><h3>지금 처리할 업무</h3>${[
        ["기한이 지난 요청을 먼저 확인하세요", d.counts.overdue, "overdue"],
        ["담당자를 기다리는 요청", d.counts.unassigned, "unassigned"],
        ["내가 맡은 요청 이어서 처리하기", "내 티켓", "mine"],
      ]
        .map(
          ([l, n, q]) =>
            `<button class="demoTaskRow" data-href="/admin/tickets?queue=${q}"><span><b>${l}</b><small>${n}${typeof n === "number" ? "건" : ""}</small></span><span class="demoTaskArrow">→</span></button>`,
        )
        .join(
          "",
        )}</section><section class="insightCard"><h3>자산 · 조직 요약</h3><div class="demoMiniMetrics">${[
        ["자산", d.assets.total],
        ["보관", d.assets.stock],
        ["수리", d.assets.repair],
        ["직원", d.people],
        ["조직", d.organizations],
      ]
        .map(([l, n]) => `<div><span>${l}</span><strong>${n}</strong></div>`)
        .join(
          "",
        )}</div><p class="muted">내 역할·법인·지원팀 범위의 정보입니다.</p></section></div><section class="insightCard"><div class="demoSectionHead"><h3>최근 접수 · 진행 요청</h3><a href="/admin/tickets">전체 티켓 보기 →</a></div>${rows(d.recent)}</section><p class="muted">갱신 시각 ${date(d.as_of)}</p>`;
  }
  async function ticketReport() {
    const today = new Date();
    const toYMD = (d) =>
      `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const defaultStart = new Date(today);
    defaultStart.setDate(today.getDate() - 29);

    const start_date = params.get("start_date") || toYMD(defaultStart);
    const end_date = params.get("end_date") || toYMD(today);
    const basis = params.get("basis") || "created";
    const company = params.get("company") || "";
    const category = params.get("category") || "";
    const query = new URLSearchParams({
      start_date,
      end_date,
      basis,
      company,
      category,
    });
    const d = (await call(`/admin/tickets/report?${query}`)).data;
    const categories = activeTicketCategories();
    const s = d.summary;

    const maxTimeline = Math.max(
      1,
      ...d.timeline.map((p) => Math.max(p.created, p.completed)),
    );
    const step = Math.max(1, Math.ceil(d.timeline.length / 10));
    const svgW = Math.max(560, d.timeline.length * 18);
    const svgH = 190;
    const padB = 28;
    const chartH = svgH - padB - 14;
    const barSlot = svgW / Math.max(1, d.timeline.length);
    const barW = Math.max(3, Math.min(14, Math.floor(barSlot * 0.36)));
    const timelineSvg = d.timeline.length
      ? `<svg class="reportTimelineSvg" viewBox="0 0 ${svgW} ${svgH}" role="img" aria-label="기간별 접수 및 처리 완료 추이">${d.timeline
          .map((p, idx) => {
            const xCenter = idx * barSlot + barSlot / 2;
            const h1 = Math.round((p.created / maxTimeline) * chartH);
            const h2 = Math.round((p.completed / maxTimeline) * chartH);
            const y1 = 14 + chartH - h1;
            const y2 = 14 + chartH - h2;
            const showLabel = idx % step === 0 || idx === d.timeline.length - 1;
            return `<g><title>${esc(p.date)} · 접수 ${p.created}건 / 처리완료 ${p.completed}건</title><rect x="${(xCenter - barW - 1).toFixed(1)}" y="${y1}" width="${barW}" height="${Math.max(h1, p.created ? 2 : 0)}" rx="2" class="barCreated"></rect><rect x="${(xCenter + 1).toFixed(1)}" y="${y2}" width="${barW}" height="${Math.max(h2, p.completed ? 2 : 0)}" rx="2" class="barCompleted"></rect>${showLabel ? `<text x="${xCenter.toFixed(1)}" y="${svgH - 8}" text-anchor="middle" class="chartAxisLabel">${esc(p.date.slice(5))}</text>` : ""}</g>`;
          })
          .join("")}</svg>`
      : '<p class="muted">표시할 기간 데이터가 없습니다.</p>';

    const companyBars = d.by_company.length
      ? d.by_company
          .map((c) => {
            const pct = s.total ? Math.round((c.total / s.total) * 100) : 0;
            const donePct = c.total ? Math.round((c.completed / c.total) * 100) : 0;
            return `<div class="reportBarItem"><div class="reportBarMeta"><b>${esc(c.code)} <small class="muted">${esc(c.name)}</small></b><span>전체 ${c.total}건 · 완료 ${c.completed}건 (${donePct}%)</span></div><div class="analysisBarTrack"><i style="width:${pct}%"></i></div></div>`;
          })
          .join("")
      : '<p class="muted">해당 기간에 법인별 티켓이 없습니다.</p>';

    const categoryBars = d.by_category.length
      ? d.by_category
          .map((c) => {
            const pct = s.total ? Math.round((c.total / s.total) * 100) : 0;
            return `<div class="reportBarItem"><div class="reportBarMeta"><b>${esc(c.name)} <span class="ticketKeyBadge">${esc(c.code)}</span></b><span>${c.total}건 (${pct}%) · 완료 ${c.completed}건</span></div><div class="analysisBarTrack"><i style="width:${pct}%"></i></div></div>`;
          })
          .join("")
      : '<p class="muted">해당 기간에 문의 종류별 티켓이 없습니다.</p>';

    const assigneeRows = d.by_assignee.length
      ? d.by_assignee
          .map((a) => {
            const rate = a.total ? Math.round((a.completed / a.total) * 100) : 0;
            return `<tr><td><b>${esc(a.name)}</b></td><td>${a.total}건</td><td>${a.completed}건</td><td>${a.open}건</td><td>${rate}%</td></tr>`;
          })
          .join("")
      : '<tr><td colspan="5" class="muted">데이터가 없습니다.</td></tr>';

    const itemRows = d.items.length
      ? d.items
          .map(
            (t) =>
              `<tr data-id="${t.id}"><td data-label="티켓 번호"><a href="${ticketPath(t.id)}"><span class="ticketKeyBadge">${esc(t.number)}</span></a></td><td data-label="법인"><b>${esc(t.company)}</b></td><td data-label="문의 종류"><span class="pill categoryPill">${esc(t.category_label)}</span></td><td data-label="제목"><a href="${ticketPath(t.id)}"><b>${esc(t.title)}</b></a><div class="muted">${esc(t.type_label)} · ${esc(t.priority_label)}</div></td><td data-label="요청자">${esc(t.requester)}<div class="muted">${esc(t.organization)}</div></td><td data-label="담당자">${esc(t.assignee)}</td><td data-label="상태">${pill(t.status_label, t.status)}</td><td data-label="접수일시">${date(t.created_at)}</td><td data-label="완료/종료일시">${t.completed_at ? date(t.completed_at) : "—"}</td></tr>`,
          )
          .join("")
      : '<tr><td colspan="9"><div class="emptyState">선택한 기간과 조건에 해당하는 티켓이 없습니다.</div></td></tr>';

    main.innerHTML =
      heading(
        "티켓 처리 현황 · 통계",
        "기간별·법인별·문의 종류별 티켓 처리 실적과 상세 내역을 차트와 표로 확인합니다.",
        `<div class="assetHeadingActions"><a class="secondary assetExportLink" href="/api/v1/admin/tickets/report/export?${query}">Excel 다운로드</a><a class="secondary assetExportLink" href="/admin/tickets">티켓 목록 →</a></div>`,
      ) +
      `<section class="filterPanel"><div class="demoTabs reportPresetTabs">${[
        ["오늘", 0],
        ["최근 7일", 6],
        ["최근 30일", 29],
        ["최근 90일", 89],
      ]
        .map(([label, days]) => {
          const pStart = new Date(today);
          pStart.setDate(today.getDate() - days);
          const sStr = toYMD(pStart);
          const eStr = toYMD(today);
          const active = start_date === sStr && end_date === eStr;
          return `<button type="button" class="pill reportPresetBtn ${active ? "active" : ""}" data-preset-start="${sStr}" data-preset-end="${eStr}">${label}</button>`;
        })
        .join("")}<button type="button" class="pill reportPresetBtn" data-preset-month="1">이번 달</button></div>
      <form class="toolbar reportFilterBar" id="ticketReportForm">
        <label>시작일<input type="date" name="start_date" value="${esc(start_date)}" required></label>
        <label>종료일<input type="date" name="end_date" value="${esc(end_date)}" required></label>
        <label>집계 기준<select name="basis"><option value="created" ${basis === "created" ? "selected" : ""}>접수일 기준</option><option value="resolved" ${basis === "resolved" ? "selected" : ""}>처리완료·종료일 기준</option></select></label>
        <label>법인<select name="company"><option value="">전체 법인</option>${d.companies.map((c) => `<option value="${esc(c)}" ${c === company ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></label>
        <label>문의 종류<select name="category"><option value="">전체 문의 종류</option>${categories.map((c) => `<option value="${esc(c.code)}" ${c.code === category ? "selected" : ""}>${esc(c.name)} (${esc(c.code)})</option>`).join("")}</select></label>
        <button type="submit">조회</button>
      </form></section>` +
      `<div class="cards">
        <div class="card"><span>조회 기간 전체</span><strong>${s.total}<small class="muted"> 건</small></strong></div>
        <div class="card"><span>처리 완료 (해결·종료)</span><strong>${s.completed}<small class="muted"> 건 (${s.completion_rate}%)</small></strong></div>
        <div class="card"><span>미완료 (진행·대기)</span><strong>${s.open}<small class="muted"> 건</small></strong></div>
        <div class="card"><span>평균 처리 시간</span><strong>${s.avg_hours !== null ? s.avg_hours : "—"}<small class="muted">${s.avg_hours !== null ? " 시간" : ""}</small></strong></div>
      </div>` +
      `<section class="insightCard reportTimelineCard"><div class="demoSectionHead"><h3>📈 일별 티켓 접수 vs 처리 완료 추이</h3><div class="chartLegend"><span><i class="legendDot created"></i> 접수</span><span><i class="legendDot completed"></i> 처리 완료</span></div></div><div class="reportChartScroll">${timelineSvg}</div></section>` +
      `<div class="demoOverviewGrid">
        <section class="insightCard"><h3>🏢 법인별 처리 현황</h3><div class="reportBarsList">${companyBars}</div></section>
        <section class="insightCard"><h3>🏷️ 문의 종류별 처리 현황</h3><div class="reportBarsList">${categoryBars}</div></section>
      </div>` +
      `<section class="insightCard sectionGap"><h3>👤 담당자별 처리 실적</h3><div class="tablewrap"><table><thead><tr><th>담당자</th><th>총 배정</th><th>처리 완료</th><th>진행 중</th><th>완료율</th></tr></thead><tbody>${assigneeRows}</tbody></table></div></section>` +
      `<section class="insightCard sectionGap"><div class="demoSectionHead"><h3>📋 기간별 티켓 처리 내역 (${d.items.length}건${d.items_truncated ? " / 상위 200건 표시 · 전체는 Excel 다운로드" : ""})</h3></div><div class="tablewrap ticketTable"><table><thead><tr><th>티켓 번호</th><th>법인</th><th>문의 종류</th><th>제목</th><th>요청자</th><th>담당자</th><th>상태</th><th>접수일시</th><th>완료/종료일시</th></tr></thead><tbody>${itemRows}</tbody></table></div></section>`;

    const reportForm = document.getElementById("ticketReportForm");
    reportForm.onsubmit = (e) => {
      e.preventDefault();
      const q = new URLSearchParams(new FormData(reportForm));
      location.href = `/admin/ticket-report?${q}`;
    };
    main.querySelectorAll("[data-preset-start]").forEach((btn) => {
      btn.onclick = () => {
        reportForm.elements.start_date.value = btn.dataset.presetStart;
        reportForm.elements.end_date.value = btn.dataset.presetEnd;
        reportForm.requestSubmit();
      };
    });
    const monthBtn = main.querySelector("[data-preset-month]");
    if (monthBtn) {
      monthBtn.onclick = () => {
        const mStart = new Date(today.getFullYear(), today.getMonth(), 1);
        reportForm.elements.start_date.value = toYMD(mStart);
        reportForm.elements.end_date.value = toYMD(today);
        reportForm.requestSubmit();
      };
    }
  }
  async function tickets() {
    const queue = params.get("queue") || (portal ? "open" : "all"),
      q = params.get("q") || "",
      category = params.get("category") || "",
      state = params.get("status") || "",
      page = params.get("page") || "1";
    const query = new URLSearchParams({ queue, q, category, status: state, page });
    const result = await call(`/${area}/tickets?${query}`);
    const categories = activeTicketCategories();
    const portalHeading = queue === "done" ? "종료된 요청" : queue === "all" ? "전체 요청" : "내 요청";
    const portalDesc =
      queue === "done"
        ? "처리 완료 및 종료된 과거 지원 요청 내역을 확인합니다."
        : "요청 진행 상황을 확인하고 담당자와 실시간 채팅으로 소통하세요.";
    const queueTabs = portal
      ? [
          ["내 요청", "open"],
          ["종료된 요청", "done"],
          ["전체", "all"],
        ]
      : [
          ["전체", "all"],
          ["진행 중", "open"],
          ["내 티켓", "mine"],
          ["미배정", "unassigned"],
          ["답변 대기", "waiting"],
          ["기한 초과", "overdue"],
          ["해결·종료", "done"],
        ];
    main.innerHTML =
      heading(
        portal ? portalHeading : "티켓 관리",
        portal ? portalDesc : "문의 종류별 티켓 큐를 관리하고 요청자와 대화하며 해결하세요.",
        "<button data-new-ticket>＋ 지원 요청</button>",
      ) +
      `<section class="filterPanel"><div class="demoTabs">${queueTabs
        .map(
          ([l, v]) =>
            `<a class="pill" href="?queue=${v}" ${queue === v ? 'aria-current="page"' : ""}>${l}</a>`,
        )
        .join("")}</div><form class="toolbar" id="searchForm"><input name="q" aria-label="티켓 검색" placeholder="티켓번호(예: SW-20261117-001), 제목, 요청자 검색" value="${esc(q)}"><input type="hidden" name="queue" value="${esc(queue)}"><select name="category" aria-label="문의 종류"><option value="">전체 문의 종류</option>${categories
        .map(
          (c) =>
            `<option value="${esc(c.code)}" ${c.code === category ? "selected" : ""}>${esc(c.name)} (${esc(c.code)})</option>`,
        )
        .join("")}</select><select name="status" aria-label="상태"><option value="">전체 상태</option>${Object.entries(
        states,
      )
        .map(
          ([k, l]) =>
            `<option value="${k}" ${k === state ? "selected" : ""}>${l}</option>`,
        )
        .join(
          "",
        )}</select><button class="secondary searchButton">검색</button></form><span class="muted">${result.meta.total}건</span></section>${rows(result.data)}<div class="page">${Number(page) > 1 ? `<a href="?${new URLSearchParams({ ...Object.fromEntries(query), page: String(Number(page) - 1) })}">이전</a>` : ""}${Number(page) * 30 < result.meta.total ? `<a href="?${new URLSearchParams({ ...Object.fromEntries(query), page: String(Number(page) + 1) })}">다음</a>` : ""}</div>`;
  }
  function localDateTime(s) {
    if (!s) return "";
    const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {timeZone:me?.time_zone || 'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date(s)).map(p=>[p.type,p.value]));
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
  }
  function filesMarkup(files) {
    return !files.length
      ? ""
      : `<h3 class="sectionTitle">첨부파일 ${files.length}개</h3><div class="fileCards">${files.map((f) => `<div class="fileCard">${f.is_image ? `<a href="${esc(f.url)}" target="_blank" rel="noopener"><img src="${esc(f.url)}" alt="${esc(f.name)}"></a>` : '<span aria-hidden="true">▤</span>'}<div class="fileInfo"><strong>${esc(f.name)}</strong><small>${(f.size / 1024).toFixed(1)} KB</small><a href="${esc(f.url)}" download>다운로드</a></div></div>`).join("")}</div>`;
  }
  function chatFilesMarkup(files) {
    if (!files || !files.length) return "";
    const images = files.filter((f) => f.is_image);
    const others = files.filter((f) => !f.is_image);
    return (
      (images.length
        ? `<div class="chatImageGrid">${images
            .map(
              (f) =>
                `<a href="${esc(f.url)}" target="_blank" rel="noopener" class="chatImageLink"><img src="${esc(f.url)}" alt="${esc(f.name)}" loading="lazy"><span>${esc(f.name)}</span></a>`,
            )
            .join("")}</div>`
        : "") +
      (others.length
        ? `<div class="chatFileChips">${others
            .map(
              (f) =>
                `<a href="${esc(f.url)}" download class="chatFileChip">▤ ${esc(f.name)} <small>(${(f.size / 1024).toFixed(1)} KB)</small></a>`,
            )
            .join("")}</div>`
        : "")
    );
  }
  function ticketStepBar(status) {
    const steps = [
      { key: "NEW", label: "접수" },
      { key: "IN_PROGRESS", label: "처리 중" },
      { key: "RESOLVED", label: "해결" },
      { key: "CLOSED", label: "종료" },
    ];
    const order = {
      NEW: 0,
      IN_PROGRESS: 1,
      WAITING_REQUESTER: 1,
      WAITING_VENDOR: 1,
      RESOLVED: 2,
      CLOSED: 3,
      CANCELLED: 3,
    };
    const currentIdx = order[status] ?? 0;
    return `<div class="ticketWorkflowBar" aria-label="티켓 진행 단계">${steps
      .map((s, idx) => {
        const cls =
          idx < currentIdx ? "done" : idx === currentIdx ? "current" : "";
        const label =
          idx === 1 &&
          (status === "WAITING_REQUESTER" || status === "WAITING_VENDOR")
            ? states[status]
            : idx === 3 && status === "CANCELLED"
              ? "취소됨"
              : s.label;
        return `<div class="workflowStep ${cls}"><span class="stepDot">${idx < currentIdx ? "✓" : idx + 1}</span><b>${esc(label)}</b></div>`;
      })
      .join('<span class="stepConnector" aria-hidden="true"></span>')}</div>`;
  }
  async function ticketDetail(id) {
    if (chatComposer) {
      chatComposer.dispose(true);
      chatComposer = null;
    }
    const t = (await call(`/${area}/tickets/${id}`)).data;
    currentTicket = t;
    const timeline = [
      ...(t.messages || []).map((m) => ({
        itemType: "message",
        time: new Date(m.created_at).getTime(),
        data: m,
      })),
      ...(t.notices || []).map((n) => ({
        itemType: "notice",
        time: new Date(n.created_at).getTime() + 1,
        data: n,
      })),
    ].sort((a, b) => a.time - b.time);

    const streamHtml = timeline.length
      ? timeline
          .map((entry) => {
            if (entry.itemType === "notice") {
              const n = entry.data;
              const isClosed =
                n.status === "CLOSED" || n.status === "RESOLVED";
              const isCancelled = n.status === "CANCELLED";
              const icon =
                n.status === "CLOSED"
                  ? "🏁"
                  : n.status === "RESOLVED"
                    ? "✅"
                    : n.kind === "claimed"
                      ? "👤"
                      : n.status === "WAITING_REQUESTER"
                        ? "💬"
                        : isCancelled
                          ? "⛔"
                          : "🔔";
              return `<div class="chatSystemNotice ${isClosed ? "resolved" : isCancelled ? "cancelled" : ""}" role="status"><span class="noticeIcon" aria-hidden="true">${icon}</span><div class="noticeBody"><b>${esc(n.text)}</b><time>${date(n.created_at)}</time></div></div>`;
            }
            const m = entry.data;
            const side = m.internal
              ? "internal"
              : m.is_mine
                ? "mine"
                : "other";
            const roleBadge = m.internal
              ? "🔒 IT 내부 메모 (요청자 비공개)"
              : m.author_role_label ||
                (m.author_role === "requester" ? "문의자" : "IT 담당자");
            return `<article class="chatRow ${side}"><div class="chatAvatar" aria-hidden="true">${esc((m.author || "?").slice(0, 1))}</div><div class="chatBubbleWrap"><div class="chatMeta"><b>${esc(m.author)}</b><span class="chatRoleBadge ${m.internal ? "internalBadge" : m.author_role === "requester" ? "requesterBadge" : "agentBadge"}">${esc(roleBadge)}</span><time>${date(m.created_at)}</time></div><div class="chatBubble">${m.body ? `<p class="chatText">${esc(m.body)}</p>` : ""}${chatFilesMarkup(m.attachments)}</div></div></article>`;
          })
          .join("")
      : `<div class="chatEmptyState">아직 등록된 대화가 없습니다. 아래 채팅 입력창에서 첫 답변이나 캡처 이미지를 남겨보세요.</div>`;

    main.innerHTML =
      `<div class="ticketDetailHeader"><div class="ticketHeaderTop"><span class="ticketKeyBadge large">${esc(t.number)}</span><span class="pill categoryPill">${esc(t.category_label || t.category)}</span>${pill(t.status_label, t.status)} ${pill(t.priority_label, t.priority)} ${t.overdue ? pill("기한 초과", "HIGH") : ""}<a class="backToListLink" href="/${portal ? "portal/requests" : "admin/tickets"}">← 목록으로</a></div><h1>${esc(t.title)}</h1><p class="muted">${esc(t.requester.company || "")} · ${esc(t.requester.organization)} · ${esc(t.requester.name)} · 접수 ${date(t.created_at)}</p>${ticketStepBar(t.status)}</div>` +
      `<div class="ticketSplit"><section class="ticketMainCol"><article class="insightCard ticketOriginalCard"><div class="originalCardHead"><div><span class="chatRoleBadge requesterBadge">최초 문의 내용</span> <b>${esc(t.requester.name)}</b> <span class="muted">(${esc(t.requester.organization)})</span></div><time class="muted">${date(t.created_at)}</time></div><p class="description">${esc(t.body)}</p>${filesMarkup(t.attachments)}</article><section class="insightCard ticketChatPanel"><div class="ticketChatHead"><div><h3>💬 대화 및 처리 기록</h3><span class="muted">담당자와 문의자가 실시간으로 대화하고 이미지를 첨부할 수 있습니다.</span></div><span class="pill">${(t.messages || []).length}개 대화</span></div><div class="ticketChatStream" id="ticketChatStream"><div class="chatSystemNotice"><span class="noticeIcon" aria-hidden="true">📋</span><div class="noticeBody"><b>티켓(${esc(t.number)})이 접수되었습니다. ${esc(help[t.status])}</b><time>${date(t.created_at)}</time></div></div>${streamHtml}</div><form id="replyForm" class="ticketChatComposer">${!portal ? `<div class="chatModeSwitch" role="group" aria-label="메시지 공개 범위"><input type="hidden" name="internal" value="false"><button type="button" class="chatModeBtn active" data-chat-internal="false">💬 공개 채팅 (요청자와 대화)</button><button type="button" class="chatModeBtn" data-chat-internal="true">🔒 내부 메모 (IT 담당자 전용)</button></div>` : ""}<div class="chatInputRow"><label class="sr-only" for="chatBodyInput">메시지 입력</label><textarea id="chatBodyInput" name="body" maxlength="20000" rows="3" placeholder="메시지를 입력하세요. (Ctrl+V로 화면 캡처 바로 붙여넣기, Ctrl+Enter로 빠른 전송)"></textarea><button type="submit" class="chatSendButton">전송</button></div>${ItamUploads.chatMarkup()}<div class="formError" role="alert"></div></form></section></section><aside class="ticketSideCol"><article class="insightCard"><h3>티켓 처리 · 상태 제어</h3><div class="kvList">${[
        ["티켓 번호", t.number],
        ["문의 종류", `${t.category_label || t.category} (${t.category_code || t.category})`],
        ["요청 유형", t.type_label || t.type],
        ["요청자", t.requester.name],
        ["소속 부서", t.requester.organization],
        ["담당 지원팀", t.team],
        ["담당자", t.assignee],
      ]
        .map(
          ([k, v]) =>
            `<div class="kv"><span class="muted">${k}</span><span><b>${esc(v)}</b></span></div>`,
        )
        .join(
          "",
        )}</div><div class="ticketActionGroup">${!portal && ["NEW", "IN_PROGRESS", "WAITING_REQUESTER", "WAITING_VENDOR"].includes(t.status) ? '<button class="secondary" data-claim>🙋 내가 담당하기</button>' : ""}${portal ? (t.status === "RESOLVED" ? '<button data-transition="CLOSED">✅ 해결 확인 (티켓 종료)</button><button class="secondary" data-transition="IN_PROGRESS">🔄 아직 해결되지 않았어요</button>' : t.status === "CLOSED" ? '<button class="secondary" data-transition="IN_PROGRESS">🔄 다시 문의하기 (재개)</button>' : "") : `${["IN_PROGRESS", "WAITING_REQUESTER", "WAITING_VENDOR"].includes(t.status) ? '<button data-transition="RESOLVED">✅ 해결 처리 (처리완료)</button><button class="secondary" data-transition="CLOSED">🏁 즉시 티켓 종료</button>' : ""}${t.status === "IN_PROGRESS" ? '<button class="secondary" data-transition="WAITING_REQUESTER">💬 요청자 답변 요청</button><button class="secondary" data-transition="WAITING_VENDOR">⏳ 외부 업체 대기</button>' : ""}${["WAITING_REQUESTER", "WAITING_VENDOR", "RESOLVED", "CLOSED"].includes(t.status) ? '<button class="secondary" data-transition="IN_PROGRESS">🔄 처리 재개</button>' : ""}${t.status === "RESOLVED" ? '<button data-transition="CLOSED">🏁 종료 확인</button>' : ""}`}</div>${
        !portal
          ? `<form id="metadataForm" class="ticketMetaForm"><label>우선순위<select name="priority">${activeTicketPriorities()
              .map(
                (p) =>
                  `<option value="${esc(p.code)}" ${t.priority === p.code ? "selected" : ""}>${esc(p.name)}</option>`,
              )
              .join(
                "",
              )}</select></label><label>목표 처리일 (SLA)<input type="datetime-local" name="due_at" value="${localDateTime(t.due_at)}"></label><p class="fieldHelp">${esc(me.time_zone || "Asia/Seoul")} 기준으로 입력합니다.</p><div class="formError" role="alert"></div><div class="formActions"><button>처리 설정 저장</button></div></form>`
          : ""
      }</article><article class="insightCard sectionGap"><h3>연결된 자산</h3>${t.assets.map((a) => `<p><a href="/${area}/assets?asset=${a.id}"><b>${esc(a.model)}</b><small class="muted"> ${esc(a.number)} →</small></a></p>`).join("") || '<p class="muted">연결된 자산이 없습니다.</p>'}</article></aside></div>`;

    const streamNode = document.getElementById("ticketChatStream");
    if (streamNode) streamNode.scrollTop = streamNode.scrollHeight;
    if (window.ITSM?.afterTicketDetail) {
      await window.ITSM.afterTicketDetail({ t, portal, me, call, esc, date, pill, toast, reload: () => ticketDetail(id) });
    }

    const metadataForm = document.getElementById("metadataForm");
    if (metadataForm)
      metadataForm.onsubmit = (e) => {
        e.preventDefault();
        submit(metadataForm, async () => {
          const data = new FormData(metadataForm);
          await call(`/admin/tickets/${id}`, {
            method: "PATCH",
            body: {
              expected_version: currentTicket.version,
              priority: data.get("priority"),
              due_at: data.get("due_at") ? data.get("due_at") : null,
            },
          });
          await ticketDetail(id);
          toast("처리 설정을 저장했습니다.");
        });
      };
    const form = document.getElementById("replyForm");
    chatComposer = new ItamUploads(form, call);
    const localChatComposer = chatComposer;
    form.querySelectorAll("[data-chat-internal]").forEach((btn) => {
      btn.onclick = () => {
        form.elements.internal.value = btn.dataset.chatInternal;
        form
          .querySelectorAll("[data-chat-internal]")
          .forEach((b) => b.classList.toggle("active", b === btn));
        form.classList.toggle(
          "internalMode",
          btn.dataset.chatInternal === "true",
        );
      };
    });
    const chatTextarea = document.getElementById("chatBodyInput");
    if (chatTextarea) {
      chatTextarea.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault();
          form.requestSubmit();
        }
      });
    }
    form.onsubmit = async (e) => {
      e.preventDefault();
      await submit(form, async () => {
        const data = new FormData(form),
          files = await localChatComposer.ready(),
          bodyText = String(data.get("body") || "").trim();
        if (!bodyText && !(files.attachment_ids && files.attachment_ids.length)) {
          throw Error("메시지 내용을 입력하거나 이미지·파일을 첨부해주세요.");
        }
        const payload = { body: bodyText, ...files };
        if (!portal) payload.internal = data.get("internal") === "true";
        await call(`/${area}/tickets/${id}/messages`, {
          method: "POST",
          body: payload,
        });
        localChatComposer.dispose(true);
        chatComposer = null;
        await ticketDetail(id);
        toast("메시지를 등록했습니다.");
      });
    };
  }
  async function assets() {
    if (params.get("asset")) return assetDetail(params.get("asset"));
    const category=params.get("category")||"", company=params.get("company")||"", status=params.get("status")||"", inspection=params.get("inspection")||"", q=params.get("q")||"";
    const query=new URLSearchParams({category,company,status,inspection,q,page:params.get("page")||"1"});
    const result=await call(`/${area}/assets?${query}`);
    const orgs=portal?[]:(await call("/admin/organizations?purpose=asset")).data;
    const companies=[...new Set(orgs.map(o=>o.company))].sort();
    const manage=!portal&&me.roles.includes("asset_manager"), counts=result.meta.categories||{};
    const link=(changes)=>"?"+new URLSearchParams({...Object.fromEntries(query),...changes});
    const options=(items,value)=>items.map(([key,label])=>`<option value="${esc(key)}" ${key===value?"selected":""}>${esc(label)}</option>`).join("");
    main.innerHTML=`<div class="assetListPage"><div class="assetBreadcrumb">자산 / ${portal?"내 자산":"자산 목록"}</div>
      <div class="assetListHeading"><div><h1>${portal?"내 자산":"자산 목록"}</h1><p>장비를 검색하고 사용자 배정과 상태를 관리합니다.</p></div><div class="assetHeadingActions"><button class="secondary" data-reload>새로고침</button>${manage?'<a class="secondary assetExportLink" href="/api/v1/admin/assets/export">Excel 다운로드</a><button data-new-asset>＋ 자산 등록</button>':""}</div></div>
      <div class="assetTypeTabs">${[["","전체 자산"],["PC","PC"],["모니터","모니터"]].map(([key,label])=>`<a href="${link({category:key,page:"1"})}" class="${category===key?"selected":""}">${label} <span>${counts[key||"all"]||0}</span></a>`).join("")}</div>
      <form class="figmaAssetFilters" method="get"><input type="hidden" name="category" value="${esc(category)}"><label>자산 검색<input name="q" placeholder="관리번호, 사용자, 모델, 일련번호 검색" value="${esc(q)}"></label><label>사업부<select name="company">${options([["","전체 사업부"],...companies.map(c=>[c,c])],company)}</select></label><label>상태<select name="status">${options([["","전체 상태"],["IN_USE","사용"],["IN_STOCK","보관"],["REPAIR","수리"],["LOST","분실"],["DISPOSED","폐기"]],status)}</select></label><label>점검 항목<select name="inspection">${options([["","전체 점검 항목"],["aged","5년 이상 노후 자산"],["missing","기준정보 누락"]],inspection)}</select></label><button class="secondary">검색</button><a href="/${area}/assets">초기화</a></form>
      <div class="assetListTools"><div>${manage?'<label class="assetSelectAll"><input type="checkbox" data-select-all-assets> 현재 페이지 전체 선택</label>':""}<b>${result.meta.total}개 자산</b><span>자산을 선택하면 QR 라벨을 인쇄할 수 있습니다.</span></div><div>${manage?'<button class="secondary" data-label-selected disabled>선택 라벨 PDF</button>':""}<button class="secondary" data-column-settings>열 설정</button></div></div>
      <div class="tablewrap figmaAssetTable mobileCards"><table><thead><tr>${manage?'<th>선택</th>':""}<th>관리번호</th><th>사업부 / 부서</th><th>사용자</th><th>장비 / 모델</th><th data-column="spec">사양</th><th>상태</th><th data-column="grade">노후 등급</th></tr></thead><tbody>${result.data.map(a=>`<tr>${manage?`<td data-label="선택"><input class="assetSelect" type="checkbox" value="${a.id}" aria-label="${esc(a.number)} 선택"></td>`:""}<td data-label="관리번호"><a href="?asset=${a.id}">${esc(a.number)}</a></td><td data-label="사업부 / 부서">${esc(a.company)} · ${esc(a.organization)}</td><td data-label="사용자">${esc(a.user)}</td><td data-label="장비 / 모델">${esc(a.category)} · ${esc(a.maker)} / ${esc(a.model)}</td><td data-label="사양" data-column="spec" class="muted">${esc(a.specification||"—")}</td><td data-label="상태"><span class="assetStatus ${a.status}">${esc(a.status_label)}</span></td><td data-label="노후 등급" data-column="grade" class="${a.grade==="C"?"aged":""}">${esc(a.grade)}${a.grade==="C"?" · 5년 이상":""}</td></tr>`).join("")||`<tr><td colspan="${manage?8:7}">표시할 자산이 없습니다.</td></tr>`}</tbody></table></div>
      <div class="assetListPagination"><span>${result.meta.total?((result.meta.page-1)*result.meta.page_size+1):0}–${Math.min(result.meta.page*result.meta.page_size,result.meta.total)} / ${result.meta.total}개</span><div><span>페이지당 ${result.meta.page_size}개</span>${result.meta.page>1?`<a href="${link({page:result.meta.page-1})}">이전</a>`:""}<b>${result.meta.page}</b>${result.meta.page*result.meta.page_size<result.meta.total?`<a href="${link({page:result.meta.page+1})}">다음</a>`:""}</div></div></div>`;
    main.querySelector("[data-column-settings]").onclick=()=>{
      showDialog("열 설정", '<label><input type="checkbox" data-toggle-column="spec" checked> 사양</label><label><input type="checkbox" data-toggle-column="grade" checked> 노후 등급</label><button data-close>닫기</button>');
      dialog.querySelectorAll("[data-toggle-column]").forEach(input=>input.onchange=()=>main.querySelectorAll('[data-column="'+input.dataset.toggleColumn+'"]').forEach(cell=>cell.hidden=!input.checked));
    };
  }
  async function assetDetail(id) {
    const a = (await call(`/${area}/assets/${id}`)).data;
    const meta = a.legacy_data || {};
    const software = meta.software || {};
    const deviceRows = [
      ["관리번호", a.number],
      ["사업부 · 조직", `${a.company} · ${a.organization}`],
      ["장비 구분", a.category === "모니터" ? "모니터" : (meta.device_type === "DESKTOP" ? "데스크톱" : "노트북")],
      ["제조사 · 모델", [a.maker, a.model].filter(Boolean).join(" · ")],
      ["일련번호", a.serial || "미등록"],
      ["CPU", meta.cpu || "미등록"],
      ["비트", meta.bits || "미등록"],
      ["메모리", meta.ram || "미등록"],
      ["저장장치", [meta.ssd && `SSD ${meta.ssd}`, meta.hdd && `HDD ${meta.hdd}`].filter(Boolean).join(" · ") || "미등록"],
      ["그래픽", meta.gpu || "미등록"],
      ["운영체제", [meta.os, meta.os_edition].filter(Boolean).join(" · ") || "미등록"],
      ...(a.category === "모니터"
        ? [["화면 크기", meta.size || "미등록"], ["제조일", meta.manufacture_date || "미등록"]]
        : [["구입일", meta.purchase_date || "미등록"]]),
      ["비고", meta.note || "—"],
    ];
    const softwareRows = [
      ["Office", software.office], ["한글", software.hangul], ["SAP", software.sap],
      ["백신", software.antivirus], ["Docuone", software.docuone],
      ["OfficeKeeper", software.officekeeper], ["기타", software.other],
    ];
    const tickets = a.tickets || [];
    const history = a.history || [];
    const historyLabel = {"asset.created":"자산 등록","asset.updated":"자산 정보 수정","asset.assigned":"직원 배정","asset.returned":"자산 반납"};
    main.innerHTML =
      `<div class="assetBreadcrumb"><a href="/${area}/assets">${portal ? "내 자산" : "자산 목록"}</a><span>›</span><span>자산 상세</span></div>` +
      heading(a.number, `${a.company} · ${a.category} · ${a.model}`, `<span class="pill" data-state="${esc(a.status)}">${esc(a.status_label)}</span>`) +
      `<div class="figmaAssetDetail"><section class="assetPrimary"><section class="assetInfoPanel"><h2 class="sectionTitle">장비 정보</h2><p class="detailPanelDescription">자산 기본 정보와 사양을 확인합니다.</p><div class="assetSpecRows">${deviceRows.map(([k,v]) => `<div class="assetSpecRow"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("")}</div></section><section class="assetInfoPanel softwareSection"><h2 class="sectionTitle">소프트웨어</h2><p class="detailPanelDescription">자산에 기록된 소프트웨어 정보입니다.</p><div class="assetSoftwareGrid">${softwareRows.map(([k,v]) => `<div class="assetSoftwareRow"><span>${esc(k)}</span><b>${esc(v || "미기재")}</b></div>`).join("")}</div></section></section><aside class="assetAside"><section class="assetOwnerCard"><h2>현재 사용자</h2><div class="assetOwnerBody"><strong class="ownerName">${esc(a.user)}</strong><p class="ownerMeta">${esc(a.organization)}</p><div class="assetActionStack"><button data-request-asset="${a.id}">이 자산으로 지원 요청</button>${!portal && me.roles.includes("asset_manager") ? `<button class="secondary" data-edit-asset="${a.id}">자산 정보 수정</button>${a.status === "IN_STOCK" ? `<button class="secondary" data-assign-asset="${a.id}" data-version="${a.version}">직원에게 배정</button>` : `<button class="secondary" data-return-asset="${a.id}" data-version="${a.version}">수거 · 반납</button>`}` : ""}</div></div></section>${!portal && me.roles.includes("asset_manager") ? `<section class="assetQrCard"><h2>QR 코드</h2><img src="/api/v1/admin/assets/${a.id}/qr" alt="${esc(a.number)} QR 코드"><button class="secondary" data-label-asset="${a.id}">40mm 라벨 PDF</button></section>` : ""}<section class="assetHistoryCard"><h2>최근 변경 이력</h2>${history.length ? history.map(item => `<div class="assetHistoryItem"><b>${esc(historyLabel[item.action] || item.action)}</b><time>${esc(date(item.created_at))}</time></div>`).join("") : '<p class="muted">기록된 변경 이력이 없습니다.</p>'}</section><section class="assetHistoryCard"><h2>관련 티켓</h2>${tickets.length ? tickets.map(t => `<a class="assetTicketLink" href="/admin/tickets?ticket=${encodeURIComponent(t.id)}"><b>${esc(t.number)}</b><span>${esc(t.title)}</span>${pill(t.status_label, t.status)}</a>`).join("") : '<p class="muted">연결된 티켓이 없습니다.</p>'}</section></aside></div><div class="assetDetailFooter"><a class="secondary" href="/${area}/assets">← 자산 목록</a></div>`;
  }
  async function assetAnalysis() {
    const [first, uncollectedRes] = await Promise.all([
      call("/admin/assets?page=1&page_size=100"),
      call("/admin/assets/uncollected").catch(() => ({ data: [] })),
    ]);
    const assets = [...first.data];
    for (let page = 2; page <= Math.ceil(first.meta.total / first.meta.page_size); page++) {
      const next = await call(`/admin/assets?page=${page}&page_size=100`);
      assets.push(...next.data);
    }
    const uncollected = uncollectedRes.data || [];
    const statusLabels = {IN_USE:"사용", IN_STOCK:"보관", REPAIR:"수리", LOST:"분실", DISPOSED:"폐기"};
    const statusCounts = Object.fromEntries(Object.keys(statusLabels).map(k => [k, assets.filter(a => a.status===k).length]));
    const pc = assets.filter(a => a.category==="PC").length;
    const monitors = assets.filter(a => a.category==="모니터").length;
    const incomplete = assets.filter(a => (a.category!=="모니터" && !a.maker) || !a.model || !a.serial);
    const bars = Object.entries(statusLabels).map(([key,label]) => {
      const count=statusCounts[key]||0, width=assets.length?Math.round(count/assets.length*100):0;
      return `<div class="analysisBarRow"><span>${label}</span><div class="analysisBarTrack"><i style="width:${width}%"></i></div><b>${count}</b></div>`;
    }).join("");
    main.innerHTML = heading("분석 및 점검", "자산 보유 현황, 기준정보 누락 및 퇴사자 미수거 자산을 확인합니다.", '<a class="secondary" href="/admin/assets">자산 목록 보기</a>') +
      `<div class="cards"><div class="card"><span>전체 자산</span><strong>${assets.length}</strong></div><div class="card"><span>PC</span><strong>${pc}</strong></div><div class="card"><span>모니터</span><strong>${monitors}</strong></div><div class="card"><span>기준정보 점검 필요</span><strong>${incomplete.length}</strong></div><div class="card"><span>퇴사자 미수거 자산</span><strong style="${uncollected.length ? "color:#b42318" : ""}">${uncollected.length}</strong></div></div>
      ${uncollected.length ? `<section class="insightCard sectionGap uncollectedAlertCard"><h3>🚨 퇴사자 미수거 자산 알림 (${uncollected.length}건)</h3><p class="muted">퇴사 처리되었으나 아직 보관 상태로 반납·수거되지 않은 자산입니다. 수거 처리 시 알람에서 자동으로 사라집니다.</p><div class="tablewrap"><table><thead><tr><th>관리번호</th><th>법인</th><th>구분 · 모델</th><th>퇴사자 (부서)</th><th>현재 상태</th><th>관리</th></tr></thead><tbody>${uncollected.map(u => `<tr><td><a href="/admin/assets?asset=${u.asset_id}"><b>${esc(u.number)}</b></a></td><td>${esc(u.company)}</td><td>${esc(u.category)} · ${esc(u.model)}</td><td><b>${esc(u.employee_name)}</b> <small class="muted">(${esc(u.organization)})</small></td><td>${pill(u.status_label, u.status)}</td><td><button type="button" class="secondary" data-collect-asset="${u.asset_id}" data-version="${u.version}">수거 · 보관 처리</button></td></tr>`).join("")}</tbody></table></div></section>` : ""}
      <div class="demoOverviewGrid"><section class="insightCard"><h3>상태별 자산</h3>${bars}</section><section class="insightCard"><h3>기준정보 누락</h3><p class="muted">제조사, 모델, 시리얼번호 중 하나라도 비어 있는 자산입니다.</p><div class="analysisMissingList">${incomplete.slice(0,20).map(a => `<div><a href="/admin/assets?asset=${a.id}"><b>${esc(a.number)}</b></a><span>${esc(a.company)} · ${esc(a.model || "모델 미등록")}</span><small>${[a.category!=="모니터"&&!a.maker&&"제조사",!a.model&&"모델",!a.serial&&"시리얼"].filter(Boolean).join(" · ")} 누락</small></div>`).join("") || '<p class="muted">점검이 필요한 자산이 없습니다.</p>'}</div>${incomplete.length>20?'<p class="muted">상위 20개만 표시했습니다. 자산 목록에서 나머지를 확인하세요.</p>':""}</section></div>
      <section class="insightCard"><h3>상태별 목록</h3><div class="demoTabs">${Object.entries(statusLabels).map(([key,label])=>`<a class="pill" href="/admin/assets?status=${key}">${label} ${statusCounts[key]||0}</a>`).join("")}</div></section>`;
    main.querySelectorAll("[data-collect-asset]").forEach((btn) => {
      btn.onclick = async () => {
        if (!confirm("해당 자산을 수거하고 '보관' 상태로 변경할까요?")) return;
        btn.disabled = true;
        try {
          await call(`/admin/assets/${btn.dataset.collectAsset}/return`, {
            method: "POST",
            body: { expected_version: Number(btn.dataset.version) },
          });
          toast("자산을 수거·보관 처리했습니다.");
          await assetAnalysis();
        } catch (err) {
          toast(err.message);
          btn.disabled = false;
        }
      };
    });
  }
  async function maintenance() {
    const q = params.get("q") || "";
    const active = params.get("active") || "";
    const query = new URLSearchParams({q, active});
    const result = await call(`/admin/maintenance?${query}`);
    const money = (value) => value === undefined || value === null || value === ""
      ? "—"
      : new Intl.NumberFormat("ko-KR").format(Number(value)) + "원";
    const day = (value) => value
      ? new Date(value + "T00:00:00").toLocaleDateString("ko-KR")
      : "—";
    main.innerHTML = heading(
      "전산 유지보수",
      "유지보수 업체, 계약 기간, 연도별 비용과 만료 예정 계약을 관리합니다.",
      '<button data-new-maintenance>＋ 계약 등록</button>',
    ) + `<form class="toolbar assetFilters" method="get" action="/admin/maintenance">
      <input name="q" placeholder="업체, 서비스, 담당자 검색" value="${esc(q)}" aria-label="계약 검색">
      <select name="active" aria-label="계약 상태"><option value="">전체 상태</option><option value="true" ${active==="true"?"selected":""}>사용 중</option><option value="false" ${active==="false"?"selected":""}>종료</option></select>
      <button class="secondary">검색</button><a class="secondary filterReset" href="/admin/maintenance">초기화</a>
      <span class="muted">${result.meta.total}건</span>
    </form><div class="tablewrap mobileCards"><table><thead><tr><th>업체 · 서비스</th><th>법인 · 조직</th><th>수량</th><th>계약 기간</th><th>연도별 비용</th><th>종료일</th><th>상태</th><th></th></tr></thead><tbody>${result.data.map(c => {
      const expiring = c.remaining !== null && c.remaining <= 60 && c.remaining >= 0;
      const expired = c.remaining !== null && c.remaining < 0;
      const costs = Object.entries(c.costs || {}).sort(([a],[b]) => a.localeCompare(b)).map(([year,amount]) => `${esc(year)}: ${money(amount)}`).join("<br>") || "—";
      return `<tr><td data-label="업체 · 서비스"><b>${esc(c.vendor)}</b><div class="muted">${esc(c.service)}</div></td><td data-label="법인 · 조직">${esc(c.company)} · ${esc(c.organization || "공통")}</td><td data-label="수량">${esc(c.quantity)}</td><td data-label="계약 기간">${day(c.starts_on)} ~ ${day(c.ends_on)}</td><td data-label="연도별 비용">${costs}</td><td data-label="종료일">${day(c.ends_on)}<div class="muted">${c.remaining === null ? "" : expired ? `만료 ${Math.abs(c.remaining)}일 경과` : `D-${c.remaining}`}</div></td><td data-label="상태">${pill(!c.active ? "종료" : expired ? "만료" : expiring ? "만료 예정" : "사용 중", !c.active || expired ? "CLOSED" : expiring ? "HIGH" : "IN_PROGRESS")}</td><td data-label="관리"><button class="secondary" data-edit-contract="${c.id}">수정</button></td></tr>`;
    }).join("") || '<tr><td colspan="8"><div class="emptyState">등록된 유지보수 계약이 없습니다.</div></td></tr>'}</tbody></table></div>`;
  }
  async function maintenanceEditor(contract) {
    const orgs = (await call("/admin/organizations?purpose=asset")).data;
    if (!orgs.length) return toast("계약을 등록할 법인·조직 범위를 먼저 설정해주세요.");
    const year = new Date().getFullYear();
    const years = [...new Set([year-1, year, year+1, ...Object.keys(contract?.costs || {}).map(Number)])].sort();
    const orgValue = contract?.organization_id || orgs[0].id;
    showDialog(contract ? "유지보수 계약 수정" : "유지보수 계약 등록", `<form id="maintenanceForm">
      <fieldset class="formSection"><legend>계약 정보</legend><div class="grid">
        <label>관리 조직<select name="organization_id">${orgs.map(o => `<option value="${o.id}" ${o.id===orgValue?"selected":""}>${esc(o.company)} / ${esc(o.name)}</option>`).join("")}</select></label>
        <label>업체명 *<input name="vendor" required maxlength="160" value="${esc(contract?.vendor || "")}"></label>
        <label>서비스명 *<input name="service" required maxlength="200" value="${esc(contract?.service || "")}"></label>
        <label>수량<input type="number" name="quantity" min="1" max="100000" value="${esc(contract?.quantity || 1)}"></label>
        <label>계약 주기<input name="period" maxlength="120" placeholder="예: 연간, 월간" value="${esc(contract?.period || "")}"></label>
        <label>시작일<input type="date" name="starts_on" value="${esc(contract?.starts_on || "")}"></label>
        <label>종료일<input type="date" name="ends_on" value="${esc(contract?.ends_on || "")}"></label>
        <label>담당 연락처<input name="contact" maxlength="200" value="${esc(contract?.contact || "")}"></label>
        <label class="fullRow">비고<textarea name="note" maxlength="5000">${esc(contract?.note || "")}</textarea></label>
      </div></fieldset>
      <fieldset class="formSection"><legend>연도별 비용</legend><div class="grid">${years.map(y => `<label>${y}년 비용<input type="number" min="0" step="0.01" name="cost_${y}" value="${esc(contract?.costs?.[y] || "")}" placeholder="원 단위"></label>`).join("")}</div></fieldset>
      ${contract ? `<label class="checkRow"><input type="checkbox" name="active" ${contract.active?"checked":""}> 계약 사용 중</label>` : ""}
      <div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>${contract?"변경 저장":"계약 등록"}</button></div>
    </form>`);
    const form = document.getElementById("maintenanceForm");
    form.onsubmit = (event) => {
      event.preventDefault();
      submit(form, async () => {
        const values = Object.fromEntries(new FormData(form));
        const costs = {};
        years.forEach(y => { if (values[`cost_${y}`] !== "") costs[String(y)] = values[`cost_${y}`]; });
        const payload = {
          organization_id: values.organization_id, vendor: values.vendor, service: values.service,
          quantity: Number(values.quantity), period: values.period, starts_on: values.starts_on || null,
          ends_on: values.ends_on || null, costs, contact: values.contact, note: values.note,
        };
        if (contract) {
          payload.expected_version = contract.version;
          payload.active = form.elements.active.checked;
          await call(`/admin/maintenance/${contract.id}`, {method:"PATCH", body:payload});
        } else {
          await call("/admin/maintenance", {method:"POST", body:payload});
        }
        closeDialog(); await maintenance(); toast(contract ? "계약을 수정했습니다." : "계약을 등록했습니다.");
      });
    };
  }
  async function people() {
    const employment = ["active", "leave", "retired", "all"].includes(params.get("employment")) ? params.get("employment") : "active";
    const [orgResult, first, companyRes] = await Promise.all([
      call("/admin/organizations?directory=1&employment=" + employment),
      call("/admin/employees?directory=1&page_size=100&employment=" + employment),
      call("/admin/companies").catch(() => ({ data: me.companies || [] })),
    ]);
    const employees = [...first.data];
    if (first.meta) {
      for (let page = 2; page <= Math.ceil(first.meta.total / first.meta.page_size); page++) {
        employees.push(...(await call(`/admin/employees?directory=1&page_size=100&employment=${employment}&page=${page}`)).data);
      }
    }
    const orgs = orgResult.data;
    const companyList = companyRes.data || me.companies || [];
    const companyOrder = me.default_companies || ["BJE", "BJC", "BJM", "BJIA", "BJV", "BEI", "BJAM", "HBJ", "기타"];
    const sortCompanyCode = (a, b) => {
      const ia = companyOrder.indexOf(a), ib = companyOrder.indexOf(b);
      if (ia !== -1 || ib !== -1) return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib);
      return a.localeCompare(b, "ko");
    };
    const byId = new Map(orgs.map(o => [o.id, o]));
    const children = new Map(orgs.map(o => [o.id, []]));
    const roots = new Map();
    const companies = [...new Set([...companyList.map(c => c.code), ...orgs.map(o => o.company), ...employees.map(e => e.company)])].sort(sortCompanyCode);
    companies.forEach(code => roots.set(code, []));
    // Invalid, cross-company, or cyclic parent chains become visible roots.
    function validParent(o) {
      let parent = byId.get(o.parent_id);
      if (!parent || parent.company !== o.company) return null;
      const seen = new Set([o.id]);
      let cursor = parent;
      while (cursor) {
        if (seen.has(cursor.id)) return null;
        seen.add(cursor.id);
        cursor = byId.get(cursor.parent_id);
      }
      return parent;
    }
    for (const o of orgs) {
      const parent = validParent(o);
      if (parent) children.get(parent.id).push(o);
      else roots.get(o.company).push(o);
    }
    function breadcrumb(id) {
      const labels = [], seen = new Set();
      let node = byId.get(id);
      while (node && !seen.has(node.id)) {
        seen.add(node.id); labels.unshift(node.name); node = validParent(node);
      }
      return labels.join(" / ");
    }
    const sortOrg = (a, b) => (a.sort_order || 0) - (b.sort_order || 0) || a.name.localeCompare(b.name, "ko");
    children.forEach(list => list.sort(sortOrg));
    roots.forEach(list => list.sort(sortOrg));
    const descendants = new Map();
    function subtree(id) {
      if (descendants.has(id)) return descendants.get(id);
      const ids = new Set([id]);
      descendants.set(id, ids);
      (children.get(id) || []).forEach(child => subtree(child.id).forEach(key => ids.add(key)));
      return ids;
    }
    orgs.forEach(o => subtree(o.id));
    const directPeople = new Map();
    employees.forEach(e => {
      if (!directPeople.has(e.organization_id)) directPeople.set(e.organization_id, []);
      directPeople.get(e.organization_id).push(e);
    });
    directPeople.forEach(list => list.sort((a,b) => a.name.localeCompare(b.name,"ko")));
    let selected = byId.has(params.get("organization"))
      ? {kind:"org", id:params.get("organization")} : {kind:"all", id:""};
    let search = "", company = "";
    const expanded = new Set(companies.map(c => "company:" + c));
    if (selected.kind === "org") {
      let node = byId.get(selected.id);
      const seen = new Set();
      while (node && !seen.has(node.id)) {
        seen.add(node.id); expanded.add("org:" + node.id);
        node = byId.get(node.parent_id);
      }
    }
    main.innerHTML = heading("사용자 · 조직", "법인과 부서를 추가·수정·삭제하고, 사용자 정보 및 상태(재직/휴직/퇴사)를 관리·LDAP 반영합니다.") +
      `<div class="directoryControls"><label><span class="sr-only">재직 상태</span><select id="directoryEmployment">${[["active","재직자"],["leave","휴직자"],["retired","퇴사자"],["all","전체 사용자"]].map(([value,label]) => `<option value="${value}" ${value===employment?"selected":""}>${label}</option>`).join("")}</select></label><label><span class="sr-only">조직 또는 사용자 검색</span><input id="directorySearch" type="search" placeholder="이름, 이메일, 부서 검색" autocomplete="off"></label><label><span class="sr-only">법인</span><select id="directoryCompany"><option value="">전체 법인</option>${companies.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("")}</select></label></div>
      <div class="directoryLayout"><aside class="directoryTreePanel"><div class="directoryPanelHead"><h2>조직도</h2><div><button type="button" class="secondary" data-tree-expand>모두 펼치기</button><button type="button" class="secondary" data-tree-collapse>접기</button></div></div><div class="directoryManageActions"><button type="button" class="secondary" data-add-company>＋ 법인</button><button type="button" class="secondary" data-add-org>＋ 부서</button><button type="button" class="secondary" data-edit-selected-node>선택 수정</button><button type="button" class="secondary" data-del-selected-node>선택 삭제</button></div><nav id="directoryTree" aria-label="법인 및 부서별 사용자"></nav></aside><section class="directoryPeoplePanel" id="directoryPeople" aria-live="polite"></section></div>`;
    document.getElementById("directoryEmployment").onchange = event => {
      const url = new URL(location.href); url.searchParams.set("employment",event.target.value); url.searchParams.delete("organization"); location.href=url.toString();
    };
    const tree = document.getElementById("directoryTree");
    const panel = document.getElementById("directoryPeople");
    function organizationPath(employee) {
      const names = [];
      const seen = new Set();
      let node = byId.get(employee.organization_id);
      while (node && !seen.has(node.id)) {
        seen.add(node.id); names.push(node.name); node = byId.get(node.parent_id);
      }
      return names.join(" ");
    }
    const matches = e => !search || [e.name,e.email,e.organization,e.company,organizationPath(e)].join(" ").toLocaleLowerCase().includes(search);
    const branchMatch = id => !search || [...subtree(id)].some(key => {
      const org = byId.get(key);
      return [org?.name,org?.company].join(" ").toLocaleLowerCase().includes(search) ||
        (directPeople.get(key) || []).some(matches);
    });
    const isSelected = (kind,id) => selected.kind === kind && selected.id === id ? " isSelected" : "";
    function selectButton(kind,id,label,count,extra="") {
      return `<button type="button" class="directoryNode${isSelected(kind,id)} ${extra}" data-directory-kind="${kind}" data-directory-id="${esc(id)}"><span>${esc(label)}</span>${count === null ? "" : `<small>${count}</small>`}</button>`;
    }
    function orgMarkup(o) {
      if (!branchMatch(o.id)) return "";
      const own = directPeople.get(o.id) || [];
      const total = employees.filter(e => e.company === o.company && subtree(o.id).has(e.organization_id)).length;
      const label = o.name === o.company && !o.parent_id ? "법인 공통" : o.name;
      return `<details class="directoryBranch" data-tree-key="org:${o.id}" ${search || expanded.has("org:"+o.id) ? "open" : ""}><summary>${selectButton("org",o.id,label,total)}</summary><div class="directoryChildren">${(children.get(o.id) || []).map(orgMarkup).join("")}${own.filter(matches).map(e => selectButton("user",e.id,e.name,null,"directoryPerson")).join("")}${!own.length && !(children.get(o.id)||[]).length ? '<span class="directoryEmptyBranch">등록된 사용자 없음</span>' : ""}</div></details>`;
    }
    function drawTree() {
      tree.innerHTML = selectButton("all","","전체 사용자",employees.length) +
        companies.filter(c => !company || c===company).map(c => {
          const list = roots.get(c) || [];
          const visible = !search || c.toLocaleLowerCase().includes(search) || list.some(o => branchMatch(o.id)) || employees.some(e => e.company===c && matches(e));
          if (!visible) return "";
          const unplaced = employees.filter(e => e.company===c && !byId.has(e.organization_id));
          return `<details class="directoryCompanyBranch" data-tree-key="company:${esc(c)}" ${search || expanded.has("company:"+c) ? "open" : ""}><summary>${selectButton("company",c,c,employees.filter(e => e.company===c).length)}</summary><div class="directoryChildren">${list.map(orgMarkup).join("")}${unplaced.filter(matches).map(e => selectButton("user",e.id,e.name,null,"directoryPerson")).join("")}</div></details>`;
        }).join("");
    }
    function drawPeople() {
      let list = employees.filter(e => (!company || e.company===company) && matches(e));
      let title = employment === "retired" ? "퇴사자" : "전체 사용자", description = "그룹웨어 부서 매핑과 재직 상태를 기준으로 표시합니다.";
      if (selected.kind === "company") {
        list = list.filter(e => e.company===selected.id); title=selected.id;
        description="법인 전체 사용자를 표시합니다.";
      } else if (selected.kind === "org") {
        const o=byId.get(selected.id);
        list=list.filter(e => e.company===o.company && subtree(o.id).has(e.organization_id));
        title=o.name; description=o.company + " · 하위 조직 사용자를 포함합니다.";
      } else if (selected.kind === "user") {
        list=list.filter(e => e.id===selected.id);
        title=employees.find(e => e.id===selected.id)?.name || "사용자";
        description="선택한 사용자의 소속과 연락처입니다.";
      }
      list.sort((a,b)=>a.name.localeCompare(b.name,"ko"));
      panel.innerHTML=`<div class="directorySelectionHead"><div><h2>${esc(title)}</h2><p>${esc(description)}</p></div><span class="directoryCount">${list.length}명</span></div>${list.length ? `<div class="tablewrap mobileCards"><table class="directoryTable"><thead><tr><th>이름</th><th>계정 ID</th><th>상태</th><th>법인</th><th>소속 부서</th><th>이메일</th><th>LDAP 부서</th><th>관리</th></tr></thead><tbody>${list.map(e=>`<tr><td data-label="이름"><b>${esc(e.name)}</b></td><td data-label="계정 ID">${esc(e.groupware_uid || e.directory_uid || "미연결")}</td><td data-label="상태">${esc(e.employment_status_label || (e.active === false ? "퇴사" : "재직"))}</td><td data-label="법인">${esc(e.company_label || e.company)}</td><td data-label="소속 부서">${esc(e.organization)}</td><td data-label="이메일">${e.email ? `<a href="mailto:${esc(e.email)}">${esc(e.email)}</a>` : '<span class="muted">미등록</span>'}</td><td data-label="LDAP 부서">${esc(({synced:"반영 완료",pending:"반영 대기",failed:"반영 실패"})[e.ldap_department?.status] || "미반영")}${e.ldap_department?.message ? `<small class="muted">${esc(e.ldap_department.message)}</small>` : ""}</td><td data-label="관리"><div style="display:flex;gap:4px;flex-wrap:wrap"><button type="button" class="secondary" data-employee-edit="${esc(e.id)}">정보 수정 · LDAP</button>${e.active !== false ? `<button type="button" class="secondary" data-department-edit="${esc(e.id)}">부서만 반영</button>` : ""}</div></td></tr>`).join("")}</tbody></table></div>` : '<div class="directoryEmpty">조건에 맞는 사용자가 없습니다.<br><small>조직을 선택하거나 검색 조건을 변경해주세요.</small></div>'}`;
    }
    panel.onclick = event => {
      const empBtn = event.target.closest("[data-employee-edit]");
      if (empBtn) {
        const emp = employees.find(e => e.id === empBtn.dataset.employeeEdit);
        const curStatus = emp.employment_status || (emp.active === false ? "RESIGNED" : "ACTIVE");
        showDialog("사용자 정보 · 상태 수정 (LDAP 연동)", `<form id="empEditForm">
          <p class="muted">계정: <b>${esc(emp.directory_uid || emp.groupware_uid || "미연결")}</b></p>
          <div class="grid">
            <label>이름 *<input name="name" required maxlength="80" value="${esc(emp.name)}"></label>
            <label>이메일<input name="email" type="email" value="${esc(emp.email || "")}"></label>
            <label>재직 상태 *<select name="employment_status">
              <option value="ACTIVE" ${curStatus === "ACTIVE" ? "selected" : ""}>재직</option>
              <option value="LEAVE" ${curStatus === "LEAVE" ? "selected" : ""}>휴직</option>
              <option value="RESIGNED" ${curStatus === "RESIGNED" ? "selected" : ""}>퇴사 (LDAP 계정 비활성화)</option>
            </select></label>
            <label>법인 · 소속 부서 *<select name="organization_id" required>${orgs.map(o => `<option value="${esc(o.id)}" ${o.id === emp.organization_id ? "selected" : ""}>${esc(o.company + " · " + breadcrumb(o.id))}</option>`).join("")}</select></label>
          </div>
          <p class="muted">저장 시 이름·이메일·부서·상태가 DB와 Synology LDAP에 동시 반영됩니다. <b>퇴사</b>로 변경하면 LDAP 계정이 비활성화되며, 보유 중인 자산은 '분석 및 점검'에 미수거 자산으로 표시됩니다.</p>
          <div class="formError" role="alert"></div>
          <div class="formActions"><button type="button" class="secondary" data-close>취소</button><button type="submit">저장 및 LDAP 반영</button></div>
        </form>`);
        const form = document.getElementById("empEditForm");
        form.onsubmit = ev => {
          ev.preventDefault();
          submit(form, async () => {
            const fd = new FormData(form);
            const r = await call(`/admin/employees/${emp.id}`, {
              method: "PATCH",
              body: {
                expected_version: emp.version,
                name: fd.get("name"),
                email: fd.get("email"),
                employment_status: fd.get("employment_status"),
                organization_id: fd.get("organization_id"),
              },
            });
            closeDialog();
            await people();
            const syncMsg = r.data.ldap_sync?.message ? ` (${r.data.ldap_sync.message})` : "";
            toast("사용자 정보를 저장했습니다." + syncMsg);
          });
        };
        return;
      }
      const button = event.target.closest("[data-department-edit]");
      if (!button) return;
      const employee = employees.find(e => e.id === button.dataset.departmentEdit);
      showDialog("부서 지정 · NAS LDAP 반영", `<form id="departmentForm"><p>${esc(employee.name)} · ${esc(employee.directory_uid || employee.groupware_uid)}</p><label>소속 부서<select name="organization_id" required>${orgs.map(o => `<option value="${esc(o.id)}" ${o.id === employee.organization_id ? "selected" : ""}>${esc(o.company + " · " + breadcrumb(o.id))}</option>`).join("")}</select></label><p class="muted">부서를 저장한 뒤 NAS LDAP 부서 칸에 반영합니다. 실패하면 부서는 저장되며, 같은 버튼으로 다시 반영할 수 있습니다.</p><div class="formError" role="alert"></div><button type="submit">저장 및 LDAP 반영</button></form>`);
      const form = document.getElementById("departmentForm");
      form.onsubmit = event => {
        event.preventDefault();
        submit(form, async () => {
          const result = await call(`/admin/employees/${employee.id}/department`, {method:"POST", body:{organization_id:form.elements.organization_id.value, expected_version:employee.version}});
          closeDialog(); await people();
          toast(result.data.ldap_department.status === "synced" ? "부서 저장 및 NAS LDAP 반영 완료" : "부서는 저장했습니다. LDAP 반영 실패 사유를 확인하세요.");
        });
      };
    };
    main.querySelector("[data-add-company]").onclick = () => {
      showDialog("법인 추가", `<form id="compCreateForm"><label>법인 코드 *<input name="code" required maxlength="20" placeholder="예: BJE"></label><label>법인명 *<input name="name" required maxlength="80" placeholder="예: 범진엔지니어링"></label><div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>법인 추가</button></div></form>`);
      const form = document.getElementById("compCreateForm");
      form.onsubmit = ev => {
        ev.preventDefault();
        submit(form, async () => {
          const fd = new FormData(form);
          await call("/admin/companies", { method: "POST", body: { code: fd.get("code"), name: fd.get("name") } });
          closeDialog();
          await people();
          toast("법인을 추가했습니다.");
        });
      };
    };
    main.querySelector("[data-add-org]").onclick = () => {
      if (!companyList.length) return toast("먼저 법인을 추가하세요.");
      const defComp = selected.kind === "company" ? companyList.find(c => c.code === selected.id)?.id : selected.kind === "org" ? byId.get(selected.id)?.company_id : companyList[0]?.id;
      const defParent = selected.kind === "org" ? selected.id : "";
      showDialog("부서 추가", `<form id="orgCreateForm"><label>법인 *<select name="company_id" required>${companyList.map(c => `<option value="${c.id}" ${c.id === defComp ? "selected" : ""}>${esc(c.code)} (${esc(c.name)})</option>`).join("")}</select></label><label>상위 부서 (선택)<select name="parent_id"><option value="">최상위 부서</option>${orgs.map(o => `<option value="${o.id}" ${o.id === defParent ? "selected" : ""}>${esc(o.company + " · " + breadcrumb(o.id))}</option>`).join("")}</select></label><label>부서명 *<input name="name" required maxlength="80" placeholder="예: IT운영팀"></label><div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>부서 추가</button></div></form>`);
      const form = document.getElementById("orgCreateForm");
      form.onsubmit = ev => {
        ev.preventDefault();
        submit(form, async () => {
          const fd = new FormData(form);
          await call("/admin/organizations/manage", {
            method: "POST",
            body: { company_id: fd.get("company_id"), parent_id: fd.get("parent_id") || null, name: fd.get("name") },
          });
          closeDialog();
          await people();
          toast("부서를 추가했습니다.");
        });
      };
    };
    main.querySelector("[data-edit-selected-node]").onclick = () => {
      if (selected.kind === "company") {
        const comp = companyList.find(c => c.code === selected.id);
        if (!comp) return toast("수정할 법인 정보를 찾지 못했습니다.");
        showDialog("법인 수정", `<form id="compEditForm"><label>법인 코드 *<input name="code" required maxlength="20" value="${esc(comp.code)}"></label><label>법인명 *<input name="name" required maxlength="80" value="${esc(comp.name)}"></label><div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>저장</button></div></form>`);
        const form = document.getElementById("compEditForm");
        form.onsubmit = ev => {
          ev.preventDefault();
          submit(form, async () => {
            const fd = new FormData(form);
            await call(`/admin/companies/${comp.id}`, { method: "PATCH", body: { code: fd.get("code"), name: fd.get("name") } });
            closeDialog();
            await people();
            toast("법인을 수정했습니다.");
          });
        };
      } else if (selected.kind === "org") {
        const org = byId.get(selected.id);
        if (!org) return toast("수정할 부서를 찾지 못했습니다.");
        const sameCompOrgs = orgs.filter(o => o.company === org.company && o.id !== org.id);
        showDialog("부서 수정", `<form id="orgEditForm"><label>부서명 *<input name="name" required maxlength="80" value="${esc(org.name)}"></label><label>상위 부서<select name="parent_id"><option value="">최상위 부서</option>${sameCompOrgs.map(o => `<option value="${o.id}" ${o.id === org.parent_id ? "selected" : ""}>${esc(breadcrumb(o.id))}</option>`).join("")}</select></label><div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>저장</button></div></form>`);
        const form = document.getElementById("orgEditForm");
        form.onsubmit = ev => {
          ev.preventDefault();
          submit(form, async () => {
            const fd = new FormData(form);
            await call(`/admin/organizations/${org.id}`, { method: "PATCH", body: { name: fd.get("name"), parent_id: fd.get("parent_id") || null } });
            closeDialog();
            await people();
            toast("부서를 수정했습니다.");
          });
        };
      } else {
        toast("왼쪽 조직도에서 수정할 법인이나 부서를 먼저 선택하세요.");
      }
    };
    main.querySelector("[data-del-selected-node]").onclick = async () => {
      try {
        if (selected.kind === "company") {
          const comp = companyList.find(c => c.code === selected.id);
          if (!comp) return toast("삭제할 법인을 찾지 못했습니다.");
          if (!confirm(`법인 [${comp.code}]을(를) 삭제할까요? 소속 직원/자산/티켓이 있으면 삭제되지 않습니다.`)) return;
          await call(`/admin/companies/${comp.id}`, { method: "DELETE" });
          toast("법인을 삭제했습니다.");
          await people();
        } else if (selected.kind === "org") {
          const org = byId.get(selected.id);
          if (!org) return toast("삭제할 부서를 찾지 못했습니다.");
          if (!confirm(`부서 [${org.name}]을(를) 삭제할까요? 하위 부서나 소속 직원이 있으면 삭제되지 않습니다.`)) return;
          await call(`/admin/organizations/${org.id}`, { method: "DELETE" });
          toast("부서를 삭제했습니다.");
          await people();
        } else {
          toast("왼쪽 조직도에서 삭제할 법인이나 부서를 먼저 선택하세요.");
        }
      } catch (err) {
        toast(err.message);
      }
    };
    tree.addEventListener("toggle", event => {
      const key=event.target.dataset.treeKey;
      if (key) event.target.open ? expanded.add(key) : expanded.delete(key);
    }, true);
    tree.onclick = event => {
      const button=event.target.closest("[data-directory-kind]");
      if (!button) return;
      event.preventDefault(); event.stopPropagation();
      selected={kind:button.dataset.directoryKind,id:button.dataset.directoryId};
      tree.querySelectorAll(".isSelected").forEach(node=>node.classList.remove("isSelected"));
      button.classList.add("isSelected");
      const url=new URL(location.href);
      if (selected.kind==="org") url.searchParams.set("organization",selected.id);
      else url.searchParams.delete("organization");
      history.replaceState(null,"",url);
      drawPeople();
    };
    document.getElementById("directorySearch").oninput = event => {
      search=event.target.value.trim().toLocaleLowerCase();drawTree();drawPeople();
    };
    document.getElementById("directoryCompany").onchange = event => {
      company=event.target.value;selected={kind:"all",id:""};drawTree();drawPeople();
    };
    main.querySelector("[data-tree-expand]").onclick=()=>{
      companies.forEach(c=>expanded.add("company:"+c));orgs.forEach(o=>expanded.add("org:"+o.id));drawTree();
    };
    main.querySelector("[data-tree-collapse]").onclick=()=>{expanded.clear();drawTree();};
    drawTree();drawPeople();
  }
  async function portalHome() {
    const [openResult, doneResult, assetResult, noticeResult, helpResult] = await Promise.all([
      call("/portal/tickets?queue=open"),
      call("/portal/tickets?queue=done"),
      call("/portal/assets"),
      call("/portal/content/articles?kind=NOTICE&page_size=5"),
      call("/portal/content/articles?kind=HELP&page_size=6"),
    ]);
    main.innerHTML =
      heading(
        `${me.name}님, 어떤 도움이 필요하신가요?`,
        "오류 화면을 붙여넣어 지원을 요청하면 담당자가 확인합니다.",
        "<button data-new-ticket>＋ 지원 요청</button>",
      ) +
      portalBoardHome(noticeResult,helpResult) +
      `<div class="cards"><a class="card" href="/portal/assets"><span>내 자산</span><strong>${assetResult.meta.total}</strong></a><a class="card" href="/portal/requests?queue=open"><span>내 요청 (진행 중)</span><strong>${openResult.meta.total}</strong></a><a class="card" href="/portal/requests?queue=done"><span>종료된 요청</span><strong>${doneResult.meta.total}</strong></a></div><h2 class="sectionGap">내 자산</h2><div class="userDirectory">${
        assetResult.data
          .slice(0, 6)
          .map(
            (a) =>
              `<article class="insightCard">${pill(a.status_label)}<h3 class="sectionGap">${esc(a.model)}</h3><p class="muted">${esc(a.number)}</p><div class="actions"><a href="/portal/assets?asset=${a.id}">상세 보기</a><button data-request-asset="${a.id}">문제 신고</button></div></article>`,
          )
          .join("") || '<p class="muted">현재 배정된 자산이 없습니다.</p>'
      }</div><div class="portalListHead sectionGap"><h2>내 요청 (진행 중)</h2><a class="pill portalMoreLink" href="/portal/requests?queue=open">전체 보기 →</a></div>${rows(openResult.data.slice(0, 6))}<div class="portalListHead sectionGap"><h2>종료된 요청</h2><a class="pill portalMoreLink" href="/portal/requests?queue=done">전체 보기 →</a></div>${rows(doneResult.data.slice(0, 6))}`;
  }
  async function submit(form, fn) {
    const button = form.querySelector(
      'button[type="submit"],button:not([type])',
    );
    if (button) button.disabled = true;
    try {
      await fn();
    } catch (error) {
      const node = form.querySelector(".formError");
      if (node) {
        node.className = "formError notice error";
        node.textContent = error.message;
      } else toast(error.message);
    } finally {
      if (button && button.isConnected) button.disabled = false;
    }
  }
  function closeDialog(force = false) {
    const boardForm=dialog.querySelector('#boardEditor');
    if(!force&&boardForm?.dataset.dirty==='true'&&!confirm('저장하지 않은 게시글 변경사항을 닫을까요?'))return;
    const form = dialog.querySelector("#ticketForm");
    if (
      !force &&
      form?.dataset.dirty === "true" &&
      !confirm("작성 중인 요청을 닫을까요? 임시 첨부는 정리됩니다.")
    )
      return;
    dialog.close();
  }
  dialog.addEventListener("input", () => {
    const boardForm=dialog.querySelector('#boardEditor');if(boardForm)boardForm.dataset.dirty='true';
    const form = dialog.querySelector("#ticketForm");
    if (form) form.dataset.dirty = "true";
  });
  dialog.addEventListener("cancel", (e) => {
    const boardForm=dialog.querySelector('#boardEditor');
    if(boardForm?.dataset.dirty==='true'&&!confirm('저장하지 않은 게시글 변경사항을 닫을까요?')){e.preventDefault();return;}
    if (
      dialog.querySelector("#ticketForm")?.dataset.dirty === "true" &&
      !confirm("작성 중인 요청을 닫을까요?")
    )
      e.preventDefault();
  });
  function showDialog(title, body) {
    if (dialog.open) dialog.close();
    dialog.innerHTML = `<div class="modalHead"><h2 id="editorTitle">${esc(title)}</h2><button type="button" class="secondary" data-close>닫기 ×</button></div>${body}`;
    dialog.showModal();
    dialog.querySelector("input,textarea,select,button")?.focus();
  }
  async function newTicket(assetId = "") {
    const people = portal
      ? []
      : (await call("/admin/employees?purpose=request")).data;
    if (!portal && !people.length) {
      toast("접수할 수 있는 직원·지원팀 범위를 설정해주세요.");
      return;
    }
    const categories = activeTicketCategories();
    const types = activeTicketTypes();
    const initialCategory = categories[0];
    const initialType = initialCategory?.default_type && types.some((t) => t.code === initialCategory.default_type)
      ? initialCategory.default_type
      : types[0]?.code || "INCIDENT";
    showDialog(
      "새 지원 요청",
      `<form id="ticketForm"><fieldset class="formSection"><legend>무엇을 도와드릴까요?</legend><div class="grid"><label class="fullRow">제목 *<input name="title" required maxlength="200" placeholder="예: 노트북 화면이 깜빡여요"></label>${!portal ? `<label>요청자 *<select name="requester_id">${people.map((p) => `<option value="${p.id}">${esc(p.name)} · ${esc(p.organization)}</option>`).join("")}</select></label>` : `<label>요청자<input value="${esc(me.name)}" readonly></label>`}<label>문의 종류 *<select name="category">${categories.map((c) => `<option value="${esc(c.code)}">${esc(c.name)} (${esc(c.code)})</option>`).join("")}</select></label><label>요청 유형 *<select name="type">${types.map((t) => `<option value="${esc(t.code)}" ${t.code === initialType ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></label><label class="fullRow">관련 자산 (선택)<select name="asset_ids" multiple size="3" aria-describedby="assetHelp"></select><p class="fieldHelp" id="assetHelp">문제가 있는 자산을 선택하세요. 생성될 티켓 번호 예시: <b id="ticketNumberPreview">${esc(formatTicketPreview(initialCategory?.code || "SW"))}</b></p></label><label class="fullRow">상세 내용 *<textarea name="body" required maxlength="20000" rows="5" placeholder="언제부터 어떤 문제가 발생했나요? 오류 화면을 복사해 붙여넣으면 첨부됩니다."></textarea></label></div></fieldset>${ItamUploads.markup()}<div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button type="submit">지원 요청 보내기</button></div></form>`,
    );
    const form = document.getElementById("ticketForm");
    form.elements.category.addEventListener("change", () => {
      const cat = categories.find((c) => c.code === form.elements.category.value);
      const preview = document.getElementById("ticketNumberPreview");
      if (preview) preview.textContent = formatTicketPreview(cat?.code || form.elements.category.value);
      if (cat?.default_type && types.some((t) => t.code === cat.default_type)) {
        form.elements.type.value = cat.default_type;
      }
    });
    form.onsubmit = (event) => event.preventDefault();
    const sendButton = form.querySelector('[type="submit"]');
    sendButton.disabled = true;
    composer = new ItamUploads(form, call);
    const localComposer = composer;
    const key = uuid4();
    let committed = false;
    dialog.addEventListener("close", () => localComposer.dispose(committed), {
      once: true,
    });
    async function loadAssets() {
      const data = portal
        ? await call("/portal/assets")
        : await call(
            `/admin/employees/${form.elements.requester_id.value}/assets`,
          );
      form.elements.asset_ids.innerHTML = data.data
        .map(
          (a) =>
            `<option value="${a.id}" ${a.id === assetId ? "selected" : ""}>${esc(a.number)} · ${esc(a.model)}</option>`,
        )
        .join("");
    }
    if (!portal)
      form.elements.requester_id.onchange = () =>
        loadAssets().catch((e) => toast(e.message));
    try {
      await loadAssets();
    } catch (error) {
      const help = form.querySelector(".formError");
      help.className = "formError notice error";
      help.textContent =
        "자산 목록을 불러오지 못했습니다. 자산을 선택하지 않는 일반 문의는 등록할 수 있습니다.";
    }
    sendButton.disabled = false;
    if (window.ITSM?.afterNewTicketDialog) {
      window.ITSM.afterNewTicketDialog({ form, portal, call, esc });
    }
    form.onsubmit = (e) => {
      e.preventDefault();
      submit(form, async () => {
        const f = new FormData(form),
          files = await localComposer.ready();
        const payload = {
          title: f.get("title"),
          body: f.get("body"),
          type: f.get("type"),
          category: f.get("category"),
          asset_ids: f.getAll("asset_ids"),
          ...files,
        };
        if (!portal) payload.requester_id = f.get("requester_id");
        const result = await call(`/${area}/tickets`, {
          method: "POST",
          body: payload,
          headers: { "Idempotency-Key": key },
        });
        committed = true;
        closeDialog(true);
        location.href = ticketPath(result.data.id);
      });
    };
  }
  function transitionDialog(status) {
    const titles = {
      RESOLVED: "해결 처리 (처리 완료)",
      CLOSED: "티켓 종료 확인",
      WAITING_REQUESTER: "요청자 추가 확인 요청",
      WAITING_VENDOR: "외부 업체 확인 대기",
      IN_PROGRESS: "문의 처리 재개",
    };
    const descriptions = {
      RESOLVED:
        "해결 상태로 변경하며 채팅창에 해결 처리 알림과 처리 내용을 남깁니다.",
      CLOSED:
        "티켓을 최종 종료하며 채팅창에 '해당 문의가 해결되어 티켓이 종료됩니다.' 알림을 표시합니다.",
    };
    const defaultReason =
      status === "CLOSED"
        ? portal
          ? "해결 내용을 확인하여 문의를 종료합니다."
          : "문의 사항 처리가 완료되어 티켓을 종료합니다."
        : "";
    showDialog(
      titles[status] || "처리 상태 변경",
      `<form id="transitionForm"><p>${esc(descriptions[status] || `${states[status]} 상태로 변경합니다. 입력한 내용은 대화창에 함께 기록됩니다.`)}</p><label>처리 내용 · 사유 *<textarea name="reason" required rows="4" maxlength="20000" placeholder="처리 결과나 안내 메시지를 입력하세요.">${esc(defaultReason)}</textarea></label><div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>${status === "CLOSED" ? "티켓 종료" : status === "RESOLVED" ? "해결 완료 등록" : "상태 변경"}</button></div></form>`,
    );
    const form = document.getElementById("transitionForm");
    form.onsubmit = (e) => {
      e.preventDefault();
      submit(form, async () => {
        await call(`/${area}/tickets/${currentTicket.id}/transition`, {
          method: "POST",
          body: {
            status,
            reason: new FormData(form).get("reason"),
            expected_version: currentTicket.version,
          },
        });
        closeDialog();
        await ticketDetail(currentTicket.id);
        toast("처리 상태를 변경했습니다.");
      });
    };
  }
  async function newAsset() { return assetEditor(null); }
  async function assetEditor(asset) {
    const orgs = (await call("/admin/organizations?purpose=asset")).data;
    if (!orgs.length) return toast("자산을 등록할 법인·조직 범위를 먼저 설정해주세요.");
    const meta = asset?.legacy_data || {}, sw = meta.software || {};
    const v = (key) => esc(meta[key] || "");
    const orgValue = asset?.organization_id || orgs[0].id;
    showDialog(asset ? "자산 정보 수정" : "자산 등록", `<form id="assetForm">
      <fieldset class="formSection"><legend>기본 정보</legend><div class="grid">
        <label>관리 조직<select name="organization_id">${orgs.map(o => `<option value="${o.id}" ${o.id === orgValue ? "selected" : ""}>${esc(o.company)} / ${esc(o.name)}</option>`).join("")}</select></label>
        <label>장비 구분<select name="category"><option value="PC" ${asset?.category === "PC" || !asset ? "selected" : ""}>PC</option><option value="모니터" ${asset?.category === "모니터" ? "selected" : ""}>모니터</option></select></label>
        <label>PC 유형<select name="device_type"><option value="NOTEBOOK" ${meta.device_type !== "DESKTOP" ? "selected" : ""}>노트북</option><option value="DESKTOP" ${meta.device_type === "DESKTOP" ? "selected" : ""}>데스크톱</option></select></label>
        <label>관리번호<input name="number" maxlength="80" value="${esc(asset?.number || "")}" ${asset ? "required" : ""} placeholder="비워두면 자동 채번"></label>
        <label>제조사<input name="maker" maxlength="80" value="${esc(asset?.maker || "")}"></label>
        <label>모델 *<input name="model" maxlength="160" value="${esc(asset?.model || "")}" required></label>
        <label>일련번호<input name="serial" maxlength="160" value="${esc(asset?.serial || "")}"></label>
        ${asset ? `<label>상태<select name="status">${[["IN_USE","사용"],["IN_STOCK","보관"],["REPAIR","수리"],["LOST","분실"],["DISPOSED","폐기"]].map(([key,label]) => `<option value="${key}" ${asset.status === key ? "selected" : ""}>${label}</option>`).join("")}</select></label>` : ""}
      </div></fieldset>
      <fieldset class="formSection"><legend>상세 사양</legend><div class="grid">
        <label>CPU<input name="cpu" maxlength="160" value="${v("cpu")}"></label><label>비트<input name="bits" maxlength="40" value="${v("bits")}"></label><label>RAM<input name="ram" maxlength="80" value="${v("ram")}"></label>
        <label>SSD<input name="ssd" maxlength="80" value="${v("ssd")}"></label><label>HDD<input name="hdd" maxlength="80" value="${v("hdd")}"></label>
        <label>그래픽<input name="gpu" maxlength="160" value="${v("gpu")}"></label><label>운영체제<input name="os" maxlength="120" value="${v("os")}"></label>
        <label>OS 에디션<input name="os_edition" maxlength="120" value="${v("os_edition")}"></label><label>화면 크기<input name="size" maxlength="40" value="${v("size")}"></label>
        <label>${asset?.category === "모니터" ? "제조일" : "구입일"}<input type="date" name="${asset?.category === "모니터" ? "manufacture_date" : "purchase_date"}" value="${v(asset?.category === "모니터" ? "manufacture_date" : "purchase_date")}"></label><label class="fullRow">비고<textarea name="note" maxlength="2000">${v("note")}</textarea></label>
      </div></fieldset>
      <fieldset class="formSection"><legend>소프트웨어</legend><div class="grid">
        <label>Office<input name="sw_office" maxlength="120" value="${esc(sw.office || "")}"></label><label>한글<input name="sw_hangul" maxlength="120" value="${esc(sw.hangul || "")}"></label>
        <label>SAP<input name="sw_sap" maxlength="120" value="${esc(sw.sap || "")}"></label><label>백신<input name="sw_antivirus" maxlength="120" value="${esc(sw.antivirus || "")}"></label>
        <label>Docuone<input name="sw_docuone" maxlength="120" value="${esc(sw.docuone || "")}"></label><label>OfficeKeeper<input name="sw_officekeeper" maxlength="120" value="${esc(sw.officekeeper || "")}"></label>
        <label class="fullRow">기타<input name="sw_other" maxlength="500" value="${esc(sw.other || "")}"></label>
      </div></fieldset>
      <p class="fieldHelp">${asset ? "수정 내용은 변경 이력에 기록됩니다." : "새 자산은 보관 상태로 등록됩니다. 저장 후 직원에게 배정할 수 있습니다."}</p>
      <div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>${asset ? "변경 저장" : "자산 등록"}</button></div></form>`);
    const form = document.getElementById("assetForm");
    const dateField = form.querySelector('input[type="date"]');
    if (dateField && form.elements.category) {
      form.elements.category.onchange = () => {
        const isMonitor = form.elements.category.value === "모니터";
        dateField.name = isMonitor ? "manufacture_date" : "purchase_date";
        dateField.parentElement.firstChild.textContent = isMonitor ? "제조일" : "구입일";
      };
    }
    form.onsubmit = (event) => {
      event.preventDefault();
      submit(form, async () => {
        const values = Object.fromEntries(new FormData(form));
        const legacy_data = {
          device_type: values.device_type, cpu: values.cpu, bits: values.bits, ram: values.ram, ssd: values.ssd,
          hdd: values.hdd, gpu: values.gpu, os: values.os, os_edition: values.os_edition,
          size: values.size, purchase_date: values.purchase_date, manufacture_date: values.manufacture_date, note: values.note,
          software: {office: values.sw_office, hangul: values.sw_hangul, sap: values.sw_sap,
            antivirus: values.sw_antivirus, docuone: values.sw_docuone,
            officekeeper: values.sw_officekeeper, other: values.sw_other},
        };
        Object.keys(legacy_data).forEach(key => { if (legacy_data[key] === "") delete legacy_data[key]; });
        Object.keys(legacy_data.software).forEach(key => { if (!legacy_data.software[key]) delete legacy_data.software[key]; });
        const payload = {organization_id: values.organization_id, number: values.number, category: values.category,
          maker: values.maker, model: values.model, serial: values.serial, legacy_data};
        if (asset) {
          payload.expected_version = asset.version;
          payload.status = values.status;
          const result = await call(`/admin/assets/${asset.id}`, {method:"PATCH", body:payload});
          closeDialog(); await assetDetail(result.data.id); toast("자산 정보를 수정했습니다.");
        } else {
          payload.device_type = values.device_type;
          const result = await call("/admin/assets", {method:"POST", body:payload});
          closeDialog(); location.href = "/admin/assets?asset=" + result.data.id;
        }
      });
    };
  }
  async function assignDialog(id, version) {
    const people = (await call("/admin/employees?purpose=assignment")).data;
    showDialog(
      "직원에게 자산 배정",
      `<form id="assignForm"><label>사용 직원<select name="employee_id" required>${people.map((e) => `<option value="${e.id}">${esc(e.name)} · ${esc(e.company)} / ${esc(e.organization)}</option>`).join("")}</select></label><p class="fieldHelp">같은 법인의 재직 직원에게만 배정할 수 있습니다.</p><div class="formError" role="alert"></div><div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>배정 확인</button></div></form>`,
    );
    const form = document.getElementById("assignForm");
    form.onsubmit = (e) => {
      e.preventDefault();
      submit(form, async () => {
        await call(`/admin/assets/${id}/assign`, {
          method: "POST",
          body: {
            expected_version: version,
            employee_id: new FormData(form).get("employee_id"),
          },
        });
        closeDialog();
        await assetDetail(id);
        toast("자산을 배정했습니다.");
      });
    };
  }
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    try {
      if (button.hasAttribute("data-new-ticket")) await newTicket();
      else if (button.hasAttribute("data-new-asset")) await newAsset();
      else if (button.hasAttribute("data-new-maintenance")) await maintenanceEditor(null);
      else if (button.dataset.editContract) {
        const contract = (await call("/admin/maintenance")).data.find(c => c.id === button.dataset.editContract);
        if (!contract) throw Error("계약 정보를 찾을 수 없습니다.");
        await maintenanceEditor(contract);
      }
      else if (button.dataset.requestAsset)
        await newTicket(button.dataset.requestAsset);
      else if (button.dataset.href) location.href = button.dataset.href;
      else if (button.hasAttribute("data-close")) closeDialog();
      else if (button.hasAttribute("data-reload")) await render();
      else if (button.dataset.transition)
        transitionDialog(button.dataset.transition);
      else if (button.hasAttribute("data-claim")) {
        button.disabled = true;
        await call(`/admin/tickets/${currentTicket.id}/claim`, {
          method: "POST",
          body: { expected_version: currentTicket.version },
        });
        await ticketDetail(currentTicket.id);
        toast("요청을 담당하게 되었습니다.");
      } else if (button.dataset.labelAsset || button.hasAttribute("data-label-selected")) {
        const assetIds = button.dataset.labelAsset
          ? [button.dataset.labelAsset]
          : [...document.querySelectorAll(".assetSelect:checked")].map(input => input.value);
        if (!assetIds.length) throw Error("라벨을 출력할 자산을 선택하세요.");
        const response = await fetch("/api/v1/admin/assets/labels", {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": document.querySelector('meta[name="csrf-token"]').content,
          },
          body: JSON.stringify({asset_ids: assetIds}),
        });
        if (!response.ok) {
          const result = await response.json().catch(() => ({}));
          throw Error(result.error?.message || "라벨 PDF를 만들지 못했습니다.");
        }
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url; link.download = "Bumjin_QR_labels.pdf"; link.click();
        URL.revokeObjectURL(url);
      } else if (button.dataset.editAsset) {
        const asset = (await call(`/admin/assets/${button.dataset.editAsset}`)).data;
        await assetEditor(asset);
      } else if (button.dataset.assignAsset)
        await assignDialog(
          button.dataset.assignAsset,
          Number(button.dataset.version),
        );
      else if (
        button.dataset.returnAsset &&
        confirm("현재 사용자 배정을 해제하고 보관 상태로 반납할까요?")
      ) {
        await call(`/admin/assets/${button.dataset.returnAsset}/return`, {
          method: "POST",
          body: { expected_version: Number(button.dataset.version) },
        });
        await assetDetail(button.dataset.returnAsset);
      }
    } catch (error) {
      toast(error.message);
      button.disabled = false;
    }
  });
  document.addEventListener("change", event => {
    if (event.target.matches("[data-select-all-assets]")) {
      document.querySelectorAll(".assetSelect").forEach(input => { input.checked = event.target.checked; });
    }
    if (event.target.matches(".assetSelect, [data-select-all-assets]")) {
      const selected = document.querySelectorAll(".assetSelect:checked").length;
      const action = document.querySelector("[data-label-selected]");
      if (action) { action.disabled = selected === 0; action.textContent = `선택 라벨 PDF (${selected})`; }
      const all = document.querySelector("[data-select-all-assets]");
      if (all) all.checked = selected > 0 && selected === document.querySelectorAll(".assetSelect").length;
    }
  });
  async function adminSettings() {
    const [mailResult, ldapResult, systemResult, grantResult, accessResult] = await Promise.all([
      call('/admin/settings/mail'), call('/admin/settings/ldap'), call('/admin/settings/system'), call('/admin/settings/grants'), call('/admin/settings/access')
    ]);
    const labels = {
      ENABLED:'메일 알림 사용',PUBLIC_BASE_URL:'프로그램 접속 주소',FROM_EMAIL:'보내는 이메일',FROM_NAME:'공통 발신자 표시명',REPLY_ADDRESS:'답장 수신 이메일',NOTIFY_EMAILS:'공통 알람 수신 이메일 (쉼표 구분)',
      SMTP_HOST:'SMTP 호스트',SMTP_PORT:'SMTP 포트',SMTP_USER:'SMTP 계정',SMTP_PASSWORD:'SMTP 비밀번호',SMTP_USE_TLS:'STARTTLS 사용 (587)',SMTP_USE_SSL:'SSL 사용 (465)',
      INBOUND_ENABLED:'메일 답장 자동 등록',IMAP_HOST:'IMAP 호스트',IMAP_PORT:'IMAP 포트',IMAP_USER:'IMAP 계정',IMAP_PASSWORD:'IMAP 비밀번호',IMAP_FOLDER:'수신 폴더',IMAP_CA_FILE:'IMAP CA 인증서 경로',AUTH_SERV_ID:'수신 인증 게이트웨이 ID',
      LDAP_HOST:'LDAP 호스트',LDAP_PORT:'LDAPS 포트',LDAP_BASE_DN:'Base DN',LDAP_BIND_DN:'연결 계정 Bind DN',LDAP_BIND_PASSWORD:'연결 비밀번호',LDAP_CA_FILE:'CA 인증서 경로',LDAP_DIRECTORY_SOURCE:'디렉터리 소스 이름',LDAP_ID_ATTRIBUTE:'사용자 고유 ID 속성',LDAP_USER_FILTER:'사용자 조회 필터',LDAP_DEPARTMENT_ATTRIBUTE:'NAS 부서 속성',LDAP_DEPARTMENT_WRITE_ENABLED:'NAS 부서 쓰기 사용',LDAP_TLS_VERIFY:'LDAPS 인증서 검증'
    };
    Object.assign(labels,{VPN_WRITE_ENABLED:'VPN 그룹 쓰기 사용',PASSWORD_WRITE_ENABLED:'NAS 비밀번호 변경 사용',PASSWORD_RECOVERY_ENABLED:'이메일 비밀번호 재설정 사용',EXPIRY_DISABLE_ACCOUNT:'만료 시 LDAP description에 DISABLED 표시',LDAP_USERS_DN:'LDAP 사용자 Base DN (선택)',LDAP_GROUPS_DN:'LDAP 그룹 Base DN',GROUP_MEMBER_ATTRIBUTE:'그룹 멤버 속성 (member 또는 memberUid)',VPN_GROUPS:'관리할 그룹 (|로 구분)',PERIOD_GROUPS:'기간 설정 그룹 (|로 구분)',SYSTEM_GROUPS:'제외 시스템 그룹 (|로 구분)',GW_VPN_GROUP:'그룹웨어 VPN 대상 그룹',DEFAULT_VPN_DAYS:'기간 파싱 실패 시 기본 일수',GW_URL:'그룹웨어 HTTPS 주소',GW_USERNAME:'그룹웨어 연동 계정',GW_PASSWORD:'그룹웨어 비밀번호',GW_COOKIE:'그룹웨어 세션 쿠키 (선택)',GW_CA_FILE:'그룹웨어 CA 인증서 경로',ADMIN_NOTIFY_EMAIL:'만료·동기화 알림 관리자 참조(CC) 이메일',VPN_INTERNAL_URL:'VPN 내부 안내 주소 (선택)',VPN_EXTERNAL_URL:'VPN 외부 안내 주소 (선택)'});
    const booleans = new Set(['ENABLED','SMTP_USE_TLS','SMTP_USE_SSL','INBOUND_ENABLED','LDAP_DEPARTMENT_WRITE_ENABLED','LDAP_TLS_VERIFY','VPN_WRITE_ENABLED','PASSWORD_WRITE_ENABLED','PASSWORD_RECOVERY_ENABLED','EXPIRY_DISABLE_ACCOUNT']);
    function fields(group, result) {
      const d=result.data;
      return Object.keys(labels).filter(k => Object.hasOwn(d.values,k)||Object.hasOwn(d.secret_configured,k)).map(k => {
        const secret=k.endsWith('PASSWORD')||k==='GW_COOKIE', value=d.values[k] ?? '';
        return `<label>${esc(labels[k])}${booleans.has(k) ? `<select name="${k}"><option value="0" ${String(value)==='0'?'selected':''}>꺼짐</option><option value="1" ${String(value)==='1'?'selected':''}>켜짐</option></select>` : `<input name="${k}" type="${secret?'password':k.endsWith('PORT')?'number':'text'}" ${k.endsWith('PORT')?'min="1" max="65535"':''} value="${secret?'':esc(value)}" ${secret?'autocomplete="new-password"':''} placeholder="${secret?(d.secret_configured[k]?'저장됨 · 빈칸이면 유지':'새 비밀번호 입력'):''}">`}</label>`;
      }).join('');
    }
    const roleNames={system_admin:'시스템 관리자',asset_manager:'자산 관리자',support_agent:'티켓 담당자',organization_manager:'조직 관리자'};
    main.innerHTML = heading('관리자 설정', `로그 표시 시간대: ${me.time_zone}. 권한과 연결 설정 변경 이력을 기록합니다.`) + `
      <nav class="settingsTabs" aria-label="설정 종류">${[['permissions','사용자 권한'],['ticket','티켓 · 문의 종류'],['board','공지 · 도움말'],['mail','SMTP · 수신 메일'],['ldap','LDAP 연결'],['access','VPN · NAS'],['system','시간대'],['history','변경 이력']].map(([id,label])=>`<button class="secondary" data-settings-tab="${id}" aria-pressed="${id==='permissions'}">${label}</button>`).join('')}</nav>
      <section data-settings-panel="permissions" class="settingsPanel"><h2>LDAP 사용자 관리자 권한</h2><p>처음에는 관리자 권한이 부여된 계정만 표시됩니다. 일반 사용자에게 권한을 추가하려면 이름 또는 LDAP 계정으로 검색하세요.</p><form id="settingsUserSearch" class="toolbar"><input name="q" aria-label="LDAP 사용자 검색" placeholder="이름 또는 LDAP 계정 검색"><button type="submit">검색</button><button type="button" class="secondary" id="settingsUserSearchReset" hidden>권한 보유 계정만 보기</button></form><div id="settingsAccounts"></div>
      <form id="grantForm"><h3 id="selectedAccount">사용자를 선택하세요</h3><input type="hidden" name="employee_id"><div class="roleCheckSection"><span class="roleCheckTitle">부여할 권한 (다중 선택 가능)</span><div class="roleCheckboxGroup">${grantResult.data.roles.map(r=>`<label class="roleCheckboxItem"><input type="checkbox" name="roles" value="${esc(r)}"><span><b>${esc(roleNames[r]||r)}</b><small>${r==='system_admin'?'전체 범위만 가능':r==='support_agent'?'지원팀 선택 필수':r==='asset_manager'?'자산·유지보수 관리':'조직·직원 관리'}</small></span></label>`).join('')}</div></div><div class="grid"><label>권한 범위<select name="scope_type"><option value="COMPANY">선택 법인</option><option value="GLOBAL">전체 법인</option></select></label><label>법인<select name="company_id">${grantResult.data.companies.map(c=>`<option value="${c.id}">${esc(c.code)}</option>`).join('')}</select></label><label>지원팀 (티켓 담당자)<select name="team_id"><option value="">선택</option>${grantResult.data.teams.map(t=>`<option value="${t.id}">${esc(t.name)}</option>`).join('')}</select></label></div><p class="muted" id="grantScopeHelp">시스템 관리자는 전체 법인 범위를 사용합니다. 티켓 담당자를 선택한 경우 지원팀도 선택하세요.</p><div class="formError" role="alert"></div><button type="submit">선택한 권한 부여</button></form></section>
      <section data-settings-panel="ticket" class="settingsPanel" hidden></section>
      ${[['mail','SMTP · 수신 메일',mailResult],['ldap','LDAP 연결',ldapResult],['access','VPN · NAS',accessResult]].map(([group,title,result])=>`<section data-settings-panel="${group}" class="settingsPanel" hidden><h2>${title}</h2><p>${group==='access'?'VPN 그룹과 비밀번호 쓰기는 기본 꺼짐입니다. LDAP 연결 테스트 후 테스트 계정으로 검증하세요. 그룹웨어 연동은 계정/비밀번호 또는 세션 쿠키를 사용합니다.':group==='mail'?'발송은 SMTP, 메일 답장 등록은 IMAP 설정을 사용합니다. 수신 게이트웨이 인증 설정을 확인한 뒤 자동 등록을 켜세요.':'기존 LDAP 계정 연결·로그인·부서 반영에 같은 설정을 사용합니다. LDAPS 인증서를 검증합니다.'}</p>${!result.data.encryption_ready?'<div class="notice">비밀번호 저장 전에 서버 암호화 키를 설정해야 합니다. ADMIN_SETTINGS.md를 확인하세요.</div>':''}<form data-settings-form="${group}" data-version="${result.data.version}"><div class="grid">${fields(group,result)}</div><p class="muted">비밀번호 빈칸은 기존 값을 유지합니다. 연결 테스트는 저장한 값으로 인증만 확인합니다.</p><div class="formError" role="alert"></div><div class="actions"><button type="submit">설정 저장</button>${group!=='access'?`<button type="button" class="secondary" data-connection-test="${group}">저장한 연결 테스트</button>`:''}${group==='ldap'?`<button type="button" class="secondary" data-ldap-import>LDAP 사용자·조직 가져오기</button>`:''}</div></form><p data-test-result="${group}" role="status"></p></section>`).join('')}
      <section data-settings-panel="system" class="settingsPanel" hidden><h2>시간대 설정</h2><p>업무 처리 기록은 UTC로 저장하고 선택한 시간대로 표시합니다. 서버 시계는 운영체제의 NTP 설정을 사용합니다.</p><form data-settings-form="system" data-version="${systemResult.data.version}"><label>업무 표시 시간대<select name="TIME_ZONE">${systemResult.data.timezones.map(z=>`<option value="${esc(z)}" ${z===systemResult.data.values.TIME_ZONE?'selected':''}>${esc(z)}</option>`).join('')}</select></label><p>현재 시각: <b>${esc(date(new Date().toISOString()))}</b></p><div class="formError" role="alert"></div><button type="submit">시간대 저장</button></form></section>
      <section data-settings-panel="board" class="settingsPanel" hidden></section><section data-settings-panel="history" class="settingsPanel" hidden><h2>설정 · 권한 변경 이력</h2><div id="settingsHistory"></div></section>`;
    function tab(name) {
      main.querySelectorAll('[data-settings-panel]').forEach(p=>p.hidden=p.dataset.settingsPanel!==name);
      main.querySelectorAll('[data-settings-tab]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.settingsTab===name)));
    }
    main.querySelectorAll('[data-settings-tab]').forEach(b=>b.onclick=()=>tab(b.dataset.settingsTab));
    main.querySelectorAll('[data-settings-form]').forEach(form=>form.onsubmit=event=>{
      event.preventDefault();submit(form,async()=>{
        const group=form.dataset.settingsForm, values=Object.fromEntries(new FormData(form));
        const result=await call('/admin/settings/'+group,{method:'PATCH',body:{values,version:Number(form.dataset.version)}});
        form.dataset.version=result.data.version;
        form.querySelectorAll('input[type="password"]').forEach(input=>{input.value='';input.placeholder='저장됨 · 빈칸이면 유지';});
        if(group==='system') {me.time_zone=values.TIME_ZONE;await adminSettings();tab('system');}
        toast('설정을 저장했습니다.');await loadHistory();
      });
    });
    main.querySelectorAll('[data-connection-test]').forEach(button=>button.onclick=async()=>{
      const group=button.dataset.connectionTest;button.disabled=true;
      try {const r=await call(`/admin/settings/${group}/test`,{method:'POST',body:{}});main.querySelector(`[data-test-result="${group}"]`).textContent=r.data.message;await loadHistory();}
      catch(error){toast(error.message);}finally{button.disabled=false;}
    });
    const ldapImportBtn = main.querySelector('[data-ldap-import]');
    if (ldapImportBtn) ldapImportBtn.onclick = async () => {
      ldapImportBtn.disabled = true;
      try {
        const r = await call('/admin/settings/ldap/import', { method: 'POST', body: {} });
        const d = r.data;
        const msg = `LDAP 동기화 완료 (조회 ${d.total_scanned}명 · 신규 ${d.created_users}명 · 갱신 ${d.updated_users}명)`;
        main.querySelector('[data-test-result="ldap"]').textContent = msg;
        toast(msg);
        await loadAccounts(1);
        await loadHistory();
      } catch (error) {
        toast(error.message);
      } finally {
        ldapImportBtn.disabled = false;
      }
    };
    let accountPage=1, query='';
    const searchForm=document.getElementById('settingsUserSearch');
    const searchResetBtn=document.getElementById('settingsUserSearchReset');
    async function loadAccounts(page=1) {
      const trimmedQuery=query.trim();
      const result=await call('/admin/settings/accounts?'+new URLSearchParams({q:trimmedQuery,page,page_size:20}));accountPage=page;
      if(searchResetBtn)searchResetBtn.hidden=!trimmedQuery;
      const target=document.getElementById('settingsAccounts');
      const headerHtml=trimmedQuery
        ?`<div class="accountsHeaderBar"><small>검색어 "<b>${esc(trimmedQuery)}</b>" 결과 (일반 사용자 포함 ${result.meta.total}명)</small></div>`
        :`<div class="accountsHeaderBar"><small>관리자 권한 보유 계정 (${result.meta.total}명)</small></div>`;
      const emptyMsg=trimmedQuery
        ?'<p class="muted">검색된 LDAP 사용자가 없습니다. 이름·LDAP 계정을 다시 확인하거나 LDAP 동기화를 실행하세요.</p>'
        :'<p class="muted">권한이 부여된 계정이 없습니다. 위 검색창에서 이름 또는 LDAP 계정을 검색해 권한을 부여하세요.</p>';
      target.innerHTML=headerHtml+(result.data.map(e=>`<article class="settingsAccount"><button type="button" class="secondary" data-pick-account="${e.id}">${esc(e.name)} · ${esc(e.uid)} · ${esc(e.company)}</button><div>${e.grants.map(g=>`<span>${esc(roleNames[g.role]||g.role)} · ${g.scope_type==='GLOBAL'?'전체':esc(grantResult.data.companies.find(c=>c.id===g.company_id)?.code||'법인')} <button type="button" class="secondary" data-revoke-grant="${g.id}">해제</button></span>`).join('')||'<small>관리 권한 없음 (일반 사용자)</small>'}</div></article>`).join('')||emptyMsg);
      target.innerHTML+=`<div class="page"><span>${result.meta.total}명 · ${page}페이지</span>${page>1?'<button type="button" class="secondary" data-account-prev>이전</button>':''}${page*result.meta.page_size<result.meta.total?'<button type="button" class="secondary" data-account-next>다음</button>':''}</div>`;
      target.querySelectorAll('[data-pick-account]').forEach(button=>button.onclick=()=>{
        const e=result.data.find(e=>e.id===button.dataset.pickAccount);
        document.getElementById('grantForm').elements.employee_id.value=e.id;
        document.getElementById('selectedAccount').textContent=`선택된 사용자: ${e.name} · ${e.uid} (${e.company})`;
      });
      target.querySelectorAll('[data-revoke-grant]').forEach(button=>button.onclick=async()=>{
        if(!confirm('이 관리 권한을 해제할까요?'))return;
        try {await call('/admin/settings/grants',{method:'DELETE',body:{grant_id:Number(button.dataset.revokeGrant)}});await loadAccounts(accountPage);await loadHistory();toast('권한을 해제했습니다.');}catch(error){toast(error.message);}
      });
      const prev=target.querySelector('[data-account-prev]'),next=target.querySelector('[data-account-next]');
      if(prev)prev.onclick=()=>loadAccounts(page-1).catch(e=>toast(e.message));if(next)next.onclick=()=>loadAccounts(page+1).catch(e=>toast(e.message));
    }
    searchForm.onsubmit=event=>{event.preventDefault();query=new FormData(event.target).get('q')||'';loadAccounts().catch(e=>toast(e.message));};
    if(searchResetBtn)searchResetBtn.onclick=()=>{searchForm.reset();query='';loadAccounts().catch(e=>toast(e.message));};
    const grantForm=document.getElementById('grantForm');
    function syncGrantScopeUI(){
      const checkedRoles=[...grantForm.querySelectorAll('input[name="roles"]:checked')].map(el=>el.value);
      const hasSystemAdmin=checkedRoles.includes('system_admin');
      if(hasSystemAdmin)grantForm.elements.scope_type.value='GLOBAL';
      const isGlobal=grantForm.elements.scope_type.value==='GLOBAL';
      grantForm.elements.company_id.disabled=isGlobal;
    }
    grantForm.querySelectorAll('input[name="roles"]').forEach(cb=>cb.addEventListener('change',syncGrantScopeUI));
    grantForm.elements.scope_type.addEventListener('change',syncGrantScopeUI);
    syncGrantScopeUI();
    grantForm.onsubmit=event=>{event.preventDefault();submit(grantForm,async()=>{
      const roles=[...grantForm.querySelectorAll('input[name="roles"]:checked')].map(el=>el.value);
      if(!roles.length)throw Error('부여할 권한을 하나 이상 선택하세요.');
      const payload={
        employee_id:grantForm.elements.employee_id.value,
        roles,
        scope_type:grantForm.elements.scope_type.value,
        team_id:grantForm.elements.team_id.value||'',
      };
      if(payload.scope_type==='COMPANY')payload.company_id=grantForm.elements.company_id.value;
      await call('/admin/settings/grants',{method:'POST',body:payload});
      grantForm.querySelectorAll('input[name="roles"]').forEach(cb=>{cb.checked=false;});
      syncGrantScopeUI();
      await loadAccounts(accountPage);await loadHistory();toast('선택한 권한을 부여했습니다.');
    });};
    async function loadHistory(page=1) {
      const result=await call('/admin/settings/history?page='+page);
      const target=document.getElementById('settingsHistory');
      target.innerHTML=result.data.map(e=>`<article class="settingsAudit"><time datetime="${esc(e.created_at)}">${esc(date(e.created_at))}</time><b>${esc(e.action)}</b><span>변경자 ID: ${esc(e.actor)}</span><small>${esc(JSON.stringify(e.data))}</small></article>`).join('')||'<p>변경 이력이 없습니다.</p>';
      target.innerHTML+=`<div class="page">${page>1?'<button class="secondary" data-history-prev>이전</button>':''}${page*result.meta.page_size<result.meta.total?'<button class="secondary" data-history-next>다음</button>':''}</div>`;
      const prev=target.querySelector('[data-history-prev]'),next=target.querySelector('[data-history-next]');if(prev)prev.onclick=()=>loadHistory(page-1).catch(e=>toast(e.message));if(next)next.onclick=()=>loadHistory(page+1).catch(e=>toast(e.message));
    }
    async function setupTicketSettings() {
      const panel = main.querySelector('[data-settings-panel="ticket"]');
      const r = (await call("/admin/settings/ticket")).data;
      let categories = r.categories.map((c) => ({ ...c }));
      let types = (r.types || defaultTicketTypes).map((t) => ({ ...t }));
      let priorities = (r.priorities || defaultTicketPriorities).map((p) => ({ ...p }));
      let numbering = { ...(r.numbering || defaultTicketNumbering) };
      let version = r.version;

      function optionTable(items, listKey, title, desc, codePlaceholder, namePlaceholder) {
        return `<div class="ticketConfigBlock"><h3>${title}</h3><p class="muted">${desc}</p><div class="tablewrap"><table class="ticketCategoryTable"><thead><tr><th>순번</th><th>코드</th><th>표시 이름</th><th>상태</th><th>순서 / 관리</th></tr></thead><tbody>${items
          .map(
            (item, idx) =>
              `<tr><td><b>${idx + 1}</b></td><td><input data-opt-list="${listKey}" data-opt-field="code" data-opt-idx="${idx}" value="${esc(item.code)}" maxlength="${listKey === "priorities" ? 10 : 20}" required placeholder="${codePlaceholder}"></td><td><input data-opt-list="${listKey}" data-opt-field="name" data-opt-idx="${idx}" value="${esc(item.name)}" maxlength="40" required placeholder="${namePlaceholder}"></td><td><select data-opt-list="${listKey}" data-opt-field="active" data-opt-idx="${idx}"><option value="1" ${item.active !== false ? "selected" : ""}>사용</option><option value="0" ${item.active === false ? "selected" : ""}>숨김</option></select></td><td><div class="boardAdminActions"><button type="button" class="secondary" data-list-action="up" data-list-key="${listKey}" data-idx="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button><button type="button" class="secondary" data-list-action="down" data-list-key="${listKey}" data-idx="${idx}" ${idx === items.length - 1 ? "disabled" : ""}>↓</button><button type="button" class="secondary" data-list-action="remove" data-list-key="${listKey}" data-idx="${idx}" ${items.length <= 1 ? "disabled" : ""}>삭제</button></div></td></tr>`,
          )
          .join("")}</tbody></table></div><div class="actions"><button type="button" class="secondary" data-list-add="${listKey}">＋ 항목 추가</button></div></div>`;
      }

      function drawTicketSettings() {
        const previewCode = categories[0]?.code || "SW";
        panel.innerHTML = `<h2>티켓 분류 · 채번 규칙 커스텀 설정</h2><p>문의 종류, 앞자리 코드(Prefix), 티켓 번호 형식, 요청 유형, 우선순위를 모두 원하는 대로 추가·수정할 수 있습니다.</p><form id="ticketCategoriesForm">
          <div class="ticketConfigBlock"><h3>1. 티켓 번호 채번 규칙</h3><div class="grid"><label>구분자<select id="numSeparator"><option value="-" ${numbering.separator === "-" ? "selected" : ""}>하이픈 (-)</option><option value="_" ${numbering.separator === "_" ? "selected" : ""}>밑줄 (_)</option><option value="/" ${numbering.separator === "/" ? "selected" : ""}>슬래시 (/)</option></select></label><label>날짜 형식<select id="numDateFormat"><option value="YYYYMMDD" ${numbering.date_format === "YYYYMMDD" ? "selected" : ""}>YYYYMMDD (예: 20261119)</option><option value="YYMMDD" ${numbering.date_format === "YYMMDD" ? "selected" : ""}>YYMMDD (예: 261119)</option><option value="YYYYMM" ${numbering.date_format === "YYYYMM" ? "selected" : ""}>YYYYMM (예: 202611)</option><option value="NONE" ${numbering.date_format === "NONE" ? "selected" : ""}>날짜 미포함</option></select></label><label>일련번호 자리수<select id="numSeqDigits">${[2, 3, 4, 5].map((d) => `<option value="${d}" ${Number(numbering.seq_digits) === d ? "selected" : ""}>${d}자리 (${"1".padStart(d, "0")})</option>`).join("")}</select></label></div><p class="muted">실시간 채번 예시: <span class="ticketKeyBadge large" id="numberingGlobalPreview">${esc(formatTicketPreview(previewCode, numbering))}</span></p></div>
          <div class="ticketConfigBlock"><h3>2. 문의 종류 및 앞자리 코드 (Prefix)</h3><div class="tablewrap"><table class="ticketCategoryTable"><thead><tr><th>순번</th><th>앞자리 코드</th><th>문의 종류 이름</th><th>기본 요청 유형</th><th>기본 우선순위</th><th>티켓 번호 예시</th><th>상태</th><th>순서 / 관리</th></tr></thead><tbody>${categories
            .map(
              (c, idx) =>
                `<tr data-cat-idx="${idx}"><td><b>${idx + 1}</b></td><td><input data-cat-code="${idx}" value="${esc(c.code)}" maxlength="10" required placeholder="예: SW"></td><td><input data-cat-name="${idx}" value="${esc(c.name)}" maxlength="40" required placeholder="예: 소프트웨어"></td><td><select data-cat-default-type="${idx}"><option value="">선택 안 함</option>${types.map((t) => `<option value="${esc(t.code)}" ${c.default_type === t.code ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></td><td><select data-cat-default-priority="${idx}"><option value="">보통(기본)</option>${priorities.map((p) => `<option value="${esc(p.code)}" ${c.default_priority === p.code ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></td><td><span class="ticketKeyBadge" data-cat-preview="${idx}">${esc(formatTicketPreview(c.code || "CODE", numbering))}</span></td><td><select data-cat-active="${idx}"><option value="1" ${c.active !== false ? "selected" : ""}>사용</option><option value="0" ${c.active === false ? "selected" : ""}>숨김</option></select></td><td><div class="boardAdminActions"><button type="button" class="secondary" data-list-action="up" data-list-key="categories" data-idx="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button><button type="button" class="secondary" data-list-action="down" data-list-key="categories" data-idx="${idx}" ${idx === categories.length - 1 ? "disabled" : ""}>↓</button><button type="button" class="secondary" data-list-action="remove" data-list-key="categories" data-idx="${idx}" ${categories.length <= 1 ? "disabled" : ""}>삭제</button></div></td></tr>`,
            )
            .join("")}</tbody></table></div><div class="actions"><button type="button" class="secondary" id="addTicketCategory">＋ 문의 종류 추가</button></div></div>
          ${optionTable(types, "types", "3. 요청 유형 (Type) 설정", "티켓 생성 시 선택할 수 있는 요청 유형을 추가·수정합니다.", "예: INCIDENT", "예: 장애")}
          ${optionTable(priorities, "priorities", "4. 우선순위 (Priority) 설정", "티켓 처리 시 지정할 수 있는 우선순위 단계를 추가·수정합니다.", "예: URGENT", "예: 긴급")}
          <div class="formError" role="alert"></div><div class="actions"><button type="submit">티켓 설정 전체 저장</button></div></form>`;

        const form = panel.querySelector("#ticketCategoriesForm");
        const listMap = { categories, types, priorities };
        function refreshPreviews() {
          const gp = form.querySelector("#numberingGlobalPreview");
          if (gp) gp.textContent = formatTicketPreview(categories[0]?.code || "CODE", numbering);
          categories.forEach((c, idx) => {
            const p = form.querySelector(`[data-cat-preview="${idx}"]`);
            if (p) p.textContent = formatTicketPreview(c.code || "CODE", numbering);
          });
        }
        form.oninput = (e) => {
          const t = e.target;
          if (t.id === "numSeparator") { numbering.separator = t.value; refreshPreviews(); return; }
          if (t.id === "numDateFormat") { numbering.date_format = t.value; refreshPreviews(); return; }
          if (t.id === "numSeqDigits") { numbering.seq_digits = Number(t.value); refreshPreviews(); return; }
          const codeIdx = t.dataset.catCode;
          const nameIdx = t.dataset.catName;
          const activeIdx = t.dataset.catActive;
          const defTypeIdx = t.dataset.catDefaultType;
          const defPriIdx = t.dataset.catDefaultPriority;
          if (codeIdx !== undefined) {
            const val = t.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
            t.value = val;
            categories[Number(codeIdx)].code = val;
            refreshPreviews();
          } else if (nameIdx !== undefined) {
            categories[Number(nameIdx)].name = t.value;
          } else if (activeIdx !== undefined) {
            categories[Number(activeIdx)].active = t.value === "1";
          } else if (defTypeIdx !== undefined) {
            categories[Number(defTypeIdx)].default_type = t.value;
          } else if (defPriIdx !== undefined) {
            categories[Number(defPriIdx)].default_priority = t.value;
          } else if (t.dataset.optList) {
            const arr = listMap[t.dataset.optList];
            const item = arr[Number(t.dataset.optIdx)];
            if (t.dataset.optField === "code") {
              const val = t.value.toUpperCase().replace(/[^A-Z0-9_]/g, "");
              t.value = val;
              item.code = val;
            } else if (t.dataset.optField === "name") {
              item.name = t.value;
            } else if (t.dataset.optField === "active") {
              item.active = t.value === "1";
            }
          }
        };
        form.onclick = (e) => {
          const btn = e.target.closest("button");
          if (!btn) return;
          if (btn.id === "addTicketCategory") {
            categories.push({ code: "", name: "", default_type: "", default_priority: "", active: true });
            drawTicketSettings();
            const inputs = panel.querySelectorAll("[data-cat-code]");
            inputs[inputs.length - 1]?.focus();
            return;
          }
          if (btn.dataset.listAdd) {
            listMap[btn.dataset.listAdd].push({ code: "", name: "", active: true });
            drawTicketSettings();
            return;
          }
          if (btn.dataset.listAction) {
            const arr = listMap[btn.dataset.listKey];
            const i = Number(btn.dataset.idx);
            if (btn.dataset.listAction === "up" && i > 0) {
              [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]];
              drawTicketSettings();
            } else if (btn.dataset.listAction === "down" && i < arr.length - 1) {
              [arr[i], arr[i + 1]] = [arr[i + 1], arr[i]];
              drawTicketSettings();
            } else if (btn.dataset.listAction === "remove" && arr.length > 1) {
              arr.splice(i, 1);
              drawTicketSettings();
            }
          }
        };
        form.onsubmit = (e) => {
          e.preventDefault();
          submit(form, async () => {
            const res = (
              await call("/admin/settings/ticket", {
                method: "PATCH",
                body: { categories, types, priorities, numbering, version },
              })
            ).data;
            categories = res.categories.map((c) => ({ ...c }));
            types = res.types.map((t) => ({ ...t }));
            priorities = res.priorities.map((p) => ({ ...p }));
            numbering = { ...res.numbering };
            version = res.version;
            me.ticket_categories = categories.filter((c) => c.active !== false);
            me.ticket_types = types.filter((t) => t.active !== false);
            me.ticket_priorities = priorities.filter((p) => p.active !== false);
            me.ticket_numbering = numbering;
            drawTicketSettings();
            await loadHistory();
            toast("티켓 분류 및 채번 설정을 저장했습니다.");
          });
        };
      }
      drawTicketSettings();
    }
    await Promise.all([
      loadAccounts(),
      loadHistory(),
      setupBoardAdmin(grantResult.data.companies),
      setupTicketSettings(),
    ]);
  }

  async function directoryManagement() {
    const [leaseResult, approvalsResult, historyResult] = await Promise.all([
      call('/admin/directory/leases?page_size=30'),
      call('/admin/directory/approvals'),
      call('/admin/directory/history'),
    ]);
    let leasePage=1,accountPage=1,accountQuery='',leaseQuery='',leaseStatus='',approvalPage=1,historyPage=1;
    let leases=leaseResult.data,accounts=[],approvals=approvalsResult.data,groupsData=[];
    let groups=leaseResult.groups||[],periodGroups=leaseResult.period_groups||['01. VPN_User_Period'];
    const todayStr=new Date().toISOString().slice(0,10);
    main.innerHTML=heading('VPN · NAS 계정','VPN 권한, 그룹웨어 자동 동기화, LDAP 그룹·계정 및 비밀번호를 통합 관리합니다.')+
      `<nav class="settingsTabs">${[['leases','VPN 권한 관리'],['approvals','그룹웨어 VPN 결재'],['groups','LDAP 그룹 · 멤버'],['accounts','LDAP 계정 관리'],['history','처리 이력']].map(([id,label])=>`<button class="secondary" data-directory-tab="${id}" aria-pressed="${id==='leases'}">${label}</button>`).join('')}</nav>
      <div class="notice">${leaseResult.write_enabled?'VPN 쓰기 사용 중 (등록·승인 시 LDAP 즉시 반영)':'VPN 쓰기 꺼짐 (DB만 저장됨)'} · <a href="/admin/settings">관리자 설정 → VPN·NAS</a>에서 연결·쓰기 설정을 확인하세요.</div>
      <section class="settingsPanel" data-directory-panel="leases"><div id="vpnStats" class="cards"></div><form id="vpnSearch" class="toolbar"><input name="q" placeholder="계정·이름·그룹·설명 검색" aria-label="VPN 검색"><select name="status" aria-label="상태 필터"><option value="">전체 상태</option><option value="active">사용 중 / 상시</option><option value="expired">만료</option></select><button>검색</button><button class="secondary" type="button" data-new-lease-direct>＋ 권한 등록</button><button class="secondary" type="button" data-bulk-lease>＋ 일괄 등록</button><button class="secondary" type="button" data-process-expired>만료 처리 실행</button></form><div id="vpnLeases"></div></section>
      <section class="settingsPanel" data-directory-panel="approvals" hidden><h2>그룹웨어 VPN 결재 연동</h2><div id="gwStatusBanner" class="notice"></div><div class="actions" style="margin-bottom:12px"><button type="button" data-gw-sync>지금 동기화 실행</button><button type="button" class="secondary" data-gw-dryrun>미리보기 (DRY-RUN)</button><button type="button" class="secondary" data-gw-test>연결 테스트</button><button type="button" class="secondary" data-gw-fetch>문서만 가져오기</button></div><div id="gwSyncOutput"></div><div id="vpnApprovals"></div></section>
      <section class="settingsPanel" data-directory-panel="groups" hidden><h2>LDAP 그룹 · 멤버 관리</h2><form id="groupCreateForm" class="toolbar"><input name="group_name" placeholder="새 그룹명 (예: 04. Dev_Team)" required><select name="group_type"><option value="always">상시 그룹</option><option value="period">기간 설정 그룹</option></select><button type="submit">그룹 생성</button><button type="button" class="secondary" data-reload-groups>새로고침</button></form><div id="ldapGroupsList"></div><div id="ldapGroupMembers" style="margin-top:16px"></div></section>
      <section class="settingsPanel" data-directory-panel="accounts" hidden><h2>LDAP 계정 관리</h2><form id="nasSearch" class="toolbar"><input name="q" placeholder="이름 또는 LDAP 계정" aria-label="NAS 계정 검색"><button>검색</button><button type="button" class="secondary" data-new-account>＋ 계정 생성</button><button type="button" class="secondary" data-bulk-account>＋ 일괄 생성</button></form><div id="nasAccounts"></div></section>
      <section class="settingsPanel" data-directory-panel="history" hidden><div class="toolbar"><h2 style="margin:0;margin-right:auto">VPN · 비밀번호 처리 이력</h2><a class="button secondary" href="/api/v1/admin/directory/history/export">CSV 다운로드</a></div><div id="directoryHistory"></div></section>`;
    const tab=name=>{main.querySelectorAll('[data-directory-panel]').forEach(p=>p.hidden=p.dataset.directoryPanel!==name);main.querySelectorAll('[data-directory-tab]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.directoryTab===name)));if(name==='groups'&&!groupsData.length)loadGroups().catch(e=>toast(e.message));};
    main.querySelectorAll('[data-directory-tab]').forEach(b=>b.onclick=()=>tab(b.dataset.directoryTab));
    function pagination(meta,name){return `<div class="page"><span>${meta.total}건 · ${meta.page}페이지</span>${meta.page>1?`<button class="secondary" type="button" data-${name}-prev>이전</button>`:''}${meta.page*meta.page_size<meta.total?`<button class="secondary" type="button" data-${name}-next>다음</button>`:''}</div>`;}
    function nav(target,name,page,loader){const prev=target.querySelector(`[data-${name}-prev]`),next=target.querySelector(`[data-${name}-next]`);if(prev)prev.onclick=()=>loader(page-1).catch(e=>toast(e.message));if(next)next.onclick=()=>loader(page+1).catch(e=>toast(e.message));}
    function renderStats(stats){const el=document.getElementById('vpnStats');if(!stats)return;el.innerHTML=`<div class="card"><span>전체 등록</span><strong>${stats.total}</strong></div><div class="card"><span>정상 사용</span><strong>${stats.active}</strong></div><div class="card"><span>만료 임박</span><strong>${stats.soon}</strong></div><div class="card"><span>만료됨</span><strong>${stats.expired}</strong></div>`;}
    async function loadLeases(page=1,ready=null){
      const r=ready||await call('/admin/directory/leases?'+new URLSearchParams({page,q:leaseQuery,status:leaseStatus,page_size:30}));
      leases=r.data;leasePage=page;if(r.groups)groups=r.groups;if(r.period_groups)periodGroups=r.period_groups;renderStats(r.stats);
      const target=document.getElementById('vpnLeases');
      target.innerHTML=leases.map(l=>{
        const dday=l.permanent?'상시':l.days_left===null?'':l.days_left<0?`(${Math.abs(l.days_left)}일 경과)`:l.days_left===0?'(오늘 만료)':`(D-${l.days_left})`;
        return `<article class="directoryAccessCard"><div><b>${esc(l.name)} · ${esc(l.uid)}</b><span>${esc(l.group)}</span><span>${esc(l.starts_on)} ~ ${l.permanent?'상시 (9999-12-31)':esc(l.expires_on)} ${esc(dday)}</span><small>${esc(l.status)} · ${esc(l.sync_state)} ${esc(l.error_code)}</small><small>${esc(l.description)}</small></div><div class="directoryAccessActions"><button type="button" class="secondary" data-lease-edit="${l.id}">기간/계정 수정</button><button type="button" class="secondary" data-lease-apply="${l.id}">LDAP 반영</button>${l.enabled?`<button type="button" class="secondary" data-lease-revoke="${l.id}">해제</button>`:''}<button type="button" class="secondary" data-lease-delete="${l.id}">삭제</button></div></article>`;
      }).join('')||'<p>등록된 VPN 권한이 없습니다.</p>';
      target.innerHTML+=pagination(r.meta,'lease');nav(target,'lease',page,loadLeases);
    }
    async function loadAccounts(page=1){
      const r=await call('/admin/directory/accounts?'+new URLSearchParams({page,q:accountQuery,page_size:20}));
      accounts=r.data;accountPage=page;const target=document.getElementById('nasAccounts');
      target.innerHTML=accounts.map(e=>`<article class="directoryAccessCard"><div><b>${esc(e.name)} · ${esc(e.uid)}</b><span>${esc(e.company)} · ${esc(e.email||'메일 미등록')}</span></div><div class="directoryAccessActions"><button type="button" class="secondary" data-new-lease="${e.id}">VPN 권한 등록</button><button type="button" class="secondary" data-reset-nas="${e.id}">비밀번호 초기화</button><button type="button" class="secondary" data-delete-account="${esc(e.uid)}">계정 삭제</button></div></article>`).join('')||'<p>연결된 LDAP 사용자가 없습니다. 그룹웨어/LDAP 계정 동기화를 먼저 실행하세요.</p>';
      target.innerHTML+=pagination(r.meta,'account');nav(target,'account',page,loadAccounts);
    }
    async function loadApprovals(page=1,ready=null){
      const r=ready||await call('/admin/directory/approvals?page='+page);
      approvals=r.data;approvalPage=page;
      const banner=document.getElementById('gwStatusBanner');
      if(banner&&r.session){
        const c=r.counts||{};
        banner.textContent=`세션: ${r.session.ok?'유효':'만료/미저장'} (${r.session.saved_at}) · 마지막 동기화: ${r.last_sync||'기록 없음'} · 전체 ${c.total||0}건 (적용 ${c.applied||0} · 검토대기 ${c.review||0} · 제외 ${c.excluded||0})`;
      }
      const target=document.getElementById('vpnApprovals');
      target.innerHTML=r.data.map(a=>`<article class="directoryAccessCard"><div><b>${esc(a.number||a.id)} · ${esc(a.drafter)}${a.employee_uid?` (${esc(a.employee_uid)})`:''}</b><span>${esc(a.starts_on||'시작일 미확인')} ~ ${esc(a.expires_on||'종료일 미확인')}</span><small>${esc(a.status)} · ${esc(a.reason)}</small></div><div class="directoryAccessActions"><button type="button" class="secondary" data-approval-detail="${esc(a.id)}">원문 보기</button>${!['applied','legacy_processed'].includes(a.status)?`<button data-review-approval="${esc(a.id)}">사용자 확인 후 등록</button><button class="secondary" data-exclude-approval="${esc(a.id)}">제외</button>`:''}</div></article>`).join('')||'<p>가져온 결재가 없습니다.</p>';
      target.innerHTML+=pagination(r.meta,'approval');nav(target,'approval',page,loadApprovals);
    }
    async function loadGroups(){
      const r=await call('/admin/directory/groups');
      groupsData=r.data||[];
      groups=groupsData.map(g=>g.name);
      periodGroups=r.period_groups||periodGroups;
      const target=document.getElementById('ldapGroupsList');
      target.innerHTML=groupsData.map(g=>`<article class="directoryAccessCard"><div><b>${esc(g.name)}</b><small>${g.is_period?'기간 설정 그룹':'상시 권한 그룹'}</small></div><div class="directoryAccessActions"><button type="button" class="secondary" data-group-members="${esc(g.name)}">멤버 조회</button><button type="button" class="secondary" data-group-delete="${esc(g.name)}">그룹 삭제</button></div></article>`).join('')||'<p>조회된 그룹이 없습니다.</p>';
    }
    async function loadGroupMembers(groupName){
      const r=await call('/admin/directory/groups?'+new URLSearchParams({group:groupName,with_members:'1'}));
      const g=(r.data||[])[0];
      const box=document.getElementById('ldapGroupMembers');
      if(!g){box.innerHTML='';return;}
      box.innerHTML=`<h3>${esc(g.name)} 소속 멤버 (${(g.members||[]).length}명)</h3>`+(g.error?`<p class="notice">${esc(g.error)}</p>`:'')+((g.members||[]).map(m=>`<article class="directoryAccessCard"><div><b>${esc(m.name||m.uid)} · ${esc(m.uid)}</b><small>${esc(m.mail||'이메일 없음')}</small></div><div class="directoryAccessActions"><button type="button" class="secondary" data-remove-member-uid="${esc(m.uid)}" data-remove-member-group="${esc(g.name)}">그룹에서 제외</button></div></article>`).join('')||'<p>소속 멤버가 없습니다.</p>');
    }
    async function loadHistory(page=1,ready=null){
      const r=ready||await call('/admin/directory/history?page='+page);
      historyPage=page;const target=document.getElementById('directoryHistory');
      target.innerHTML=r.data.map(e=>`<article class="settingsAudit"><time>${esc(date(e.created_at))}</time><b>${esc(e.action)}</b><span>변경자: ${esc(e.actor||'작업자/이관')}</span><small>${esc(JSON.stringify(e.data))}</small></article>`).join('')||'<p>처리 이력이 없습니다.</p>';
      target.innerHTML+=pagination(r.meta,'dirhistory');nav(target,'dirhistory',page,loadHistory);
    }
    function userPicker(form,initial){const search=form.querySelector('[data-picker-search]'),button=form.querySelector('[data-picker-load]'),select=form.elements.employee_id;button.onclick=async()=>{try{const r=await call('/admin/directory/accounts?'+new URLSearchParams({q:search.value,page_size:100}));select.innerHTML=r.data.map(e=>`<option value="${e.id}">${esc(e.name)} · ${esc(e.uid)}</option>`).join('');if(initial&&r.data.some(e=>e.id===initial.id))select.value=initial.id;if(r.meta.total>100)toast('검색어를 더 구체적으로 입력하세요.');}catch(e){toast(e.message);}};if(initial)select.innerHTML=`<option value="${initial.id}">${esc(initial.name)} · ${esc(initial.uid)}</option>`;}
    const pickerMarkup=`<div class="toolbar"><input data-picker-search placeholder="이름/계정으로 사용자 검색" aria-label="사용자 검색"><button type="button" class="secondary" data-picker-load>사용자 검색</button></div><label>LDAP 사용자<select name="employee_id" required></select></label>`;
    function leaseEditor(employee=null,lease=null){
      showDialog(lease?'VPN 권한 수정':'VPN 권한 등록',`<form id="vpnEditor">${pickerMarkup}<div class="grid"><label>그룹<select name="group">${groups.map(g=>`<option ${g===lease?.group?'selected':''}>${esc(g)}</option>`).join('')}</select></label><label>권한 종류<select name="permanent"><option value="0">기간 권한</option><option value="1" ${lease?.permanent?'selected':''}>상시 권한</option></select></label><label>시작일<input type="date" name="starts_on" required value="${esc(lease?.starts_on||todayStr)}"></label><label>만료일<input type="date" name="expires_on" value="${esc(lease?.expires_on||'')}"></label><label>설명<input name="description" maxlength="500" value="${esc(lease?.description||'')}"></label></div><p class="muted">기간 설정 그룹(${esc(periodGroups.join(', '))}) 외 그룹은 상시 권한으로 자동 처리되며 저장 즉시 LDAP에 반영됩니다.</p><div class="formError" role="alert"></div><button type="submit">권한 저장 및 반영</button></form>`);
      const form=document.getElementById('vpnEditor');
      userPicker(form,employee||(lease?.employee_id?{id:lease.employee_id,name:lease.name,uid:lease.uid}:null));
      const syncAlways=()=>{const isAlways=!periodGroups.includes(form.elements.group.value);if(isAlways)form.elements.permanent.value='1';form.elements.expires_on.disabled=form.elements.permanent.value==='1';if(form.elements.permanent.value==='1')form.elements.expires_on.value='';};
      form.elements.group.onchange=syncAlways;form.elements.permanent.onchange=syncAlways;syncAlways();
      form.onsubmit=e=>{e.preventDefault();submit(form,async()=>{const payload=Object.fromEntries(new FormData(form));payload.permanent=payload.permanent==='1';if(lease)payload.expected_version=lease.version;const r=await call('/admin/directory/leases',{method:'POST',body:payload});closeDialog();await loadLeases();tab('leases');await loadHistory();toast(r.data.sync_state==='synced'?'저장 및 LDAP 반영 완료':'권한 저장 완료 (상태: '+r.data.sync_state+')');});};
    }
    function bulkLeaseDialog(){
      const makeRow=()=>`<div class="grid" data-bulk-row style="border-bottom:1px solid var(--edge);padding-bottom:8px;margin-bottom:8px"><label>UID 또는 이름<input name="ident" required placeholder="hong 또는 홍길동"></label><label>그룹<select name="group">${groups.map(g=>`<option>${esc(g)}</option>`).join('')}</select></label><label>시작일<input type="date" name="starts_on" value="${todayStr}" required></label><label>만료일 (상시그룹은 자동)<input type="date" name="expires_on"></label><label>설명<input name="description" maxlength="500"></label></div>`;
      showDialog('VPN 권한 일괄 등록',`<form id="vpnBulkEditor"><div id="vpnBulkRows">${makeRow()}${makeRow()}</div><div class="actions"><button type="button" class="secondary" id="addBulkRow">＋ 행 추가</button><button type="submit">일괄 등록 실행</button></div><div class="formError" role="alert"></div></form>`);
      document.getElementById('addBulkRow').onclick=()=>document.getElementById('vpnBulkRows').insertAdjacentHTML('beforeend',makeRow());
      const form=document.getElementById('vpnBulkEditor');
      form.onsubmit=e=>{e.preventDefault();submit(form,async()=>{
        const rows=[...form.querySelectorAll('[data-bulk-row]')].map(r=>{
          const ident=r.querySelector('[name="ident"]').value.trim();
          const group=r.querySelector('[name="group"]').value;
          const starts_on=r.querySelector('[name="starts_on"]').value;
          const expires_on=r.querySelector('[name="expires_on"]').value;
          const description=r.querySelector('[name="description"]').value;
          return {uid:/^[A-Za-z0-9._-]+$/.test(ident)?ident:'',name:ident,group,starts_on,expires_on,description};
        }).filter(x=>x.name);
        const r=await call('/admin/directory/leases/bulk',{method:'POST',body:{rows}});
        closeDialog();await loadLeases();await loadHistory();
        toast(`일괄 등록 ${r.data.ok_count}/${r.data.total}건 완료`);
      });};
    }
    function renderSyncReport(data){
      const box=document.getElementById('gwSyncOutput');
      if(!box)return;
      if(data.steps){
        box.innerHTML=`<div class="notice">${data.steps.map(s=>`${esc(s.step)}: ${esc(s.message)}`).join(' · ')}</div>`;
        return;
      }
      const items=data.items||[];
      box.innerHTML=`<div class="notice">${esc(data.mode==='dry_run'?'[DRY-RUN] ':'')}조회 ${data.fetched||0}건 · 신규 ${data.created||0} · 연장 ${data.extended||0} · 스킵 ${data.skipped||0} · 실패/검토 ${data.failed||0}</div>`+
        (items.length?`<div style="margin-bottom:12px">${items.map(i=>`<div style="font-size:12px;padding:4px 0">${esc(i.name)} (${esc(i.uid)}) · ${esc(i.start)}~${esc(i.expire)} · ${esc(i.doc_num)} · <b>${esc(i.note)}</b></div>`).join('')}</div>`:'');
    }
    document.getElementById('groupCreateForm').onsubmit=async e=>{
      e.preventDefault();const form=e.target;const payload=Object.fromEntries(new FormData(form));
      try{await call('/admin/directory/groups',{method:'POST',body:payload});form.reset();await loadGroups();await loadHistory();toast('그룹을 생성했습니다.');}
      catch(err){toast(err.message);}
    };
    main.onclick=async event=>{const button=event.target.closest('button');if(!button)return;try{
      if(button.dataset.newLease)leaseEditor(accounts.find(e=>e.id===button.dataset.newLease));
      else if(button.hasAttribute('data-new-lease-direct'))leaseEditor(null,null);
      else if(button.hasAttribute('data-bulk-lease'))bulkLeaseDialog();
      else if(button.hasAttribute('data-process-expired')){if(!confirm('만료된 권한을 LDAP 그룹에서 제거하고 만료 처리를 실행할까요?'))return;button.disabled=true;const r=await call('/admin/directory/leases/process',{method:'POST',body:{}});await loadLeases(leasePage);await loadHistory();toast(`만료 처리 완료 (확인 ${r.data.leases.checked} · 만료 ${r.data.leases.expired} · 실패 ${r.data.leases.failed})`);}
      else if(button.dataset.leaseEdit)leaseEditor(null,leases.find(l=>l.id===button.dataset.leaseEdit));
      else if(button.dataset.leaseDelete){const lease=leases.find(l=>l.id===button.dataset.leaseDelete);if(!confirm(`${lease.uid} (${lease.group}) 권한을 목록에서 삭제하고 LDAP 그룹에서도 즉시 제외할까요?`))return;button.disabled=true;await call(`/admin/directory/leases/${lease.id}/delete`,{method:'POST',body:{expected_version:lease.version,remove_now:true}});await loadLeases(leasePage);await loadHistory();toast('삭제 및 그룹 제외 완료');}
      else if(button.dataset.leaseApply||button.dataset.leaseRevoke){const revoke=!!button.dataset.leaseRevoke;const lease=leases.find(l=>l.id===(button.dataset.leaseApply||button.dataset.leaseRevoke));if(!confirm(revoke?'이 VPN 그룹 권한을 해제할까요?':'저장한 기간에 맞춰 NAS VPN 그룹을 반영할까요?'))return;button.disabled=true;const r=await call(`/admin/directory/leases/${lease.id}/${revoke?'revoke':'apply'}`,{method:'POST',body:{expected_version:lease.version}});await loadLeases(leasePage);await loadHistory();toast(r.data.sync_state==='synced'?'NAS 반영 완료':'반영 실패. 설정/오류 코드를 확인하고 재시도하세요.');}
      else if(button.hasAttribute('data-new-account')){showDialog('LDAP 계정 생성',`<form id="accCreate"><div class="grid"><label>아이디 (UID)<input name="uid" required></label><label>이름<input name="name" required></label><label>초기 비밀번호 (8자 이상)<input name="password" type="password" required minlength="8" autocomplete="new-password"></label><label>이메일 (선택)<input name="mail" type="email"></label></div><label><input type="checkbox" name="send_mail" value="1"> 생성 안내 메일 발송</label><div class="formError" role="alert"></div><button type="submit">계정 생성</button></form>`);const form=document.getElementById('accCreate');form.onsubmit=e=>{e.preventDefault();submit(form,async()=>{const p=Object.fromEntries(new FormData(form));p.send_mail=!!p.send_mail;await call('/admin/directory/accounts',{method:'POST',body:p});closeDialog();await loadAccounts(1);await loadHistory();toast('LDAP 계정을 생성했습니다.');});};}
      else if(button.hasAttribute('data-bulk-account')){showDialog('LDAP 계정 일괄 생성',`<form id="accBulk"><label>계정 목록 (줄마다 UID,비밀번호,이름,이메일 — 쉼표 또는 탭 구분)<textarea name="csv_data" rows="8" required placeholder="hong,Pass1234!,홍길동,hong@bumjin.net"></textarea></label><div class="formError" role="alert"></div><button type="submit">일괄 생성 실행</button></form>`);const form=document.getElementById('accBulk');form.onsubmit=e=>{e.preventDefault();submit(form,async()=>{const p=Object.fromEntries(new FormData(form));const r=await call('/admin/directory/accounts/bulk',{method:'POST',body:p});closeDialog();await loadAccounts(1);await loadHistory();toast(`일괄 생성 ${r.data.ok_count}/${r.data.total}건 완료`);});};}
      else if(button.dataset.deleteAccount){const uid=button.dataset.deleteAccount;if(!confirm(`LDAP 계정 [${uid}]을(를) 삭제할까요? 연결된 VPN 권한도 삭제됩니다.`))return;button.disabled=true;await call('/admin/directory/accounts',{method:'DELETE',body:{uid}});await loadAccounts(accountPage);await loadLeases(leasePage);await loadHistory();toast(`계정 삭제 완료: ${uid}`);}
      else if(button.dataset.resetNas){const employee=accounts.find(e=>e.id===button.dataset.resetNas);showDialog('NAS 비밀번호 초기화',`<form id="nasReset"><p>${esc(employee.name)} · ${esc(employee.uid)}</p><label>초기화 사유<input name="reason" required maxlength="500"></label><label>현재 관리자 비밀번호<input name="operator_password" type="password" required autocomplete="current-password"></label><label><input type="checkbox" name="send_mail" value="1"> 초기화된 비밀번호 안내 메일 발송</label><p>임시 비밀번호는 한 번만 표시됩니다. 사용자에게 안전하게 전달하세요.</p><div class="formError" role="alert"></div><button type="submit">비밀번호 초기화 실행</button></form>`);const form=document.getElementById('nasReset');form.onsubmit=e=>{e.preventDefault();submit(form,async()=>{const payload=Object.fromEntries(new FormData(form));payload.send_mail=!!payload.send_mail;const r=await call(`/admin/directory/accounts/${employee.id}/reset-password`,{method:'POST',body:payload});form.elements.operator_password.value='';showDialog('임시 비밀번호 · 한 번만 표시',`<p>${esc(r.data.uid)} · ${esc(r.data.message)}</p>${r.data.mail_msg?`<p>${esc(r.data.mail_msg)}</p>`:''}<label>임시 비밀번호<input id="temporaryNasPassword" type="password" readonly autocomplete="off"></label><button class="secondary" type="button" id="toggleTemporaryPassword">표시 / 숨김</button><button type="button" data-close>확인 후 닫기</button>`);const field=document.getElementById('temporaryNasPassword');field.value=r.data.temporary_password;document.getElementById('toggleTemporaryPassword').onclick=()=>field.type=field.type==='password'?'text':'password';await loadHistory();});};}
      else if(button.hasAttribute('data-gw-sync')){button.disabled=true;const r=await call('/admin/directory/approvals',{method:'POST',body:{action:'sync'}});renderSyncReport(r.data);await loadApprovals();await loadLeases();await loadHistory();toast(`동기화 완료: 신규 ${r.data.created} · 연장 ${r.data.extended}`);}
      else if(button.hasAttribute('data-gw-dryrun')){button.disabled=true;const r=await call('/admin/directory/approvals',{method:'POST',body:{action:'dry_run'}});renderSyncReport(r.data);await loadHistory();toast('미리보기 완료');}
      else if(button.hasAttribute('data-gw-test')){button.disabled=true;const r=await call('/admin/directory/approvals',{method:'POST',body:{action:'test'}});renderSyncReport(r.data);toast('연결 테스트 완료');}
      else if(button.hasAttribute('data-gw-fetch')){button.disabled=true;const r=await call('/admin/directory/approvals',{method:'POST',body:{action:'fetch'}});await loadApprovals();await loadHistory();toast(`결재 ${r.data.fetched}건 조회 · 신규 ${r.data.new}건`);}
      else if(button.dataset.approvalDetail){button.disabled=true;const r=await call('/admin/directory/approvals/detail?'+new URLSearchParams({document_id:button.dataset.approvalDetail}));const d=r.data;const doc=new DOMParser().parseFromString(String(d.docBodyContent||''),'text/html');const bodyText=(doc.body?.textContent||'').replace(/\s+\n/g,'\n').trim();showDialog(`결재 문서 원문 · ${esc(d.docNum||d.id)}`,`<p><b>${esc(d.title||'')}</b></p><p>${esc(d.drafterName||'')} (${esc(d.drafterDeptName||'')}) · 완료: ${esc(d.completedAt||'')}</p><pre style="white-space:pre-wrap;max-height:50vh;overflow:auto;background:#f7f8fa;padding:12px;border:1px solid var(--edge)">${esc(bodyText||'본문 없음')}</pre><button type="button" data-close>닫기</button>`);}
      else if(button.dataset.excludeApproval){const a=approvals.find(a=>a.id===button.dataset.excludeApproval);await call('/admin/directory/approvals',{method:'POST',body:{action:'exclude',document_id:a.id,expected_version:a.version}});await loadApprovals(approvalPage);await loadHistory();}
      else if(button.dataset.reviewApproval){const a=approvals.find(a=>a.id===button.dataset.reviewApproval);showDialog('VPN 결재 사용자 확인',`<form id="vpnReview"><p>${esc(a.number)} · ${esc(a.drafter)}</p><p>${esc(a.starts_on)} ~ ${esc(a.expires_on)} · ${esc(a.reason)}</p>${pickerMarkup}<div class="formError" role="alert"></div><button type="submit">확인한 사용자로 VPN 권한 등록 및 반영</button></form>`);const form=document.getElementById('vpnReview');userPicker(form,a.employee_id?{id:a.employee_id,name:a.drafter,uid:a.employee_uid}:null);form.onsubmit=e=>{e.preventDefault();submit(form,async()=>{await call('/admin/directory/approvals',{method:'POST',body:{action:'approve',document_id:a.id,expected_version:a.version,employee_id:form.elements.employee_id.value}});closeDialog();await loadApprovals();await loadLeases();await loadHistory();toast('승인 및 LDAP 반영을 완료했습니다.');});};}
      else if(button.hasAttribute('data-reload-groups')){await loadGroups();}
      else if(button.dataset.groupMembers){await loadGroupMembers(button.dataset.groupMembers);}
      else if(button.dataset.groupDelete){const g=button.dataset.groupDelete;if(!confirm(`LDAP 그룹 [${g}]을(를) 삭제할까요?`))return;await call('/admin/directory/groups',{method:'DELETE',body:{group_name:g}});document.getElementById('ldapGroupMembers').innerHTML='';await loadGroups();await loadLeases();await loadHistory();toast(`그룹 삭제 완료: ${g}`);}
      else if(button.dataset.removeMemberUid){const uid=button.dataset.removeMemberUid,group_name=button.dataset.removeMemberGroup;if(!confirm(`[${uid}] 사용자를 [${group_name}] 그룹에서 제외할까요?`))return;await call('/admin/directory/groups/remove-member',{method:'POST',body:{uid,group_name}});await loadGroupMembers(group_name);await loadLeases();await loadHistory();toast(`그룹 제외 완료: ${uid}`);}
    }catch(error){toast(error.message);}finally{if(button.isConnected)button.disabled=false;}};
    document.getElementById('vpnSearch').onsubmit=e=>{e.preventDefault();const fd=new FormData(e.target);leaseQuery=fd.get('q');leaseStatus=fd.get('status');loadLeases().catch(e=>toast(e.message));};
    document.getElementById('nasSearch').onsubmit=e=>{e.preventDefault();accountQuery=new FormData(e.target).get('q');loadAccounts().catch(e=>toast(e.message));};
    await Promise.all([loadLeases(1,leaseResult),loadAccounts(),loadApprovals(1,approvalsResult),loadHistory(1,historyResult)]);
  }

  async function myDirectoryAccount(){
    const r=(await call('/portal/account')).data;
    main.innerHTML=heading('내 NAS 계정 · VPN','소속 LDAP 그룹·VPN 사용 기간 확인 및 비밀번호를 변경할 수 있습니다.')+
      `<section class="settingsPanel">
        <h2>${esc(r.name||'')} (${esc(r.uid||'LDAP 미연결')})</h2>
        <p>${esc(r.email||'이메일 미등록')}</p>
        ${(r.vpn_links||[]).length?`<div class="actions" style="margin-bottom:16px">${r.vpn_links.map(link=>`<a class="button secondary" href="${esc(link.url)}" target="_blank" rel="noopener noreferrer">${esc(link.label)}</a>`).join('')}</div>`:''}
        <h3>소속 LDAP 그룹</h3>
        <div class="actions" style="margin-bottom:16px">${(r.ldap_groups||[]).length?r.ldap_groups.map(g=>`<span class="badge">${esc(g)}</span>`).join(''):'<span class="muted">소속 그룹 없음</span>'}</div>
        <h3>VPN 사용 기간</h3>
        ${r.leases.map(l=>`<article class="directoryAccessCard"><div><b>${esc(l.group)}</b><span>${esc(l.starts_on)} ~ ${l.permanent?'상시':esc(l.expires_on)}</span><small>${esc(l.status)} · ${esc(l.sync_state)}</small></div></article>`).join('')||'<p>등록된 VPN 사용 기간이 없습니다.</p>'}
        ${r.linked&&r.password_enabled?`<form id="myNasPassword" style="margin-top:20px"><h3>NAS 비밀번호 변경</h3><label>현재 비밀번호<input type="password" name="current_password" required autocomplete="current-password"></label><label>새 비밀번호 (12자 이상)<input type="password" name="new_password" required minlength="12" maxlength="128" autocomplete="new-password"></label><label>새 비밀번호 확인<input type="password" name="confirm_password" required autocomplete="new-password"></label><div class="formError" role="alert"></div><button type="submit">NAS 비밀번호 변경</button></form>`:'<div class="notice">LDAP 계정 연결과 비밀번호 쓰기 설정을 관리자에게 확인하세요.</div>'}
      </section>`;
    const form=document.getElementById('myNasPassword');
    if(form)form.onsubmit=e=>{e.preventDefault();submit(form,async()=>{const result=await call('/portal/account',{method:'POST',body:Object.fromEntries(new FormData(form))});form.reset();toast(result.data.message);});};
  }

  function portalArticleMarkup(article) {
    const formatSize = (bytes) => {
      const n = Number(bytes || 0);
      if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + " MB";
      if (n >= 1024) return Math.round(n / 1024) + " KB";
      return n + " B";
    };
    const filesHtml = (article.files || []).length
      ? `<div class="portalArticleFiles"><h4>첨부파일 (${article.files.length})</h4><div class="portalArticleFileList">${article.files.map(f => `<a class="portalArticleFileLink" href="${esc(f.url)}" download="${esc(f.name)}"><span>📎</span><b>${esc(f.name)}</b><span class="muted">(${esc(formatSize(f.size))})</span></a>`).join('')}</div></div>`
      : '';
    return `<article class="portalArticle"><div class="portalArticleMeta"><span>${article.kind==='NOTICE'?'공지':'도움말'}</span>${article.pinned?'<span>상단 고정</span>':''}<time>${esc(date(article.published_at||article.updated_at))}</time></div><h2>${esc(article.title)}</h2><div class="portalArticleBody">${esc(article.body)}</div><div class="portalArticleImages">${(article.images||[]).map(image=>`<figure><a href="${esc(image.url)}" target="_blank" rel="noopener noreferrer"><img src="${esc(image.url)}" alt="${esc(image.caption||article.title)}" loading="lazy"></a>${image.caption?`<figcaption>${esc(image.caption)}</figcaption>`:''}</figure>`).join('')}</div>${filesHtml}</article>`;
  }
  function portalBoardHome(notices, help) {
    const section=(title,kind,result)=>`<section class="portalBoardPanel"><div class="portalBoardHeading"><h2>${title}</h2><a href="/portal/knowledge?kind=${kind}">전체 보기</a></div>${result.data.length?`<ul class="portalArticleLinks">${result.data.map(a=>`<li><a href="/portal/knowledge?article=${a.id}">${a.pinned?'<span class="boardPinned">고정</span>':''}<span>${esc(a.title)}</span><time>${esc(date(a.published_at||a.updated_at))}</time></a></li>`).join('')}</ul>`:`<p class="muted">${kind==='NOTICE'?'등록된 공지가 없습니다.':'등록된 도움말이 없습니다.'}</p>`}</section>`;
    return `<div class="portalBoards">${section('공지사항','NOTICE',notices)}${section('자주 찾는 도움말','HELP',help)}</div>`;
  }
  async function knowledge() {
    const articleId=params.get('article');
    if(articleId){const article=(await call('/portal/content/articles/'+encodeURIComponent(articleId))).data;main.innerHTML=heading(article.kind==='NOTICE'?'공지사항':'도움말','직원 안내 및 문제 해결 방법')+`<p><a href="/portal/knowledge?kind=${article.kind}">← 목록으로</a></p>`+portalArticleMarkup(article);return;}
    const kind=params.get('kind')==='HELP'?'HELP':'NOTICE',q=params.get('q')||'',page=Number(params.get('page')||1);
    const r=await call('/portal/content/articles?'+new URLSearchParams({kind,q,page,page_size:20}));
    main.innerHTML=heading('공지 · 자주 찾는 도움말','공지와 업무에 필요한 해결 방법을 찾아보세요.')+`<nav class="settingsTabs"><a href="?kind=NOTICE" ${kind==='NOTICE'?'aria-current="page"':''}>공지사항</a><a href="?kind=HELP" ${kind==='HELP'?'aria-current="page"':''}>자주 찾는 도움말</a></nav><form class="toolbar"><input type="hidden" name="kind" value="${kind}"><input name="q" value="${esc(q)}" placeholder="제목·내용 검색" aria-label="게시글 검색"><button>검색</button></form><div class="portalBoardPanel"><ul class="portalArticleLinks">${r.data.map(a=>`<li><a href="?article=${a.id}"><span>${a.pinned?'[고정] ':''}${esc(a.title)}<small>${esc(a.summary)}</small></span><time>${esc(date(a.published_at||a.updated_at))}</time></a></li>`).join('')||'<li>검색된 게시글이 없습니다.</li>'}</ul></div><div class="page"><span>${r.meta.total}건</span>${page>1?`<a href="?${new URLSearchParams({kind,q,page:page-1})}">이전</a>`:''}${page*r.meta.page_size<r.meta.total?`<a href="?${new URLSearchParams({kind,q,page:page+1})}">다음</a>`:''}</div>`;
  }

  async function setupBoardAdmin(companies) {
    const panel=main.querySelector('[data-settings-panel="board"]');
    panel.innerHTML=`<h2>공지 · 자주 찾는 도움말 게시글</h2><p>작성 후 <b>게시</b> 상태로 저장하면 해당 직원의 포털에 바로 표시됩니다. 이미지는 최대 5장, 일반 첨부파일은 파일당 100MB·최대 10개까지 등록할 수 있습니다.</p><div class="actions"><button type="button" data-new-article="NOTICE">공지 작성</button><button type="button" class="secondary" data-new-article="HELP">도움말 작성</button></div><form id="boardAdminSearch" class="toolbar"><input name="q" placeholder="게시글 검색" aria-label="관리 게시글 검색"><select name="kind" aria-label="게시글 종류"><option value="">전체 종류</option><option value="NOTICE">공지</option><option value="HELP">도움말</option></select><select name="status" aria-label="게시 상태"><option value="ACTIVE">게시 · 초안</option><option value="PUBLISHED">게시만 보기</option><option value="DRAFT">초안만 보기</option></select><button type="submit" class="secondary">검색</button></form><div id="boardAdminList"></div><section class="boardArchiveBox sectionGap" id="boardArchiveSection"><div class="demoSectionHead"><h3>📦 보관된 게시글 (<span id="boardArchiveCount">0</span>건)</h3><small class="muted">보관 처리된 글은 직원 포털에서 숨겨지며 여기서 복구하거나 영구 삭제할 수 있습니다.</small></div><div id="boardArchiveList"></div></section>`;
    let query={status:'ACTIVE'},currentPage=1;
    function renderRow(a, isArchived=false){
      return `<article class="boardAdminRow"><div><b>${esc(a.title||'제목 없는 초안')}</b><span>${a.kind==='NOTICE'?'공지':'도움말'} · ${{DRAFT:'초안',PUBLISHED:'게시',ARCHIVED:'보관'}[a.status]} · ${esc(a.company)}${a.pinned?' · 상단 고정':''}</span><time>${esc(date(a.updated_at))}</time></div><div class="boardAdminActions"><button type="button" class="secondary" data-edit-article="${a.id}">수정</button><button type="button" class="secondary" data-preview-article="${a.id}">미리보기</button>${isArchived?`<button type="button" class="secondary" data-restore-article="${a.id}" data-version="${a.version}">다시 게시</button>`:`<button type="button" class="secondary" data-archive-article="${a.id}" data-version="${a.version}">보관</button>`}<button type="button" class="secondary boardDeleteBtn" data-delete-article="${a.id}" data-version="${a.version}">삭제</button></div></article>`;
    }
    async function load(page=1){
      currentPage=page;
      const [activeRes, archiveRes]=await Promise.all([
        call('/admin/content/articles?'+new URLSearchParams({...query,status:query.status||'ACTIVE',page,page_size:20})),
        call('/admin/content/articles?'+new URLSearchParams({q:query.q||'',kind:query.kind||'',status:'ARCHIVED',page:1,page_size:50})),
      ]);
      const list=panel.querySelector('#boardAdminList');
      list.innerHTML=activeRes.data.map(a=>renderRow(a,false)).join('')||'<p class="muted">등록된 게시·초안 글이 없습니다.</p>';
      list.innerHTML+=`<div class="page"><span>${activeRes.meta.total}건 · ${page}페이지</span>${page>1?'<button class="secondary" type="button" data-board-prev>이전</button>':''}${page*activeRes.meta.page_size<activeRes.meta.total?'<button class="secondary" type="button" data-board-next>다음</button>':''}</div>`;
      const prev=list.querySelector('[data-board-prev]'),next=list.querySelector('[data-board-next]');
      if(prev)prev.onclick=()=>load(page-1).catch(e=>toast(e.message));
      if(next)next.onclick=()=>load(page+1).catch(e=>toast(e.message));
      panel.querySelector('#boardArchiveCount').textContent=String(archiveRes.meta.total);
      const archList=panel.querySelector('#boardArchiveList');
      archList.innerHTML=archiveRes.data.map(a=>renderRow(a,true)).join('')||'<p class="muted">보관된 게시글이 없습니다.</p>';
    }
    panel.querySelector('#boardAdminSearch').onsubmit=event=>{event.preventDefault();query=Object.fromEntries(new FormData(event.target));load(1).catch(e=>toast(e.message));};
    panel.onclick=async event=>{const button=event.target.closest('button');if(!button)return;try{
      if(button.dataset.newArticle){button.disabled=true;const r=await call('/admin/content/articles',{method:'POST',body:{kind:button.dataset.newArticle}});await load();await editor(r.data,true);}
      else if(button.dataset.editArticle){const r=await call('/admin/content/articles/'+button.dataset.editArticle);await editor(r.data,false);}
      else if(button.dataset.previewArticle){const r=await call('/admin/content/articles/'+button.dataset.previewArticle);showDialog('게시글 미리보기',portalArticleMarkup(r.data));}
      else if(button.dataset.archiveArticle){if(!confirm('직원 포털에서 이 글을 내리고 보관함으로 이동할까요?'))return;await call('/admin/content/articles/'+button.dataset.archiveArticle,{method:'DELETE',body:{expected_version:Number(button.dataset.version)}});await load(currentPage);toast('게시글을 보관함으로 이동했습니다.');}
      else if(button.dataset.restoreArticle){await call('/admin/content/articles/'+button.dataset.restoreArticle,{method:'PATCH',body:{status:'PUBLISHED',expected_version:Number(button.dataset.version)}});await load(currentPage);toast('게시글을 다시 게시했습니다.');}
      else if(button.dataset.deleteArticle){if(!confirm('이 게시글과 첨부된 이미지·파일을 영구 삭제할까요? 삭제 후 복구할 수 없습니다.'))return;await call('/admin/content/articles/'+button.dataset.deleteArticle,{method:'DELETE',body:{expected_version:Number(button.dataset.version),permanent:true}});await load(currentPage);toast('게시글을 영구 삭제했습니다.');}
    }catch(error){toast(error.message);}finally{if(button.isConnected)button.disabled=false;}};
    async function editor(article, isNew=false){
      let images=(article.images||[]).map(i=>({...i})), files=(article.files||[]).map(f=>({...f})), uploading=false;
      const defaultStatus = isNew ? 'PUBLISHED' : article.status;
      const formatSize = (bytes) => {
        const n = Number(bytes || 0);
        if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + " MB";
        if (n >= 1024) return Math.round(n / 1024) + " KB";
        return n + " B";
      };
      showDialog('공지 · 도움말 작성',`<form id="boardEditor"><div class="grid"><label>게시글 종류<select name="kind"><option value="NOTICE" ${article.kind==='NOTICE'?'selected':''}>공지</option><option value="HELP" ${article.kind==='HELP'?'selected':''}>도움말</option></select></label><label>공개 대상<select name="company_id"><option value="">전체 직원</option>${companies.map(c=>`<option value="${c.id}" ${c.id===article.company_id?'selected':''}>${esc(c.code)}</option>`).join('')}</select></label><label>상태<select name="status">${[['PUBLISHED','게시 (포털 표시)'],['DRAFT','초안 (임시 저장)'],['ARCHIVED','보관']].map(([v,l])=>`<option value="${v}" ${v===defaultStatus?'selected':''}>${l}</option>`).join('')}</select></label><label>상단 고정<select name="pinned"><option value="0">사용 안 함</option><option value="1" ${article.pinned?'selected':''}>고정</option></select></label><label>표시 순서 (작은 값 우선)<input name="sort_order" type="number" min="0" max="9999" value="${article.sort_order}"></label></div><label>제목<input name="title" maxlength="200" value="${esc(article.title)}" placeholder="제목을 입력하세요"></label><label>본문<textarea name="body" maxlength="20000" rows="10" placeholder="직원에게 안내할 내용을 입력하세요">${esc(article.body)}</textarea></label><div class="boardImageDrop" tabindex="0"><label>이미지 추가 (파일당 5MB · 최대 5장)<input type="file" id="boardImageFiles" accept="image/png,image/jpeg,image/webp" multiple></label><p class="muted">이미지를 끌어 놓거나 본문에 스크린샷을 붙여넣을 수 있습니다. 첨부 이미지는 본문 아래에 표시됩니다.</p></div><div id="boardImageList"></div><div class="boardImageDrop" style="margin-top:10px"><label>일반 파일 첨부 (파일당 최대 100MB · 최대 10개)<input type="file" id="boardGeneralFiles" multiple></label><p class="muted">PDF, Excel, Word, PowerPoint, 한글(HWP), ZIP 등 안내 문서를 첨부할 수 있습니다.</p></div><div id="boardFileList"></div><p id="boardUploadStatus" role="status"></p><div class="formError" role="alert"></div><div class="actions"><button type="button" class="secondary" id="boardPreviewButton">미리보기</button><button type="submit">저장</button></div><div id="boardDraftPreview" hidden></div></form>`);
      const form=document.getElementById('boardEditor'),input=document.getElementById('boardImageFiles'),fileInput=document.getElementById('boardGeneralFiles'),imageList=document.getElementById('boardImageList'),fileList=document.getElementById('boardFileList'),drop=form.querySelector('.boardImageDrop');
      function drawImages(){imageList.innerHTML=images.map((i,index)=>`<figure class="boardImageEditor"><img src="${esc(i.url)}" alt="첨부 이미지 ${index+1}"><div><label>이미지 설명<input data-image-caption="${i.id}" maxlength="200" value="${esc(i.caption)}"></label><div class="boardAdminActions"><button type="button" class="secondary" data-image-up="${i.id}" ${index===0?'disabled':''}>위로</button><button type="button" class="secondary" data-image-down="${i.id}" ${index===images.length-1?'disabled':''}>아래로</button><button type="button" class="secondary" data-image-remove="${i.id}">제외</button></div></div></figure>`).join('');}
      function drawFiles(){fileList.innerHTML=files.map(f=>`<div class="boardAdminRow" style="margin-top:6px"><div><b>📎 ${esc(f.name)}</b> <span class="muted">(${esc(formatSize(f.size))})</span></div><button type="button" class="secondary" data-file-remove="${f.id}">제외</button></div>`).join('');}
      imageList.oninput=event=>{if(event.target.dataset.imageCaption){const image=images.find(i=>i.id===event.target.dataset.imageCaption);if(image)image.caption=event.target.value;}};
      imageList.onclick=event=>{const button=event.target.closest('button');if(!button||uploading)return;const id=button.dataset.imageRemove||button.dataset.imageUp||button.dataset.imageDown,index=images.findIndex(i=>i.id===id);if(index<0)return;form.dataset.dirty='true';if(button.dataset.imageRemove)images.splice(index,1);else {const other=button.dataset.imageUp?index-1:index+1;if(other>=0&&other<images.length)[images[index],images[other]]=[images[other],images[index]];}drawImages();};
      fileList.onclick=event=>{const button=event.target.closest('[data-file-remove]');if(!button||uploading)return;const idx=files.findIndex(f=>f.id===button.dataset.fileRemove);if(idx>=0){files.splice(idx,1);form.dataset.dirty='true';drawFiles();}};
      async function upload(selectedFiles){if(uploading)return;if(images.length+selectedFiles.length>5){toast('이미지는 최대 5장까지 첨부할 수 있습니다.');return;}uploading=true;input.disabled=true;fileInput.disabled=true;form.querySelector('button[type="submit"]').disabled=true;const status=document.getElementById('boardUploadStatus');try{for(const file of selectedFiles){status.textContent='이미지를 업로드하고 있습니다.';const body=new FormData();body.append('file',file);body.append('expected_version',article.version);const r=await call(`/admin/content/articles/${article.id}/images`,{method:'POST',body});images.push(r.data);form.dataset.dirty='true';drawImages();}status.textContent='이미지 준비 완료. 저장하면 게시글에 반영됩니다.';}catch(error){status.textContent=error.message;}finally{uploading=false;input.disabled=false;fileInput.disabled=false;input.value='';form.querySelector('button[type="submit"]').disabled=false;}}
      async function uploadGeneralFiles(selectedFiles){if(uploading)return;if(files.length+selectedFiles.length>10){toast('첨부파일은 최대 10개까지 등록할 수 있습니다.');return;}uploading=true;input.disabled=true;fileInput.disabled=true;form.querySelector('button[type="submit"]').disabled=true;const status=document.getElementById('boardUploadStatus');try{for(const file of selectedFiles){if(file.size>100*1024*1024)throw Error(`'${file.name}' 파일이 100MB를 초과했습니다.`);status.textContent=`'${file.name}' 파일을 업로드하고 있습니다…`;const body=new FormData();body.append('file',file);body.append('expected_version',article.version);const r=await call(`/admin/content/articles/${article.id}/files`,{method:'POST',body});files.push(r.data);form.dataset.dirty='true';drawFiles();}status.textContent='파일 첨부 준비 완료. 저장하면 게시글에 반영됩니다.';}catch(error){status.textContent=error.message;toast(error.message);}finally{uploading=false;input.disabled=false;fileInput.disabled=false;fileInput.value='';form.querySelector('button[type="submit"]').disabled=false;}}
      input.onchange=()=>upload(Array.from(input.files));fileInput.onchange=()=>uploadGeneralFiles(Array.from(fileInput.files));form.elements.body.addEventListener('paste',event=>{const pasted=Array.from(event.clipboardData?.items||[]).filter(i=>i.kind==='file'&&i.type.startsWith('image/')).map(i=>i.getAsFile()).filter(Boolean);if(pasted.length){event.preventDefault();upload(pasted);}});drop.ondragover=event=>event.preventDefault();drop.ondrop=event=>{event.preventDefault();upload(Array.from(event.dataTransfer.files));};
      document.getElementById('boardPreviewButton').onclick=()=>{const preview=document.getElementById('boardDraftPreview');preview.hidden=false;preview.innerHTML=portalArticleMarkup({...article,kind:form.elements.kind.value,title:form.elements.title.value,body:form.elements.body.value,images,files,pinned:form.elements.pinned.value==='1'});};
      form.onsubmit=event=>{event.preventDefault();if(uploading)return;submit(form,async()=>{const values=Object.fromEntries(new FormData(form));const payload={...values,company_id:values.company_id||null,pinned:values.pinned==='1',sort_order:Number(values.sort_order),expected_version:article.version,images:images.map(i=>({id:i.id,caption:i.caption})),files:files.map(f=>({id:f.id}))};await call('/admin/content/articles/'+article.id,{method:'PATCH',body:payload});form.dataset.dirty='false';closeDialog();await load(currentPage);toast('게시글을 저장했습니다.');});};
      drawImages(); drawFiles();
    }
    await load();
  }

  async function render() {
    try {
      me = (await call("/auth/me")).data;
      document
        .querySelectorAll(".navItem")
        .forEach((a) => {
          const target = new URL(a.href);
          const category = target.searchParams.get("category");
          a.classList.toggle(
            "active",
            target.pathname === location.pathname &&
              (category ? category === params.get("category") : !params.has("category")),
          );
        });
      const create = document.querySelector(".sidebarCreate");
      if (!portal && !me.roles.includes("support_agent")) create.hidden = true;
      if (portal && location.pathname.endsWith("/knowledge")) await knowledge();
      else if (window.ITSM?.renderRoute && await window.ITSM.renderRoute({ main, portal, me, call, esc, date, pill, toast, openDialog: showDialog, closeDialog, submit, dialog, ticketPath })) {}
      else if (params.get("ticket")) await ticketDetail(params.get("ticket"));
      else if (location.pathname.endsWith("/assets")) await assets();
      else if (location.pathname.endsWith("/maintenance")) await maintenance();
      else if (location.pathname.endsWith("/asset-analysis")) await assetAnalysis();
      else if (location.pathname.endsWith("/organizations")) await people();
      else if (location.pathname.endsWith("/directory")) await directoryManagement();
      else if (location.pathname.endsWith("/account")) await myDirectoryAccount();
      else if (location.pathname.endsWith("/settings")) await adminSettings();
      else if (location.pathname.endsWith("/ticket-report")) await ticketReport();
      else if (
        location.pathname.endsWith("/tickets") ||
        location.pathname.endsWith("/requests")
      )
        await tickets();
      else if (portal) await portalHome();
      else await dashboard();
    } catch (error) {
      main.innerHTML = errorPanel(error);
    }
  }
  let notifyStarted = false;
  function setupBrowserNotifications() {
    if (notifyStarted || !me) return;
    notifyStarted = true;
    const btn = document.getElementById("notifyToggle");
    const desktopBtn = document.getElementById("desktopNotifyDownload");
    const baseTitle = document.title;
    const prefKey = `itam_notify_enabled_${area}_${me.username}`;
    const lastIdKey = `itam_last_ticket_event_${area}_${me.username}`;
    const canPopup = () => "Notification" in window && window.isSecureContext;
    let unread = 0;
    let cursor = null;
    let audioCtx = null;

    const getPref = () => {
      try {
        return localStorage.getItem(prefKey);
      } catch {
        return null;
      }
    };
    const setPref = (val) => {
      try {
        localStorage.setItem(prefKey, val);
      } catch {}
    };
    const getLastNotified = () => {
      try {
        return Number(localStorage.getItem(lastIdKey) || 0);
      } catch {
        return 0;
      }
    };
    const setLastNotified = (id) => {
      try {
        localStorage.setItem(lastIdKey, String(id));
      } catch {}
    };

    function unlockAudio() {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return null;
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === "suspended") {
        audioCtx.resume().catch(() => {});
      }
      return audioCtx;
    }

    function playChime() {
      try {
        const ctx = unlockAudio();
        if (!ctx || ctx.state !== "running") return;
        const now = ctx.currentTime;
        [659.25, 880].forEach((freq, idx) => {
          const osc = ctx.createOscillator();
          const gain = ctx.createGain();
          osc.type = "sine";
          osc.frequency.setValueAtTime(freq, now + idx * 0.11);
          gain.gain.setValueAtTime(0.0001, now + idx * 0.11);
          gain.gain.exponentialRampToValueAtTime(0.12, now + idx * 0.11 + 0.02);
          gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.22);
          osc.connect(gain);
          gain.connect(ctx.destination);
          osc.start(now + idx * 0.11);
          osc.stop(now + idx * 0.11 + 0.24);
        });
      } catch {}
    }

    function isNotifyActive() {
      if (getPref() === "0") return false;
      if (canPopup()) return Notification.permission === "granted";
      return getPref() === "1";
    }

    function updateButton() {
      const canUseNotify = portal || me?.roles?.includes("support_agent");
      if (desktopBtn) {
        desktopBtn.hidden = !canUseNotify;
      }
      if (!btn) return;
      if (!canUseNotify) {
        btn.hidden = true;
        return;
      }
      if (canPopup() && Notification.permission === "denied") {
        btn.textContent = "🔕 알림 차단됨";
        btn.title = "브라우저 주소창의 사이트 설정에서 알림을 허용해 주세요.";
      } else if (isNotifyActive()) {
        btn.textContent = "🔔 알림 켜짐";
        btn.title = "클릭하면 브라우저 알림을 끕니다.";
      } else {
        btn.textContent = "🔔 알림 켜기";
        btn.title = "티켓 문의·답변·처리 시 브라우저 알림과 소리 울림을 켭니다.";
      }
    }

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && unread > 0) {
        unread = 0;
        document.title = baseTitle;
      }
    });
    document.addEventListener("pointerdown", () => {
      if (isNotifyActive()) unlockAudio();
    }, { once: true });

    let desktopDock = document.getElementById("itsmDesktopToastDock");
    if (!desktopDock) {
      desktopDock = document.createElement("div");
      desktopDock.id = "itsmDesktopToastDock";
      document.body.appendChild(desktopDock);
    }

    const NOTIFY_ICON = "/static/operations/bumjinicon.png";
    let swReg = null;
    if (canPopup() && "serviceWorker" in navigator) {
      navigator.serviceWorker
        .register("/sw.js", { scope: "/" })
        .then((reg) => { swReg = reg; })
        .catch(() => {});
    }

    async function showNativeNotification(title, body, url = "", tag = "itam-notify") {
      if (!canPopup() || Notification.permission !== "granted") return;
      try {
        const reg =
          swReg ||
          ("serviceWorker" in navigator ? await navigator.serviceWorker.ready.catch(() => null) : null);
        if (reg && typeof reg.showNotification === "function") {
          await reg.showNotification(title, {
            body,
            icon: NOTIFY_ICON,
            badge: NOTIFY_ICON,
            tag,
            renotify: true,
            data: { url: url || (portal ? "/portal/requests" : "/admin/tickets") },
            actions: [
              { action: "open", title: url && url.includes("/knowledge") ? "공지 바로가기" : "티켓 바로가기" },
              { action: "dismiss", title: "닫기" },
            ],
          });
          return;
        }
      } catch {}
      const n = new Notification(title, { body, icon: NOTIFY_ICON, tag });
      n.onclick = () => {
        window.focus();
        if (url) location.href = url;
        n.close();
      };
    }

    function showBottomRightPopup(title, body, url = "") {
      const card = document.createElement("div");
      card.className = "itsmDesktopPopup";
      const openLabel = url && url.includes("/knowledge") ? "공지 바로가기" : "티켓 바로가기";
      card.innerHTML = `<div class="itsmDesktopPopupHead"><span style="display:inline-flex;align-items:center;gap:6px"><img src="${NOTIFY_ICON}" alt="" style="width:16px;height:16px;border-radius:3px">BUMJIN IT 알림</span><button type="button" class="secondary" style="padding:1px 6px;font-size:11px" aria-label="닫기">×</button></div><div class="itsmDesktopPopupTitle">${esc(title)}</div><div class="itsmDesktopPopupBody">${esc(body)}</div>${url ? `<div style="display:flex;gap:6px;margin-top:8px"><button type="button" class="secondary" data-pop-open style="flex:1;padding:5px 8px;font-size:12px">${openLabel}</button><button type="button" class="secondary" data-pop-close style="padding:5px 10px;font-size:12px">닫기</button></div>` : ""}`;
      const closeBtns = card.querySelectorAll("button[aria-label='닫기'], [data-pop-close]");
      closeBtns.forEach((b) => { b.onclick = (e) => { e.stopPropagation(); card.remove(); }; });
      card.onclick = () => {
        if (url) location.href = url;
        card.remove();
      };
      desktopDock.appendChild(card);
      setTimeout(() => card.remove(), 12000);
    }

    if (btn) {
      btn.onclick = async () => {
        unlockAudio();
        if (canPopup()) {
          if (Notification.permission === "denied") {
            toast("주소창 왼쪽 자물쇠/설정 아이콘에서 '알림' 권한을 허용으로 변경해 주세요.");
            updateButton();
            return;
          }
          if (Notification.permission === "default") {
            const perm = await Notification.requestPermission();
            if (perm !== "granted") {
              toast("브라우저 알림 권한이 허용되지 않았습니다.");
              updateButton();
              return;
            }
            setPref("1");
            playChime();
            await showNativeNotification(
              "BUMJIN IT 알림 설정 완료",
              "이제 티켓 문의·답변·처리 시 Windows 바탕화면 알림이 표시됩니다.",
              portal ? "/portal/requests" : "/admin/tickets",
              "itam-notify-ready",
            );
            updateButton();
            return;
          }
          const next = isNotifyActive() ? "0" : "1";
          setPref(next);
          if (next === "1") {
            playChime();
            await showNativeNotification(
              "BUMJIN IT 알림 켜짐",
              "새 문의·답변·상태 변경 시 바탕화면 알림을 받습니다.",
              portal ? "/portal/requests" : "/admin/tickets",
              "itam-notify-on",
            );
            toast("브라우저 알림을 켰습니다.");
          } else {
            toast("브라우저 알림을 껐습니다.");
          }
          updateButton();
          return;
        }
        // In HTTP (non-HTTPS) origins, Chrome blocks Web Notification API.
        const next = isNotifyActive() ? "0" : "1";
        setPref(next);
        if (next === "1") {
          playChime();
          showBottomRightPopup("BUMJIN IT 알림 설정 완료", "우측 하단 팝업과 소리 알림이 활성화되었습니다. 브라우저를 닫아도 PC 바탕화면 알림을 받으려면 '💻 PC 알림 앱'을 설치하세요.");
          if (confirm("현재 HTTP 접속 주소에서는 Chrome 보안 정책상 Windows 바탕화면 직접 팝업이 제한됩니다.\n브라우저를 닫아도 카카오톡처럼 PC 우측 하단에 팝업을 띄워주는 '💻 PC 알림 앱'을 지금 다운로드하시겠습니까?")) {
            desktopBtn?.click();
          }
        } else {
          toast("알림을 껐습니다.");
        }
        updateButton();
      };
    }

    if (desktopBtn) {
      desktopBtn.onclick = () => {
        const link = document.createElement("a");
        link.href = `/api/v1/${area}/desktop-notifier/download`;
        link.download = "bumjin-it-notifier.zip";
        document.body.appendChild(link);
        link.click();
        link.remove();
        toast("PC 알림 앱(ZIP) 다운로드를 시작합니다. 압축을 푼 뒤 install.bat을 실행하세요.");
      };
    }

    updateButton();

    async function pollEvents() {
      if (!portal && !me?.roles?.includes("support_agent")) return;
      try {
        const path = cursor === null
          ? `/${area}/ticket-events`
          : `/${area}/ticket-events?since_id=${encodeURIComponent(cursor)}`;
        const r = await call(path);
        const d = r.data || {};
        if (typeof d.cursor === "number") cursor = d.cursor;
        const events = d.events || [];
        if (!events.length) return;
        const lastSeen = getLastNotified();
        let maxNewId = lastSeen;
        for (const ev of events) {
          if (ev.id <= lastSeen) continue;
          if (ev.id > maxNewId) maxNewId = ev.id;
          showBottomRightPopup(ev.title, ev.body, ev.url);
          if (isNotifyActive()) {
            playChime();
            if (canPopup() && Notification.permission === "granted") {
              await showNativeNotification(ev.title, ev.body, ev.url, `itam-ticket-${ev.id}`);
            }
          }
          if (document.hidden) {
            unread += 1;
            document.title = `(${unread}) ${baseTitle}`;
          }
          if (currentTicket && ev.ticket_id && currentTicket.id === ev.ticket_id && !dialog.open) {
            const chatBox = main.querySelector("#chatForm textarea");
            if (!chatBox || !chatBox.value.trim()) {
              await ticketDetail(ev.ticket_id);
            }
          }
        }
        if (maxNewId > lastSeen) setLastNotified(maxNewId);
      } catch {}
    }

    pollEvents();
    setInterval(pollEvents, 10000);
  }

  dialog.addEventListener('close',()=>{dialog.querySelectorAll('input[type="password"],#temporaryNasPassword').forEach(field=>field.value='');});
  const refreshPageBtn = document.getElementById("refreshPage");
  if (refreshPageBtn) refreshPageBtn.onclick = render;
  render().then(setupBrowserNotifications);
})();




