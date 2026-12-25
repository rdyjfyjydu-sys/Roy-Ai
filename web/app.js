const $ = (id) => document.getElementById(id);
const messagesEl = $("messages");
const form = $("chatForm");
const promptEl = $("prompt");
const sendBtn = $("send");
const historyEl = $("history");
const sidebar = $("sidebar");
const scrim = $("scrim");

let conversationId = null;
let busy = false;

async function api(path, options = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    /* non-JSON error body */
  }
  if (!res.ok) {
    const err = new Error((data && data.detail) || `خطأ ${res.status}`);
    err.code = data && data.code;
    err.requestId = data && data.request_id;
    throw err;
  }
  return data;
}

/* Safe rendering: text nodes only, never innerHTML. */
function renderRichText(container, text) {
  const parts = text.split(/```/);
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = part.replace(/^[\w+-]*\n/, "").replace(/\n$/, "");
      pre.appendChild(code);
      container.appendChild(pre);
      return;
    }
    part
      .split(/\n{2,}/)
      .filter((p) => p.trim())
      .forEach((para) => {
        const p = document.createElement("p");
        p.dir = "auto";
        para.split(/(`[^`\n]+`)/).forEach((chunk) => {
          if (chunk.length > 2 && chunk.startsWith("`") && chunk.endsWith("`")) {
            const c = document.createElement("code");
            c.className = "inline";
            c.textContent = chunk.slice(1, -1);
            p.appendChild(c);
          } else {
            p.appendChild(document.createTextNode(chunk));
          }
        });
        container.appendChild(p);
      });
  });
}

