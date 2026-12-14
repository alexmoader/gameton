import { Arena, fieldText, identifier, mouseFields, position, readSnapshot } from "./arena.js";
import { ArenaMap } from "./map.js";

const MIN_INTERVAL = 700;
const TIMEOUT = 8000;
const TURN_MARGIN = 80;
const FALLBACK_INTERVAL = 1000;
const ERROR_INTERVAL = 3000;
const NO_ROUND_INTERVAL = 5000;
const timeFormat = new Intl.DateTimeFormat("ru-RU", { timeStyle: "medium" });
const numberFormat = new Intl.NumberFormat("ru-RU");
const byId = (id) => document.getElementById(id);
const arena = new Arena();
const form = byId("connect-form");
const tokenInput = byId("token");
const mapCard = byId("map-card");
const fullscreenButton = byId("map-fullscreen");
let windowExpanded = false;
let selected = null;
let session = null;
let timer = null;
let request = null;
let lastStart = -Infinity;
let retryNotBefore = 0;
let countdownDeadline = null;
let lastUpdate = null;
let stale = false;
let reviewFrame = null;
let shownFrame = null;
let shownCamera = null;

const map = new ArenaMap(
  byId("map"), byId("tooltip"), byId("cell-panel"), selectMouse,
  (point) => {
    byId("coordinates").textContent = point ? `x: ${point[0]} · y: ${point[1]}` : "x: — · y: —";
  },
);

function element(tag, value = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = value;
  if (className) node.className = className;
  return node;
}

function positionText(point) {
  return `[${point.join(", ")}]`;
}

function setStatus(state, label, message = "") {
  byId("status").dataset.state = state;
  if (byId("status").textContent !== label) byId("status").textContent = label;
  byId("notice").hidden = !message;
  if (byId("notice").textContent !== message) byId("notice").textContent = message;
}

function updateHeader() {
  byId("round").textContent = shownFrame?.roundId ?? "—";
  byId("turn").textContent = shownFrame?.turnNo ?? "—";
  byId("updates").hidden = !session && !arena.latest;
  byId("last-update").textContent = lastUpdate === null ? "" :
    `Обновлено в ${timeFormat.format(lastUpdate)}${stale ? " · снимок устарел" : ""}`;
  byId("gap").hidden = !shownFrame?.missed;
  byId("gap").textContent = `Ходов между полученными снимками: ${shownFrame?.missed ?? 0}`;
  refreshCountdown();
}

function refreshCountdown() {
  const remaining = reviewFrame || countdownDeadline === null ? null :
    Math.max(0, countdownDeadline - performance.now()) / 1000;
  const clock = remaining === null ? null : `${remaining.toFixed(1).replace(".", ",")} с`;
  byId("countdown").textContent = clock ?? "—";
  if (mapCard.classList.contains("is-fullscreen")) {
    const info = [reviewFrame ? "История" : byId("status").textContent];
    if (shownFrame) info.push(`Раунд ${shownFrame.roundId}`, `Ход ${shownFrame.turnNo}`);
    if (clock !== null) info.push(clock);
    if (stale && !reviewFrame) info.push("Снимок устарел");
    const label = info.join(" · ");
    const panel = byId("fullscreen-info");
    if (panel.textContent !== label) panel.textContent = label;
  }
}

function syncFullscreen() {
  const expanded = windowExpanded || document.fullscreenElement === mapCard;
  mapCard.classList.toggle("is-fullscreen", expanded);
  document.body.classList.toggle("map-fullscreen", expanded);
  for (const section of document.querySelectorAll(".topbar, .overview, .notice, .sidebar")) {
    section.inert = windowExpanded;
  }
  fullscreenButton.textContent = expanded ? "Выйти из полного экрана" : "На весь экран";
  refreshCountdown();
}

async function toggleFullscreen() {
  if (document.fullscreenElement === mapCard) {
    await document.exitFullscreen();
    return;
  }
  if (!windowExpanded && document.fullscreenEnabled && mapCard.requestFullscreen) {
    try {
      await mapCard.requestFullscreen();
      return;
    } catch {
      // Some browser views only allow filling the page area.
    }
  }
  windowExpanded = !windowExpanded;
  syncFullscreen();
  fullscreenButton.focus();
}

