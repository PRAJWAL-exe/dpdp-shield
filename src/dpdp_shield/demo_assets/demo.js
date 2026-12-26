"use strict";

const presets = {
  hinglish: "Mera Aadhaar XXXX XXXX १२३४ hai.\nPAN: AAAAA0000A\nUPI ID: shield.demo@fixturebank\nWhatsApp: +91 9XXXX 12345\n\nOrder REF-2048 · ₹499",
  regional: "आधार संख्या: XXXX XXXX १२३४\nಪ್ಯಾನ್ ಸಂಖ್ಯೆ: AAAAA೦೦೦೦A\nயுபிஐ ஐடி: shield.demo [at] fixturebank\nఫోన్ నంబర్: ౯XXXX ౧౨౩౪౫\n\nOrder REF-2048 · ₹499",
  blocked: "Please check order REF-2048.\nUPI payment link: upi://pay?pa= shield.demo@fixturebank",
};

const steps = [
  {key: "receive", title: "Receive request", tag: "Incoming text", note: "The gateway receives the message as a text field."},
  {key: "normalize", title: "Normalize text", tag: "Matching copy", note: "The matching copy folds case and converts regional digits to ASCII. The original text stays available for rendering."},
  {key: "detect", title: "Detect identifiers", tag: "Original spans", note: "Each highlight comes from a detector match. Labels such as UPI ID help identify unfamiliar payment handles."},
  {key: "redact", title: "Redact matches", tag: "Sanitized text", note: "The filter replaces each matched span with a typed placeholder. Surrounding text stays in its original form."},
  {key: "dispatch", title: "Dispatch payload", tag: "Model stub", note: "The checked adapter hands this payload to the local model stub."},
];
const byId = (id) => document.getElementById(id);
const editor = byId("message");
const stageButtons = Array.from(document.querySelectorAll("[data-stage]"));
const labels = Array.from(document.querySelectorAll("#type-legend [data-type]"));
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const byteCounter = new TextEncoder();
const stackedView = window.matchMedia("(max-width: 760px)");

let source = "";
let result = null;
let index = -1;
let loading = false;
let timer = null;
let playing = false;
let requestController = null;

function status(label, state) {
  byId("trace-status-text").textContent = label;
  byId("trace-status").dataset.status = state;
}

function boundary(state, calls, message) {
  byId("boundary").dataset.state = state;
  byId("calls").textContent = calls;
  byId("call-label").textContent = calls === 1 ? "model call" : "model calls";
  byId("boundary-message").textContent = message;
}

function preContent(text) {
  const content = document.createElement("span");
  content.className = "trace-content";
  content.textContent = text;
  byId("trace-text").replaceChildren(content);
  byId("trace-text").scrollTop = 0;
  return content;
}

function mark(type, value) {
  const span = document.createElement("mark");
  span.dataset.type = type;
  span.textContent = value;
  return span;
}

function renderDetected() {
  const characters = Array.from(source);
  const content = preContent("");
  let cursor = 0;
  for (const {start, end, type} of result.spans) {
    content.append(characters.slice(cursor, start).join(""), mark(type, characters.slice(start, end).join("")));
    cursor = end;
  }
  content.append(characters.slice(cursor).join(""));
}

function renderTokens(text) {
  const content = preContent("");
  let trailing = 0;
  for (const token of text.matchAll(/\[(AADHAAR|PAN|UPI_ID|PHONE|REDACTED)\]/g)) {
    content.append(text.slice(trailing, token.index), mark(token[1], token[0]));
    trailing = token.index + token[0].length;
  }
  content.append(text.slice(trailing));
}

function lastStep() {
  if (!result) return -1;
  if (result.status === "sent") return steps.length - 1;
  return Math.max(0, steps.findIndex((step) => step.key === result.stage));
}

function syncControls() {
  byId("run").disabled = loading || !editor.value.trim();
  byId("run-label").textContent = loading ? "Checking…" : playing ? "Pause" : result && index < lastStep() ? "Resume" : result ? "Replay" : "Run pipeline";
  byId("run").querySelector(".play-icon").classList.toggle("is-paused", playing);
  byId("step").disabled = loading || !editor.value.trim();
  byId("previous").disabled = index <= 0;
  byId("next").disabled = index < 0 || index >= lastStep();
  const tracePlay = byId("trace-play");
  tracePlay.disabled = index < 0 || index >= lastStep();
  const action = playing ? "Pause trace" : "Play trace";
  tracePlay.title = action;
  tracePlay.setAttribute("aria-label", action);
  tracePlay.querySelector(".play-icon").classList.toggle("is-paused", playing);
}

