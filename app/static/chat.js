// Чат FitCoach: показ історії, надсилання повідомлень, простий безпечний markdown
(function () {
  const box = document.getElementById("messages");
  const form = document.getElementById("chatform");
  const input = document.getElementById("input");
  const send = document.getElementById("send");
  const examples = document.getElementById("examples");
  const profileBox = document.getElementById("profiledata") ? document.getElementById("profilebox") : null;

  const escapeHtml = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function inline(s) {
    return escapeHtml(s)
      .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
      .replace(/(^|[^*])\*(?!\s)(.+?)\*(?!\*)/g, "$1<i>$2</i>")
      .replace(/(^|\s)_(.+?)_(?=\s|$|[.,!?])/g, "$1<i>$2</i>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
  }

  // Мінімальний markdown: абзаци, списки, жирний/курсив. Спершу екрануємо HTML — XSS неможливий.
  function md(text) {
    const lines = text.replace(/\r/g, "").split("\n");
    let html = "", list = null, para = [];
    const flushPara = () => { if (para.length) { html += "<p>" + para.map(inline).join("<br>") + "</p>"; para = []; } };
    const closeList = () => { if (list) { html += `</${list}>`; list = null; } };
    for (const raw of lines) {
      const line = raw.trimEnd();
      const ul = line.match(/^\s*[-*•]\s+(.*)$/);
      const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      const h = line.match(/^#{1,4}\s+(.*)$/);
      if (ul || ol) {
        flushPara();
        const type = ul ? "ul" : "ol";
        if (list !== type) { closeList(); html += `<${type}>`; list = type; }
        html += "<li>" + inline((ul || ol)[1]) + "</li>";
      } else if (h) {
        flushPara(); closeList(); html += "<p><b>" + inline(h[1]) + "</b></p>";
      } else if (!line.trim()) {
        flushPara(); closeList();
      } else {
        closeList(); para.push(line);
      }
    }
    flushPara(); closeList();
    return html;
  }

  function addMessage(role, content, tools, pending, retryText) {
    const el = document.createElement("div");
    el.className = "msg " + role + (pending ? " pending" : "");
    if (role === "assistant" && !pending) el.innerHTML = md(content);
    else el.textContent = content;
    if (tools && tools.length) {
      const t = document.createElement("div");
      t.className = "tools";
      for (const name of tools) {
        const b = document.createElement("span");
        const isCheck = /^(pre-check|output-check|помилка)/.test(name);
        const isModel = /^модель:/.test(name);
        b.className = "tool" + (isCheck ? " check" : isModel ? " model" : "");
        b.textContent = (isCheck ? "⚙ " : isModel ? "↪ " : "🔧 ") + name;
        t.appendChild(b);
      }
      el.appendChild(t);
    }
    if (retryText) {
      // Кнопка «Спитати ще раз»: те саме повідомлення без нової «бульбашки» користувача
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "retry";
      btn.textContent = "↻ Спитати ще раз";
      btn.addEventListener("click", () => {
        if (busy) return;
        el.remove();
        submit(retryText, true);
      });
      el.appendChild(btn);
    }
    box.appendChild(el);
    box.scrollTop = box.scrollHeight;
    return el;
  }

  // ── Debug-панель ──────────────────────────────────────────────────────────
  const dbgBody = document.getElementById("debug-body");
  const dbgTitle = document.getElementById("debug-title");
  const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const pretty = (v) => { try { return JSON.stringify(typeof v === "string" ? JSON.parse(v) : v, null, 2); } catch (e) { return String(v); } };

  function renderDebug(d, title) {
    if (!dbgBody || !d) return;
    dbgTitle.textContent = title || "";
    dbgBody.innerHTML = "";
    const sec = (name) => dbgBody.appendChild(h("h4", null, name));
    const line = (text) => dbgBody.appendChild(h("p", null, text));

    const summary = [];
    if (d.model) summary.push("модель " + d.model);
    if (d.seconds !== undefined) summary.push(d.seconds + " с");
    if (d.tokens) summary.push(d.tokens.total + " токенів (вхід " + d.tokens.input + ", вихід " + d.tokens.output + ")");
    sec("Підсумок"); line(summary.join(" · ") || "—");

    sec("Safety pre-check"); line(d.precheck || "—");

    if (d.attempts && d.attempts.length) {
      sec("Моделі");
      for (const a of d.attempts) {
        const row = h("div", "att " + (a.ok ? "att-ok" : "att-fail"));
        row.appendChild(h("span", "st", a.ok ? "✓" : "✗"));
        const txt = h("span", null, a.model + " · " + a.seconds + " с" + (a.stage && a.stage !== "основний" ? " · " + a.stage : ""));
        if (a.error) txt.appendChild(h("span", "err", a.error));
        row.appendChild(txt);
        dbgBody.appendChild(row);
      }
      if (d.chain) line("Ланцюжок: " + d.chain.join(" → "));
    }

    sec("Інструменти (" + (d.tools ? d.tools.length : 0) + ")");
    if (!d.tools || !d.tools.length) line("не викликались");
    for (const t of d.tools || []) {
      const det = h("details");
      det.appendChild(h("summary", null, "🔧 " + t.name + (t.error ? " (помилка)" : "")));
      det.appendChild(h("p", "muted", "аргументи"));
      det.appendChild(h("pre", null, pretty(t.args)));
      det.appendChild(h("p", "muted", "результат"));
      det.appendChild(h("pre", null, pretty(t.result)));
      dbgBody.appendChild(det);
    }

    sec("Перевірка виходу"); line(d.output_check || "—");

    if (d.profile_context !== null && d.profile_context !== undefined) {
      sec("Контекст для моделі");
      line("Повідомлень історії: " + d.history_messages);
      const det = h("details");
      det.appendChild(h("summary", null, "профіль, переданий моделі"));
      det.appendChild(h("pre", null, d.profile_context));
      dbgBody.appendChild(det);
    }
  }

  let msgCounter = 0;
  function attachDebug(el, debug) {
    if (!debug) return;
    const n = ++msgCounter;
    const title = "відповідь #" + n + " · " + new Date().toLocaleTimeString();
    let row = el.querySelector(".tools");
    if (!row) { row = h("div", "tools"); el.insertBefore(row, el.querySelector(".retry")); }
    const btn = h("button", "dbg-link", "debug #" + n);
    btn.type = "button";
    btn.addEventListener("click", () => {
      document.querySelectorAll(".dbg-link.active").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      renderDebug(debug, title);
    });
    row.appendChild(btn);
    document.querySelectorAll(".dbg-link.active").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    renderDebug(debug, title);
  }

  const LABELS = { age: "Вік", sex: "Стать", height_cm: "Зріст, см", weight_kg: "Вага, кг", activity_level: "Активність",
                   goal: "Мета", equipment: "Інвентар", exclude_tags: "Виключити", target_kcal: "Ціль, ккал", bmi: "ІМТ" };
  function renderProfile(p) {
    if (!profileBox) return;
    profileBox.innerHTML = "";
    let any = false;
    for (const [k, label] of Object.entries(LABELS)) {
      let v = p ? p[k] : null;
      if (Array.isArray(v)) v = v.join(", ");
      if (v === null || v === undefined || v === "") continue;
      any = true;
      const dt = document.createElement("dt"); dt.textContent = label;
      const dd = document.createElement("dd"); dd.textContent = v;
      profileBox.append(dt, dd);
    }
    if (!any) profileBox.innerHTML = '<dd class="muted small" style="grid-column:1/-1;font-weight:400">Поки порожньо. Розкажіть про себе в чаті або заповніть профіль.</dd>';
  }

  const history = JSON.parse(document.getElementById("history").textContent || "[]");
  for (const m of history) addMessage(m.role, m.content, m.tools);
  if (history.length && examples) examples.style.display = "none";
  renderProfile(JSON.parse(document.getElementById("profiledata").textContent || "{}"));

  let busy = false;

  async function submit(text, isRetry) {
    if (!text.trim() || busy) return;
    busy = true;
    if (examples) examples.style.display = "none";
    if (!isRetry) { addMessage("user", text); input.value = ""; }
    send.disabled = true; input.disabled = true;
    const wait = addMessage("assistant", isRetry ? "Пробую ще раз…" : "FitCoach думає…", null, true);
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": window.CSRF },
        body: JSON.stringify({ message: text }),
      });
      const data = await res.json().catch(() => ({}));
      wait.remove();
      if (!res.ok) {
        // 4xx — проблема в запиті (немає ключа, задовге повідомлення): повтор не допоможе
        const msg = typeof data.error === "string" ? data.error : (data.detail || "Помилка сервера.");
        addMessage("assistant", msg, ["помилка"], false, res.status >= 500 ? text : null);
      } else {
        const el = addMessage("assistant", data.reply, data.tools, false, data.retryable ? text : null);
        attachDebug(el, data.debug);
        renderProfile(data.profile);
      }
    } catch (e) {
      wait.remove();
      addMessage("assistant", "Немає з’єднання з сервером.", ["помилка"], false, text);
    } finally {
      busy = false;
      send.disabled = false; input.disabled = false; input.focus();
    }
  }

  form.addEventListener("submit", (e) => { e.preventDefault(); submit(input.value); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(input.value); }
  });
  document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => {
    if (input.disabled) return;
    submit(c.textContent.trim());
  }));
})();