function renderMice() {
  const mice = shownFrame?.objects.mice ?? [];
  const list = byId("mouse-list");
  const focusId = list.contains(document.activeElement) ? document.activeElement.dataset.mouse : null;
  byId("mouse-count").hidden = !shownFrame;
  byId("mouse-count").textContent = mice.length;
  byId("no-mice").hidden = mice.length > 0;
  byId("no-mice").textContent = shownFrame ? "На арене нет своих мышей." : "Данные появятся после подключения.";
  list.replaceChildren(...mice.map((mouse) => {
    const row = element("li");
    const button = element("button", "", "mouse-row");
    button.type = "button";
    button.dataset.mouse = mouse.id;
    button.title = mouse.id;
    button.setAttribute("aria-pressed", String(mouse.id === selected));
    const dot = element("i", "", "swatch mice");
    dot.style.backgroundColor = mouse.color;
    button.append(
      dot,
      element("span", mouse.id, "mouse-id"),
      element("span", positionText(mouse.point), "mouse-position"),
    );
    row.append(button);
    if (mouse.id === focusId) requestAnimationFrame(() => {
      if (document.activeElement === document.body) button.focus({ preventScroll: true });
    });
    return row;
  }));

  const details = byId("mouse-details");
  const mouse = mice.find((item) => item.id === selected);
  details.hidden = !mouse;
  details.replaceChildren();
  if (!mouse) return;
  for (const [label, value] of [["ID", mouse.id], ["Координаты", positionText(mouse.point)], ...mouseFields(mouse.data)]) {
    details.append(element("dt", label), element("dd", fieldText(value)));
  }
}

function selectMouse(id) {
  selected = id;
  map.select(selected);
  renderMice();
}

function moveText(move) {
  const { steps, requested, reason } = move;
  const id = identifier(move.mouseId);
  const title = id === null ? "Мышь" : `Мышь ${id}`;
  const traveled = Number.isSafeInteger(steps) && steps >= 0;
  const planned = Number.isSafeInteger(requested) && requested >= 0;
  const point = position(move.position);
  const parts = [];
  if (traveled && planned) parts.push(`${title} · шаги: ${steps} из ${requested}.`);
  else if (traveled) parts.push(`${title} · пройдено шагов: ${steps}.`);
  else if (planned) parts.push(`${title} · запрошено шагов: ${requested}.`);
  else parts.push(`${title}.`);

  if (reason === "wall") parts.push("Остановилась у стены.");
  else if (reason === "invalid") parts.push("Маршрут некорректен.");
  else if (reason === "teleport") parts.push("Сработал телепорт.");
  else if (reason === "trap") parts.push("Сработала ловушка.");
  else if (reason !== undefined && reason !== null && reason !== "") parts.push(`Причина: ${fieldText(reason)}.`);
  if (point) parts.push(`Позиция после действия: ${positionText(point)}.`);
  return parts.join(" ");
}

function renderResults() {
  const { moves = [], trapEvents = [] } = shownFrame ?? {};
  byId("no-moves").hidden = moves.length > 0;
  byId("move-list").replaceChildren(...moves.map((move) => element("li", moveText(move))));
  byId("trap-events").hidden = trapEvents.length === 0;
  byId("trap-list").replaceChildren(...trapEvents.map((event) => {
    if (typeof event.raw === "string") return element("div", event.raw);
    const details = element("details");
    const parts = [event.label, event.mouseId];
    if (event.point) parts.push(positionText(event.point));
    details.append(
      element("summary", parts.filter(Boolean).join(" · ")),
      element("pre", JSON.stringify(event.raw, null, 2)),
    );
    return details;
  }));
}

function saveCamera() {
  if (!shownFrame) return;
  const camera = map.camera();
  if (!camera) return;
  // Browsing can carry another frame's viewport. Only camera edits belong to this frame.
  if (!shownFrame.camera || camera.scale !== shownCamera?.scale ||
      camera.minimumScale !== shownCamera?.minimumScale ||
      camera.center.some((coordinate, i) => coordinate !== shownCamera?.center[i])) {
    shownFrame.camera = camera;
  }
  shownCamera = camera;
}

function renderHistory() {
  byId("history").hidden = !shownFrame;
  if (!shownFrame) return;
  const { round, index } = arena.locate(shownFrame);
  const options = byId("history-round");
  if (options.length !== arena.rounds.length || arena.rounds.some(({ id }, i) => options[i].value !== id)) {
    options.replaceChildren(...arena.rounds.map(({ id }) => new Option(id, id)));
  }
  options.value = round.id;
  options.disabled = arena.rounds.length < 2;
  const slider = byId("history-slider");
  slider.max = round.frames.length - 1;
  slider.value = index;
  slider.disabled = round.frames.length < 2;
  slider.setAttribute("aria-valuetext", `Ход ${shownFrame.turnNo}`);
  byId("history-turn").textContent = `Ход ${shownFrame.turnNo}${reviewFrame ? " · история" : ""}`;
  byId("history-prev").disabled = !arena.step(shownFrame, -1);
  byId("history-next").disabled = !arena.step(shownFrame, 1);
  byId("history-live").disabled = !reviewFrame;
}

