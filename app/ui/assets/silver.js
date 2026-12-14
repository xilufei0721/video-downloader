(() => {
  "use strict";
  const root = document.querySelector("#silver-flow .gd");
  const $ = selector => root.querySelector(selector);
  const all = selector => [...root.querySelectorAll(selector)];
  const input = $(".g-control textarea");
  const go = $(".g-go");
  const nav = all("nav button");
  const filters = all(".g-filter button");
  const confirm = $(".g-confirm");
  const popup = $(".g-pop");
  const rail = document.createElement("div");
  rail.className = "g-rail";
  const posters = $(".g-posters");
  posters.append(rail);
  const historyButton = $(".g-history");
  const clearHistoryButton = $(".g-clear-history");
  const [previousPage, nextPage] = all(".g-pages > button");
  const pageNumbers = $(".g-numbers");
  const pageSize = 3;
  const jobStatuses = ["", "active", "done"];
  const historyStatuses = ["", "done", "canceled", "error"];
  const historyLabels = ["全部", "已完成", "已取消", "失败"];
  const taskLabels = ["全部", "下载中", "已完成"];
  const activeStatuses = new Set(["queued", "parsing", "downloading", "converting", "merging"]);
  const engines = { bbdown: "哔哩哔哩", ytdlp: "通用视频", anich: "AniCh", ffmpeg: "本地转换" };
  const selectedEpisodes = new Map();
  const selectedLines = new Map();
  const defaults = {
    kind: [["video", "视频"], ["audio", "仅音频"]],
    quality: [["best", "最高画质"], ["2160", "4K"], ["1080", "1080P"], ["720", "720P"], ["480", "480P"], ["360", "360P"]],
    mode: [["auto", "自动识别"], ["bbdown", "BBDown"], ["ytdlp", "yt-dlp"]],
    encoding: [["avc,hevc,av1", "AVC 优先"], ["hevc,av1,avc", "HEVC 优先"], ["av1,hevc,avc", "AV1 优先"]],
    container: [["auto", "自动"], ["mp4", "MP4"], ["mkv", "MKV"], ["webm", "WebM"]],
    mp4Codec: [["copy", "保留源编码"], ["h264", "H.264 / AVC"], ["hevc", "H.265 / HEVC"], ["av1", "AV1"]],
    audioFormat: [["mp3", "MP3"], ["m4a", "M4A"]],
    browser: [["none", "不使用"]],
  };
  const settings = Object.fromEntries(Object.entries(defaults).map(([key, options]) => [key, options[0][0]]));
  let folder = "", hydrated = false;
  let linkCompat = false, animeCompat = false, previousFormat = null;
  let anime = false, linkDraft = "", searchDraft = "", submitting = false;
  let jobs = [], loggedIn = false, qrTime = 0, toastTimer;
  let loginState = {}, loginBusy = false, loginMessage = "", confirmLogout = false, loginVersion = 0;
  let loginStart = null, loginMode = "tv";
  let history = false, filter = 0, archiveTotal = 0, historyRequest = 0, stateRequest = 0;
  let results = [], searchTerm = "", hasMore = false, offset = 0, searchVersion = 0, loadingMore = false;
  let page = 0, activeSeries = null, episodes = [], episodeVersion = 0;
  let menuOpener = null, searchShortcuts = [];

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function icon(name) {
    return document.getElementById("silver-icon-" + name).content.firstElementChild.cloneNode(true);
  }

  function notify(message) {
    const toast = $(".g-toast");
    toast.textContent = message;
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.hidden = true; }, 3300);
  }

  async function api(path, data) {
    const response = await fetch(path, data === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || result.message || "请求失败");
    return result;
  }

  async function action(button, perform) {
    button.disabled = true;
    try {
      await perform();
    } catch (error) {
      notify(error.message);
    } finally {
      button.disabled = false;
    }
  }

  function showView(showAnime, changeHash = true) {
    if (anime) searchDraft = input.value;
    else linkDraft = input.value;
    closeMenu();
    anime = showAnime;
    root.classList.toggle("series", anime);
    nav.forEach((button, i) => button.setAttribute("aria-pressed", String(i === Number(anime))));
    $(".g-show").hidden = !anime;
    $(".g-tasks").hidden = anime;
    $(".g-extra").hidden = true;
    $(".g-more").setAttribute("aria-expanded", "false");
    $(".g-form h2 span").textContent = anime ? "番剧搜索" : "新建下载";
    input.value = anime ? searchDraft : linkDraft;
    input.placeholder = anime ? "输入番剧名" : "粘贴视频链接或 BV 号";
    input.setAttribute("aria-label", input.placeholder);
    go.querySelector("span").textContent = anime ? "搜索" : "下载";
    $(".g-clear").hidden = !anime || (!searchTerm && !input.value);
    if (changeHash) window.history.replaceState(null, "", anime ? "#anime" : location.pathname);
  }

  nav.forEach((button, i) => button.onclick = () => showView(Boolean(i)));
  window.addEventListener("hashchange", () => showView(location.hash === "#anime", false));
  $(".g-more").onclick = () => {
    closeMenu();
    const settings = $(".g-extra");
    settings.hidden = !settings.hidden;
    $(".g-more").setAttribute("aria-expanded", String(!settings.hidden));
  };
  input.oninput = () => { $(".g-clear").hidden = !anime || (!searchTerm && !input.value); };
  input.onkeydown = event => {
    if (!event.isComposing && event.key === "Enter" && (anime || event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      go.click();
    }
  };

  function closeMenu(restoreFocus = false) {
    if (!menuOpener) return;
    const button = menuOpener;
    menuOpener = null;
    popup.hidden = true;
    button.setAttribute("aria-expanded", "false");
    if (restoreFocus) button.focus({ preventScroll: true });
  }

  function showMenu(button, options, current, select, keyboard, navigation = false) {
    if (menuOpener === button) {
      closeMenu(true);
      return;
    }
    closeMenu();
    menuOpener = button;
    button.setAttribute("aria-expanded", "true");
    popup.replaceChildren(...options.map(([value, label]) => {
      const item = element("button", "", label);
      item.setAttribute("role", navigation ? "menuitem" : "menuitemradio");
      if (!navigation) {
        item.setAttribute("aria-checked", String(value === current));
        if (value === current) item.append(icon("check"));
      }
      item.onclick = () => { select(value); closeMenu(true); };
      return item;
    }));
    popup.hidden = false;
    const trigger = button.getBoundingClientRect();
    const shell = root.getBoundingClientRect();
    const belowFits = trigger.bottom + popup.offsetHeight + 6 <= window.innerHeight;
    const aboveFits = trigger.top >= popup.offsetHeight + 6;
    const up = !belowFits && aboveFits || trigger.bottom - shell.top + popup.offsetHeight + 6 > shell.height;
    popup.classList.toggle("up", up);
    popup.style.top = Math.max(6, (up ? trigger.top - popup.offsetHeight - 6 : trigger.bottom + 6) - shell.top) + "px";
    popup.style.left = Math.max(10, Math.min(trigger.left - shell.left, shell.width - popup.offsetWidth - 10)) + "px";
    if (keyboard) (popup.querySelector('[aria-checked="true"]') || popup.firstElementChild).focus();
  }

  popup.onkeydown = event => {
    if (event.key === "Tab") { closeMenu(true); return; }
    const items = [...popup.children];
    const index = items.indexOf(document.activeElement);
    const target = { Home: 0, End: items.length - 1, ArrowDown: (index + 1) % items.length, ArrowUp: (index + items.length - 1) % items.length }[event.key];
    if (target !== undefined) { event.preventDefault(); items[target].focus(); }
  };

  document.addEventListener("keydown", event => {
    if (menuOpener && event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
    }
  });
  document.addEventListener("pointerdown", event => {
    if (menuOpener && !menuOpener.contains(event.target) && !popup.contains(event.target)) closeMenu();
  });
  window.addEventListener("resize", () => closeMenu());

  const legacyButton = $(".g-legacy");
  const legacyPages = [["/bili", "哔哩哔哩 · BBDown"], ["/general", "通用下载 · yt-dlp"], ["/anich", "AniCh 番剧"]];
  legacyButton.onclick = event => showMenu(legacyButton, legacyPages, null, path => location.assign(path), event.detail === 0, true);

  function paintOptions() {
    for (const [key, options] of Object.entries(defaults)) {
      $('[data-menu="' + key + '"] span').textContent = options.find(item => item[0] === settings[key])?.[1] || options[0][1];
    }
    const video = settings.kind === "video";
    $('[data-compat="link"]').hidden = !video;
    $('[data-compat="link"]').setAttribute("aria-pressed", String(linkCompat));
    $('[data-compat="anime"]').setAttribute("aria-pressed", String(animeCompat));
    $('[data-menu="quality"]').hidden = !video;
    $('[data-menu="encoding"]').closest(".g-setting").hidden = !video || settings.mode === "ytdlp";
    $('[data-menu="container"]').closest(".g-setting").hidden = !video;
    $('[data-menu="mp4Codec"]').closest(".g-setting").hidden = !video || settings.container !== "mp4";
    $('[data-menu="audioFormat"]').closest(".g-setting").hidden = video || settings.mode === "bbdown";
    $('[data-menu="browser"]').closest(".g-setting").hidden = settings.mode === "bbdown";
  }

  for (const key of Object.keys(defaults)) {
    const button = $('[data-menu="' + key + '"]');
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", "flow-menu");
    const open = keyboard => showMenu(button, defaults[key], settings[key], value => {
      settings[key] = value;
      if ((key === "container" && value !== "mp4") || (key === "mp4Codec" && value !== "h264")) {
        linkCompat = false;
        previousFormat = null;
      }
      paintOptions();
    }, keyboard);
    button.onclick = event => open(event.detail === 0);
    button.onkeydown = event => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        open(true);
      }
    };
  }
  $('[data-compat="link"]').onclick = () => {
    linkCompat = !linkCompat;
    if (linkCompat) {
      previousFormat = { container: settings.container, mp4Codec: settings.mp4Codec };
      settings.container = "mp4";
      settings.mp4Codec = "h264";
    } else {
      Object.assign(settings, previousFormat || { container: "auto", mp4Codec: "copy" });
      previousFormat = null;
    }
    paintOptions();
  };
  $('[data-compat="anime"]').onclick = () => {
    animeCompat = !animeCompat;
    paintOptions();
  };

  function paintFolder() {
    const label = folder.split(/[\\/]/).filter(Boolean).at(-1) || "保存位置";
    $("#choose-location span").textContent = label;
    $("#choose-location").title = folder;
    $(".g-anime-folder").title = folder;
  }

  for (const button of [$("#choose-location"), $(".g-anime-folder")]) {
    button.onclick = () => action(button, async () => {
      const chosen = await api("/api/choose-dir", { current: folder });
      if (chosen.path) { folder = chosen.path; paintFolder(); }
    });
  }

  $(".g-folder").onclick = () => action($(".g-folder"), () => api("/api/open", { path: folder }));
  const convertLocal = $(".g-convert-local");
  convertLocal.onclick = () => action(convertLocal, async () => {
    const result = await api("/api/convert-local", { current: folder });
    if (!result.count) return;
    showJobs();
    notify("已创建 " + result.count + " 个视频转换任务");
    await updateState();
  });

  function showJobs() {
    history = false;
    historyRequest++;
    filter = 0;
    showView(false);
    paintTaskHeader();
    paintJobs();
  }

  async function startLinks() {
    const urls = input.value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    if (!urls.length) { input.focus(); return; }
    const result = await api("/api/start", {
      ...settings, urls, dir: folder, source: "silver", page: $("#download-part").value, compatibleMp4: linkCompat,
    });
    input.value = "";
    showJobs();
    notify("已创建 " + result.count + " 个下载任务");
    await updateState();
  }

  go.onclick = () => {
    if (anime) {
      const keyword = input.value.trim();
      if (keyword) search(keyword);
      else input.focus();
    } else action(go, startLinks);
  };

  function paintTaskHeader() {
    const labels = history ? historyLabels : taskLabels;
    filters.forEach((button, index) => {
      button.hidden = index >= labels.length;
      if (!button.hidden) button.textContent = labels[index];
      button.setAttribute("aria-pressed", String(filter === index));
    });
    $(".g-jobbar h3 b").textContent = history ? "下载历史" : "下载任务";
    historyButton.setAttribute("aria-expanded", String(history));
    historyButton.querySelector("span").textContent = history ? "返回任务" : "历史记录";
    $(".g-list").hidden = history;
    $("#flow-history").hidden = !history;
    clearHistoryButton.hidden = !history;
    convertLocal.hidden = history;
    clearHistoryButton.disabled = !archiveTotal;
  }

  function paintCount(count, message) {
    $(".g-jobbar h3 span").textContent = count;
    $(".g-no-tasks").hidden = count > 0;
    $(".g-no-tasks strong").textContent = message;
    $(".g-history-hint").hidden = !history || filter !== 0;
    $(".g-folder").hidden = history;
  }

  function coverImage(url) {
    try {
      const parsed = new URL(url);
      if (!["https:", "http:"].includes(parsed.protocol)) return null;
      const image = element("img");
      image.alt = "";
      image.loading = "lazy";
      image.referrerPolicy = "no-referrer";
      image.onerror = () => image.remove();
      image.src = parsed.href;
      return image;
    } catch { return null; }
  }

  function taskName(task) {
    return task.title || task.url || "下载任务";
  }

  function taskRow(task, archived = false) {
    const template = document.getElementById("flow-task");
    const row = template.content.firstElementChild.cloneNode(true);
    const select = s => row.querySelector(s);
    row.dataset.id = archived ? task.historyId : task.id;
    const title = taskName(task);
    const thumb = select(".g-thumb");
    const image = coverImage(task.cover);
    if (image) { thumb.append(image); image.addEventListener("load", () => thumb.classList.add("has-image")); }
    else if (task.engine === "ytdlp") thumb.classList.add("g-red");
    select(".g-txt strong").textContent = title;
    select(".g-txt strong").title = title;
    const qualityLabel = defaults.quality.find(entry => entry[0] === task.quality)?.[1];
    const outputCodec = task.mp4Codec && defaults.mp4Codec.find(([codec]) => codec === task.mp4Codec)?.[1];
    select(".g-txt div").textContent = [engines[task.engine], task.biliApi && task.biliApi + " 接口",
      task.caption || (task.kind === "audio" ? "仅音频" : qualityLabel),
      task.compatibleMp4 ? "兼容 MP4" : outputCodec && "MP4 " + outputCodec, task.size].filter(Boolean).join(" · ");
    if (archived && task.ended) {
      const date = new Date(task.ended * 1000);
      const stamp = select("time");
      stamp.hidden = false;
      stamp.dateTime = date.toISOString();
      stamp.textContent = date.toLocaleString("zh-CN", { hour12: false });
    }
    const status = select(".g-state");
    const active = activeStatuses.has(task.status);
    const progress = active && !task.indeterminate && Number.isFinite(task.progress);
    if (progress) status.append(element("b", "", task.progress + "%"));
    if (!active) status.append(icon(task.status === "done" ? "circle-check" : "circle-x"));
    status.append([progress ? "" : task.stage || task.statusText, active ? task.speed : "", active && task.eta ? "剩余 " + task.eta : ""].filter(Boolean).join(" · "));
    select(".g-track").hidden = !progress;
    if (progress) select(".g-track div").style.width = task.progress + "%";
    const details = select(".g-info");
    if (task.error) details.append(element("p", "g-task-error", task.error));
    if (task.dir) details.append(element("p", "", "保存位置 " + task.dir));
    if (task.file) details.append(element("p", "", task.file));
    if (task.file || task.dir) {
      const open = element("button", "g-open", task.file ? "显示文件" : "打开文件夹");
      open.onclick = () => action(open, () => archived
        ? api("/api/history/open", { id: task.historyId })
        : api("/api/open", { id: task.id }));
      details.append(open);
    }
    const detail = select(".g-detail");
    detail.setAttribute("aria-label", title + "的下载详情");
    detail.onclick = () => {
      details.hidden = !details.hidden;
      detail.setAttribute("aria-expanded", String(!details.hidden));
    };
    const cancel = select(".g-cancel");
    cancel.hidden = archived || !active;
    cancel.disabled = task.stage === "正在取消";
    if (cancel.disabled) cancel.textContent = "取消中";
    cancel.onclick = () => action(cancel, async () => {
      await api("/api/cancel", { id: task.id });
      await updateState();
    });
    const retry = select(".g-retry");
    retry.hidden = !archived && !["error", "canceled"].includes(task.status);
    if (task.engine === "ffmpeg") retry.replaceChildren("重新转换");
    retry.onclick = () => action(retry, async () => {
      await api(archived ? "/api/history/retry" : "/api/retry", { id: archived ? task.historyId : task.id });
      showJobs();
      await updateState();
      notify(task.engine === "ffmpeg" ? "已创建重新转换任务" : "已创建重新下载任务");
    });
    const remove = select(".g-remove");
    remove.hidden = !archived;
    remove.setAttribute("aria-label", "删除记录 " + title);
    remove.title = "删除记录";
    remove.onclick = () => confirmDelete(task);
    return row;
  }

  function paintJobs() {
    if (history) return;
    const status = jobStatuses[filter];
    const visible = jobs.filter(job => !status || (status === "active" ? activeStatuses.has(job.status) : job.status === status));
    const parent = $(".g-list");
    const previous = new Map([...parent.children].map(row => [row.dataset.id, row]));
    for (const [index, task] of visible.entries()) {
      const old = previous.get(task.id);
      const signature = JSON.stringify({ ...task, log: undefined });
      let row = old;
      if (!row || row.dataset.signature !== signature) {
        row = taskRow(task);
        row.dataset.signature = signature;
        if (old && !old.querySelector(".g-info").hidden) row.querySelector(".g-detail").click();
        const focused = old?.contains(document.activeElement) && document.activeElement.classList[0];
        old?.replaceWith(row);
        if (focused) row.querySelector("." + CSS.escape(focused))?.focus({ preventScroll: true });
      }
      if (parent.children[index] !== row) parent.insertBefore(row, parent.children[index] || null);
      previous.delete(task.id);
    }
    for (const row of previous.values()) row.remove();
    paintCount(visible.length, ["还没有下载任务", "暂无下载中的任务", "暂无已完成的任务"][filter]);
  }

  async function loadHistory(append = false) {
    const version = ++historyRequest;
    $(".g-storage").hidden = true;
    const archive = $(".g-archive");
    try {
      const next = append ? archive.childElementCount : 0;
      const response = await api("/api/history?status=" + historyStatuses[filter] + "&limit=12&offset=" + next);
      if (!history || version !== historyRequest) return;
      archiveTotal = response.total;
      if (!append) archive.replaceChildren();
      archive.append(...response.items.map(task => taskRow(task, true)));
      $(".g-load-records").hidden = response.count <= archive.childElementCount;
      paintTaskHeader();
      paintCount(response.count, ["还没有下载记录", "暂无已完成的记录", "暂无已取消的记录", "暂无失败的记录"][filter]);
    } catch (error) {
      if (version !== historyRequest) return;
      const note = $(".g-storage");
      note.hidden = false;
      note.textContent = error.message;
    }
  }

  function confirmDelete(task) {
    $("#flow-confirm-title").textContent = task ? "删除这条记录？" : "清空全部历史记录？";
    $("#flow-confirm-record").textContent = task ? taskName(task) : "将删除全部 " + archiveTotal + " 条历史记录。";
    const accept = $(".g-accept");
    accept.textContent = task ? "删除记录" : "清空历史";
    accept.onclick = () => action(accept, async () => {
      const result = await api("/api/history/delete", task ? { id: task.historyId } : { all: true });
      confirm.close();
      if (!task) filter = 0;
      await loadHistory();
      if (!task || result.count) historyButton.focus({ preventScroll: true });
      notify(task ? "记录已删除" : "历史记录已清空");
    });
    confirm.showModal();
  }

  $(".g-dismiss").onclick = () => confirm.close();
  clearHistoryButton.onclick = () => confirmDelete();
  historyButton.onclick = () => {
    if (history) { showJobs(); return; }
    history = true;
    filter = 0;
    $(".g-archive").replaceChildren();
    paintCount(0, "正在读取下载历史…");
    paintTaskHeader();
    loadHistory();
  };
  filters.forEach((button, index) => button.onclick = () => {
    filter = index;
    paintTaskHeader();
    if (history) loadHistory();
    else paintJobs();
  });
  $(".g-load-records").onclick = () => action($(".g-load-records"), () => loadHistory(true));

  async function updateState() {
    const version = ++stateRequest;
    try {
      const state = await api("/api/state?compact=1");
      if (version !== stateRequest) return;
      const wasActive = new Set(jobs.filter(job => activeStatuses.has(job.status)).map(job => job.id));
      jobs = state.tasks;
      $(".g-connection").hidden = true;
      if (!hydrated) {
        hydrated = true;
        const saved = Object.keys(state.options?.silver || {}).length ? state.options.silver : state.options?.bbdown || {};
        linkCompat = saved.compatible_mp4 === true;
        animeCompat = state.options?.anich?.compatible_mp4 === true;
        folder ||= saved.dir || state.downloadDir;
        $("#download-part").value = saved.page || "";
        if (Array.isArray(state.browsers)) {
          state.browsers.forEach(browser => {
            const value = typeof browser === "string" ? browser : browser.key || browser.id;
            const names = { edge: "Edge", chrome: "Chrome", firefox: "Firefox" };
            if (value && !defaults.browser.some(([id]) => id === value)) {
              defaults.browser.push([value, browser.label || browser.name || names[value] || value]);
            }
          });
        }
        for (const [key, options] of Object.entries(defaults)) {
          const value = saved[key === "audioFormat" ? "audio_format" : key === "mp4Codec" ? "mp4_codec" : key];
          if (options.some(([id]) => id === value)) settings[key] = value;
        }
        if (saved.container === "mp4-h264") {
          settings.container = "mp4";
          settings.mp4Codec = "h264";
        }
        paintOptions();
        paintFolder();
      }
      paintJobs();
      if (history && !confirm.open && jobs.some(job => job.ended && wasActive.has(job.id))) loadHistory();
      paintLogin(state);
    } catch {
      if (version === stateRequest) $(".g-connection").hidden = false;
    }
  }

  async function poll() {
    await updateState();
    setTimeout(poll, 1400);
  }

  function paintLogin(state) {
    if (state) {
      loginState = state.login || state;
      loggedIn = !!loginState.loggedIn;
    }
    const account = $(".g-account");
    account.querySelector("span").textContent = loggedIn ? "B 站已登录" : "B 站登录";
    account.setAttribute("aria-label", loggedIn ? "管理已登录的 B 站账号" : "登录哔哩哔哩");
    account.title = loggedIn ? (loginState.credentialMode === "tv" ? "B 站 TV 已登录" : "B 站网页已登录") : "登录哔哩哔哩";
    const login = $(".g-login");
    if (!login.open) return;
    const status = $(".g-login-status");
    status.hidden = !loggedIn || confirmLogout;
    status.textContent = loginState.credentialMode === "tv" ? "TV 已登录 · 普通 B 站下载默认使用 TV 接口" : "网页已登录";
    $(".g-login-modes").hidden = confirmLogout;
    for (const button of all("[data-login-mode]")) {
      button.disabled = loginBusy;
      button.setAttribute("aria-pressed", String(button.dataset.loginMode === loginMode));
    }
    const logout = $(".g-login-logout");
    logout.hidden = !loggedIn || confirmLogout;
    logout.disabled = loginBusy;
    const action = $(".g-login-action");
    $(".g-login-close").textContent = confirmLogout ? "取消" : "关闭";
    action.disabled = loginBusy;
    action.textContent = confirmLogout ? "确认退出" : loginState.active ? "刷新二维码" : loggedIn ? "重新扫码" : "获取二维码";
    const note = $(".g-login-note");
    note.textContent = loginMessage || (confirmLogout ? "退出后需要重新扫码登录。" : loginState.message ||
      (loggedIn ? "" : "用哔哩哔哩 App 扫码登录。"));
    note.hidden = !note.textContent;
    const qr = $(".g-qr");
    qr.hidden = !loginState.hasQr || loginBusy || confirmLogout;
    if (!qr.hidden && qrTime !== loginState.qrTime) {
      qrTime = loginState.qrTime;
      qr.src = "/api/qrcode.png?v=" + qrTime;
    }
  }

  const loginDialog = $(".g-login");
  function requestQr(mode = loginMode) {
    const version = loginVersion;
    loginMode = mode;
    loginBusy = true;
    loginMessage = mode === "tv" ? "正在获取 TV 二维码…" : "正在获取网页二维码…";
    qrTime = 0;
    paintLogin();
    const pending = api("/api/login/start", { mode });
    loginStart = pending;
    return pending.then(() => api("/api/login/state")).then(state => {
      if (version !== loginVersion) return;
      stateRequest++;
      loginMessage = "";
      paintLogin(state);
    }).catch(error => {
      if (version === loginVersion) loginMessage = error.message;
    }).finally(() => {
      if (loginStart === pending && version === loginVersion) loginStart = null;
      if (version === loginVersion) { loginBusy = false; paintLogin(); }
    });
  }
  $(".g-account").onclick = async () => {
    const version = ++loginVersion;
    loginBusy = true;
    confirmLogout = false;
    loginMessage = "正在检查登录状态…";
    loginDialog.showModal();
    paintLogin();
    try {
      const state = await api("/api/login/state");
      if (version !== loginVersion || !loginDialog.open) return;
      loginMode = state.active ? state.scanMode : state.credentialMode || "tv";
      loginMessage = "";
      paintLogin(state);
      if (!state.loggedIn && !state.active) await requestQr();
    } catch (error) {
      if (version === loginVersion) loginMessage = error.message;
    } finally {
      if (version === loginVersion) { loginBusy = false; paintLogin(); }
    }
  };
  $(".g-login-close").onclick = () => {
    if (!confirmLogout) { loginDialog.close(); return; }
    confirmLogout = false;
    loginMessage = "";
    paintLogin();
  };
  loginDialog.addEventListener("close", async () => {
    if (loginDialog.open) return;
    const version = ++loginVersion;
    const pending = loginStart;
    loginStart = null;
    if (pending || loginState.active) {
      try {
        if (pending) await pending.catch(() => {});
        if (version === loginVersion) {
          await api("/api/login/cancel", {});
          const state = await api("/api/login/state");
          if (version === loginVersion) paintLogin(state);
        }
      } catch (error) { if (version === loginVersion) notify(error.message); }
    }
  });
  for (const button of all("[data-login-mode]")) {
    button.onclick = () => {
      if (!loginBusy && button.dataset.loginMode !== loginMode) requestQr(button.dataset.loginMode);
    };
  }
  $(".g-login-logout").onclick = () => {
    confirmLogout = true;
    loginMessage = "";
    paintLogin();
    $(".g-login-close").focus();
  };
  $(".g-login-action").onclick = async () => {
    if (!confirmLogout) { await requestQr(); return; }
    loginBusy = true;
    loginMessage = "正在退出登录…";
    paintLogin();
    try {
      await api("/api/login/logout", {});
      stateRequest++;
      paintLogin({ loggedIn: false, active: false });
      loginDialog.close();
      notify("已退出登录");
    } catch (error) {
      loginMessage = error.message;
    } finally {
      confirmLogout = false;
      loginBusy = false;
      paintLogin();
    }
  };

  function showSearchState(message, retry = false) {
    posters.hidden = true;
    $(".g-choose").hidden = true;
    $(".g-pages").hidden = true;
    $(".g-empty").hidden = false;
    $(".g-empty strong").textContent = message;
    $(".g-search-retry").hidden = !retry;
  }

  function paintShortcuts() {
    const bar = $(".g-recent");
    bar.querySelector("span").textContent = searchShortcuts.length ? "最近搜索" : "搜索 AniCh 番剧";
    bar.querySelectorAll(".g-shortcut").forEach(button => button.remove());
    for (const term of searchShortcuts) {
      const button = element("button", "g-shortcut", term);
      button.title = term;
      button.onclick = () => { input.value = term; search(term); };
      bar.append(button);
    }
  }

  async function search(term) {
    const version = ++searchVersion;
    closeMenu();
    episodeVersion++;
    activeSeries = null;
    episodes = [];
    results = [];
    searchTerm = term;
    hasMore = false;
    offset = 0;
    page = 0;
    loadingMore = false;
    rail.replaceChildren();
    rail.style.transform = "translate3d(0,0,0)";
    $(".g-results h3 span").textContent = "";
    $(".g-clear").hidden = false;
    showSearchState("正在搜索…");
    try {
      await fetchResults(version);
      if (version !== searchVersion) return;
      if (!results.length) { showSearchState("没有找到相关番剧"); return; }
      searchShortcuts = [term, ...searchShortcuts.filter(item => item !== term)].slice(0, 2);
      paintShortcuts();
      showPage(0);
    } catch (error) {
      if (version === searchVersion) showSearchState(error.message, true);
    }
  }

  async function fetchResults(version) {
    const params = new URLSearchParams({ q: searchTerm, skip: String(offset) });
    const data = await api("/api/anich/search?" + params);
    if (version !== searchVersion) return;
    const known = new Set(results.map(item => item.id));
    for (const item of data.items) {
      if (!known.has(item.id)) { results.push(item); known.add(item.id); }
    }
    offset += data.items.length;
    hasMore = data.hasMore && data.items.length > 0;
    paintSheets();
  }

  function seriesCard(series) {
    const button = element("button", "g-title");
    button.dataset.series = series.id;
    button.setAttribute("aria-pressed", "false");
    const cover = element("span", "g-cover-slot");
    const image = coverImage(series.image);
    if (image) cover.append(image);
    button.title = series.title;
    const count = series.episodesTotal || series.episode;
    button.append(cover, element("strong", "", series.title), element("small", "", count ? count + " 集" : (series.date || "")));
    button.onclick = () => selectSeries(series);
    return button;
  }

  function paintSheets() {
    for (const [index, series] of results.entries()) {
      const sectionIndex = Math.floor(index / pageSize);
      let sheet = rail.children[sectionIndex];
      if (!sheet) {
        sheet = element("div", "g-sheet");
        sheet.inert = sectionIndex !== page;
        rail.append(sheet);
      }
      if (!sheet.children[index % pageSize]) sheet.append(seriesCard(series));
    }
    $(".g-results h3 span").textContent = results.length ? results.length + " 部" + (hasMore ? "+" : "") : "";
  }

  async function showPage(index) {
    restoreRail();
    if (index < 0 || loadingMore) return;
    const wanted = index * pageSize;
    if (wanted >= results.length && hasMore) {
      loadingMore = true;
      const version = searchVersion;
      nextPage.disabled = true;
      try { await fetchResults(version); }
      catch (error) { notify(error.message); }
      if (version !== searchVersion) return;
      loadingMore = false;
    }
    if (wanted >= results.length) { paintPager(); return; }
    page = index;
    for (const [i, sheet] of [...rail.children].entries()) sheet.inert = page !== i;
    rail.style.transform = "translate3d(" + (-100 * index) + "%,0,0)";
    $(".g-empty").hidden = true;
    $(".g-choose").hidden = false;
    posters.hidden = false;
    paintPager();
    const visible = results.slice(wanted, wanted + pageSize);
    if (!visible.some(series => series.id === activeSeries?.id)) selectSeries(visible[0]);
  }

  function paintPager() {
    const known = Math.ceil(results.length / pageSize);
    const count = known + Number(hasMore);
    $(".g-pages").hidden = count <= 1;
    previousPage.disabled = page === 0;
    nextPage.disabled = !hasMore && page + 1 >= known;
    const start = Math.max(0, Math.min(page - 1, count - 3));
    pageNumbers.style.setProperty("--dot", (page - start) * 100 + "%");
    const focused = pageNumbers.contains(document.activeElement);
    pageNumbers.replaceChildren(...Array.from({ length: Math.min(3, count) }, (_, index) => {
      const target = start + index;
      const button = element("button", "", target + 1);
      button.setAttribute("aria-label", "第 " + (target + 1) + " 页");
      if (target === page) button.setAttribute("aria-current", "page");
      button.onclick = () => showPage(target);
      return button;
    }));
    if (focused) pageNumbers.querySelector('[aria-current="page"]')?.focus({ preventScroll: true });
    $(".g-readout").textContent = "第 " + (page + 1) + " 页";
  }

  previousPage.onclick = () => showPage(page - 1);
  nextPage.onclick = () => showPage(page + 1);
  $(".g-pages").onkeydown = event => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      showPage(page + (event.key === "ArrowLeft" ? -1 : 1));
    }
  };
  let drag = null;
  function restoreRail() {
    rail.classList.remove("dragging");
    rail.style.transform = "translate3d(" + (-100 * page) + "%,0,0)";
  }
  posters.ondragstart = event => event.preventDefault();
  posters.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0 || $(".g-pages").hidden) return;
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, moving: false };
  };
  posters.onpointermove = event => {
    if (!drag || drag.id !== event.pointerId) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.moving) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 9) return;
      if (Math.abs(dx) <= Math.abs(dy)) { drag = null; return; }
      drag.moving = true;
      posters.setPointerCapture(event.pointerId);
      rail.classList.add("dragging");
    }
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const edge = (page === 0 && dx > 0) || (nextPage.disabled && dx < 0);
    rail.style.transform = "translate3d(calc(" + (-100 * page) + "% + " + (dx * (edge ? .18 : 1)) + "px),0,0)";
  };
  function finishDrag(event) {
    if (!drag || drag.id !== event.pointerId) return;
    const { moving, x } = drag;
    drag = null;
    const distance = event.clientX - x;
    if (moving && event.type === "pointerup" && Math.abs(distance) > 48) {
      showPage(page + (distance > 0 ? -1 : 1));
    } else restoreRail();
  }
  posters.onpointerup = posters.onpointercancel = finishDrag;
  posters.onlostpointercapture = event => { if (event.target === posters) finishDrag(event); };
  posters.onpointerleave = event => { if (event.pointerType === "mouse" && drag && !drag.moving) drag = null; };
  $(".g-search-retry").onclick = () => search(searchTerm);
  $(".g-clear").onclick = () => {
    searchVersion++;
    episodeVersion++;
    searchTerm = input.value = searchDraft = "";
    $(".g-clear").hidden = true;
    $(".g-results h3 span").textContent = "";
    showSearchState("搜索你感兴趣的番剧");
    input.focus();
  };

  const linePicker = $('[data-menu="source"]');
  const lineDialog = $(".g-lines-dialog");
  let lineRequest = 0;
  linePicker.setAttribute("aria-haspopup", "dialog");
  lineDialog.addEventListener("close", () => { lineRequest++; });
  $(".g-line-close").onclick = () => lineDialog.close();

  function activeSelection() {
    if (!activeSeries) return new Set();
    if (!selectedEpisodes.has(activeSeries.id)) selectedEpisodes.set(activeSeries.id, new Set());
    return selectedEpisodes.get(activeSeries.id);
  }

  function seriesLines(series) {
    if (!selectedLines.has(series.id)) selectedLines.set(series.id, new Map());
    return selectedLines.get(series.id);
  }

  async function selectSeries(series) {
    if (!series) return;
    const version = ++episodeVersion;
    closeMenu();
    activeSeries = series;
    episodes = [];
    all(".g-title").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.series === String(series.id))));
    $(".g-choose h3 span").textContent = series.title;
    $(".g-choose h3 span").title = series.title;
    $(".g-episodes").replaceChildren();
    const status = $(".g-episode-note");
    status.hidden = false;
    status.textContent = "正在读取剧集…";
    paintEpisodes();
    try {
      const result = await api("/api/anich/episodes?id=" + encodeURIComponent(series.id));
      if (version !== episodeVersion) return;
      episodes = result.items;
      status.hidden = episodes.length > 0;
      status.textContent = "暂无可选剧集";
      paintEpisodes();
    } catch (error) {
      if (version === episodeVersion) status.textContent = error.message;
    }
  }

  function paintEpisodes() {
    const selected = activeSelection();
    const grid = $(".g-episodes");
    grid.replaceChildren(...episodes.map(episode => {
      const button = element("button", "", String(episode.sort).padStart(2, "0"));
      button.setAttribute("aria-label", "第 " + episode.sort + " 集 " + episode.title);
      button.setAttribute("aria-pressed", String(selected.has(episode.sort)));
      button.title = episode.title;
      button.onclick = () => {
        closeMenu();
        if (selected.has(episode.sort)) selected.delete(episode.sort);
        else selected.add(episode.sort);
        button.setAttribute("aria-pressed", String(selected.has(episode.sort)));
        paintEpisodeActions();
      };
      return button;
    }));
    paintEpisodeActions();
  }

  function paintEpisodeActions() {
    const selection = activeSelection();
    const count = selection.size;
    const take = $(".g-take");
    take.disabled = !episodes.length || !count || submitting;
    take.textContent = count ? "下载 " + count + " 集" : "下载所选";
    $(".g-all").disabled = !episodes.length;
    $(".g-all").textContent = episodes.length && count === episodes.length ? "清空" : "全选";
    linePicker.disabled = !episodes.length;
    const choices = activeSeries ? seriesLines(activeSeries) : new Map();
    const manual = [...selection].filter(episode => choices.has(episode));
    const label = count === 1 && manual.length ? lineLabel(choices.get(manual[0]))
      : manual.length ? "线路 · 已指定 " + manual.length + " 集" : "选择线路";
    linePicker.querySelector("span").textContent = label;
    linePicker.title = manual.length ? label : "默认自动选线，可为每集指定线路";
  }

  $(".g-all").onclick = () => {
    const selected = activeSelection();
    const wasAll = selected.size === episodes.length;
    selected.clear();
    if (!wasAll) episodes.forEach(episode => selected.add(episode.sort));
    closeMenu();
    paintEpisodes();
  };

  function lineLabel(line) {
    return ["线路 " + line.index, line.quality, line.kind === "hls" ? "HLS" : "直链"].filter(Boolean).join(" · ");
  }

  async function showLines(series, episode, selectable) {
    const request = ++lineRequest;
    const choices = seriesLines(series);
    const episodeBar = $(".g-line-episodes");
    const continueFocus = episodeBar.contains(document.activeElement);
    episodeBar.replaceChildren(...selectable.map(item => {
      const button = element("button", "g-line-episode", "第 " + item.sort + " 集");
      button.setAttribute("aria-pressed", String(item.sort === episode.sort));
      button.title = item.title;
      button.onclick = () => showLines(series, item, selectable);
      return button;
    }));
    if (continueFocus) episodeBar.querySelector('[aria-pressed="true"]')?.focus();
    const options = $(".g-line-options");
    const status = $(".g-line-note");
    options.replaceChildren();
    status.textContent = "正在读取第 " + episode.sort + " 集的线路…";
    try {
      const data = await api("/api/anich/lines?" + new URLSearchParams({ id: series.id, ep: episode.sort }));
      if (request !== lineRequest || !lineDialog.open || activeSeries !== series) return;
      status.textContent = data.lines.length ? "设置只用于这一集。" : "这一集暂时没有可用线路。";
      const entries = [null, ...data.lines];
      const buttons = entries.map(line => {
        const button = element("button", "g-line-choice");
        const description = element("span", "g-line-description");
        description.append(element("strong", "", line ? lineLabel(line) : "自动选线"));
        if (line?.caption) description.append(element("small", "", line.caption));
        button.append(description, icon("check"));
        button.setAttribute("aria-pressed", String(choices.get(episode.sort)?.key === line?.key));
        button.onclick = () => {
          if (line) {
            choices.set(episode.sort, line);
            activeSelection().add(episode.sort);
          } else choices.delete(episode.sort);
          buttons.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
          paintEpisodes();
        };
        return button;
      });
      options.replaceChildren(...buttons);
    } catch (error) {
      if (request === lineRequest && lineDialog.open) status.textContent = error.message;
    }
  }

  linePicker.onclick = () => {
    if (!activeSeries || !episodes.length) return;
    const selected = activeSelection();
    const selectable = selected.size ? episodes.filter(episode => selected.has(episode.sort)) : episodes;
    if (!selectable.length) return;
    closeMenu();
    lineDialog.showModal();
    showLines(activeSeries, selectable[0], selectable);
  };

  $(".g-take").onclick = async () => {
    const series = activeSeries;
    const selected = activeSelection();
    if (!series || !selected.size || submitting) return;
    const choices = seriesLines(series);
    const picks = episodes.filter(episode => selected.has(episode.sort)).map(episode => {
      const line = choices.get(episode.sort);
      return {
        episode: episode.sort, epTitle: episode.title,
        ...(line ? { index: line.index, lineKey: line.key, caption: lineLabel(line) } : {}),
      };
    });
    submitting = true;
    paintEpisodeActions();
    try {
      const result = await api("/api/anich/start", {
        id: series.id, title: series.title, cover: series.image, dir: folder, picks, compatibleMp4: animeCompat,
      });
      showJobs();
      notify("已创建 " + result.count + " 个番剧下载任务");
      await updateState();
    } catch (error) { notify(error.message); }
    finally { submitting = false; paintEpisodeActions(); }
  };

  paintOptions();
  paintTaskHeader();
  showView(location.hash === "#anime", false);
  poll();
})();
