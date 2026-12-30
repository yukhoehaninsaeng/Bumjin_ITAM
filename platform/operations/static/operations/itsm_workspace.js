(() => {
  const pickResults = (res) => res?.data?.results || res?.results || [];
  const pickData = (res) => res?.data || res || {};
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

  window.ITSM = {
    async renderRoute(ctx) {
      const p = location.pathname;
      if (ctx.portal && p.endsWith("/catalog")) {
        await renderPortalCatalog(ctx);
        return true;
      }
      if (!ctx.portal && p.endsWith("/catalog")) {
        await renderAdminCatalog(ctx);
        return true;
      }
      if (!ctx.portal && p.endsWith("/problems")) {
        await renderProblems(ctx);
        return true;
      }
      if (!ctx.portal && p.endsWith("/changes")) {
        await renderChanges(ctx);
        return true;
      }
      return false;
    },

    async afterTicketDetail({ t, portal, call, esc, date, pill, toast, reload }) {
      const aside = document.querySelector(".ticketSideCol") || document.querySelector(".detailAside");
      if (!aside) return;

      // 1. Catalog Data & Approvals panel (visible to both portal & admin)
      if (t.catalog_item || (t.approvals && t.approvals.length)) {
        const card = document.createElement("article");
        card.className = "insightCard sectionGap";
        const catEntries = Object.entries(t.catalog_data || {});
        const labelMap = Object.fromEntries(
          (t.catalog_item?.form_schema || []).map((f) => [f.name, f.label || f.name])
        );
        card.innerHTML = `
          <h3>${t.catalog_item ? `카탈로그: ${esc(t.catalog_item.name)}` : "승인 워크플로우"}</h3>
          ${
            catEntries.length
              ? `<div class="kvList" style="margin-bottom:12px">${catEntries
                  .map(([k, v]) => `<div class="kv"><span class="muted">${esc(labelMap[k] || k)}</span><span><b>${esc(String(v))}</b></span></div>`)
                  .join("")}</div>`
              : ""
          }
          ${
            (t.approvals || []).length
              ? `<div class="itsmApprovalList">${t.approvals
                  .map(
                    (ap) => `
                <div class="itsmApprovalRow">
                  <div class="itsmApprovalMeta">
                    <b>${ap.step_order}. ${esc(ap.step_name)}</b>
                    <div class="muted" style="font-size:12px">${esc(ap.status_label)}${ap.decided_by ? ` · ${esc(ap.decided_by)}` : ""}${ap.comment ? ` (${esc(ap.comment)})` : ""}</div>
                  </div>
                  ${
                    !portal && ap.status === "PENDING"
                      ? `<div class="itsmApprovalBtns">
                           <button type="button" class="secondary" data-approve-id="${ap.id}" data-decision="APPROVED">승인</button>
                           <button type="button" class="secondary" data-approve-id="${ap.id}" data-decision="REJECTED">반려</button>
                         </div>`
                      : pill(ap.status_label, ap.status)
                  }
                </div>`
                  )
                  .join("")}</div>`
              : ""
          }`;
        aside.prepend(card);

        card.querySelectorAll("[data-approve-id]").forEach((btn) => {
          btn.onclick = async () => {
            const decision = btn.dataset.decision;
            const comment = prompt(decision === "APPROVED" ? "승인 의견을 입력하세요 (선택):" : "반려 사유를 입력하세요:") ?? "";
            if (decision === "REJECTED" && !comment.trim()) {
              toast("반려 사유를 입력해야 합니다.");
              return;
            }
            await call(`/admin/tickets/${t.id}/approvals/${btn.dataset.approveId}/decide`, {
              method: "POST",
              body: { status: decision, comment },
            });
            toast(decision === "APPROVED" ? "승인 처리되었습니다." : "반려 처리되었습니다.");
            await reload();
          };
        });
      }

      if (portal) return;

      // 2. Sub-tasks checklist panel (Admin)
      const subCard = document.createElement("article");
      subCard.className = "insightCard sectionGap";
      const subtasks = t.subtasks || [];
      subCard.innerHTML = `
        <h3>하위 작업 (${subtasks.filter((s) => s.status === "DONE").length}/${subtasks.length})</h3>
        <div id="itsmSubtaskList">
          ${
            subtasks.length
              ? subtasks
                  .map(
                    (s) => `
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;padding:4px 0;border-bottom:1px solid #f0f0f0">
                <label style="display:flex;align-items:center;gap:6px;margin:0;cursor:pointer;flex:1">
                  <input type="checkbox" data-subtask-toggle="${s.id}" ${s.status === "DONE" ? "checked" : ""}>
                  <span style="${s.status === "DONE" ? "text-decoration:line-through;color:#888" : ""}">${esc(s.title)}</span>
                </label>
                <button type="button" class="secondary" data-subtask-del="${s.id}" style="padding:2px 6px;font-size:11px">×</button>
              </div>`
                  )
                  .join("")
              : '<p class="muted">등록된 하위 작업이 없습니다.</p>'
          }
        </div>
        <form id="itsmSubtaskForm" style="display:flex;gap:6px;margin-top:8px">
          <input name="title" placeholder="새 하위 작업 제목" required style="flex:1">
          <button type="submit" class="secondary">추가</button>
        </form>
      `;
      aside.appendChild(subCard);

      subCard.querySelectorAll("[data-subtask-toggle]").forEach((cb) => {
        cb.onchange = async () => {
          await call(`/admin/tickets/${t.id}/subtasks/${cb.dataset.subtaskToggle}`, {
            method: "PATCH",
            body: { status: cb.checked ? "DONE" : "TODO" },
          });
          await reload();
        };
      });
      subCard.querySelectorAll("[data-subtask-del]").forEach((btn) => {
        btn.onclick = async () => {
          await call(`/admin/tickets/${t.id}/subtasks/${btn.dataset.subtaskDel}`, {
            method: "DELETE",
          });
          await reload();
        };
      });
      const subForm = subCard.querySelector("#itsmSubtaskForm");
      subForm.onsubmit = async (e) => {
        e.preventDefault();
        const title = new FormData(subForm).get("title").trim();
        if (!title) return;
        await call(`/admin/tickets/${t.id}/subtasks`, {
          method: "POST",
          body: { title },
        });
        toast("하위 작업을 추가했습니다.");
        await reload();
      };

      // 3. Linked Problems / Changes / KB Conversion
      const kbCard = document.createElement("article");
      kbCard.className = "insightCard sectionGap";
      kbCard.innerHTML = `
        <h3>ITSM 연계 · 지식베이스</h3>
        ${
          (t.linked_problems || []).length
            ? `<p><b>연결 문제:</b> ${t.linked_problems.map((p) => `${esc(p.problem_number)} (${esc(p.status_label)})`).join(", ")}</p>`
            : ""
        }
        ${
          (t.linked_changes || []).length
            ? `<p><b>연결 변경:</b> ${t.linked_changes.map((c) => `${esc(c.change_number)} (${esc(c.status_label)})`).join(", ")}</p>`
            : ""
        }
        ${
          (t.kb_articles || []).length
            ? `<p><b>생성된 KB:</b> ${t.kb_articles.map((a) => `${esc(a.title)} (${esc(a.status_label)})`).join(", ")}</p>`
            : ""
        }
        <button type="button" class="secondary" id="itsmConvertKbBtn" style="margin-top:6px;width:100%">이 티켓을 KB 도움말 초안으로 변환</button>
      `;
      aside.appendChild(kbCard);
      kbCard.querySelector("#itsmConvertKbBtn").onclick = async () => {
        const res = await call(`/admin/tickets/${t.id}/to-article`, { method: "POST", body: {} });
        toast(`도움말 초안 '${res.data.title}'이 생성되었습니다.`);
        await reload();
      };

      // 4. Canned Response (Macro) selector above reply textarea
      const chatInput = document.getElementById("chatBodyInput");
      if (chatInput && chatInput.parentElement) {
        try {
          const macrosRes = await call("/admin/canned-responses");
          const macros = pickResults(macrosRes);
          if (macros.length) {
            const bar = document.createElement("div");
            bar.style.cssText = "display:flex;gap:6px;align-items:center;margin-bottom:6px";
            bar.innerHTML = `
              <select id="itsmMacroSelect" style="flex:1;max-width:320px">
                <option value="">답변 템플릿(매크로) 선택…</option>
                ${macros.map((m) => `<option value="${m.id}">${esc(m.title)}</option>`).join("")}
              </select>
            `;
            chatInput.parentElement.insertBefore(bar, chatInput);
            bar.querySelector("#itsmMacroSelect").onchange = (e) => {
              const found = macros.find((m) => m.id === e.target.value);
              if (found) {
                chatInput.value = chatInput.value ? `${chatInput.value}\n${found.body}` : found.body;
                e.target.value = "";
              }
            };
          }
        } catch (_) {}
      }
    },

    afterNewTicketDialog({ form, portal, call, esc }) {
      if (!portal || !form) return;
      const titleInput = form.querySelector('input[name="title"]');
      const catSelect = form.querySelector('select[name="category"]');
      if (!titleInput) return;
      const box = document.createElement("div");
      box.id = "itsmKbSuggestBox";
      box.style.cssText = "margin:6px 0;padding:8px 10px;border-radius:8px;background:#f4f7fb;display:none;font-size:13px";
      titleInput.parentElement.insertAdjacentElement("afterend", box);

      let timer = null;
      const runSuggest = async () => {
        const q = titleInput.value.trim();
        if (q.length < 2) {
          box.style.display = "none";
          return;
        }
        try {
          const cat = catSelect ? catSelect.value : "";
          const res = await call(`/portal/content/suggest?q=${encodeURIComponent(q)}&category=${encodeURIComponent(cat)}`);
          const items = pickResults(res);
          if (!items.length) {
            box.style.display = "none";
            return;
          }
          box.style.display = "block";
          box.innerHTML = `
            <b>접수 전 참고할 수 있는 도움말</b>
            <ul style="margin:4px 0 0 16px;padding:0">
              ${items.map((a) => `<li><a href="/portal/knowledge?article=${a.id}" target="_blank">${esc(a.title)}</a></li>`).join("")}
            </ul>
          `;
        } catch (_) {}
      };
      titleInput.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(runSuggest, 300);
      });
      if (catSelect) catSelect.addEventListener("change", runSuggest);
    },
  };

  async function renderPortalCatalog({ main, call, esc, openDialog, closeDialog, submit, toast, ticketPath }) {
    const res = await call("/portal/catalog");
    const items = pickResults(res);
    main.innerHTML = `
      <div class="pageHeader"><div><h1>서비스 신청 카탈로그</h1><p class="muted">표준 IT 서비스를 선택해 필요한 항목을 입력하고 승인 요청을 진행합니다.</p></div></div>
      <div class="cardGrid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px">
        ${
          items.length
            ? items
                .map(
                  (it) => `
            <article class="insightCard" style="display:flex;flex-direction:column;justify-content:space-between;gap:10px">
              <div>
                <div style="display:flex;justify-content:space-between;align-items:center">
                  <span class="muted" style="font-size:12px">${esc(it.code)}</span>
                  <span class="pill">${esc(it.category)}</span>
                </div>
                <h3 style="margin:6px 0">${esc(it.name)}</h3>
                <p class="muted" style="font-size:13px">${esc(it.description || "표준 서비스 요청")}</p>
                ${(it.approval_steps || []).length ? `<p style="font-size:12px;color:#355">승인 ${it.approval_steps.length}단계 필요</p>` : ""}
              </div>
              <button type="button" data-cat-request="${it.id}">신청하기</button>
            </article>`
                )
                .join("")
            : '<div class="notice">등록된 서비스 카탈로그 항목이 없습니다.</div>'
        }
      </div>
    `;
    main.querySelectorAll("[data-cat-request]").forEach((btn) => {
      btn.onclick = () => {
        const item = items.find((i) => i.id === btn.dataset.catRequest);
        if (!item) return;
        const fieldsHtml = (item.form_schema || [])
          .map((f) => {
            const req = f.required ? "required" : "";
            if (Array.isArray(f.options) && f.options.length) {
              return `<label>${esc(f.label || f.name)}<select name="cf_${esc(f.name)}" ${req}><option value="">선택</option>${f.options.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join("")}</select></label>`;
            }
            return `<label>${esc(f.label || f.name)}<input name="cf_${esc(f.name)}" ${req}></label>`;
          })
          .join("");
        openDialog(
          `${item.name} 신청`,
          `<form id="catReqForm">
            <label>제목<input name="title" value="${esc(item.name)}" required></label>
            ${fieldsHtml}
            <label>상세 사유 / 비고<textarea name="body" rows="4" required></textarea></label>
            <div class="formError" role="alert"></div>
            <div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>신청 제출</button></div>
          </form>`
        );
        const form = document.getElementById("catReqForm");
        form.onsubmit = (e) => {
          e.preventDefault();
          submit(form, async () => {
            const fd = new FormData(form);
            const catalogData = {};
            (item.form_schema || []).forEach((f) => {
              catalogData[f.name] = fd.get(`cf_${f.name}`) || "";
            });
            const created = await call("/portal/tickets", {
              method: "POST",
              headers: { "Idempotency-Key": uuid4() },
              body: {
                title: fd.get("title"),
                body: fd.get("body"),
                type: "REQUEST",
                category: item.category,
                catalog_item_id: item.id,
                catalog_data: catalogData,
              },
            });
            closeDialog(true);
            toast("서비스 요청이 접수되었습니다.");
            location.href = ticketPath(created.data.id);
          });
        };
      };
    });
  }

  async function renderAdminCatalog({ main, call, esc, openDialog, closeDialog, submit, toast }) {
    const [catRes, ruleRes, macroRes] = await Promise.all([
      call("/admin/catalog"),
      call("/admin/routing-rules"),
      call("/admin/canned-responses"),
    ]);
    const catalog = pickResults(catRes);
    const rules = pickResults(ruleRes);
    const macros = pickResults(macroRes);

    main.innerHTML = `
      <div class="pageHeader"><div><h1>서비스 카탈로그 · 자동화</h1><p class="muted">표준 요청 카탈로그, 자동 라우팅 규칙, 답변 템플릿(매크로)을 관리합니다.</p></div></div>
      <section class="insightCard sectionGap">
        <div class="demoSectionHead"><h3>서비스 카탈로그 (${catalog.length})</h3><button type="button" id="addCatBtn">＋ 카탈로그 추가</button></div>
        <div class="tableWrap"><table><thead><tr><th>코드</th><th>서비스명</th><th>분류</th><th>승인단계</th><th>상태</th><th>관리</th></tr></thead><tbody>
          ${catalog.map((c) => `<tr><td>${esc(c.code)}</td><td><b>${esc(c.name)}</b></td><td>${esc(c.category)}</td><td>${(c.approval_steps || []).length}단계</td><td>${c.is_active ? "활성" : "비활성"}</td><td><div style="display:flex;gap:6px;flex-wrap:wrap"><button type="button" class="secondary" data-edit-cat="${c.id}">수정</button><button type="button" class="secondary" data-toggle-cat="${c.id}" data-active="${c.is_active}">${c.is_active ? "비활성화" : "활성화"}</button><button type="button" class="secondary" data-del-cat="${c.id}" style="color:#c81e3a">삭제</button></div></td></tr>`).join("") || '<tr><td colspan="6" class="muted">항목 없음</td></tr>'}
        </tbody></table></div>
      </section>
      <section class="insightCard sectionGap">
        <div class="demoSectionHead"><h3>자동 라우팅 규칙 (${rules.length})</h3><button type="button" id="addRuleBtn">＋ 규칙 추가</button></div>
        <div class="tableWrap"><table><thead><tr><th>우선순위</th><th>규칙명</th><th>조건 (분류/키워드)</th><th>지정 우선순위</th><th>상태</th><th>관리</th></tr></thead><tbody>
          ${rules.map((r) => `<tr><td>${r.priority_order}</td><td><b>${esc(r.name)}</b></td><td>${esc(r.category || "전체")} / ${esc(r.keyword || "-")}</td><td>${esc(r.set_priority || "-")}</td><td>${r.is_active ? "활성" : "비활성"}</td><td><div style="display:flex;gap:6px;flex-wrap:wrap"><button type="button" class="secondary" data-edit-rule="${r.id}">수정</button><button type="button" class="secondary" data-toggle-rule="${r.id}" data-active="${r.is_active}">${r.is_active ? "비활성화" : "활성화"}</button><button type="button" class="secondary" data-del-rule="${r.id}" style="color:#c81e3a">삭제</button></div></td></tr>`).join("") || '<tr><td colspan="6" class="muted">규칙 없음</td></tr>'}
        </tbody></table></div>
      </section>
      <section class="insightCard sectionGap">
        <div class="demoSectionHead"><h3>답변 템플릿 · 매크로 (${macros.length})</h3><button type="button" id="addMacroBtn">＋ 템플릿 추가</button></div>
        <div class="tableWrap"><table><thead><tr><th>제목</th><th>분류</th><th>내용 미리보기</th><th>관리</th></tr></thead><tbody>
          ${macros.map((m) => `<tr><td><b>${esc(m.title)}</b></td><td>${esc(m.category || "공통")}</td><td>${esc((m.body || "").slice(0, 60))}</td><td><div style="display:flex;gap:6px;flex-wrap:wrap"><button type="button" class="secondary" data-edit-macro="${m.id}">수정</button><button type="button" class="secondary" data-del-macro="${m.id}" style="color:#c81e3a">삭제</button></div></td></tr>`).join("") || '<tr><td colspan="4" class="muted">템플릿 없음</td></tr>'}
        </tbody></table></div>
      </section>
    `;

    const reload = () => renderAdminCatalog({ main, call, esc, openDialog, closeDialog, submit, toast });

    const openCatModal = (existing = null) => {
      const schemaText = existing ? JSON.stringify(existing.form_schema || [], null, 2) : "[]";
      const stepsText = existing ? JSON.stringify(existing.approval_steps || [], null, 2) : "[]";
      openDialog(
        existing ? "서비스 카탈로그 수정" : "서비스 카탈로그 추가",
        `<form id="catForm">
          <label>코드 (영문/숫자)<input name="code" placeholder="NEW_LAPTOP" value="${esc(existing ? existing.code : "")}" required></label>
          <label>서비스명<input name="name" placeholder="신규 노트북 지급 요청" value="${esc(existing ? existing.name : "")}" required></label>
          <label>설명<textarea name="description" rows="2">${esc(existing ? existing.description || "" : "")}</textarea></label>
          <label>분류 코드<input name="category" value="${esc(existing ? existing.category : "HW")}" required></label>
          <label>입력 필드 JSON (예: [{"name":"reason","label":"지급 사유","required":true}])<textarea name="form_schema" rows="4">${esc(schemaText)}</textarea></label>
          <label>승인 단계 JSON (예: [{"step_order":1,"name":"부서 확인","approver_role":"support_agent"}])<textarea name="approval_steps" rows="4">${esc(stepsText)}</textarea></label>
          <div class="formError" role="alert"></div>
          <div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>저장</button></div>
        </form>`
      );
      const form = document.getElementById("catForm");
      form.onsubmit = (e) => {
        e.preventDefault();
        submit(form, async () => {
          const fd = new FormData(form);
          let formSchema, approvalSteps;
          try {
            formSchema = JSON.parse(fd.get("form_schema") || "[]");
          } catch (_) {
            throw new Error("입력 필드 JSON 형식이 올바르지 않습니다.");
          }
          try {
            approvalSteps = JSON.parse(fd.get("approval_steps") || "[]");
          } catch (_) {
            throw new Error("승인 단계 JSON 형식이 올바르지 않습니다.");
          }
          const payload = {
            code: fd.get("code"),
            name: fd.get("name"),
            description: fd.get("description"),
            category: fd.get("category"),
            form_schema: formSchema,
            approval_steps: approvalSteps,
          };
          if (existing) {
            await call(`/admin/catalog/${existing.id}`, { method: "PATCH", body: payload });
            closeDialog(true);
            toast("카탈로그 항목을 수정했습니다.");
          } else {
            await call("/admin/catalog", { method: "POST", body: payload });
            closeDialog(true);
            toast("카탈로그 항목을 추가했습니다.");
          }
          await reload();
        });
      };
    };

    const openRuleModal = (existing = null) => {
      const sp = existing ? existing.set_priority || "" : "";
      openDialog(
        existing ? "자동 라우팅 규칙 수정" : "자동 라우팅 규칙 추가",
        `<form id="ruleForm">
          <label>규칙명<input name="name" value="${esc(existing ? existing.name : "")}" required></label>
          <label>분류 코드 (선택)<input name="category" placeholder="NW" value="${esc(existing ? existing.category || "" : "")}"></label>
          <label>제목/본문 포함 키워드 (선택)<input name="keyword" placeholder="VPN" value="${esc(existing ? existing.keyword || "" : "")}"></label>
          <label>자동 지정 우선순위<select name="set_priority"><option value="" ${sp === "" ? "selected" : ""}>변경 안 함</option><option value="URGENT" ${sp === "URGENT" ? "selected" : ""}>긴급</option><option value="HIGH" ${sp === "HIGH" ? "selected" : ""}>높음</option><option value="NORMAL" ${sp === "NORMAL" ? "selected" : ""}>보통</option><option value="LOW" ${sp === "LOW" ? "selected" : ""}>낮음</option></select></label>
          <label>규칙 평가 순서<input type="number" name="priority_order" value="${existing ? existing.priority_order : 100}"></label>
          <div class="formError" role="alert"></div>
          <div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>저장</button></div>
        </form>`
      );
      const form = document.getElementById("ruleForm");
      form.onsubmit = (e) => {
        e.preventDefault();
        submit(form, async () => {
          const fd = new FormData(form);
          const payload = {
            name: fd.get("name"),
            category: fd.get("category"),
            keyword: fd.get("keyword"),
            set_priority: fd.get("set_priority"),
            priority_order: Number(fd.get("priority_order") || 100),
          };
          if (existing) {
            await call(`/admin/routing-rules/${existing.id}`, { method: "PATCH", body: payload });
            closeDialog(true);
            toast("라우팅 규칙을 수정했습니다.");
          } else {
            await call("/admin/routing-rules", { method: "POST", body: payload });
            closeDialog(true);
            toast("라우팅 규칙을 추가했습니다.");
          }
          await reload();
        });
      };
    };

    const openMacroModal = (existing = null) => {
      openDialog(
        existing ? "답변 템플릿 수정" : "답변 템플릿 추가",
        `<form id="macroForm">
          <label>템플릿 제목<input name="title" value="${esc(existing ? existing.title : "")}" required></label>
          <label>분류 (선택)<input name="category" placeholder="SW" value="${esc(existing ? existing.category || "" : "")}"></label>
          <label>본문 내용<textarea name="body" rows="5" required>${esc(existing ? existing.body || "" : "")}</textarea></label>
          <div class="formError" role="alert"></div>
          <div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>저장</button></div>
        </form>`
      );
      const form = document.getElementById("macroForm");
      form.onsubmit = (e) => {
        e.preventDefault();
        submit(form, async () => {
          const fd = new FormData(form);
          const payload = {
            title: fd.get("title"),
            category: fd.get("category"),
            body: fd.get("body"),
          };
          if (existing) {
            await call(`/admin/canned-responses/${existing.id}`, { method: "PATCH", body: payload });
            closeDialog(true);
            toast("답변 템플릿을 수정했습니다.");
          } else {
            await call("/admin/canned-responses", { method: "POST", body: payload });
            closeDialog(true);
            toast("답변 템플릿을 추가했습니다.");
          }
          await reload();
        });
      };
    };

    main.querySelectorAll("[data-edit-cat]").forEach((btn) => {
      btn.onclick = () => {
        const found = catalog.find((c) => c.id === btn.dataset.editCat);
        if (found) openCatModal(found);
      };
    });
    main.querySelectorAll("[data-toggle-cat]").forEach((btn) => {
      btn.onclick = async () => {
        await call(`/admin/catalog/${btn.dataset.toggleCat}`, {
          method: "PATCH",
          body: { is_active: btn.dataset.active !== "true" },
        });
        await reload();
      };
    });
    main.querySelectorAll("[data-del-cat]").forEach((btn) => {
      btn.onclick = async () => {
        const found = catalog.find((c) => c.id === btn.dataset.delCat);
        if (!confirm(`'${found ? found.name : "이 카탈로그"}' 항목을 완전히 삭제하시겠습니까?\n(기존에 접수된 티켓 내역은 유지됩니다.)`)) return;
        await call(`/admin/catalog/${btn.dataset.delCat}`, { method: "DELETE" });
        toast("카탈로그 항목을 삭제했습니다.");
        await reload();
      };
    });

    main.querySelectorAll("[data-edit-rule]").forEach((btn) => {
      btn.onclick = () => {
        const found = rules.find((r) => r.id === btn.dataset.editRule);
        if (found) openRuleModal(found);
      };
    });
    main.querySelectorAll("[data-toggle-rule]").forEach((btn) => {
      btn.onclick = async () => {
        await call(`/admin/routing-rules/${btn.dataset.toggleRule}`, {
          method: "PATCH",
          body: { is_active: btn.dataset.active !== "true" },
        });
        await reload();
      };
    });
    main.querySelectorAll("[data-del-rule]").forEach((btn) => {
      btn.onclick = async () => {
        const found = rules.find((r) => r.id === btn.dataset.delRule);
        if (!confirm(`'${found ? found.name : "이 규칙"}' 규칙을 삭제하시겠습니까?`)) return;
        await call(`/admin/routing-rules/${btn.dataset.delRule}`, { method: "DELETE" });
        toast("규칙을 삭제했습니다.");
        await reload();
      };
    });

    main.querySelectorAll("[data-edit-macro]").forEach((btn) => {
      btn.onclick = () => {
        const found = macros.find((m) => m.id === btn.dataset.editMacro);
        if (found) openMacroModal(found);
      };
    });
    main.querySelectorAll("[data-del-macro]").forEach((btn) => {
      btn.onclick = async () => {
        const found = macros.find((m) => m.id === btn.dataset.delMacro);
        if (!confirm(`'${found ? found.title : "이 템플릿"}' 템플릿을 삭제하시겠습니까?`)) return;
        await call(`/admin/canned-responses/${btn.dataset.delMacro}`, { method: "DELETE" });
        toast("템플릿을 삭제했습니다.");
        await reload();
      };
    });

    document.getElementById("addCatBtn").onclick = () => openCatModal(null);
    document.getElementById("addRuleBtn").onclick = () => openRuleModal(null);
    document.getElementById("addMacroBtn").onclick = () => openMacroModal(null);
  }

  async function renderProblems({ main, me, call, esc, pill, date, openDialog, closeDialog, submit, toast }) {
    const res = await call("/admin/problems");
    const items = pickResults(res);
    const companies = pickData(res).companies || me.companies || [];
    main.innerHTML = `
      <div class="pageHeader">
        <div><h1>문제 관리 (Problem / KEDB)</h1><p class="muted">반복 장애의 근본 원인(RCA)과 임시 우회 방법(Workaround)을 관리합니다.</p></div>
        <button type="button" id="newProblemBtn">＋ 문제 등록</button>
      </div>
      <section class="insightCard">
        <div class="tableWrap"><table><thead><tr><th>문제번호</th><th>제목</th><th>상태</th><th>우선순위</th><th>KEDB</th><th>연결 티켓</th><th>등록일</th></tr></thead><tbody>
          ${
            items.length
              ? items
                  .map(
                    (p) => `<tr data-problem-id="${p.id}" style="cursor:pointer">
                  <td><b>${esc(p.problem_number)}</b></td>
                  <td>${esc(p.title)}</td>
                  <td>${pill(p.status_label, p.status)}</td>
                  <td>${esc(p.priority_label)}</td>
                  <td>${p.known_error ? "알려진 오류" : "-"}</td>
                  <td>${p.ticket_count}건</td>
                  <td>${esc(date(p.created_at))}</td>
                </tr>`
                  )
                  .join("")
              : '<tr><td colspan="7" class="muted">등록된 문제가 없습니다.</td></tr>'
          }
        </tbody></table></div>
      </section>
    `;

    document.getElementById("newProblemBtn").onclick = () => {
      openDialog(
        "문제 등록",
        `<form id="problemCreateForm">
          <label>법인<select name="company_id" required>${companies.map((c) => `<option value="${c.id}">${esc(c.code)} (${esc(c.name)})</option>`).join("")}</select></label>
          <label>제목<input name="title" required></label>
          <label>상세 설명<textarea name="description" rows="3"></textarea></label>
          <label>근본 원인 (RCA)<textarea name="root_cause" rows="2"></textarea></label>
          <label>임시 우회 방법 (Workaround)<textarea name="workaround" rows="2"></textarea></label>
          <div class="formError" role="alert"></div>
          <div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>등록</button></div>
        </form>`
      );
      const form = document.getElementById("problemCreateForm");
      form.onsubmit = (e) => {
        e.preventDefault();
        submit(form, async () => {
          const fd = new FormData(form);
          await call("/admin/problems", {
            method: "POST",
            body: {
              company_id: fd.get("company_id"),
              title: fd.get("title"),
              description: fd.get("description"),
              root_cause: fd.get("root_cause"),
              workaround: fd.get("workaround"),
            },
          });
          closeDialog(true);
          toast("문제를 등록했습니다.");
          await renderProblems({ main, me, call, esc, pill, date, openDialog, closeDialog, submit, toast });
        });
      };
    };

    main.querySelectorAll("[data-problem-id]").forEach((row) => {
      row.onclick = async () => {
        const d = (await call(`/admin/problems/${row.dataset.problemId}`)).data;
        openDialog(
          `${d.problem_number} · ${d.title}`,
          `<form id="problemEditForm">
            <label>상태<select name="status">
              <option value="OPEN" ${d.status === "OPEN" ? "selected" : ""}>등록</option>
              <option value="INVESTIGATING" ${d.status === "INVESTIGATING" ? "selected" : ""}>원인 조사 중</option>
              <option value="KNOWN_ERROR" ${d.status === "KNOWN_ERROR" ? "selected" : ""}>알려진 오류(KEDB)</option>
              <option value="RESOLVED" ${d.status === "RESOLVED" ? "selected" : ""}>해결</option>
              <option value="CLOSED" ${d.status === "CLOSED" ? "selected" : ""}>종료</option>
            </select></label>
            <label>근본 원인 (RCA)<textarea name="root_cause" rows="3">${esc(d.root_cause)}</textarea></label>
            <label>임시 우회 방법 (Workaround)<textarea name="workaround" rows="3">${esc(d.workaround)}</textarea></label>
            <div class="formError" role="alert"></div>
            <div class="formActions"><button type="button" class="secondary" data-close>닫기</button><button>저장</button></div>
          </form>`
        );
        const form = document.getElementById("problemEditForm");
        form.onsubmit = (e) => {
          e.preventDefault();
          submit(form, async () => {
            const fd = new FormData(form);
            await call(`/admin/problems/${d.id}`, {
              method: "PATCH",
              body: {
                expected_version: d.version,
                status: fd.get("status"),
                root_cause: fd.get("root_cause"),
                workaround: fd.get("workaround"),
              },
            });
            closeDialog(true);
            toast("문제 정보를 업데이트했습니다.");
            await renderProblems({ main, me, call, esc, pill, date, openDialog, closeDialog, submit, toast });
          });
        };
      };
    });
  }

  async function renderChanges({ main, me, call, esc, pill, date, openDialog, closeDialog, submit, toast }) {
    const res = await call("/admin/changes");
    const items = pickResults(res);
    const companies = pickData(res).companies || me.companies || [];
    main.innerHTML = `
      <div class="pageHeader">
        <div><h1>변경 관리 (RFC · CAB)</h1><p class="muted">인프라·시스템 변경 계획, 롤백 계획, CAB 승인 및 작업 일정 충돌을 관리합니다.</p></div>
        <button type="button" id="newChangeBtn">＋ 변경 요청(RFC)</button>
      </div>
      <section class="insightCard">
        <div class="tableWrap"><table><thead><tr><th>변경번호</th><th>제목</th><th>유형</th><th>위험도</th><th>상태</th><th>작업 예정</th><th>CAB 승인</th></tr></thead><tbody>
          ${
            items.length
              ? items
                  .map(
                    (c) => `<tr data-change-id="${c.id}" style="cursor:pointer">
                  <td><b>${esc(c.change_number)}</b></td>
                  <td>${esc(c.title)} ${c.has_conflict ? '<span class="pill" style="background:#fde8e8;color:#b91c1c">일정충돌</span>' : ""}</td>
                  <td>${esc(c.change_type_label)}</td>
                  <td>${esc(c.risk_level_label)}</td>
                  <td>${pill(c.status_label, c.status)}</td>
                  <td>${c.scheduled_start ? esc(date(c.scheduled_start)) : "-"}</td>
                  <td>${esc(c.cab_approver || "-")}</td>
                </tr>`
                  )
                  .join("")
              : '<tr><td colspan="7" class="muted">등록된 변경 요청이 없습니다.</td></tr>'
          }
        </tbody></table></div>
      </section>
    `;

    document.getElementById("newChangeBtn").onclick = () => {
      openDialog(
        "변경 요청(RFC) 등록",
        `<form id="changeCreateForm">
          <label>법인<select name="company_id" required>${companies.map((c) => `<option value="${c.id}">${esc(c.code)} (${esc(c.name)})</option>`).join("")}</select></label>
          <label>제목<input name="title" required></label>
          <label>변경 유형<select name="change_type"><option value="NORMAL">일반 변경</option><option value="STANDARD">표준 변경</option><option value="EMERGENCY">긴급 변경</option></select></label>
          <label>위험도<select name="risk_level"><option value="LOW">낮음</option><option value="MEDIUM">중간</option><option value="HIGH">높음</option></select></label>
          <label>작업 계획<textarea name="implementation_plan" rows="3"></textarea></label>
          <label>롤백(원복) 계획<textarea name="rollback_plan" rows="2"></textarea></label>
          <div class="formError" role="alert"></div>
          <div class="formActions"><button type="button" class="secondary" data-close>취소</button><button>등록</button></div>
        </form>`
      );
      const form = document.getElementById("changeCreateForm");
      form.onsubmit = (e) => {
        e.preventDefault();
        submit(form, async () => {
          const fd = new FormData(form);
          await call("/admin/changes", {
            method: "POST",
            body: {
              company_id: fd.get("company_id"),
              title: fd.get("title"),
              change_type: fd.get("change_type"),
              risk_level: fd.get("risk_level"),
              implementation_plan: fd.get("implementation_plan"),
              rollback_plan: fd.get("rollback_plan"),
            },
          });
          closeDialog(true);
          toast("변경 요청을 등록했습니다.");
          await renderChanges({ main, me, call, esc, pill, date, openDialog, closeDialog, submit, toast });
        });
      };
    };

    main.querySelectorAll("[data-change-id]").forEach((row) => {
      row.onclick = async () => {
        const c = (await call(`/admin/changes/${row.dataset.changeId}`)).data;
        const nextMap = {
          DRAFT: [["PENDING_CAB", "CAB 승인 요청"]],
          PENDING_CAB: [["APPROVED", "CAB 승인"], ["DRAFT", "초안으로 반려"]],
          APPROVED: [["SCHEDULED", "일정 확정"], ["IMPLEMENTING", "즉시 작업 시작"]],
          SCHEDULED: [["IMPLEMENTING", "작업 시작"]],
          IMPLEMENTING: [["COMPLETED", "작업 완료"], ["ROLLED_BACK", "원복 완료"], ["FAILED", "실패"]],
        };
        const actions = nextMap[c.status] || [];
        openDialog(
          `${c.change_number} · ${c.title}`,
          `<div>
            <p><b>상태:</b> ${esc(c.status_label)} · <b>위험도:</b> ${esc(c.risk_level_label)}</p>
            <p><b>작업 계획:</b><br>${esc(c.implementation_plan || "-")}</p>
            <p><b>롤백 계획:</b><br>${esc(c.rollback_plan || "-")}</p>
            ${c.conflicts && c.conflicts.length ? `<div class="notice error">동일 시간대 일정 충돌: ${c.conflicts.map((cf) => esc(cf.change_number)).join(", ")}</div>` : ""}
            <form id="changeTransForm" style="margin-top:12px">
              ${c.status === "APPROVED" ? `<label>작업 시작<input type="datetime-local" name="scheduled_start"></label><label>작업 종료<input type="datetime-local" name="scheduled_end"></label>` : ""}
              <label>의견 / 메모<input name="comment"></label>
              <div class="formError" role="alert"></div>
              <div class="formActions">
                <button type="button" class="secondary" data-close>닫기</button>
                ${actions.map(([st, label]) => `<button type="button" data-chg-next="${st}">${label}</button>`).join("")}
              </div>
            </form>
          </div>`
        );
        const form = document.getElementById("changeTransForm");
        form.querySelectorAll("[data-chg-next]").forEach((btn) => {
          btn.onclick = () => {
            submit(form, async () => {
              const fd = new FormData(form);
              const body = {
                expected_version: c.version,
                status: btn.dataset.chgNext,
                comment: fd.get("comment") || "",
              };
              if (fd.get("scheduled_start")) body.scheduled_start = fd.get("scheduled_start");
              if (fd.get("scheduled_end")) body.scheduled_end = fd.get("scheduled_end");
              await call(`/admin/changes/${c.id}/transition`, { method: "POST", body });
              closeDialog(true);
              toast("변경 상태를 업데이트했습니다.");
              await renderChanges({ main, me, call, esc, pill, date, openDialog, closeDialog, submit, toast });
            });
          };
        });
      };
    });
  }
})();