function renderSnapshot(force = false) {
  const frame = reviewFrame ?? arena.latest;
  renderFrame(frame, { force });
  renderHistory();
}

function renderFrame(frame, { force = false, restoreCamera = false } = {}) {
  if (frame === shownFrame && !force && !restoreCamera) return;
  if (!restoreCamera) saveCamera();
  const newRound = shownFrame?.roundId !== frame?.roundId;
  const carriedCamera = newRound || restoreCamera ? null : map.camera();
  shownFrame = frame;
  const view = arena.view(frame);
  if (newRound || !frame?.objects.mice.some((mouse) => mouse.id === selected)) selected = null;
  map.update(view, selected, carriedCamera ?? frame?.camera, newRound);
  shownCamera = map.camera();
  byId("map-empty").hidden = map.hasData();
  byId("map-empty-text").textContent = frame ? "В снимке нет видимых клеток и объектов" :
    session ? "Ожидаем снимок арены" : "Подключитесь, чтобы увидеть арену";
  for (const id of ["fit", "zoom-in", "zoom-out", "history-camera"]) byId(id).disabled = !map.hasData();
  byId("explored").textContent = `Разведано · ${frame ? numberFormat.format(view.geometry.size) : "—"}`;
  renderMice();
  renderResults();
}

function showTurn(frame) {
  reviewFrame = frame;
  renderSnapshot();
  updateHeader();
}

function stop(focusToken) {
  if (session) session.token = "";
  session = null;
  clearTimeout(timer);
  request?.abort();
  countdownDeadline = null;
  stale = Boolean(arena.latest);
  form.hidden = false;
  byId("disconnect").hidden = true;
  if (!arena.latest) renderSnapshot(true);
  updateHeader();
  if (focusToken) tokenInput.focus();
}

function schedule(delay) {
  clearTimeout(timer);
  if (!session || document.hidden || request) return;
  const now = performance.now();
  const earliest = Math.max(lastStart + MIN_INTERVAL, retryNotBefore, session.retryAt);
  timer = setTimeout(poll, Math.min(2147483647, Math.max(delay, earliest - now, 0)));
}

function retryAfter(response) {
  const value = response.headers.get("Retry-After");
  if (!value) return ERROR_INTERVAL;
  const delay = /^\d+$/.test(value) ? Number(value) * 1000 : Date.parse(value) - Date.now();
  return Number.isFinite(delay) ? Math.max(ERROR_INTERVAL, delay) : ERROR_INTERVAL;
}

const errors = {
  no_round: ["Нет активной игры", "Сервер не видит активного раунда для этого токена. Проверьте, что токен выдан для тренировки DatsEscape."],
  rate_limit: ["Лимит запросов", "Достигнут общий лимит токена. Опрос продолжится после паузы."],
  network: ["Ошибка связи", "Не удалось связаться с сервером. Повторим запрос автоматически."],
  timeout: ["Тайм-аут", "Сервер арены не ответил вовремя. Повторим запрос автоматически."],
  upstream: ["Ошибка сервера", "Тренировочный сервер вернул ошибку. Повторим запрос автоматически."],
  invalid_response: ["Некорректный ответ", "Не удалось прочитать состояние арены. Повторим запрос автоматически."],
  redirect: ["Перенаправление", "Тренировочный сервер перенаправил запрос. Повторим запрос автоматически."],
  busy: ["Ожидание запроса", "Локальный сервер ещё обрабатывает запрос или выдерживает интервал."],
};

function showFailure(code) {
  const [label, message] = errors[Object.hasOwn(errors, code) ? code : "upstream"];
  countdownDeadline = null;
  stale = Boolean(arena.latest);
  setStatus("warning", label, message);
  updateHeader();
}