function renderSources(container, sources) {
  if (!sources || !sources.length) return;
  const box = document.createElement("div");
  box.className = "sources";
  const h = document.createElement("h3");
  h.textContent = "المصادر المستخدمة";
  const ol = document.createElement("ol");
  sources.forEach((s) => {
    if (!/^https?:\/\//i.test(s.url || "")) return;
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = s.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = s.title || s.url;
    li.appendChild(a);
    if (s.domain) {
      const d = document.createElement("span");
      d.className = "domain";
      d.textContent = s.domain;
      li.appendChild(d);
    }
    ol.appendChild(li);
  });
  box.append(h, ol);
  container.appendChild(box);
}

function addBubble(kind) {
  $("welcome")?.remove();
  const el = document.createElement("div");
  el.className = `bubble ${kind}`;
  messagesEl.appendChild(el);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return el;
}

function addMessage({ role, content, sources, engine, model }) {
  const el = addBubble(role === "user" ? "user" : "bot");
  renderRichText(el, content);
  if (role !== "user") {
    renderSources(el, sources);
    if (engine) {
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = model && model !== "none" ? `${engine} · ${model}` : engine;
      el.appendChild(meta);
    }
  }
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return el;
}

function showError(message, requestId) {
  const el = addBubble("bot error");
  el.setAttribute("role", "alert");
  el.textContent = message + (requestId ? ` (رقم الطلب: ${requestId})` : "");
}

/* Sidebar */
function openSidebar(open) {
  sidebar.classList.toggle("open", open);
  scrim.hidden = !open;
}
$("openSidebar").addEventListener("click", () => openSidebar(true));
$("closeSidebar").addEventListener("click", () => openSidebar(false));
scrim.addEventListener("click", () => openSidebar(false));

function resetChat() {
  conversationId = null;
  messagesEl.replaceChildren();
  const w = document.createElement("div");
  w.className = "welcome";
  w.id = "welcome";
  w.innerHTML = "";
  const h = document.createElement("h2");
  h.textContent = "اسأل، ابحث، حلّل، أو اكتب كوداً.";
  const p = document.createElement("p");
  p.textContent = "فعّل البحث في الويب لتحصل على إجابة مدعومة بمصادر قابلة للفتح.";
  w.append(h, p);
  messagesEl.appendChild(w);
  markActive();
}

function markActive() {
  historyEl.querySelectorAll(".history-item").forEach((el) => {
    el.classList.toggle("active", el.dataset.id === conversationId);
  });
}

async function loadHistory() {
  try {
    const data = await api("/api/conversations");
    historyEl.replaceChildren();
    $("historyNote").hidden = data.enabled;
    if (!data.enabled) {
      $("historyNote").textContent = "سجل المحادثات غير مفعّل على هذا الخادم.";
      return;
    }
    if (!data.conversations.length) {
      $("historyNote").hidden = false;
      $("historyNote").textContent = "لا توجد محادثات سابقة بعد.";
    }
    data.conversations.forEach((c) => {
      const row = document.createElement("div");
      row.className = "history-item";
      row.dataset.id = c.id;
      const open = document.createElement("button");
      open.className = "history-open";
      open.type = "button";
      open.dir = "auto";
      open.textContent = c.title;
      open.addEventListener("click", () => openConversation(c.id));
      const del = document.createElement("button");
      del.className = "history-del";
      del.type = "button";
      del.setAttribute("aria-label", `حذف المحادثة: ${c.title}`);
      del.textContent = "×";
      del.addEventListener("click", () => deleteConversation(c.id));
      row.append(open, del);
      historyEl.appendChild(row);
    });
    markActive();
  } catch (err) {
    $("historyNote").hidden = false;
    $("historyNote").textContent = "تعذر تحميل سجل المحادثات.";
  }
}

async function openConversation(id) {
  try {
    const data = await api(`/api/conversations/${id}`);
    conversationId = data.id;
    messagesEl.replaceChildren();
    data.messages.forEach(addMessage);
    markActive();
    openSidebar(false);
  } catch (err) {
    showError(err.message, err.requestId);
  }
}

async function deleteConversation(id) {
  if (!confirm("حذف هذه المحادثة نهائياً؟")) return;
  try {
    await api(`/api/conversations/${id}`, { method: "DELETE" });
    if (id === conversationId) resetChat();
    loadHistory();
  } catch (err) {
    showError(err.message, err.requestId);
  }
}

$("newChat").addEventListener("click", () => {
  resetChat();
  openSidebar(false);
  promptEl.focus();
});

/* Engine status */
async function loadStatus() {
  const el = $("engineStatus");
  try {
    const s = await api("/api/status");
    if (s.engine.configured) {
      const p = s.engine.providers[0];
      el.textContent = `المحرك: ${p.name} · ${p.model}`;
      el.className = "engine ok";
    } else {
      el.textContent = "لا يوجد مزود نموذج لغوي مضبوط على الخادم";
      el.className = "engine bad";
    }
  } catch {
    el.textContent = "تعذر قراءة حالة الخادم";
    el.className = "engine bad";
  }
}

/* Composer */
function autosize() {
  promptEl.style.height = "auto";
  promptEl.style.height = `${Math.min(promptEl.scrollHeight, 180)}px`;
}
promptEl.addEventListener("input", autosize);
promptEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent?.isComposing && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    form.requestSubmit();
  }
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const message = promptEl.value.trim();
  if (!message || busy) return;
  busy = true;
  addMessage({ role: "user", content: message });
  promptEl.value = "";
  autosize();
  sendBtn.disabled = true;
  sendBtn.textContent = "...";
  const waiting = addBubble("bot");
  waiting.textContent = $("searchMode").checked ? "أبحث في الويب ثم أجيب..." : "جاري التفكير...";
  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        use_search: $("searchMode").checked,
        conversation_id: conversationId,
      }),
    });
    const isNew = !conversationId && data.conversation_id;
    conversationId = data.conversation_id || conversationId;
    waiting.remove();
    const bubble = addMessage({
      role: "assistant",
      content: data.answer,
      sources: data.sources,
      engine: data.engine,
      model: data.model,
    });
    if (data.search && data.search.requested && data.search.ok === false) {
      const note = document.createElement("div");
      note.className = "search-note";
      note.textContent = "تعذر تنفيذ البحث في الويب هذه المرة، فالإجابة بدون مصادر.";
      bubble.appendChild(note);
    }
    if (isNew) loadHistory();
  } catch (err) {
    waiting.remove();
    showError(err.message, err.requestId);
  } finally {
    busy = false;
    sendBtn.disabled = false;
    sendBtn.textContent = "إرسال";
    promptEl.focus();
  }
});

loadStatus();
loadHistory();
