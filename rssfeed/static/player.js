// Reader view + text-to-speech for the daily briefing.
//
// - "Read here" fetches the article through a reader service (your own Cloudflare
//   Worker if configured, else Jina Reader) and shows it in an overlay. Nothing is
//   stored; if no reader can get it, the overlay shows our summary instead.
// - "Listen" / "Play today's briefing" read text aloud with either the device's
//   built-in voices (Web Speech API) or the on-device Kokoro HD voice.

const CONFIG = (() => {
  try { return JSON.parse(document.getElementById("briefing-config")?.textContent || "{}"); } catch { return {}; }
})();
const KOKORO_URL = "https://cdn.jsdelivr.net/npm/kokoro-js@1.2.1/dist/kokoro.web.js";
const KOKORO_MODEL = "onnx-community/Kokoro-82M-v1.0-ONNX";
const KOKORO_VOICES = {
  af_heart: "Heart (US, female)", af_bella: "Bella (US, female)", am_michael: "Michael (US, male)",
  am_fenrir: "Fenrir (US, male)", bf_emma: "Emma (UK, female)", bm_george: "George (UK, male)",
};

// --- small helpers -------------------------------------------------------------

const store = {
  get(key, fallback) {
    try { const v = localStorage.getItem("briefing-" + key); return v === null ? fallback : JSON.parse(v); } catch { return fallback; }
  },
  set(key, value) { try { localStorage.setItem("briefing-" + key, JSON.stringify(value)); } catch {} },
};

const settings = {
  engine: store.get("engine", "device"),   // "device" | "kokoro"
  deviceVoice: store.get("deviceVoice", ""),
  kokoroVoice: store.get("kokoroVoice", "af_heart"),
  rate: store.get("rate", 1),
  mode: store.get("mode", "recorded"),    // "recorded" (the morning MP3, when there is one) or "live"
};

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null) node.append(c);
  return node;
}