async function poll() {
  if (!session || document.hidden || request) return;
  const now = performance.now();
  if (now < Math.max(lastStart + MIN_INTERVAL, retryNotBefore, session.retryAt)) {
    schedule(0);
    return;
  }

  const active = session;
  const controller = new AbortController();
  request = controller;
  let timedOut = false;
  const timeout = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, TIMEOUT);
  let delay = ERROR_INTERVAL;
  let failed = true;
  try {
    lastStart = performance.now();
    const response = await fetch("/api/arena", {
      headers: { "X-Auth-Token": active.token },
      cache: "no-store",
      redirect: "error",
      signal: controller.signal,
    });
    const data = await response.json().catch(() => null);
    if (session !== active) return;
    if (timedOut) {
      showFailure("timeout");
      return;
    }

    if (response.status === 401 || response.status === 403 || data?.error === "authorization") {
      stop(true);
      setStatus("error", "Токен отклонён", "Введите действующий тренировочный токен DatsEscape.");
      return;
    }
    if (!response.ok) {
      const code = response.status === 429 ? "rate_limit" : data?.error;
      if (code === "rate_limit") {
        delay = retryAfter(response);
        retryNotBefore = performance.now() + delay;
      } else if (code === "no_round") delay = NO_ROUND_INTERVAL;
      else if (code === "busy") delay = MIN_INTERVAL;
      showFailure(code);
      return;
    }

    const snapshot = readSnapshot(data);
    if (snapshot && !reviewFrame) saveCamera();
    const result = snapshot ? arena.update(snapshot) : "invalid";
    if (result === "invalid" || result === "older") {
      showFailure("invalid_response");
      return;
    }

    failed = false;
    lastUpdate = Date.now();
    stale = false;
    countdownDeadline = snapshot.nextTurnIn === null ? null : performance.now() + snapshot.nextTurnIn * 1000;
    delay = snapshot.nextTurnIn === null ? FALLBACK_INTERVAL : snapshot.nextTurnIn * 1000 + TURN_MARGIN;
    if (result !== "repeat") {
      if (reviewFrame && arena.locate(reviewFrame).index < 0) {
        reviewFrame = (arena.round(reviewFrame.roundId) ?? arena.rounds[0]).frames[0];
      }
      renderSnapshot();
    }
    setStatus("active", "Активный раунд");
    updateHeader();
  } catch {
    if (session === active) showFailure(timedOut ? "timeout" : "network");
  } finally {
    clearTimeout(timeout);
    request = null;
    if (session) {
      // A replacement session may have started while an aborted fetch was unwinding.
      if (session === active && failed) session.retryAt = performance.now() + delay;
      if (session !== active || (active.refresh && !failed)) delay = 0;
      session.refresh = false;
      schedule(delay);
    }
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (session || !tokenInput.value.trim()) return;
  session = { token: tokenInput.value.trim(), refresh: false, retryAt: 0 };
  tokenInput.value = "";
  arena.reset();
  reviewFrame = null;
  lastUpdate = null;
  countdownDeadline = null;
  stale = false;
  form.hidden = true;
  byId("disconnect").hidden = false;
  byId("disconnect").focus();
  renderSnapshot(true);
  updateHeader();
  setStatus("loading", "Загрузка арены");
  schedule(0);
});

byId("disconnect").addEventListener("click", () => {
  stop(true);
  setStatus("idle", "Отключено");
});
byId("mouse-list").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-mouse]");
  if (button) selectMouse(button.dataset.mouse);
});
byId("fit").addEventListener("click", () => map.fit());
byId("zoom-in").addEventListener("click", () => map.zoom(1.25));
byId("zoom-out").addEventListener("click", () => map.zoom(0.8));
for (const [id, offset] of [["history-prev", -1], ["history-next", 1]]) {
  byId(id).addEventListener("click", () => {
    const frame = arena.step(shownFrame, offset);
    if (frame) showTurn(frame);
  });
}
byId("history-live").addEventListener("click", () => showTurn(null));
byId("history-camera").addEventListener("click", () => renderFrame(shownFrame, { restoreCamera: true }));
byId("history-round").addEventListener("change", (event) => {
  const frame = arena.round(event.currentTarget.value)?.frames.at(-1);
  if (frame) showTurn(frame);
});
byId("history-slider").addEventListener("input", (event) => {
  const frame = arena.round(shownFrame?.roundId)?.frames[event.currentTarget.valueAsNumber];
  if (frame) showTurn(frame);
});
byId("map-wide").addEventListener("click", (event) => {
  const wide = byId("dashboard").classList.toggle("map-wide");
  event.currentTarget.setAttribute("aria-pressed", String(wide));
});
fullscreenButton.addEventListener("click", toggleFullscreen);
document.addEventListener("fullscreenchange", syncFullscreen);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && (windowExpanded || document.fullscreenElement === mapCard)) {
    toggleFullscreen();
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearTimeout(timer);
  else if (session && request) session.refresh = true;
  else if (session) schedule(0);
});
window.addEventListener("pagehide", () => {
  if (session) {
    stop(false);
    setStatus("idle", "Отключено");
  }
  tokenInput.value = "";
});
setInterval(refreshCountdown, 100);