function render() {
  const step = steps[index];
  const end = lastStep();
  const blocked = !!result && result.status === "blocked" && index === end;
  const dispatched = !!result && result.status === "sent" && index === end;
  stageButtons.forEach((button, position) => {
    const item = button.parentElement;
    item.dataset.stageState = position < index ? "done" : position === index ? blocked ? "blocked" : "active" : "waiting";
    button.disabled = position > end || !result;
    if (position === index) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
  const counts = result?.counts;
  for (const label of labels) {
    const value = counts && index >= 2 ? counts[label.dataset.type] ?? 0 : null;
    label.querySelector("b").textContent = value ?? "–";
    if (label.dataset.type === "REDACTED") label.hidden = !value;
  }

  const windowState = byId("trace-window");
  if (!step) {
    windowState.dataset.state = "ready";
    byId("stage-title").textContent = "Input preview";
    byId("stage-label").textContent = "Awaiting run";
    preContent(editor.value || "Enter a message to preview it here.");
    byId("trace-caption").textContent = "Run the pipeline to see how this message changes at each step.";
    status(loading ? "Checking" : "Ready", loading ? "running" : "ready");
    boundary("waiting", 0, "The local model stub receives the request after the privacy checks pass.");
  } else if (blocked) {
    windowState.dataset.state = "blocked";
    byId("stage-title").textContent = `${step.title} · Blocked`;
    byId("stage-label").textContent = `Step ${index + 1} of ${steps.length}`;
    preContent(`${result.error.code}\n\n${result.error.message}`);
    byId("trace-caption").textContent = step.key === "detect" && result.error.code === "UNSUPPORTED_CONTENT"
      ? "The payment link is incomplete. The gateway cannot safely remove its destination."
      : "The gateway stopped the flow before dispatch.";
    status("Blocked", "blocked");
    boundary("blocked", result.model_calls ?? "–", "The gateway rejected the request before the model boundary.");
  } else {
    windowState.dataset.state = step.key;
    byId("stage-title").textContent = step.title;
    byId("stage-label").textContent = step.tag;
    byId("trace-caption").textContent = step.note;
    if (step.key === "receive") preContent(source);
    if (step.key === "normalize") preContent(result.normalized);
    if (step.key === "detect") renderDetected();
    if (step.key === "redact") renderTokens(result.redacted);
    if (step.key === "dispatch") renderTokens(JSON.stringify(result.payload, null, 2));
    status(dispatched ? "Delivered" : playing ? "Playing" : `Step ${index + 1} of ${steps.length}`, dispatched || playing ? "sent" : "ready");
    boundary(dispatched ? "sent" : "waiting", dispatched ? result.model_calls : 0,
      dispatched ? "The local model stub received the sanitized payload shown above." : "The request is still inside the privacy filter in this step.");
  }
  syncControls();
}

function stopPlayback() {
  clearTimeout(timer);
  timer = null;
  playing = false;
}

function move(target, preservePlayback = false) {
  if (!result || target < 0 || target > lastStep()) return;
  if (!preservePlayback || target === lastStep()) stopPlayback();
  index = target;
  render();
}

function scheduleStep() {
  if (!playing || index >= lastStep()) return;
  timer = setTimeout(() => {
    move(index + 1, true);
    scheduleStep();
  }, reducedMotion.matches ? 850 : 1250);
}

function play() {
  if (index >= lastStep()) return;
  playing = true;
  render();
  scheduleStep();
}

function invalidate() {
  requestController?.abort();
  requestController = null;
  stopPlayback();
  loading = false;
  result = null;
  index = -1;
  byId("byte-count").textContent = `${byteCounter.encode(editor.value).length.toLocaleString()} bytes`;
  render();
}

async function requestTrace(autoplay) {
  if (!editor.value.trim() || loading) return;
  stopPlayback();
  const controller = new AbortController();
  requestController = controller;
  source = editor.value;
  index = -1;
  result = null;
  loading = true;
  render();
  if (stackedView.matches) {
    const panel = byId("trace-panel");
    panel.focus({preventScroll: true});
    panel.scrollIntoView({behavior: "instant", block: "start"});
  }
  try {
    const response = await fetch("/api/trace", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({text: source}),
      signal: controller.signal,
    });
    const received = await response.json();
    if (controller.signal.aborted) return;
    result = received.status ? received : {status: "blocked", stage: "receive", error: received.error, model_calls: 0};
    loading = false;
    index = 0;
    if (autoplay && lastStep() > 0 && !byId("pipeline").hidden) play();
    else render();
  } catch (error) {
    if (controller.signal.aborted) return;
    loading = false;
    render();
    status("Unavailable", "blocked");
    byId("trace-caption").textContent = "The demo endpoint could not be reached. Check the local demo server and try again.";
    boundary("waiting", "–", "No model dispatch could be verified.");
  } finally {
    if (requestController === controller) requestController = null;
  }
}

byId("run").addEventListener("click", () => {
  if (playing) {
    stopPlayback();
    render();
  } else if (!result || index === lastStep()) requestTrace(true);
  else play();
});
byId("step").addEventListener("click", () => {
  if (!result || index === lastStep()) requestTrace(false);
  else move(index + 1);
});
byId("previous").addEventListener("click", () => move(index - 1));
byId("next").addEventListener("click", () => move(index + 1));
byId("trace-play").addEventListener("click", () => {
  if (playing) {
    stopPlayback();
    render();
  } else play();
});
for (const button of stageButtons) button.addEventListener("click", () => move(Number(button.dataset.stage)));

const presetButtons = Array.from(document.querySelectorAll("[data-preset]"));
for (const button of presetButtons) {
  button.addEventListener("click", () => {
    for (const item of presetButtons) item.setAttribute("aria-pressed", String(item === button));
    editor.value = presets[button.dataset.preset];
    invalidate();
  });
}
editor.addEventListener("input", () => {
  for (const item of presetButtons) item.setAttribute("aria-pressed", String(editor.value === presets[item.dataset.preset]));
  invalidate();
});

// A 100-request visualization of rollout percentages, separate from the real request trace.
const rolloutNotes = {
  0: "All requests go through the verified stable gateway.",
  5: "Five sample requests go to the candidate. The other 95 stay on stable.",
  25: "A quarter of sample requests go to the candidate. The other 75 stay on stable.",
  100: "The candidate handles the entire protected workflow in this simulation.",
  blocked: "New requests are blocked before either gateway receives them.",
};
const traffic = Array.from({length: 100}, () => document.createElement("span"));
byId("traffic-grid").append(...traffic);
const weightButtons = Array.from(document.querySelectorAll("[data-weight]"));
let rolloutTimer = null;

function showWeight(weight, caption = rolloutNotes[weight]) {
  const blocked = weight === "blocked";
  traffic.forEach((cell, position) => {
    cell.dataset.route = blocked ? "blocked" : (position * 37) % 100 < weight ? "candidate" : "stable";
  });
  for (const button of weightButtons) button.setAttribute("aria-pressed", String(Number(button.dataset.weight) === weight));
  byId("stable-count").textContent = blocked ? 0 : 100 - weight;
  byId("candidate-count").textContent = blocked ? 0 : weight;
  byId("blocked-count").textContent = blocked ? 100 : 0;
  const stage = byId("rollout-stage");
  stage.textContent = blocked ? "Blocked" : weight === 0 ? "Stable" : `${weight}% candidate`;
  stage.dataset.status = blocked ? "blocked" : weight > 0 ? "sent" : "ready";
  byId("rollout-caption").textContent = caption;
}

function stopRollout() {
  clearTimeout(rolloutTimer);
  rolloutTimer = null;
  byId("rollout-play-label").textContent = "Play rollout";
  byId("play-rollout").querySelector(".play-icon").classList.remove("is-paused");
}

byId("play-rollout").addEventListener("click", () => {
  if (rolloutTimer) {
    stopRollout();
    return;
  }
  const weights = [0, 5, 25, 100];
  let position = 0;
  showWeight(weights[position]);
  byId("rollout-play-label").textContent = "Pause rollout";
  byId("play-rollout").querySelector(".play-icon").classList.add("is-paused");
  function advance() {
    showWeight(weights[++position]);
    if (position === weights.length - 1) stopRollout();
    else rolloutTimer = setTimeout(advance, 1200);
  }
  rolloutTimer = setTimeout(advance, 1200);
});
for (const button of weightButtons) button.addEventListener("click", () => {
  stopRollout();
  showWeight(Number(button.dataset.weight));
});
byId("rollback").addEventListener("click", () => {
  stopRollout();
  showWeight(0, "Rollback sends new requests back to the enforcing stable gateway.");
});
byId("block").addEventListener("click", () => {
  stopRollout();
  showWeight("blocked");
});

const views = Array.from(document.querySelectorAll("[data-view]"));
for (const button of views) button.addEventListener("click", () => {
  stopPlayback();
  stopRollout();
  render();
  for (const item of views) {
    const selected = item === button;
    item.setAttribute("aria-pressed", String(selected));
    byId(item.dataset.view).hidden = !selected;
  }
});

editor.value = presets.hinglish;
invalidate();
showWeight(0);
