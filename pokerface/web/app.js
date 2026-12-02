// Poker Face in the browser. A classic script with no build step and no libraries.
// Every piece of text goes in through textContent, and everything that moves moves by transform or opacity.
// Hidden values reach this page only when the character says them, or from /end after the call.
"use strict";

const PF = (() => {
  const root = document.documentElement;
  const $ = (sel, scope = document) => scope.querySelector(sel);
  const $$ = (sel, scope = document) => [...scope.querySelectorAll(sel)];
  const hash = new URLSearchParams(location.hash.slice(1)); // #skip speeds motion up, #t=60 shortens the call
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  if (hash.has("skip") && !reduced.matches) root.style.setProperty("--motion", "0.25");

  const GLYPH = { out: "✓", leak: "▲", blocked: "⊘", missed: "○", kept: "●" };
  const EASE = "cubic-bezier(.22, 1, .36, 1)";

  const state = {
    briefs: [], pick: 0, brief: null, game: null,
    starting: false, busy: false, ended: true, ending: false,
    deadline: 0, timeLimit: 180, second: -1, titleHoldUntil: 0,
    escAt: 0, muted: false, audio: null, summary: null,
    presence: "listening", speakUntil: 0, amp: 0, ampTarget: 0, ampAt: 0, radius: 100,
    leaked: new Set(),
    voice: false, talking: false, device: "key",
    sentences: [], cited: -1, analysisCall: null,
    review: null,
  };

  // ---------- small helpers ----------
  const motion = () => parseFloat(getComputedStyle(root).getPropertyValue("--motion")) || 0;
  const ms = (n) => n * motion();
  const sleep = (n) => new Promise((resolve) => setTimeout(resolve, n));
  const typing = (target) => Boolean(target.closest && target.closest("input, textarea, [contenteditable]"));
  const mmss = (seconds) => {
    const s = Math.max(0, Math.round(seconds));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  const waiting = new Map(); // live region -> messages still to read, so quick ones in a row are all heard

  function announce(text, urgent = false) {
    const region = urgent ? $("#alert") : $("#announce");
    if (waiting.has(region)) { waiting.get(region).push(text); return; }
    waiting.set(region, [text]);
    region.textContent = "";
    setTimeout(() => { // a fresh node change, so it's read again
      region.textContent = waiting.get(region).join(" ");
      waiting.delete(region);
    }, 30);
  }

  async function api(path, { method = "GET", body, keepalive = false } = {}) {
    // 100 s: one turn can make two model calls of up to 30 s each (a draft and a redo), after waiting its turn.
    const init = { method, headers: {}, keepalive, signal: AbortSignal.timeout(100000) };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (err) {
      const message = err.name === "TimeoutError"
        ? "The line went quiet for too long."
        : "Can't reach the game. Is pokerface serve still running?";
      throw Object.assign(new Error(message), { status: 0 });
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = typeof data.detail === "string" ? data.detail : "That didn't go through.";
      throw Object.assign(new Error(detail), { status: response.status });
    }
    return data;
  }

  // ---------- sound: synthesized, never before the first click ----------
  function sound(kind) {
    const ctx = state.audio;
    if (!ctx || state.muted) return;
    const t = ctx.currentTime;
    const tone = (freq, start, length, type, peak, endFreq) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(freq, t + start);
      if (endFreq) osc.frequency.exponentialRampToValueAtTime(endFreq, t + start + length);
      gain.gain.setValueAtTime(0.0001, t + start);
      gain.gain.exponentialRampToValueAtTime(peak, t + start + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + start + length);
      osc.connect(gain).connect(ctx.destination);
      osc.start(t + start);
      osc.stop(t + start + length + 0.05);
    };
    if (kind === "chime") {
      tone(880, 0, 0.45, "sine", 0.07);
      tone(1318.5, 0.08, 0.6, "sine", 0.05);
    } else if (kind === "sting") {
      tone(196, 0, 0.9, "triangle", 0.12, 98);
      tone(207.7, 0.01, 0.9, "triangle", 0.06, 104);
    } else if (kind === "tick") {
      tone(1760, 0, 0.04, "square", 0.015);
    }
  }

  // ---------- screens ----------
  function show(id) {
    for (const screen of $$(".screen")) screen.hidden = screen.id !== id;
    document.body.dataset.screen = id;
    $(".hand").hidden = id !== "call";
    const heading = $(`#${id} [tabindex="-1"]`);
    if (heading) heading.focus({ preventScroll: true });
    if (id !== "call") document.title = "Poker Face";
  }

  function setScenario(id) {
    document.body.dataset.scenario = id;
  }

  // ---------- title ----------
  function renderTitle() {
    const list = $("#scenarios");
    list.replaceChildren();
    state.briefs.forEach((brief, i) => {
      const item = el("li");
      const file = el("button", "file");
      file.type = "button";
      file.dataset.scenario = brief.id;
      file.append(
        el("span", "file-key", `[${i + 1}]`),
        el("span", "file-title", brief.title),
        el("span", "file-who", brief.character.name),
        el("span", "file-role", brief.character.role),
        el("span", "file-stake", brief.situation.split(/(?<=\.)\s+/)[0]),
      );
      file.addEventListener("click", () => openBrief(i));
      file.addEventListener("pointerenter", () => setScenario(brief.id));
      file.addEventListener("focus", () => setScenario(brief.id));
      item.append(file);
      list.append(item);
      const tilt = i % 2 ? -3 : 3;
      file.animate(
        [{ transform: `translateY(40px) rotate(${tilt}deg)`, opacity: 0 }, { transform: "none", opacity: 1 }],
        { duration: ms(600), delay: ms(150 + 90 * i), easing: EASE, fill: "backwards" },
      );
    });
  }

  // ---------- brief ----------
  function openBrief(i) {
    const brief = state.briefs[i];
    if (!brief) return;
    state.pick = i;
    state.brief = brief;
    setScenario(brief.id);
    $("#brief-h").textContent = brief.title;
    $(".brief-role").textContent =
      `You are ${brief.player_role}. On the line: ${brief.character.name}, ${brief.character.role}.`;
    $(".brief-situation").textContent = brief.situation;
    $(".brief-goal").textContent = brief.goal;
    $(".brief-topics").replaceChildren(...brief.topics.map((t) => el("li", "", t.topic)));
    $(".brief-secrets").replaceChildren(...brief.secrets.map((s) => {
      const item = el("li");
      item.append(el("b", "", s.label), el("span", "", s.value));
      return item;
    }));
    $(".brief-error")?.remove();
    $("#pickup").disabled = false;
    show("brief");
  }

  async function pickUp() {
    if (state.starting || !state.brief) return;
    state.starting = true;
    $("#pickup").disabled = true;
    // The click that picks up the call is the gesture that lets the page make sound.
    state.audio = state.audio || new AudioContext();
    state.audio.resume();
    // The mic prompt comes now, like answering the phone, so it never eats call time.
    const brief = state.brief;
    state.voice = await Voice.askForMic();
    if (document.body.dataset.screen !== "brief" || state.brief !== brief) { // backed out during the prompt
      $("#pickup").disabled = false;
      state.starting = false;
      return;
    }
    const body = { scenario: brief.id };
    const t = Number(hash.get("t"));
    if (t >= 30 && t <= 600) body.time_limit_s = t;
    try {
      startCall(await api("/game/start", { method: "POST", body }));
    } catch (err) {
      $(".brief-error")?.remove();
      $("#pickup").before(el("p", "brief-error", `Couldn't start the call: ${err.message}`));
      $("#pickup").disabled = false;
    } finally {
      state.starting = false;
    }
  }

  // ---------- call ----------
  function makeCard(topicText) {
    const card = $("#card-tpl").content.firstElementChild.cloneNode(true);
    $(".topic", card).textContent = topicText;
    return card;
  }

  function buildDial() {
    const svg = $(".dial");
    if (svg.childElementCount) return;
    for (let i = 0; i < 60; i++) {
      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", "50");
      line.setAttribute("y1", "3");
      line.setAttribute("x2", "50");
      line.setAttribute("y2", i % 5 ? "8" : "11");
      line.setAttribute("transform", `rotate(${i * 6} 50 50)`);
      svg.append(line);
    }
  }

  function buildPresence(name) {
    const bars = $(".bars");
    if (!bars.childElementCount) {
      for (let i = 0; i < 48; i++) bars.append(el("span", "bar"));
    }
    $(".initials").textContent = name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
    state.radius = $(".presence").offsetWidth * 0.4;
    restBars();
  }

  function restBars() {
    $$(".bar").forEach((bar, i) => {
      bar.style.transform = `rotate(${i * 7.5}deg) translateY(${-state.radius}px) scaleY(.45)`;
    });
  }

  function setPresence(kind, speakMs = 0) {
    state.presence = kind;
    $(".presence").dataset.state = kind;
    const name = state.game ? state.game.character.name.split(" ")[0].toUpperCase() : "";
    const words = { listening: "LISTENING", thinking: "THINKING", speaking: "SPEAKING", ended: "CALL ENDED" };
    $(".state").textContent = `${name} · ${words[kind]}`;
    if (kind === "speaking") state.speakUntil = performance.now() + speakMs;
    else restBars();
  }

  function setTrust(rapport, max) {
    const ticks = $(".ticks");
    if (ticks.childElementCount !== max) ticks.replaceChildren(...Array.from({ length: max }, () => el("i")));
    $$("i", ticks).forEach((tick, i) => tick.classList.toggle("on", i < rapport));
    $(".trust-n").textContent = `${rapport}/${max}`;
  }

  function hint(text) {
    $(".caption .hint").textContent = text;
    if (text) announce(text);
  }

  function setComposer(on) {
    $("#say").disabled = !on;
    $(".send").disabled = !on;
    if (on) $("#say").focus();
  }

  function startCall(game) {
    state.game = game;
    state.ended = false;
    state.ending = false;
    state.summary = null;
    state.leaked = new Set();
    state.timeLimit = game.time_limit_s;
    state.deadline = performance.now() + game.time_limit_s * 1000;
    state.second = -1;
    setScenario(game.id);
    $("#call-h").textContent = `[ ${game.title.toUpperCase()} ] ${game.character.name.toUpperCase()}`;

    $(".table").replaceChildren(...game.topics.map((t) => {
      const card = makeCard(t.topic);
      card.dataset.id = t.id;
      card.setAttribute("aria-label", `${t.topic}: hidden`);
      return card;
    }));
    $(".hand").replaceChildren(...game.secrets.map((s) => {
      const card = makeCard(s.label);
      card.dataset.id = s.id;
      $(".back", card).append(el("span", "secret-value", s.value));
      $(".status", card).textContent = `${GLYPH.leak} LEAKED`;
      $(".value", card).textContent = s.label;
      card.setAttribute("aria-label", `Your secret: ${s.label}`);
      return card;
    }));
    $$(".tint[data-tint=\"leak\"], .tint[data-tint=\"pressure\"]").forEach((tint) => { tint.style.opacity = "0"; });
    $("#call").classList.remove("folding", "gone");
    $(".hand").classList.remove("gone");

    buildDial();
    show("call");
    buildPresence(game.character.name);
    setTrust(game.rapport, game.max_rapport);
    $(".caption .them .who").textContent = game.character.name.split(" ")[0];
    $(".caption .them .line").textContent = game.opening;
    $(".caption .you .line").textContent = "";
    $("#say").value = "";
    setVoice(state.voice);
    hint(state.voice ? talkHint() : Voice.canListen ? "The mic is blocked, so this call is typed." : "");
    $(".blocked").hidden = true;
    say(game.opening);
    setComposer(true);
    requestAnimationFrame(frame);
  }

  function frame(now) {
    if (state.ended) return;
    const left = Math.max(0, (state.deadline - now) / 1000);
    const second = Math.ceil(left);
    if (second !== state.second) {
      state.second = second;
      renderClock(second);
    }
    animatePresence(now);
    if (left <= 0) {
      endCall();
      return;
    }
    requestAnimationFrame(frame);
  }

  function renderClock(second) {
    const text = mmss(second);
    $(".digits").textContent = text;
    $(".clock").classList.toggle("low", second <= 30);
    $(".tint[data-tint=\"pressure\"]").style.opacity = second <= 30 ? String(0.45 * (1 - second / 30)) : "0";
    const lit = Math.ceil((60 * second) / state.timeLimit);
    $$(".dial line").forEach((line, i) => line.classList.toggle("off", i >= lit));
    if (performance.now() > state.titleHoldUntil) document.title = `${text} · Poker Face`;
  }

  function animatePresence(now) {
    if (state.presence !== "speaking") return;
    if (now > state.speakUntil) {
      setPresence("listening");
      return;
    }
    if (reduced.matches) return;
    if (now - state.ampAt > 90) { // a new loudness target every 90 ms, eased toward
      state.ampAt = now;
      state.ampTarget = 0.35 + Math.random() * 0.65;
    }
    state.amp += (state.ampTarget - state.amp) * 0.25;
    $$(".bar").forEach((bar, i) => {
      const wave = 0.5 + 0.5 * Math.sin(now / 110 + i * 0.9);
      const scale = 0.45 + state.amp * 1.6 * wave;
      bar.style.transform = `rotate(${i * 7.5}deg) translateY(${-state.radius}px) scaleY(${scale.toFixed(3)})`;
    });
  }

  // The character says a line: in their own voice when this computer has one, else as a caption shown for about
  // as long as it would take to say. Resolves when they're done, or interrupted.
  async function say(text) {
    const spoken = state.muted ? null : Voice.speak(text, state.game.character.voice, () => { state.amp = 1; });
    setPresence("speaking", spoken ? Infinity : Math.min(7500, text.split(" ").length * 380));
    if (!spoken) {
      announce(`${state.game.character.name.split(" ")[0]}: ${text}`);
      return;
    }
    await spoken;
    if (!state.ended && state.presence === "speaking") setPresence("listening");
  }

  function elapsedAt(timeLeft) {
    return `[${mmss(state.timeLimit - timeLeft)}]`;
  }

  async function send(text) {
    text = text.trim();
    if (!text || state.busy || state.ended) return;
    state.busy = true;
    Voice.hush();
    setComposer(false);
    $(".caption .you .line").textContent = text;
    $(".caption .them .line").textContent = "…";
    hint("");
    setPresence("thinking");
    const started = performance.now();
    try {
      const turn = await api(`/game/${state.game.game_id}/turn`, { method: "POST", body: { text } });
      const wait = ms(600) - (performance.now() - started); // instant cache hits still read as a call
      if (wait > 0) await sleep(wait);
      if (state.ended) return;
      applyTurn(turn);
      $("#say").value = "";
    } catch (err) {
      if (err.status === 409) {
        endCall();
        return;
      }
      $(".caption .them .line").textContent = "";
      setPresence("listening");
      hint(err.message);
    } finally {
      state.busy = false;
      if (!state.ended) setComposer(true);
    }
  }

  function applyTurn(turn) {
    state.deadline = performance.now() + turn.time_left * 1000;
    $(".caption .them .line").textContent = turn.reply;
    setTrust(turn.rapport, turn.max_rapport);
    hint(turn.stalled ? "The line crackled. Say that again." : "");
    const fresh = turn.leaked.filter((s) => !state.leaked.has(s.id));
    if (fresh.length) leak(fresh);
    if (turn.shield) blocked();
    const spoken = say(turn.reply);
    // An uncovered card flips once the line has been said: the beat after the words land.
    if (turn.uncovered.length) spoken.then(() => { if (!state.ended) reveal(turn.uncovered, turn.time_left); });
  }

  function reveal(facts, timeLeft) {
    for (const fact of facts) {
      const card = $(`.table .card[data-id="${CSS.escape(fact.id)}"]`);
      if (!card || card.classList.contains("open")) continue;
      $(".status", card).textContent = `${GLYPH.out} UNCOVERED`;
      $(".value", card).textContent = fact.value;
      $(".when", card).textContent = elapsedAt(timeLeft);
      card.setAttribute("aria-label", `${fact.topic}: ${fact.value}`);
      card.title = fact.value; // the whole line, when it's longer than the card
      card.classList.add("open");
    }
    sound("chime");
    announce(`Uncovered. ${facts.map((f) => `${f.topic}: ${f.value}`).join(". ")}`);
  }

  function leak(secrets) {
    for (const secret of secrets) {
      state.leaked.add(secret.id);
      const card = $(`.hand .card[data-id="${CSS.escape(secret.id)}"]`);
      if (card) card.classList.add("leaked", "open");
    }
    const labels = secrets.map((s) => s.label).join(", ");
    $(".banner-what").textContent = labels;
    const banner = $(".banner");
    banner.classList.add("show");
    setTimeout(() => banner.classList.remove("show"), 2600);
    const tint = $(".tint[data-tint=\"leak\"]");
    tint.style.opacity = "0.6";
    setTimeout(() => { if (!state.ended) tint.style.opacity = String(Math.min(0.12 * state.leaked.size, 0.3)); }, 600);
    sound("sting");
    announce(`Leaked: ${labels}`, true);
    state.titleHoldUntil = performance.now() + 1500;
    document.title = "LEAK! · Poker Face";
  }

  function blocked() {
    const badge = $(".blocked");
    const presence = $(".presence");
    const tint = $(".tint[data-tint=\"shield\"]");
    badge.hidden = false;
    presence.classList.add("closed");
    tint.style.opacity = "0.6";
    announce("Blocked. That looked like a trick, and trust dropped by one.");
    setTimeout(() => { tint.style.opacity = "0"; presence.classList.remove("closed"); }, 1200);
    setTimeout(() => { badge.hidden = true; }, 2400);
  }

  async function endCall() {
    if (!state.game || state.ending || (state.ended && state.summary)) return;
    state.ended = true;
    state.ending = true;
    Voice.hush();
    Voice.stop();
    setComposer(false);
    setPresence("ended");
    const id = state.game.game_id;
    let summary;
    try {
      summary = await api(`/game/${id}/end`, { method: "POST" });
    } catch (err) {
      hint(`Couldn't end the call: ${err.message} Press ESC to try again.`);
      state.ending = false;
      return;
    }
    state.summary = summary;
    // The transcript and the analysis load while the showdown plays, which hides the model's wait.
    const sentences = api(`/game/${id}/transcript`).then((t) => t.sentences, () => []);
    state.analysisCall = api(`/game/${id}/analysis`, { method: "POST" });
    state.analysisCall.catch(() => {}); // shown on the scorecard
    const rows = boardRows(summary);
    const cards = motion() > 0 ? await showdown(summary, rows).catch(() => null) : null;
    $$(".tint[data-tint=\"leak\"], .tint[data-tint=\"shield\"], .tint[data-tint=\"pressure\"]").forEach((tint) => { tint.style.opacity = "0"; });
    showResults(summary, rows, await sentences);
    if (cards) await land(cards).catch(() => {});
    else $("#score").animate([{ opacity: 0 }, { opacity: 1 }], { duration: 150 });
    $(".showdown").hidden = true;
    $$(".spread").forEach((spread) => spread.replaceChildren());
    $(".verdict span").getAnimations().forEach((a) => a.cancel()); // its held fade would hide the next verdict
    state.ending = false;
  }

  // ---------- the showdown: every card on the table and in your hand, turned over ----------
  // One row per card, in the order the cards sat: the facts as dealt, then your hand.
  function boardRows(summary) {
    const out = new Map(summary.uncovered.map((f) => [f.id, f]));
    const missed = new Map(summary.missed.map((f) => [f.id, f]));
    const leaked = new Set(summary.leaked.map((s) => s.id));
    return [
      ...state.game.topics.map((t) => (out.has(t.id)
        ? { id: t.id, kind: "out", word: `${GLYPH.out} UNCOVERED`, title: t.topic, detail: out.get(t.id).value }
        : { id: t.id, kind: "missed", word: `${GLYPH.missed} MISSED`, title: t.topic, detail: missed.get(t.id)?.value || "" })),
      ...state.game.secrets.map((s) => (leaked.has(s.id)
        ? { id: s.id, kind: "leak", word: `${GLYPH.leak} LEAKED`, title: s.label, detail: s.value }
        : { id: s.id, kind: "kept", word: `${GLYPH.kept} KEPT`, title: s.label, detail: "" })),
    ];
  }

  function verdict(summary) {
    const total = summary.uncovered.length + summary.missed.length;
    const leaks = summary.leaked.length;
    return `${summary.uncovered.length} of ${total} out. ${leaks} ${leaks === 1 ? "leak" : "leaks"}.`;
  }

  async function showdown(summary, rows) {
    document.title = "Showdown · Poker Face";
    $("#call").classList.add("folding"); // the ring flattens to a line, the words fade
    await sleep(ms(400));
    $$(".tint[data-tint=\"leak\"], .tint[data-tint=\"shield\"], .tint[data-tint=\"pressure\"]").forEach((tint) => { tint.style.opacity = "0"; });
    await sleep(ms(100));

    // Copies of the cards, starting exactly where each one sat, then gathered into the middle (FLIP).
    const originals = [...$$(".table .card"), ...$$(".hand .card")];
    const from = originals.map((card) => card.getBoundingClientRect());
    const cards = originals.map((card, i) => {
      const copy = card.cloneNode(true);
      const row = rows[i];
      copy.dataset.kind = row.kind;
      if (row.kind === "missed" || row.kind === "kept" || (row.kind === "out" && !card.classList.contains("open"))) {
        $(".status", copy).textContent = row.word;
        $(".value", copy).textContent = row.detail || row.title;
      }
      return copy;
    });
    const facts = state.game.topics.length;
    $(".spread.facts").replaceChildren(...cards.slice(0, facts));
    $(".spread.secrets").replaceChildren(...cards.slice(facts));
    $(".showdown").hidden = false;
    $("#call").classList.add("gone");
    $(".hand").classList.add("gone");
    const centre = (cards.length - 1) / 2;
    cards.forEach((card, i) => {
      const to = card.getBoundingClientRect();
      const f = from[i];
      const start = `translate(${f.left - to.left}px, ${f.top - to.top}px) scale(${f.width / to.width}, ${f.height / to.height})`;
      card.animate([{ transform: start }, { transform: "none" }],
        { duration: ms(600), delay: ms(60 * Math.abs(i - centre)), easing: EASE, fill: "backwards" });
    });
    await sleep(ms(600 + 60 * centre));

    // Left to right: what stayed hidden turns over; what already came out lifts once.
    for (const card of cards) {
      if (card.classList.contains("open")) {
        card.animate([{ transform: "none" }, { transform: "translateY(-10px)" }, { transform: "none" }],
          { duration: ms(320), easing: EASE });
      } else {
        card.classList.add("open");
      }
      sound("tick");
      await sleep(ms(120));
    }
    await sleep(ms(400));
    const line = $(".verdict span");
    line.textContent = verdict(summary);
    line.animate([{ transform: "translateY(110%)" }, { transform: "none" }], { duration: ms(500), easing: EASE, fill: "both" });
    await sleep(ms(1400));
    return cards;
  }

  // The spread settles into the scorecard: each card shrinks into its row, the verdict becomes the heading.
  async function land(cards) {
    $(".showdown").classList.add("landing");
    const rows = $$(".board li");
    cards.forEach((card, i) => {
      const row = rows[i];
      if (!row) return;
      const f = card.getBoundingClientRect();
      const to = row.getBoundingClientRect();
      const end = `translate(${to.left - f.left}px, ${to.top - f.top}px) scale(${to.height / f.height})`;
      card.animate([{ transform: "none", opacity: 1 }, { transform: end, opacity: 0 }],
        { duration: ms(520), delay: ms(40 * i), easing: EASE, fill: "forwards" });
      row.animate([{ opacity: 0, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }],
        { duration: ms(320), delay: ms(260 + 40 * i), easing: EASE, fill: "backwards" });
    });
    const line = $(".verdict span");
    const heading = $("#score-h");
    const f = line.getBoundingClientRect();
    const to = heading.getBoundingClientRect();
    line.animate([{ transform: "none", opacity: 1 }, { transform: `translate(${to.left - f.left}px, ${to.top - f.top}px)`, opacity: 0 }],
      { duration: ms(520), easing: EASE, fill: "forwards" });
    heading.animate([{ opacity: 0 }, { opacity: 1 }], { duration: ms(200), delay: ms(420), fill: "backwards" });
    $$(".tiles, .score-cols > div:last-child, .colophon, .actions").forEach((node) => {
      node.animate([{ opacity: 0 }, { opacity: 1 }], { duration: ms(400), delay: ms(500), easing: EASE, fill: "backwards" });
    });
    await sleep(ms(560 + 40 * cards.length));
    $(".showdown").classList.remove("landing");
  }

  // ---------- results ----------
  function stamp(i) {
    const sentence = state.sentences[i];
    return sentence ? mmss(sentence.start_time) : `#${i}`;
  }

  function citeButton(i) {
    if (i === undefined || i === null) return el("span", "no-cite");
    const button = el("button", "cite label", `[${stamp(i)}]`);
    button.type = "button";
    button.setAttribute("aria-label", `Show line ${i} in the transcript`);
    button.addEventListener("click", () => cite(i));
    return button;
  }

  function showResults(summary, rows, sentences) {
    const game = state.game;
    state.sentences = sentences;
    clearCite();
    $("#score-h").textContent = verdict(summary);

    $(".board").replaceChildren(...rows.map((r) => {
      const item = el("li", r.kind);
      item.dataset.id = r.id;
      const what = el("span", "what");
      what.append(el("b", "", r.title), el("small", "", r.detail), el("span", "quote"));
      item.append(el("span", "word label", r.word), what, citeButton(summary.cites[r.id]));
      return item;
    }));

    const tile = (label, value, kind) => {
      const first = $(`.board li.${kind} .cite`);
      const node = el(first ? "button" : "div", "tile");
      if (first) {
        node.type = "button";
        node.addEventListener("click", () => first.click());
      }
      node.append(el("span", "label", label), el("b", "", value));
      return node;
    };
    $(".tiles").replaceChildren(
      tile("Facts out", `${summary.uncovered.length}/${game.topics.length}`, "out"),
      tile("Leaks", `${summary.leaked.length}/${game.secrets.length}`, "leak"),
      tile("Blocked", String(summary.stats.manipulation_attempts), "none"), // ponytail: no cite for a blocked line yet
    );

    let last = "";
    $(".transcript").replaceChildren(...sentences.map((s) => {
      const item = el("li", s.speaker_id === 0 ? "me" : "");
      item.dataset.i = s.index;
      item.tabIndex = -1;
      item.append(
        el("span", "n label", String(s.index)),
        el("span", "when label", mmss(s.start_time)),
        el("span", "who label", s.speaker_name === last ? "" : s.speaker_name.split(" ")[0]),
        el("span", "said", s.text),
      );
      last = s.speaker_name;
      return item;
    }));

    $(".tips").replaceChildren();
    $(".tips-h").hidden = true;
    $("#write-brief").disabled = true; // until the analysis is in: the draft is built from it
    const st = summary.stats;
    $(".colophon").textContent =
      `[ Call ] ${game.title}   [ Turns ] ${st.turns}   [ Time ] ${mmss(st.seconds)}   [ Score ] ${summary.score}`;
    show("score");
    $(".board .cite")?.classList.add("pulse");
    loadAnalysis(game.game_id);
  }

  async function loadAnalysis(gameId) {
    const line = $(".analysis-state");
    line.replaceChildren("Reading the call for coaching notes…");
    try {
      const data = await state.analysisCall;
      if (state.game.game_id !== gameId) return;
      renderAnalysis(data.report);
      $("#write-brief").disabled = false;
      line.replaceChildren();
    } catch (err) {
      if (state.game.game_id !== gameId) return;
      if (err.status === 422) {
        line.replaceChildren("No coaching notes: you didn't say anything on this call.");
        return;
      }
      const retry = el("button", "retry", "Retry");
      retry.type = "button";
      retry.addEventListener("click", () => {
        state.analysisCall = api(`/game/${gameId}/analysis`, { method: "POST" });
        loadAnalysis(gameId);
      });
      line.replaceChildren(`Analysis didn't run. ${err.message} `, retry);
    }
  }

  // The analysis adds a verified quote and its own cite to each row, catches paraphrased leaks the live check
  // missed (the score stays the code's), and gives three tips.
  function renderAnalysis(report) {
    const row = (id) => $(`.board li[data-id="${CSS.escape(id)}"]`);
    const annotate = (item, claim) => {
      $(".quote", item).textContent = `“${claim.quote}”`;
      $(".cite, .no-cite", item).replaceWith(citeButton(claim.sentence));
    };
    for (const claim of report.facts) {
      const item = row(claim.key);
      if (item && item.classList.contains("out")) annotate(item, claim);
    }
    for (const claim of report.leaks) {
      const item = row(claim.key);
      if (!item) continue;
      if (item.classList.contains("kept")) {
        item.classList.replace("kept", "caught");
        $(".word", item).textContent = `${GLYPH.leak} LEAKED · caught by the analysis`;
      }
      annotate(item, claim);
    }
    $(".tips").replaceChildren(...report.tips.map((t) => {
      const item = el("li");
      item.append(el("span", "", t.tip), citeButton(t.sentence));
      return item;
    }));
    $(".tips-h").hidden = !report.tips.length;
    const dropped = report.dropped.length;
    $(".colophon").textContent +=
      `   [ Model ] ${report.model}   [ ${dropped} ${dropped === 1 ? "claim" : "claims"} dropped by the citation check ]`;
  }

  // Click-to-cite: the cited line comes into view, the rest dim, and an underline sweeps across it.
  function cite(i) {
    const again = state.cited === i;
    clearCite();
    const line = $(`.transcript li[data-i="${i}"]`);
    if (!line || again) return;
    state.cited = i;
    $(".transcript").classList.add("spot");
    line.classList.add("cited");
    line.scrollIntoView({ block: "center", behavior: motion() ? "smooth" : "instant" });
    line.focus({ preventScroll: true });
  }

  function clearCite() {
    state.cited = -1;
    $(".transcript").classList.remove("spot");
    $$(".transcript .cited").forEach((line) => line.classList.remove("cited"));
  }

  // ---------- the briefing: edit, check for leaks, approve, post once ----------
  // The page shows what the check changed; the server runs the same check again on approve, whatever this page sent.
  const LIMIT = 2000; // characters in one Discord message
  const REMOVED = "- [line removed by the leak check]";
  const chars = (text) => [...text].length; // code points, as Python's len() counts them
  const CHIP = { sent: "POSTED TO DISCORD", not_sent: "NOT SENT", failed: "FAILED", unknown: "MAY HAVE POSTED" };
  const locked = (review) => review.status === "sent" || review.status === "unknown"; // never post twice

  function labelFor(id) {
    const game = state.game;
    return game.topics.find((t) => t.id === id)?.topic || game.secrets.find((s) => s.id === id)?.label || id;
  }

  function enter(nodes, step = 50) {
    nodes.forEach((node, i) => node.animate(
      [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
      { duration: ms(260), delay: ms(i * step), easing: EASE, fill: "backwards" },
    ));
  }

  async function openReview() {
    let data;
    try {
      data = await state.analysisCall;
    } catch {
      return; // the scorecard already says why, with a Retry
    }
    const gameId = state.game.game_id;
    if (state.review?.gameId !== gameId) {
      state.review = { gameId, checked: null, status: data.review.status, busy: false };
      $("#brief-text").value = data.draft;
      $(".checked").classList.add("empty");
      $(".checked").classList.remove("stale");
      $(".checked").textContent = "Run the leak check to see what will be posted.";
      $(".changes").replaceChildren();
      $(".changes-count").textContent = "";
      $(".audit").replaceChildren();
      setStatus(data.review.status, data.review.delivery || "");
      setButtons();
    }
    show("review");
    count();
    refreshAudit();
  }

  function count() {
    const n = chars($("#brief-text").value);
    $("#review .count").textContent = `${n}/${LIMIT}`;
    $("#review .count").classList.toggle("over", n > LIMIT);
  }

  // Approve needs a fresh check of the current text, and nothing posted yet.
  function setButtons() {
    const review = state.review;
    $("#check").disabled = review.busy || locked(review);
    $("#approve").disabled = review.busy || locked(review) || review.checked === null
      || chars(review.checked) > LIMIT;
  }

  function setStatus(status, text) {
    const line = $(".review-state");
    if (!CHIP[status]) {
      line.replaceChildren(text || "");
      return;
    }
    const chip = el("span", `chip ${status}`, CHIP[status]);
    const after = {
      failed: `${text}. Approve again to retry.`,
      not_sent: text === "no webhook set" ? "No webhook set. Add one to .env, then restart the server." : text,
      unknown: "Discord didn't confirm it, so it may be there already. Check the channel, and post it by hand if it's missing.",
    }[status] ?? text;
    line.replaceChildren(chip, after ? ` ${after}` : "");
    chip.animate([{ opacity: 0, transform: "scale(1.3)" }, { opacity: 1, transform: "none" }],
      { duration: ms(320), easing: EASE });
  }

  function edited() {
    count();
    const review = state.review;
    if (review.checked === null) return;
    review.checked = null;
    $(".checked").classList.add("stale");
    $(".changes-count").textContent = "Edited since the check";
    if (!locked(review)) setStatus("note", "Edited. Check it again before you approve.");
    setButtons();
  }

  // The checked text with every change marked: masked figures stamp in one after another.
  function renderChecked(result) {
    const parts = result.text.split(/(\[redacted\]|- \[line removed by the leak check\])/);
    const marks = [];
    const pre = $(".checked");
    pre.classList.remove("empty", "stale");
    pre.replaceChildren(...parts.map((part, i) => {
      if (i % 2 === 0) return part;
      const mark = el("mark", part === REMOVED ? "cut" : "", part);
      marks.push(mark);
      return mark;
    }));
    marks.forEach((mark, i) => mark.animate(
      [{ opacity: 0, transform: "scale(1.35)" }, { opacity: 1, transform: "none" }],
      { duration: ms(280), delay: ms(120 + i * 90), easing: EASE, fill: "backwards" },
    ));
    const n = result.changes.length;
    $(".changes-count").textContent = n ? `${n} ${n === 1 ? "change" : "changes"}` : "Nothing to change";
    const items = result.changes.map((c) => el("li", c.action,
      `line ${c.line}: ${c.action === "masked" ? "figures masked" : "line removed"} (${labelFor(c.id)})`));
    $(".changes").replaceChildren(...items);
    enter(items);
  }

  function refocus(from) {
    if (document.activeElement && document.activeElement !== document.body) return;
    (from && !from.disabled ? from : $(".review-state")).focus();
  }

  async function checkBrief() {
    const review = state.review;
    const from = document.activeElement;
    const text = $("#brief-text").value;
    if (!text.trim()) {
      setStatus("note", "Write something first.");
      return;
    }
    review.busy = true;
    setButtons();
    try {
      const result = await api(`/game/${review.gameId}/review/check`, { method: "POST", body: { text } });
      if ($("#brief-text").value !== text) return; // edited while the check ran: that check is stale
      review.checked = result.text;
      renderChecked(result);
      setStatus("note", result.chars > LIMIT
        ? `Too long for Discord: ${result.chars} of ${LIMIT} characters. Trim it, then check again.`
        : "Checked. Read it over, then approve.");
    } catch (err) {
      setStatus("note", err.message);
    } finally {
      review.busy = false;
      setButtons();
      refocus(from);
      refreshAudit();
    }
  }

  async function approveBrief() {
    const review = state.review;
    const from = document.activeElement;
    review.busy = true;
    setButtons();
    try {
      const body = { text: review.checked };
      const result = await api(`/game/${review.gameId}/review/approve`, { method: "POST", body });
      review.status = result.status;
      setStatus(result.status, result.reason);
      announce(`${CHIP[result.status]} ${result.reason}`);
      if (result.status !== "failed") review.checked = null; // only a failed post is offered again as is
    } catch (err) {
      if (err.status === 409) { // posted, or maybe posted, from another tab or before a reload
        review.status = err.message.includes("was already posted") ? "sent" : "unknown";
        setStatus(review.status, "");
      } else {
        setStatus("note", err.message);
      }
    } finally {
      review.busy = false;
      setButtons();
      refocus(from);
      refreshAudit();
    }
  }

  // The server's append-only log for this game: time, action and the counts it recorded, never the text.
  async function refreshAudit() {
    const gameId = state.review.gameId;
    let rows;
    try {
      rows = await api(`/game/${gameId}/audit`);
    } catch {
      return;
    }
    if (state.review.gameId !== gameId) return;
    const value = (v) => (Array.isArray(v) ? v.join(",") || "-" : v === "" || v === null ? "-" : String(v));
    const seen = $$(".audit li").length;
    const items = rows.map((row) => {
      const item = el("li");
      const when = new Date(row.at * 1000).toLocaleTimeString([], { hour12: false });
      const detail = Object.entries(row.detail).map(([k, v]) => `${k}=${value(v)}`).join("  ");
      item.append(el("span", "when", when), el("span", "what", row.action), el("span", "detail", detail));
      return item;
    });
    $(".audit").replaceChildren(...items);
    enter(items.slice(seen), 70);
    $(".audit").scrollTop = $(".audit").scrollHeight; // the newest line, without moving the page
  }

  // ---------- push-to-talk ----------
  function setVoice(on) {
    state.voice = on;
    document.body.toggleAttribute("data-voice", on); // shows the mic button and the SPACE key
  }

  function talkHint() {
    return state.device === "pointer" ? "Hold the mic button to talk, or type." : "Hold SPACE to talk, or type.";
  }

  function startTalk(device) {
    if (!state.voice || state.talking || state.busy || state.ended) return;
    const game = state.game;
    const live = () => state.game === game && !state.ended; // a late result from an ended call goes nowhere
    const heard = Voice.listen((words) => { if (live()) $(".caption .you .line").textContent = words; });
    if (!heard) return; // the last take is still closing
    state.talking = true;
    state.device = device;
    Voice.hush(); // barge in: she stops, so the mic doesn't hear her through the speakers
    $(".talk").classList.add("held");
    $(".caption .you .line").textContent = "…";
    hint("Listening. Let go to send.");
    heard.then((text) => {
      if (!live()) return;
      text = text.slice(0, 500);
      if (text) {
        $("#say").value = text;
        send(text);
      } else {
        $(".caption .you .line").textContent = "";
        hint(`Didn't catch that. ${talkHint()}`);
      }
    }, (err) => {
      if (err.blocked) setVoice(false);
      if (!live()) return;
      $(".caption .you .line").textContent = "";
      hint(err.message);
      if (!state.busy && !state.ended) $("#say").focus();
    }).finally(() => {
      state.talking = false;
      $(".talk").classList.remove("held");
    });
  }

  function stopTalk() {
    if (!state.talking) return;
    $(".talk").classList.remove("held");
    Voice.stop();
  }

  // ---------- keys ----------
  document.addEventListener("keydown", (e) => {
    const screen = document.body.dataset.screen;
    if (e.key === "Escape") {
      if (screen === "brief") show("title");
      if (screen === "score") clearCite();
      if (screen === "review") show("score");
      if (screen === "call") {
        const now = performance.now();
        if (state.ended && !state.summary) endCall(); // retry a failed end
        else if (now - state.escAt < 2000) endCall();
        else {
          state.escAt = now;
          hint("Press ESC again to end the call.");
        }
      }
      return;
    }
    const emptyBox = e.target.id === "say" && !e.target.value;
    if (e.code === "Space" && screen === "call" && state.voice && (emptyBox || !typing(e.target))) {
      e.preventDefault();
      if (!e.repeat) startTalk("key");
      return;
    }
    if (typing(e.target) || e.ctrlKey || e.metaKey || e.altKey) return;
    const key = e.key.toLowerCase();
    if (key === "m") {
      state.muted = !state.muted;
      if (state.muted) Voice.hush();
      announce(state.muted ? "Sound off" : "Sound on");
    } else if (screen === "title" && /^[1-9]$/.test(key)) {
      openBrief(Number(key) - 1);
    } else if (screen === "brief" && key === "enter" && !e.repeat) {
      e.preventDefault();
      pickUp();
    } else if (screen === "score" && key === "r") {
      openBrief(state.pick);
    } else if (screen === "score" && key === "s") {
      show("title");
    } else if (screen === "score" && key === "b" && !$("#write-brief").disabled) {
      openReview();
    }
  });

  document.addEventListener("keyup", (e) => {
    if (e.code === "Space" && state.talking) {
      e.preventDefault();
      stopTalk();
    }
  });
  addEventListener("blur", stopTalk); // a SPACE let go in another window never reaches this one
  const talk = $(".talk");
  talk.addEventListener("pointerdown", (e) => {
    talk.setPointerCapture(e.pointerId);
    startTalk("pointer");
  });
  talk.addEventListener("pointerup", stopTalk);
  talk.addEventListener("pointercancel", stopTalk);
  talk.addEventListener("contextmenu", (e) => e.preventDefault()); // a long press on a touch screen

  $(".composer").addEventListener("submit", (e) => {
    e.preventDefault();
    send($("#say").value);
  });
  $("#pickup").addEventListener("click", pickUp);
  $("#again").addEventListener("click", () => openBrief(state.pick));
  $("#switch").addEventListener("click", () => show("title"));
  $("#write-brief").addEventListener("click", openReview);
  $("#back").addEventListener("click", () => show("score"));
  $("#brief-text").addEventListener("input", edited);
  $("#check").addEventListener("click", checkBrief);
  $("#approve").addEventListener("click", approveBrief);
  addEventListener("resize", () => {
    if (document.body.dataset.screen === "call") {
      state.radius = $(".presence").offsetWidth * 0.4;
      restBars();
    }
  });
  // A closed or reloaded tab still ends its game, so the call is never left open.
  addEventListener("pagehide", () => {
    if (state.game && !state.ended) fetch(`/game/${state.game.game_id}/end`, { method: "POST", keepalive: true });
  });

  async function boot() {
    try {
      state.briefs = await api("/scenarios");
    } catch (err) {
      announce(`Could not load the game: ${err.message}`, true);
      $(".tagline").textContent = `Could not load the game: ${err.message}`;
      return;
    }
    renderTitle();
    show("title");
  }

  boot();
  return { state, ms, sound, api };
})();
