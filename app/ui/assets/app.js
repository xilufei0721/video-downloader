/* ============================================================
   视频下载器 - 公共前端逻辑
   两个界面共用：任务列表、进度、轮询、提示
   ============================================================ */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const cfg = {
    engine: "bbdown",       // 当前页面负责的引擎
    collectPayload: null,   // () => 额外参数对象
    onState: null,          // (state) => 页面特定更新
    afterStart: null,       // 成功创建任务后
  };

  const ui = {
    tasks: new Map(),
    expanded: new Set(),
    serverOk: true,
    appliedOptions: false,
    currentDir: "",
    defaultDir: "",
  };

  // ---------------- 基础工具 ----------------

  function toast(msg, type) {
    const wrap = $("#toastWrap");
    if (!wrap) return;
    const el = document.createElement("div");
    el.className = "toast" + (type ? " " + type : "");
    const icon =
      type === "err"
        ? '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v5"/><path d="M12 16.5v.01"/></svg>'
        : type === "ok"
        ? '<svg viewBox="0 0 24 24"><path d="m5 12.5 4.5 4.5L19 7"/></svg>'
        : "";
    el.innerHTML = icon + "<span></span>";
    el.querySelector("span").textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 220);
    }, 2800);
  }

  async function api(path, body) {
    const opt = body === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    };
    const res = await fetch(path, opt);
    if (!res.ok) throw new Error("HTTP " + res.status);
    return await res.json();
  }

  function splitUrls(text) {
    return String(text || "")
      .split(/[\r\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean)
      .map((s) => {
        const m = s.match(/https?:\/\/[^\s'"<>]+/);
        return m ? m[0] : s;
      })
      .filter(Boolean);
  }

  const RE_BILI = /(bilibili\.com|b23\.tv|bili2233\.cn)|\b(BV[0-9A-Za-z]{10}|av\d+|ep\d+|ss\d+)\b/i;
  function detectBili(url) {
    return RE_BILI.test(String(url || ""));
  }

  // ---------------- 任务渲染 ----------------

  const ICONS = {
    cancel: '<svg viewBox="0 0 24 24"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>',
    folder: '<svg viewBox="0 0 24 24"><path d="M3 7.5A1.5 1.5 0 0 1 4.5 6H9l2 2.5h8.5A1.5 1.5 0 0 1 21 10v7.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/></svg>',
    log: '<svg viewBox="0 0 24 24"><path d="M4 6h16"/><path d="M4 12h10"/><path d="M4 18h13"/></svg>',
    retry: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>',
  };

  const ACTIVE = ["parsing", "downloading", "converting", "merging", "queued"];

  function createTaskEl(t) {
    const el = document.createElement("article");
    el.className = "task";
    el.dataset.task = t.id;
    el.innerHTML = [
      '<div class="task-stripe"></div>',
      '<div class="task-body">',
      '  <div class="task-top">',
      '    <span class="task-title"></span>',
      '    <span class="tag engine"></span>',
      '    <span class="tag status"></span>',
      "  </div>",
      '  <div class="task-meta-row">',
      '    <span class="task-url"></span>',
      '    <span class="task-stat"></span>',
      "  </div>",
      '  <div class="bar"><div class="bar-fill"></div></div>',
      '  <div class="task-error-msg"></div>',
      "</div>",
      '<div class="task-actions">',
      '  <button class="icon-btn act-log" title="显示日志">' + ICONS.log + "</button>",
      '  <button class="icon-btn act-open" title="打开所在文件夹">' + ICONS.folder + "</button>",
      '  <button class="icon-btn danger act-cancel" title="取消">' + ICONS.cancel + "</button>",
      '  <button class="icon-btn act-retry" title="重新下载" style="display:none">' + ICONS.retry + "</button>",
      "</div>",
      '<div class="task-log"><pre></pre></div>',
    ].join("");

    el.querySelector(".act-log").addEventListener("click", () => {
      if (ui.expanded.has(t.id)) {
        ui.expanded.delete(t.id);
        el.classList.remove("expanded");
      } else {
        ui.expanded.add(t.id);
        el.classList.add("expanded");
      }
    });
    el.querySelector(".act-open").addEventListener("click", () => {
      api("/api/open", { id: t.id }).then((r) => {
        if (!r.ok) toast("还没有生成文件", "err");
      }).catch(() => toast("打开失败", "err"));
    });
    el.querySelector(".act-cancel").addEventListener("click", () => {
      api("/api/cancel", { id: t.id }).catch(() => {});
    });
    el.querySelector(".act-retry").addEventListener("click", () => {
      api("/api/retry", { id: t.id }).then((r) => {
        if (r.ok) toast("已重新加入队列", "ok");
      }).catch(() => toast("重试失败", "err"));
    });
    return el;
  }

  function updateTaskEl(el, t) {
    const isActive = ACTIVE.includes(t.status);
    el.className =
      "task plat-" + t.platform +
      (isActive ? " is-active" : "") +
      " st-" + t.status +
      (ui.expanded.has(t.id) ? " expanded" : "");

    const titleEl = el.querySelector(".task-title");
    const isActiveNow = ACTIVE.includes(t.status);
    const title = t.title || (isActiveNow ? "正在解析视频…" : "未命名任务");
    if (titleEl.textContent !== title) titleEl.textContent = title;
    titleEl.title = t.title || t.url;
    titleEl.classList.toggle("untitled", !t.title);

    el.querySelector(".tag.engine").textContent =
      t.engine === "bbdown" ? "BBDown" : t.engine === "anich" ? "AniCh" : "yt-dlp";
    el.querySelector(".tag.status").textContent = t.statusText;

    const urlEl = el.querySelector(".task-url");
    if (urlEl.textContent !== t.url) urlEl.textContent = t.url;

    const bar = el.querySelector(".bar");
    const fill = el.querySelector(".bar-fill");
    const stat = el.querySelector(".task-stat");

    if (t.status === "done") {
      bar.classList.remove("indeterminate");
      fill.style.width = "100%";
      stat.innerHTML = '<span class="pct">100%</span>' +
        (t.size ? "<span>" + t.size + "</span>" : "<span>已完成</span>");
    } else if (t.status === "error") {
      bar.classList.remove("indeterminate");
      fill.style.width = "100%";
      stat.innerHTML = '<span class="pct">失败</span>';
    } else if (t.status === "canceled") {
      bar.classList.remove("indeterminate");
      fill.style.width = (t.progress || 0) + "%";
      stat.innerHTML = "<span>已取消</span>";
    } else if (t.indeterminate || t.progress === null || t.progress === undefined) {
      bar.classList.add("indeterminate");
      fill.style.width = "34%";
      const parts = [];
      if (t.stage) parts.push(t.stage);
      if (t.speed) parts.push(t.speed);
      stat.innerHTML = "<span>" + parts.join(" · ") + "</span>";
    } else {
      bar.classList.remove("indeterminate");
      fill.style.width = t.progress + "%";
      const parts = ['<span class="pct">' + Math.round(t.progress) + "%</span>"];
      // BBDown 的百分比是阶段估算值，把当前阶段一起显示出来才不会让人困惑
      if (t.engine === "bbdown" && t.stage) parts.push("<span>" + t.stage + "</span>");
      if (t.size) parts.push("<span>" + t.size + "</span>");
      if (t.speed) parts.push("<span>" + t.speed + "</span>");
      if (t.eta) parts.push("<span>剩 " + t.eta + "</span>");
      stat.innerHTML = parts.join("");
    }

    const errBox = el.querySelector(".task-error-msg");
    if (t.error) {
      const hint = localizeError(t.error);
      errBox.textContent = hint
        ? hint + "\n\n技术信息：" + t.error
        : t.error;
      errBox.style.display = "block";
    } else {
      errBox.style.display = "none";
    }

    el.querySelector(".act-cancel").style.display = isActive ? "" : "none";
    el.querySelector(".act-retry").style.display =
      t.status === "error" || t.status === "canceled" ? "" : "none";
    el.querySelector(".act-open").style.display = t.status === "done" ? "" : "none";

    if (ui.expanded.has(t.id)) {
      const pre = el.querySelector(".task-log pre");
      const text = (t.log || []).join("\n");
      if (pre.textContent !== text) {
        const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
        pre.textContent = text;
        if (atBottom) pre.scrollTop = pre.scrollHeight;
      }
    }
  }

  function renderTasks(allTasks) {
    const tasks = (allTasks || []).filter((t) => t.engine === cfg.engine);
    const list = $("#taskList");
    if (!list) return;
    const seen = new Set();

    tasks.forEach((t, idx) => {
      seen.add(t.id);
      let el = list.querySelector('[data-task="' + t.id + '"]');
      if (!el) el = createTaskEl(t);
      updateTaskEl(el, t);
      if (list.children[idx] !== el) {
        list.insertBefore(el, list.children[idx] || null);
      }
    });

    $$(".task", list).forEach((el) => {
      if (!seen.has(el.dataset.task)) el.remove();
    });

    const countEl = $("#taskCount");
    if (countEl) countEl.textContent = String(tasks.length);
    const emptyEl = $("#emptyState");
    if (emptyEl) emptyEl.style.display = tasks.length ? "none" : "";
    const clearBtn = $("#clearDoneBtn");
    if (clearBtn) {
      clearBtn.disabled = !tasks.some((t) =>
        ["done", "error", "canceled"].includes(t.status));
    }

    const activeCount = tasks.filter((t) => ACTIVE.includes(t.status)).length;
    const base = "视频下载器";
    document.title = activeCount > 0
      ? "(" + activeCount + ") 下载中 · " + base
      : (document.body.dataset.pageTitle || base) + " · " + base;
  }

  // ---------------- 错误信息中文化 ----------------
  // yt-dlp 的英文报错对普通用户没帮助，这里转成能照做的中文提示
  function localizeError(err) {
    if (!err) return "";
    const rules = [
      [/sign in to confirm you.{0,4}re not a bot/i,
        "YouTube 要求登录验证：当前代理节点的 IP 被 YouTube 标记成机器人了。\n" +
        "最快的办法：在代理软件里换一个节点（香港、日本等），再重新下载。\n" +
        "如果换节点还不行：完全退出浏览器后，在「高级选项 → 浏览器登录状态」选择对应浏览器，用登录状态下载。"],
      [/could not copy chrome cookie database/i,
        "浏览器 Cookie 被占用，读不到登录状态。\n" +
        "请完全退出 Edge（任务栏图标右键 → 退出），再重新下载。"],
      [/requested format is not available/i,
        "这个网站没有所选画质的格式。把画质改成「最高可用」再试。"],
      [/video unavailable/i,
        "视频打不开：可能已删除、有地区限制，或需要登录。"],
      [/private video/i, "这是私享视频，需要用有权限的账号登录后才能下载。"],
      [/http error 403|forbidden/i,
        "服务器拒绝访问（403）。可能是 Cookie 过期了，重新登录后再试。"],
      [/unable to download webpage|urlopen error|connection/i,
        "连不上网站。检查代理是否正常工作。"],
      [/unsupported url/i, "这个链接不是视频页面，或者网站暂不支持。"],
    ];
    for (const [re, text] of rules) {
      if (re.test(err)) return text;
    }
    return "";
  }

  // ---------------- 界面版本检测 ----------------
  // 程序更新后，已经打开的旧页面不会自动更新。这里发现版本变化时给个刷新提示，

  // 免得用户对着旧界面找不到新功能。
  let firstUiVersion = null;

  function checkUiVersion(version) {
    if (!version) return;
    if (firstUiVersion === null) {
      firstUiVersion = version;
      return;
    }
    if (version !== firstUiVersion && !document.getElementById("uiUpdateTip")) {
      const tip = document.createElement("div");
      tip.id = "uiUpdateTip";
      tip.className = "ui-update-tip";
      tip.innerHTML =
        '<span>界面已更新，刷新后才能看到新功能</span>' +
        '<button type="button" id="uiReloadBtn">立即刷新</button>';
      document.body.appendChild(tip);
      tip.querySelector("#uiReloadBtn").addEventListener("click", () => location.reload());
    }
  }

  // ---------------- 轮询 ----------------

  let pollTimer = null;

  async function poll() {
    try {
      const s = await api("/api/state");
      applyState(s);
    } catch (e) {
      if (ui.serverOk) {
        ui.serverOk = false;
        const dot = $("#serverDot");
        if (dot) dot.classList.add("off");
        toast("界面服务已断开，请重新双击「启动下载器.bat」", "err");
      }
    } finally {
      pollTimer = setTimeout(poll, 800);
    }
  }

  function applyState(s) {
    ui.serverOk = true;
    const dot = $("#serverDot");
    if (dot) dot.classList.remove("off");

    checkUiVersion(s.uiVersion);

    ui.defaultDir = s.defaultDir || "";
    const dirInput = $("#dir");
    if (dirInput && !ui.dirTouched) {
      ui.currentDir = s.downloadDir || s.defaultDir || "";
      dirInput.value = ui.currentDir;
    }

    // 浏览器 Cookie 选项（按实际安装情况填充）
    const bsel = $("#browser");
    if (bsel && s.browsers) {
      const label = { edge: "Edge", chrome: "Chrome", firefox: "Firefox" };
      const have = $$("#browser option").map((o) => o.value);
      s.browsers.forEach((b) => {
        if (!have.includes(b)) {
          const o = document.createElement("option");
          o.value = b;
          o.textContent = "从 " + (label[b] || b) + " 读取登录状态";
          bsel.appendChild(o);
        }
      });
    }

    // 回填上次选项（只回填一次，且只取当前界面自己的那份）
    const savedOpts = (s.options && typeof s.options === "object")
      ? (s.options[cfg.engine] || null) : null;
    if (!ui.appliedOptions && savedOpts && Object.keys(savedOpts).length) {
      ui.appliedOptions = true;
      if (typeof window.__applySavedOptions === "function") {
        window.__applySavedOptions(savedOpts);
      }
    }
    // 页面脚本可能刚改过原生 select 的 value / disabled，同步到自定义下拉显示
    syncVselAll();

    renderTasks(s.tasks || []);

    if (typeof cfg.onState === "function") cfg.onState(s);
  }

  // ---------------- 通用操作 ----------------

  async function chooseDir() {
    const btn = $("#chooseDir");
    const dirInput = $("#dir");
    if (btn) btn.disabled = true;
    try {
      const r = await api("/api/choose-dir", { current: dirInput ? dirInput.value : "" });
      if (r.ok && r.path && dirInput) {
        dirInput.value = r.path;
        ui.currentDir = r.path;
        ui.dirTouched = true;
      }
    } catch (e) {
      toast("打开文件夹选择框失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function startDownload() {
    const urls = splitUrls($("#urls") ? $("#urls").value : "");
    if (!urls.length) {
      toast("请先粘贴视频链接", "err");
      if ($("#urls")) $("#urls").focus();
      return;
    }
    const btn = $("#startBtn");
    if (btn) btn.disabled = true;
    try {
      const extra = (typeof cfg.collectPayload === "function") ? cfg.collectPayload() : {};
      const payload = Object.assign({ urls: urls, source: cfg.engine }, extra);
      const r = await api("/api/start", payload);
      if (!r.ok) {
        toast(r.error || "开始下载失败", "err");
        return;
      }
      if ($("#urls")) $("#urls").value = "";
      if (typeof cfg.afterStart === "function") cfg.afterStart(r);
      toast("已加入 " + r.count + " 个下载任务", "ok");
      const list = $("#taskList");
      if (list) list.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) {
      toast("请求失败：" + e.message, "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function clearDone() {
    try {
      const r = await api("/api/clear", { engine: cfg.engine });
      if (r.ok) toast("已清空完成的任务", "ok");
    } catch (e) {
      toast("清空失败", "err");
    }
  }

  async function openFolder() {
    const dir = ($("#dir") && $("#dir").value) || ui.defaultDir;
    try {
      const r = await api("/api/open", { path: dir });
      if (!r.ok) toast("打开文件夹失败", "err");
    } catch (e) {
      toast("打开文件夹失败", "err");
    }
  }

  // ---------------- 自定义下拉（统一玻璃风格 + 从点击处展开） ----------------
  // 原生 <select> 的下拉菜单改不了样式（系统白框、方角、系统蓝高亮），
  // 这里把它包成自定义组件：原生 select 隐藏但保留，value 读写和 change 事件照旧，
  // 页面里现有逻辑不用改。

  const VSELS = [];

  function syncVsel(item) {
    const opt = item.native.options[item.native.selectedIndex];
    item.label.textContent = opt ? opt.textContent.trim() : "";
    item.btn.disabled = !!item.native.disabled;
    item.btn.title = item.label.textContent;
  }

  function syncVselAll() {
    VSELS.forEach(syncVsel);
  }

  function closeVsel(item) {
    if (!item.open) return;
    item.open = false;
    item.btn.setAttribute("aria-expanded", "false");
    item.menu.classList.add("closing");
    setTimeout(() => {
      if (item.open) return;
      item.menu.hidden = true;
      item.menu.classList.remove("closing");
      item.menu.style.top = "";
      item.menu.style.bottom = "";
    }, 140);
  }

  function closeAllVsel(except) {
    VSELS.forEach((it) => {
      if (it !== except && it.open) closeVsel(it);
    });
  }

  function chooseVsel(item, index) {
    const opt = item.native.options[index];
    if (!opt || opt.disabled) return;
    item.native.selectedIndex = index;
    item.native.dispatchEvent(new Event("change", { bubbles: true }));
    syncVsel(item);
    closeVsel(item);
    item.btn.focus();
  }

  function buildVselOptions(item) {
    const menu = item.menu;
    menu.innerHTML = "";
    Array.from(item.native.options).forEach((opt, index) => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "vsel-opt" + (index === item.native.selectedIndex ? " on" : "");
      row.dataset.index = String(index);
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", index === item.native.selectedIndex ? "true" : "false");
      const text = document.createElement("span");
      text.textContent = opt.textContent.trim();
      const check = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      check.setAttribute("class", "vsel-check");
      check.setAttribute("viewBox", "0 0 24 24");
      check.innerHTML = '<path d="m5 12.5 4.5 4.5L19 7"/>';
      row.appendChild(text);
      row.appendChild(check);
      if (opt.disabled) row.disabled = true;
      row.addEventListener("click", (e) => {
        e.stopPropagation();
        chooseVsel(item, index);
      });
      menu.appendChild(row);
    });
  }

  function positionVselMenu(item) {
    const menu = item.menu;
    menu.classList.remove("up");
    menu.style.top = "";
    menu.style.bottom = "";
    menu.hidden = false;
    // 默认向下展开；下方空间不够时翻到上方，并从下方"拉开"
    const rect = item.wrap.getBoundingClientRect();
    const menuH = Math.min(menu.scrollHeight, 280);
    const spaceBelow = window.innerHeight - rect.bottom;
    const spaceAbove = rect.top;
    if (spaceBelow < menuH + 24 && spaceAbove > menuH + 24) {
      menu.style.top = "auto";
      menu.style.bottom = "calc(100% + 6px)";
      menu.classList.add("up");
    } else {
      menu.style.top = "calc(100% + 6px)";
      menu.style.bottom = "auto";
    }
    // hidden 切换后动画不会自动重播，强制重排一次
    menu.style.animation = "none";
    void menu.offsetWidth;
    menu.style.animation = "";
  }

  function openVsel(item) {
    if (item.native.disabled) return;
    closeAllVsel(item);
    item.menu.classList.remove("closing");
    buildVselOptions(item);
    positionVselMenu(item);
    item.open = true;
    item.btn.setAttribute("aria-expanded", "true");
    const current = item.menu.querySelector(".vsel-opt.on");
    if (current) current.focus({ preventScroll: true });
  }

  function onVselKeydown(e, item) {
    if (e.key === "Escape") {
      e.preventDefault();
      closeVsel(item);
      item.btn.focus();
      return;
    }
    if (e.key === "Enter" || e.key === " ") {
      const active = document.activeElement;
      if (active && active.classList.contains("vsel-opt")) {
        e.preventDefault();
        chooseVsel(item, Number(active.dataset.index));
      }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const rows = Array.from(item.menu.querySelectorAll(".vsel-opt:not(:disabled)"));
      if (!rows.length) return;
      const idx = rows.indexOf(document.activeElement);
      const next = e.key === "ArrowDown"
        ? rows[Math.min(rows.length - 1, idx + 1)]
        : rows[Math.max(0, idx - 1)];
      if (next) next.focus();
    }
  }

  function enhanceSelect(native) {
    if (!native || native.dataset.vselReady) return;
    native.dataset.vselReady = "1";
    native.classList.add("vsel-native");
    native.setAttribute("aria-hidden", "true");
    native.setAttribute("tabindex", "-1");

    const wrap = document.createElement("div");
    wrap.className = "vsel";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "vsel-btn";
    btn.setAttribute("aria-haspopup", "listbox");
    btn.setAttribute("aria-expanded", "false");
    btn.innerHTML = '<span class="vsel-label"></span>' +
      '<svg class="vsel-arrow" viewBox="0 0 24 24"><polyline points="6 9 12 15 18 9"/></svg>';

    const menu = document.createElement("div");
    menu.className = "vsel-menu";
    menu.hidden = true;
    menu.setAttribute("role", "listbox");

    const item = { native, wrap, btn, menu, label: btn.querySelector(".vsel-label"), open: false };
    native.parentNode.insertBefore(wrap, native);
    wrap.appendChild(native);
    wrap.appendChild(btn);
    wrap.appendChild(menu);

    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (item.open) closeVsel(item);
      else openVsel(item);
    });
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        openVsel(item);
      }
    });
    menu.addEventListener("click", (e) => e.stopPropagation());
    menu.addEventListener("keydown", (e) => onVselKeydown(e, item));
    native.addEventListener("change", () => syncVsel(item));

    VSELS.push(item);
    syncVsel(item);
  }

  function enhanceSelects() {
    $$("select").forEach(enhanceSelect);
  }

  document.addEventListener("click", () => closeAllVsel(null));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAllVsel(null);
  });
  window.addEventListener("scroll", () => {
    if (VSELS.some((it) => it.open)) closeAllVsel(null);
  }, { passive: true });
  window.addEventListener("resize", () => closeAllVsel(null));

  // ---------------- 滑动选中块（导航 / 分段按钮 / 筛选胶囊） ----------------
  // 选中态不再靠给按钮加背景，而是用一个绝对定位的滑块移过去：
  // 切换时滑块从旧位置平滑滑到新位置，宽度也跟着过渡。

  const SLIDERS = [];

  function sliderPlace(state, target) {
    const container = state.container;
    const ind = state.ind;
    const cr = container.getBoundingClientRect();
    const tr = target.getBoundingClientRect();
    ind.style.width = tr.width + "px";
    ind.style.height = tr.height + "px";
    ind.style.transform = "translate(" + (tr.left - cr.left - container.clientLeft) + "px," +
      (tr.top - cr.top - container.clientTop) + "px)";
  }

  function syncSlider(state) {
    const active = state.container.querySelector(".on");
    if (!active || active.offsetParent === null) return;   // 容器隐藏时先不动
    sliderPlace(state, active);
  }

  function syncSliders() {
    SLIDERS.forEach(syncSlider);
  }

  function setupSlider(container) {
    if (!container || SLIDERS.some((s) => s.container === container)) return null;
    const ind = document.createElement("div");
    ind.className = "slide-ind";
    ind.style.transition = "none";
    container.appendChild(ind);
    const state = { container, ind, ready: false };
    SLIDERS.push(state);
    syncSlider(state);
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => syncSlider(state));
      ro.observe(container);
      state.ro = ro;
    }
    return state;
  }

  function initSliders() {
    $$(".tabs, .segmented, .chips").forEach(setupSlider);

    const tabs = $(".tabs");
    const tabState = tabs ? SLIDERS.find((s) => s.container === tabs) : null;

    // 顶部导航是整页跳转，跳转会把动画打断：点击时先让滑块滑到目标标签，
    // 约 0.3 秒后再跳转，视觉上是"滑块滑过去 → 页面切换"的连续效果。
    if (tabs && tabState) {
      tabs.addEventListener("click", (e) => {
        let link = e.target && e.target.closest ? e.target.closest(".tab") : null;
        // 点在标签之间的缝隙或导航栏留白上：按水平位置选最近的标签，
        // 这样整条导航栏都是可点区域，不会出现"三个标签中间点不动"的空缺。
        // 优先在"当前未选中的标签"里找最近的，保证点缝隙一定会有切换反馈。
        if (!link) {
          const all = Array.from(tabs.querySelectorAll(".tab"));
          if (!all.length) return;
          const candidates = all.filter((it) => !it.classList.contains("on"));
          const pool = candidates.length ? candidates : all;
          const rect = tabs.getBoundingClientRect();
          const x = e.clientX - rect.left;
          let best = null;
          let bestDist = Infinity;
          pool.forEach((it) => {
            const r = it.getBoundingClientRect();
            const center = r.left - rect.left + r.width / 2;
            const dist = Math.abs(center - x);
            if (dist < bestDist) {
              bestDist = dist;
              best = it;
            }
          });
          link = best;
        }
        if (!link || !link.href) return;
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
        if (link.classList.contains("on")) return;
        e.preventDefault();
        const current = tabs.querySelector(".tab.on");
        if (current) current.classList.remove("on");
        link.classList.add("on");
        syncSlider(tabState);
        const href = link.href;
        setTimeout(() => { window.location.href = href; }, 300);
      });
      tabs.addEventListener("scroll", () => syncSlider(tabState), { passive: true });
    }

    // 初始显示：不做过渡，直接出现在正确位置（避免加载时从左上角滑过来）
    requestAnimationFrame(() => {
      SLIDERS.forEach((s) => {
        s.ind.style.transition = "";
        s.ready = true;
        s.ind.classList.add("ready");
        syncSlider(s);
      });
    });

    // 页面脚本在点击时改 .on 类，等下一帧再同步滑块位置
    document.addEventListener("click", () => requestAnimationFrame(syncSliders));
    window.addEventListener("resize", syncSliders);
  }

  // ---------------- 初始化 ----------------

  function bindCommon() {
    const startBtn = $("#startBtn");
    if (startBtn) startBtn.addEventListener("click", startDownload);
    const clearBtn = $("#clearDoneBtn");
    if (clearBtn) clearBtn.addEventListener("click", clearDone);
    const openBtn = $("#openFolderBtn");
    if (openBtn) openBtn.addEventListener("click", openFolder);
    const chooseBtn = $("#chooseDir");
    if (chooseBtn) chooseBtn.addEventListener("click", chooseDir);

    const urls = $("#urls");
    if (urls) {
      urls.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
          e.preventDefault();
          startDownload();
        }
      });
    }
  }

  function init(options) {
    Object.assign(cfg, options || {});
    bindCommon();
    enhanceSelects();
    initSliders();
    poll();
  }

  window.VD = {
    $, $$, api, toast, splitUrls, detectBili, init, ui, renderTasks,
    startDownload, openFolder, syncSelects: syncVselAll, syncSliders,
  };
})();