/** Split text into speakable sentences of reasonable length. */
export function splitSentences(text) {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (!clean) return [];
  // Break after . ! ? (plus closing quotes/brackets) when a space and a new sentence follow,
  // so "3.5x" stays whole; then re-join breaks that follow abbreviations like "Dr." or "e.g.".
  const ABBREV = /(?:\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|vs|etc|Fig|Figs|Eq|Eqs|No|Vol|al|approx|e\.g|i\.e|U\.S|U\.K)|\b[A-Z])\.$/;
  const parts = [];
  for (const piece of clean.split(/(?<=[.!?]["'”’)\]]*)\s+(?=["“'(\[]?[A-Z0-9])/)) {
    if (parts.length && ABBREV.test(parts[parts.length - 1])) parts[parts.length - 1] += " " + piece;
    else parts.push(piece);
  }
  const out = [];
  for (let p of parts.map(s => s.trim()).filter(Boolean)) {
    // Keep chunks short enough for every engine; break long ones at commas/semicolons.
    while (p.length > 240) {
      const cut = Math.max(p.lastIndexOf(", ", 220), p.lastIndexOf("; ", 220));
      const at = cut > 60 ? cut + 1 : 220;
      out.push(p.slice(0, at).trim());
      p = p.slice(at).trim();
    }
    if (p) out.push(p);
  }
  // Merge tiny fragments ("e.g.", "Fig. 2") into the previous sentence.
  return out.reduce((acc, s) => {
    if (acc.length && s.length < 12) acc[acc.length - 1] += " " + s; else acc.push(s);
    return acc;
  }, []);
}

// --- voice engines ---------------------------------------------------------------

class DeviceEngine {
  constructor() { this.current = null; }

  static voices() {
    if (!("speechSynthesis" in window)) return [];
    return speechSynthesis.getVoices().filter(v => /^en(-|_|$)/i.test(v.lang));
  }

  static bestVoice() {
    const voices = DeviceEngine.voices();
    const chosen = voices.find(v => v.name === settings.deviceVoice);
    if (chosen) return chosen;
    const good = /natural|neural|enhanced|premium|google|siri/i;
    return voices.find(v => good.test(v.name)) || voices.find(v => v.default) || voices[0] || null;
  }

  available() { return "speechSynthesis" in window; }

  say(text) {
    return new Promise((resolve, reject) => {
      const u = new SpeechSynthesisUtterance(text);
      const voice = DeviceEngine.bestVoice();
      if (voice) { u.voice = voice; u.lang = voice.lang; }
      u.rate = settings.rate;
      u.onend = () => resolve();
      u.onerror = e => (e.error === "interrupted" || e.error === "canceled" ? resolve() : reject(new Error(e.error)));
      this.current = u;
      speechSynthesis.speak(u);
    });
  }

  stop() { if ("speechSynthesis" in window) speechSynthesis.cancel(); }
}

class KokoroEngine {
  constructor(onStatus) {
    this.tts = null;
    this.loading = null;
    this.cache = new Map();          // text -> Promise<Blob>
    this.audio = null;              // created on first use
    this.onStatus = onStatus;
    this.finish = null;
  }

  available() { return true; }

  load() {
    if (this.tts) return Promise.resolve(this.tts);
    if (this.loading) return this.loading;
    this.loading = (async () => {
      this.onStatus("Loading HD voice…");
      const { KokoroTTS } = await import(KOKORO_URL);
      const device = "gpu" in navigator ? "webgpu" : "wasm";
      const files = {};
      this.tts = await KokoroTTS.from_pretrained(KOKORO_MODEL, {
        device,
        dtype: device === "webgpu" ? "fp32" : "q8",
        progress_callback: p => {
          if (p.status !== "progress" || !p.total) return;
          files[p.file] = [p.loaded, p.total];
          const [loaded, total] = Object.values(files).reduce((a, [l, t]) => [a[0] + l, a[1] + t], [0, 0]);
          this.onStatus(`Downloading HD voice (one time)… ${Math.round((100 * loaded) / total)}%`);
        },
      });
      this.onStatus("");
      return this.tts;
    })().catch(err => { this.loading = null; throw err; });
    return this.loading;
  }

  render(text) {
    const key = `${settings.kokoroVoice}|${settings.rate}|${text}`;
    if (!this.cache.has(key)) {
      const job = this.load()
        .then(tts => tts.generate(text, { voice: settings.kokoroVoice, speed: settings.rate }))
        .then(audio => audio.toBlob());
      job.catch(() => this.cache.delete(key));
      this.cache.set(key, job);
      if (this.cache.size > 40) this.cache.delete(this.cache.keys().next().value);
    }
    return this.cache.get(key);
  }

  prepare(text) { if (text && this.tts) this.render(text).catch(() => {}); }

  async say(text) {
    const blob = await this.render(text);
    this.audio ||= new Audio();
    const url = URL.createObjectURL(blob);
    try {
      await new Promise((resolve, reject) => {
        this.finish = resolve;
        this.audio.onended = () => resolve();
        this.audio.onerror = () => reject(new Error("audio playback failed"));
        this.audio.src = url;
        this.audio.play().catch(reject);
      });
    } finally {
      this.finish = null;
      URL.revokeObjectURL(url);
    }
  }

  stop() {
    this.audio?.pause();
    if (this.finish) this.finish();
  }
}

// --- player: a queue of items, each a list of sentences ----------------------------

class Player {
  constructor() {
    this.items = [];          // [{title, sentences, el}]
    this.i = 0;
    this.s = 0;
    this.token = 0;
    this.playing = false;
    this.device = new DeviceEngine();
    this.kokoro = new KokoroEngine(msg => this.status(msg));
    this.onChange = () => {};
    this.onStatus = () => {};
    this.label = "";
  }

  engine() {
    return settings.engine === "kokoro" ? this.kokoro : this.device;
  }

  status(msg) { this.onStatus(msg); }

  load(items, label) {
    this.stop();
    this.items = items.filter(it => it.sentences.length);
    this.i = 0;
    this.s = 0;
    this.label = label;
  }

  play() {
    if (!this.items.length) return;
    const token = ++this.token;
    this.playing = true;
    this.mediaSession();
    this.onChange();
    this.run(token);
  }

  async run(token) {
    while (this.i < this.items.length) {
      const item = this.items[this.i];
      this.highlight(item);
      while (this.s < item.sentences.length) {
        if (token !== this.token) return;
        const next = item.sentences[this.s + 1] ?? this.items[this.i + 1]?.sentences[0];
        this.engine().prepare?.(next);
        try {
          await this.engine().say(item.sentences[this.s]);
        } catch (err) {
          if (token !== this.token) return;
          if (this.engine() === this.kokoro) {
            console.warn("HD voice failed, using the device voice", err);
            this.status("HD voice unavailable here; using the device voice.");
            settings.engine = "device";
            continue;
          }
          console.warn("speech failed", err);
        }
        if (token !== this.token) return;
        this.s++;
      }
      this.i++;
      this.s = 0;
      this.onChange();
    }
    this.playing = false;
    this.highlight(null);
    this.onChange();
  }

  pause() {
    this.token++;
    this.playing = false;
    this.device.stop();
    this.kokoro.stop();
    this.onChange();
  }

  toggle() { this.playing ? this.pause() : this.play(); }

  skip(delta) {
    const wasPlaying = this.playing;
    this.pause();
    if (delta < 0 && this.s > 0) this.s = 0;
    else this.i = Math.min(Math.max(this.i + delta, 0), this.items.length - 1);
    this.s = 0;
    if (wasPlaying) this.play(); else this.onChange();
  }

  stop() {
    this.pause();
    this.highlight(null);
    this.items = [];
    this.onChange();
  }

  highlight(item) {
    document.querySelectorAll(".reading").forEach(n => n.classList.remove("reading"));
    if (item?.el) {
      item.el.classList.add("reading");
      item.el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  mediaSession() {
    if (!("mediaSession" in navigator)) return;
    const item = this.items[this.i];
    try {
      navigator.mediaSession.metadata = new MediaMetadata({ title: item?.title || this.label, artist: "QC · AI Daily Briefing" });
      navigator.mediaSession.setActionHandler("play", () => this.play());
      navigator.mediaSession.setActionHandler("pause", () => this.pause());
      navigator.mediaSession.setActionHandler("nexttrack", () => this.skip(1));
      navigator.mediaSession.setActionHandler("previoustrack", () => this.skip(-1));
    } catch {}
  }
}

const player = new Player();

// --- the recorded briefing (MP3 made on GitHub each morning) ----------------------------

class RecordedPlayer {
  constructor(base) {
    this.base = base;          // "audio/2026-12-08" -> .json (chapters) and .mp3
    this.audio = null;
    this.items = [];           // chapters: [{title, start, el}]
    this.i = 0;
    this.playing = false;
    this.onChange = () => {};
    this.onStatus = () => {};
  }

  get mp3() { return this.base + ".mp3"; }

  async init() {
    try {
      const resp = await fetch(this.base + ".json", { cache: "no-cache" });
      if (!resp.ok) return false;
      const data = await resp.json();
      this.items = (data.chapters || []).map(c => ({
        title: c.title, start: Number(c.start) || 0,
        el: c.url ? document.querySelector(`article.story[data-url="${CSS.escape(c.url)}"]`) : null,
      }));
      this.duration = data.duration;
    } catch { return false; }
    return this.items.length > 0;
  }

  ensureAudio() {
    if (this.audio) return this.audio;
    const a = this.audio = new Audio(this.mp3);
    a.preload = "metadata";
    a.ontimeupdate = () => {
      const i = this.indexAt(a.currentTime);
      if (i !== this.i) { this.i = i; this.highlight(); this.onChange(); }
    };
    a.onplay = () => { this.playing = true; this.onChange(); };
    a.onpause = () => { this.playing = false; this.onChange(); };
    a.onended = () => { this.playing = false; this.i = 0; player.highlight(null); this.onChange(); };
    a.onerror = () => { this.playing = false; this.onStatus("The recorded briefing couldn't be played."); this.onChange(); };
    return a;
  }

  indexAt(t) {
    let i = 0;
    this.items.forEach((c, k) => { if (c.start <= t + 0.05) i = k; });
    return i;
  }

  highlight() { player.highlight(this.items[this.i]); }

  play() {
    player.pause();
    const a = this.ensureAudio();
    a.playbackRate = settings.rate;
    this.mediaSession();
    a.play().catch(err => this.onStatus(`Couldn't start playback (${err.message}).`));
    this.highlight();
  }

  pause() { this.audio?.pause(); }

  toggle() { this.playing ? this.pause() : this.play(); }

  skip(delta) {
    const a = this.ensureAudio();
    let i = this.indexAt(a.currentTime);
    if (!(delta < 0 && a.currentTime - this.items[i].start > 3)) i += delta;   // ⏮ restarts the story first
    i = Math.min(Math.max(i, 0), this.items.length - 1);
    a.currentTime = this.items[i].start;
    this.i = i;
    this.highlight();
    this.onChange();
  }

  mediaSession() {
    if (!("mediaSession" in navigator)) return;
    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: this.items[this.i]?.title || "Today's briefing", artist: "QC · AI Daily Briefing" });
      navigator.mediaSession.setActionHandler("play", () => this.play());
      navigator.mediaSession.setActionHandler("pause", () => this.pause());
      navigator.mediaSession.setActionHandler("nexttrack", () => this.skip(1));
      navigator.mediaSession.setActionHandler("previoustrack", () => this.skip(-1));
    } catch {}
  }
}

let recorded = null;   // set in init() when today's MP3 exists

/** The player the bar controls: the recorded MP3 when there is one (unless "Live voice" is chosen),
 *  but the live voice while it's reading something (e.g. a card's Listen button). */
function barPlayer() {
  if (player.playing) return player;
  return recorded && settings.mode === "recorded" ? recorded : player;
}

// --- reading cards -------------------------------------------------------------------

function cardText(card) {
  const d = card.dataset;
  const body = d.summary || d.excerpt || "";
  const why = d.why ? ` Why it matters: ${d.why}` : "";
  return `${d.title}. ${body}${why}`;
}

function cardItem(card) {
  return { title: card.dataset.title, sentences: splitSentences(cardText(card)), el: card };
}

function briefingItems() {
  const items = [];
  if (CONFIG.edition) {
    items.push({ title: "Introduction", sentences: [`Q C and A I briefing for ${CONFIG.edition.date}.`], el: null });
  } else if (CONFIG.intro) {
    items.push({ title: "Introduction", sentences: splitSentences(CONFIG.intro.replace(/\bQEC\b/g, "Q E C")), el: null });
  }
  document.querySelectorAll("article.story").forEach(card => items.push(cardItem(card)));
  const opps = CONFIG.edition?.opportunities || 0;
  if (opps) {
    items.push({
      title: "QEC opportunities",
      sentences: [`There ${opps === 1 ? "is one new" : `are ${opps} new`} Q E C ${opps === 1 ? "opportunity" : "opportunities"} today. Open the For me page to see them.`],
      el: document.getElementById("opportunities"),
    });
  }
  return items;
}

// --- reader overlay --------------------------------------------------------------------

function readerUrl(url) {
  // arXiv abstract pages have little text; read the HTML version of the paper instead.
  const m = url.match(/^https?:\/\/(?:www\.)?arxiv\.org\/(?:abs|pdf)\/([^?#]+?)(?:\.pdf)?$/i);
  return m ? `https://arxiv.org/html/${m[1]}` : url;
}

function services() {
  const reader = CONFIG.reader || {};
  const list = [];
  if (reader.worker_url) list.push({ kind: "worker", base: reader.worker_url });
  for (const base of reader.services || ["https://r.jina.ai/"]) list.push({ kind: "jina", base });
  return list;
}

/** Turn reader-service markdown into a list of blocks: {type: "h"|"p"|"li", text}. */
export function markdownBlocks(md) {
  let text = String(md || "");
  const marker = text.indexOf("Markdown Content:");
  if (marker >= 0) text = text.slice(marker + "Markdown Content:".length);
  const blocks = [];
  for (const raw of text.split(/\n{2,}/)) {
    const lines = raw.split("\n").map(l => l.trim()).filter(Boolean);
    for (const line of lines.length && /^[-*+] |^\d+\. /.test(lines[0]) ? lines : [lines.join(" ")]) {
      let t = line
        .replace(/!\[[^\]]*\]\([^)]*\)/g, "")          // images
        .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")       // links -> text
        .replace(/[*_`]{1,3}([^*_`]+)[*_`]{1,3}/g, "$1")
        .replace(/<[^>]+>/g, "")
        .trim();
      if (!t || /^[-=_*]{3,}$/.test(t)) continue;
      if (/^#{1,6} /.test(t)) blocks.push({ type: "h", text: t.replace(/^#+ /, "") });
      else if (/^[-*+] |^\d+\. /.test(t)) blocks.push({ type: "li", text: t.replace(/^([-*+]|\d+\.) /, "") });
      else if (t.length > 1) blocks.push({ type: "p", text: t });
    }
  }
  return blocks;
}

async function fetchArticle(url) {
  const target = readerUrl(url);
  let lastError = null;
  for (const svc of services()) {
    try {
      const endpoint = svc.kind === "worker"
        ? `${svc.base.replace(/\/$/, "")}/?url=${encodeURIComponent(target)}`
        : `${svc.base.replace(/\/?$/, "/")}${target}`;
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 25000);
      const resp = await fetch(endpoint, { signal: ctrl.signal });
      clearTimeout(timer);
      if (!resp.ok) throw new Error(`${svc.kind}: HTTP ${resp.status}`);
      const blocks = markdownBlocks(await resp.text());
      const words = blocks.reduce((n, b) => n + b.text.split(" ").length, 0);
      if (words < 80) throw new Error(`${svc.kind}: too little text`);
      return blocks;
    } catch (err) {
      lastError = err;
    }
  }
  throw lastError || new Error("no reader service configured");
}

let overlay = null;

function closeReader() {
  if (!overlay) return;
  player.stop();
  overlay.remove();
  overlay = null;
  document.body.classList.remove("reader-open");
}

async function openReader(card) {
  closeReader();
  const d = card.dataset;
  const body = el("div", { class: "reader-body" }, el("p", { class: "reader-status" }, "Fetching the article…"));
  const listen = el("button", { class: "btn primary", disabled: "" }, "🔊 Listen");
  overlay = el("div", { class: "reader", role: "dialog", "aria-label": "Article reader" },
    el("div", { class: "reader-bar" },
      el("button", { class: "btn", onclick: closeReader, "aria-label": "Close reader" }, "✕ Close"),
      listen,
      el("a", { class: "btn", href: d.url, target: "_blank", rel: "noopener" }, "Open original ↗")),
    el("article", { class: "reader-page" },
      el("p", { class: "reader-source" }, d.source || ""),
      el("h1", {}, d.title),
      body));
  document.body.append(overlay);
  document.body.classList.add("reader-open");

  let blocks;
  try {
    blocks = await fetchArticle(d.url);
  } catch (err) {
    console.warn("reader failed", err);
    blocks = null;
  }
  if (!overlay || !document.body.contains(body)) return;   // closed while loading
  body.replaceChildren();
  let items;
  if (blocks) {
    items = [{ title: d.title, sentences: splitSentences(d.title), el: overlay.querySelector("h1") }];
    for (const b of blocks) {
      const node = el(b.type === "h" ? "h2" : b.type === "li" ? "li" : "p", {}, b.text);
      body.append(node);
      items.push({ title: d.title, sentences: splitSentences(b.text), el: node });
    }
  } else {
    body.append(el("p", { class: "reader-status" },
      "This site can't be shown here (paywall, blocked or unavailable). Here's the briefing's summary; use “Open original” for the full article."));
    const summary = el("p", {}, d.summary || d.excerpt || "");
    body.append(summary);
    if (d.why) body.append(el("p", { class: "why" }, el("strong", {}, "Why it matters: "), d.why));
    items = [cardItem(card)];
    items[0].el = summary;
  }
  listen.disabled = false;
  listen.onclick = () => {
    if (player.label === "reader" && player.items.length) { player.toggle(); return; }
    player.load(items, "reader");
    player.play();
  };
}

// --- player bar + settings ------------------------------------------------------------

function buildBar() {
  const status = el("span", { class: "pb-status" });
  const idle = CONFIG.label || "Play today's briefing";
  const label = el("span", { class: "pb-label" }, idle);
  const playBtn = el("button", { class: "btn primary pb-play", "aria-label": "Play" }, "▶");
  const prev = el("button", { class: "btn", "aria-label": "Previous", onclick: () => barPlayer().skip(-1) }, "⏮");
  const next = el("button", { class: "btn", "aria-label": "Next", onclick: () => barPlayer().skip(1) }, "⏭");
  const gear = el("button", { class: "btn", "aria-label": "Voice settings", onclick: () => toggleSettings() }, "⚙");
  const bar = el("div", { class: "player-bar" }, prev, playBtn, next, el("div", { class: "pb-text" }, label, status), gear);

  playBtn.onclick = () => {
    const p = barPlayer();
    if (p === player && !player.items.length) {
      const items = document.querySelector("article.story") ? briefingItems() : [];
      if (!items.length) return;
      player.load(items, "briefing");
    }
    p.toggle();
  };

  const render = () => {
    const p = barPlayer();
    const live = p === player;
    playBtn.textContent = p.playing ? "⏸" : "▶";
    playBtn.setAttribute("aria-label", p.playing ? "Pause" : "Play");
    const n = p.items.length;
    const started = live ? n > 0 : p.playing || (p.audio && p.audio.currentTime > 0);
    if (!n || !started) { label.textContent = idle + (live ? "" : " · recorded"); return; }
    const i = Math.min(p.i, n - 1);
    label.textContent = `${i + 1} / ${n} · ${p.items[i].title}`;
    p.mediaSession();
  };
  barRender = render;
  player.onChange = render;
  player.onStatus = msg => { status.textContent = msg; };
  barStatus = player.onStatus;
  document.body.append(bar);
  document.body.classList.add("has-player");
}

let panel = null;
let barRender = () => {};
let barStatus = () => {};

function toggleSettings() {
  if (panel) { panel.remove(); panel = null; return; }
  const engineSel = el("select", { "aria-label": "Voice engine" },
    el("option", { value: "device" }, "Device voice (instant)"),
    el("option", { value: "kokoro" }, "HD voice – Kokoro (one-time ~80 MB download)"));
  engineSel.value = settings.engine;
  const voiceSel = el("select", { "aria-label": "Voice" });
  const rate = el("input", { type: "range", min: "0.8", max: "2", step: "0.1", value: String(settings.rate), "aria-label": "Speed" });
  const rateLabel = el("span", {}, `${settings.rate}×`);
  const test = el("button", { class: "btn" }, "Test voice");

  function fillVoices() {
    voiceSel.replaceChildren();
    if (settings.engine === "kokoro") {
      for (const [id, name] of Object.entries(KOKORO_VOICES)) voiceSel.append(el("option", { value: id }, name));
      voiceSel.value = settings.kokoroVoice;
    } else {
      const best = DeviceEngine.bestVoice();
      for (const v of DeviceEngine.voices()) voiceSel.append(el("option", { value: v.name }, `${v.name} (${v.lang})`));
      voiceSel.value = settings.deviceVoice || best?.name || "";
    }
  }
  fillVoices();
  if ("speechSynthesis" in window) speechSynthesis.onvoiceschanged = fillVoices;

  engineSel.onchange = () => {
    player.pause();
    settings.engine = engineSel.value; store.set("engine", settings.engine);
    fillVoices();
    if (settings.engine === "kokoro") player.kokoro.load().catch(err => player.status(`HD voice failed to load (${err.message}).`));
  };
  voiceSel.onchange = () => {
    if (settings.engine === "kokoro") { settings.kokoroVoice = voiceSel.value; store.set("kokoroVoice", voiceSel.value); }
    else { settings.deviceVoice = voiceSel.value; store.set("deviceVoice", voiceSel.value); }
  };
  rate.oninput = () => {
    settings.rate = Number(rate.value); store.set("rate", settings.rate);
    rateLabel.textContent = `${settings.rate}×`;
    if (recorded?.audio) recorded.audio.playbackRate = settings.rate;
  };
  test.onclick = async () => {
    player.pause();
    try { await player.engine().say("This is how your briefing will sound."); }
    catch (err) { player.status(`Voice test failed (${err.message}).`); }
  };

  let modeRow = null;
  if (recorded) {
    const modeSel = el("select", { "aria-label": "Briefing" },
      el("option", { value: "recorded" }, "Recorded this morning (MP3)"),
      el("option", { value: "live" }, "Live voice (engine below)"));
    modeSel.value = settings.mode;
    modeSel.onchange = () => {
      recorded.pause();
      player.pause();
      settings.mode = modeSel.value; store.set("mode", settings.mode);
      barRender();
    };
    const links = el("p", { class: "vp-links" },
      el("a", { href: recorded.mp3, download: "" }, "⬇ Download MP3"),
      CONFIG.podcast ? el("a", { href: CONFIG.podcast }, "🎧 Podcast feed") : null);
    modeRow = el("div", {}, el("label", {}, "Briefing", modeSel), links);
  }

  panel = el("div", { class: "voice-panel" },
    modeRow,
    el("label", {}, "Engine", engineSel),
    el("label", {}, "Voice", voiceSel),
    el("label", {}, "Speed ", rateLabel, rate),
    el("div", { class: "vp-actions" }, test, el("button", { class: "btn", onclick: () => toggleSettings() }, "Done")),
    el("p", { class: "vp-note" }, "HD voice runs entirely on this device. It keeps playing with the screen locked."));
  document.body.append(panel);
}

// --- is the front page up to date? ---------------------------------------------------

/** The date (YYYY-MM-DD) and minutes past midnight of `now` in `timeZone`. */
export function localNow(now, timeZone) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(now).map(p => [p.type, p.value]));
  return { date: `${parts.year}-${parts.month}-${parts.day}`, minutes: Number(parts.hour) * 60 + Number(parts.minute) };
}

/** The edition the front page should show at `now`: today's once `readyBy` (HH:MM) has passed, else yesterday's. */
export function expectedEdition(now, timeZone, readyBy) {
  const { date, minutes } = localNow(now, timeZone);
  const [h, m] = String(readyBy || "06:00").split(":").map(Number);
  if (minutes >= h * 60 + (m || 0)) return date;
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

function freshnessBanner() {
  const f = CONFIG.freshness;
  if (!f) return;
  const latest = CONFIG.edition?.iso || "";
  let expected;
  try { expected = expectedEdition(new Date(), f.timezone, f.ready_by); } catch { return; }
  if (latest >= expected) return;
  const text = latest
    ? `No briefing yet today: the latest is from ${CONFIG.edition.date}. The daily run may have failed.`
    : "No briefing has been published yet.";
  const banner = el("div", { class: "stale-banner", role: "status" }, "⚠️ ", text);
  if (f.runs_url) banner.append(" ", el("a", { href: f.runs_url, target: "_blank", rel: "noopener" }, "Check the daily run ↗"));
  document.querySelector("main")?.prepend(banner);
}

// --- wire up ------------------------------------------------------------------------------

function init() {
  freshnessBanner();
  const cards = document.querySelectorAll("article.story");
  if (!cards.length) return;
  document.addEventListener("click", e => {
    const btn = e.target.closest("[data-act]");
    if (!btn) return;
    const card = btn.closest("article.story");
    if (!card) return;
    e.preventDefault();
    if (btn.dataset.act === "read") openReader(card);
    if (btn.dataset.act === "listen") { recorded?.pause(); player.load([cardItem(card)], "card"); player.play(); }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeReader(); });
  buildBar();
  if (CONFIG.edition?.audio) {
    const r = new RecordedPlayer(CONFIG.edition.audio);
    r.init().then(ok => {
      if (!ok) return;
      recorded = r;
      r.onChange = barRender;
      r.onStatus = barStatus;
      barRender();
    });
  }
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
}
