import { ballPaths, entries, facingLabels, fieldText, identifier, key, mouseFields, objectLabels } from "./arena.js";

const geometryColors = {
  cells: ["#20313b", "#bedbd9"],
  walls: ["#283a50", "#5d7d9a"],
};
const markerColors = {
  mice: "#6bd9f4", enemy: "#fc8490", coins: "#f8c56d", cheese: "#f7e892",
  traps: "#7448b2", hatch: "#a65a25", teleport: "#1d708e", trapEvent: "#7448b2",
  bags: "#efad83", boots: "#236e51", belts: "#507221", armors: "#31566e", caps: "#944c6a",
};
const angles = { up: 0, right: Math.PI / 2, down: Math.PI, left: -Math.PI / 2 };
const gearShapes = {
  boots: [[-0.64, -0.75], [0.02, -0.75], [0.02, 0.02], [0.73, 0.09], [0.73, 0.62], [-0.64, 0.62]],
  belts: [[-0.8, -0.24], [0.8, -0.24], [0.8, 0.24], [-0.8, 0.24]],
  armors: [[-0.71, -0.67], [0.71, -0.67], [0.62, 0.29], [0, 0.83], [-0.62, 0.29]],
  caps: [[-0.8, 0.37], [-0.62, -0.35], [-0.28, -0.69], [0.33, -0.69], [0.64, -0.22], [0.91, 0.37]],
};
const bagFields = {
  coins: "монеты", cheese: "сыр", boots: "сапоги", belt: "пояс", armor: "броня", cap: "кепка",
};

function polygon(ctx, points) {
  ctx.beginPath();
  points.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
  ctx.closePath();
  ctx.fill();
}

function marker(ctx, { kind, data, color }) {
  const facing = data?.facing;
  const direction = typeof facing === "string" && Object.hasOwn(angles, facing) ? angles[facing] : null;
  ctx.fillStyle = color ?? markerColors[kind];
  if (kind === "mice") {
    ctx.beginPath();
    ctx.arc(0, 0, 0.75, 0, 2 * Math.PI);
    ctx.fill();
    if (direction !== null) {
      ctx.rotate(direction);
      ctx.fillStyle = "#123341";
      polygon(ctx, [[0, -0.57], [0.34, 0.26], [0, 0.12], [-0.34, 0.26]]);
    }
  } else if (kind === "enemy") {
    if (direction !== null) ctx.rotate(direction);
    polygon(ctx, [[-0.8, 0.58], [0, -0.87], [0.8, 0.58]]);
  } else if (kind === "coins") {
    ctx.lineWidth = 0.25;
    ctx.strokeStyle = ctx.fillStyle;
    ctx.beginPath();
    ctx.arc(0, 0, 0.57, 0, 2 * Math.PI);
    ctx.stroke();
  } else if (kind === "cheese") {
    polygon(ctx, [[-0.8, 0.54], [0.8, 0.54], [0.8, -0.6]]);
  } else if (kind === "traps") {
    ctx.beginPath();
    ctx.arc(0, 0, 0.76, 0, 2 * Math.PI);
    ctx.fill();
    if (direction !== null) {
      ctx.rotate(direction);
      ctx.fillStyle = "#fff";
      polygon(ctx, [[0, -0.52], [0.32, 0.28], [0, 0.11], [-0.32, 0.28]]);
    }
  } else if (kind === "bags") {
    ctx.beginPath();
    ctx.ellipse(0, 0.17, 0.68, 0.53, 0, 0, 2 * Math.PI);
    ctx.fill();
    ctx.fillRect(-0.33, -0.7, 0.66, 0.25);
  } else if (Object.hasOwn(gearShapes, kind)) {
    polygon(ctx, gearShapes[kind]);
    if (kind === "belts") {
      ctx.strokeStyle = ctx.fillStyle;
      ctx.lineWidth = 0.16;
      ctx.strokeRect(-0.25, -0.42, 0.5, 0.84);
      ctx.fillStyle = "#d4ecc0";
      ctx.fillRect(-0.15, -0.17, 0.3, 0.34);
    }
  } else if (kind === "hatch") {
    ctx.strokeStyle = ctx.fillStyle;
    ctx.lineWidth = 0.19;
    ctx.strokeRect(-0.69, -0.69, 1.38, 1.38);
    ctx.fillRect(-0.19, -0.58, 0.38, 1.16);
  } else if (kind === "teleport") {
    ctx.strokeStyle = ctx.fillStyle;
    ctx.lineWidth = 0.22;
    ctx.beginPath();
    ctx.ellipse(0, 0, 0.49, 0.78, 0, 0, 2 * Math.PI);
    ctx.stroke();
    ctx.fillRect(-0.11, -0.23, 0.22, 0.46);
  } else if (kind === "trapEvent") {
    ctx.strokeStyle = ctx.fillStyle;
    ctx.lineWidth = 0.19;
    ctx.setLineDash([0.3, 0.2]);
    ctx.strokeRect(-0.67, -0.67, 1.34, 1.34);
  }
}

function tooltipDetails(object) {
  const { kind, data } = object;
  if (object.observedOn !== undefined) {
    return [
      object.turn === null ? "Событие предыдущего хода" : `Последнее срабатывание: ход ${object.turn}`,
      object.mouseId ? `Мышь: ${object.mouseId}` : "",
    ].filter(Boolean);
  }
  if (kind === "traps") {
    return [
      typeof data.facing === "string" && Object.hasOwn(facingLabels, data.facing) && facingLabels[data.facing],
    ].filter(Boolean);
  }
  if (kind === "bags") {
    const contents = Object.entries(bagFields).filter(([field]) => Number.isSafeInteger(data[field]) && data[field] > 0)
      .map(([field, label]) => `${label} ×${data[field]}`);
    return [contents.length ? contents.join(", ") : "Содержимое скрыто"];
  }
  if (kind === "enemy") {
    const seenBy = entries(data.seenBy).map(identifier).filter(Boolean);
    return [
      identifier(data.teamId) && `Команда: ${data.teamId}`,
      Number.isFinite(data.hp) && `HP: ${data.hp}`,
      Number.isFinite(data.speed) && `Скорость: ${data.speed}`,
      seenBy.length && `Видят: ${seenBy.join(", ")}`,
    ].filter(Boolean);
  }
  if (kind === "mice") {
    return mouseFields(data).map(([label, value]) => `${label}: ${fieldText(value)}`);
  }
  return [];
}

function objectInfo(objects) {
  const fragment = document.createDocumentFragment();
  for (const object of objects) {
    const group = document.createElement("div");
    group.className = "object-info";
    const title = document.createElement("strong");
    title.textContent = [
      object.label ?? objectLabels[object.kind], object.id,
      Number.isFinite(object.amount) ? `×${object.amount}` : "",
    ].filter(Boolean).join(" ");
    if (object.color) {
      const dot = document.createElement("i");
      dot.className = "swatch mice";
      dot.style.backgroundColor = object.color;
      title.prepend(dot);
    }
    group.append(title);
    const details = tooltipDetails(object);
    if (details.length) {
      const detail = document.createElement("small");
      detail.textContent = details.join(" · ");
      group.append(detail);
    }
    fragment.append(group);
  }
  return fragment;
}

export class ArenaMap {
  constructor(canvas, tooltip, cellPanel, onMouse, onHover) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.tooltip = tooltip;
    this.cellPanel = cellPanel;
    this.onMouse = onMouse;
    this.onHover = onHover;
    this.width = 0;
    this.height = 0;
    this.geometry = new Map();
    this.groups = new Map();
    this.arrows = [];
    this.ballPaths = [];
    this.inspected = null;
    this.resetCamera();

    new ResizeObserver(() => this.resize()).observe(canvas);
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      this.zoom(event.deltaY < 0 ? 1.2 : 1 / 1.2, ...this.eventPoint(event));
    }, { passive: false });
    canvas.addEventListener("pointerdown", (event) => this.startDrag(event));
    canvas.addEventListener("pointermove", (event) => this.pointerMove(event));
    canvas.addEventListener("pointerup", (event) => this.endDrag(event));
    canvas.addEventListener("pointercancel", () => this.cancelDrag());
    canvas.addEventListener("lostpointercapture", () => this.cancelDrag());
    canvas.addEventListener("pointerleave", () => this.hideTooltip());
    canvas.addEventListener("contextmenu", (event) => {
      event.preventDefault();
      if (!this.hasData()) return;
      this.inspected = this.world(...this.eventPoint(event)).map(Math.floor);
      this.hideTooltip();
      this.renderCell();
      this.draw();
    });
    cellPanel.querySelector("button").addEventListener("click", () => {
      this.inspected = null;
      this.renderCell();
      this.draw();
    });
  }

  resize() {
    this.width = this.canvas.clientWidth;
    this.height = this.canvas.clientHeight;
    this.ratio = window.devicePixelRatio || 1;
    this.canvas.width = Math.round(this.width * this.ratio);
    this.canvas.height = Math.round(this.height * this.ratio);
    if (!this.fitted && this.hasData()) this.fit();
    else this.draw();
  }

  resetCamera() {
    this.cancelDrag();
    this.center = [0, 0];
    this.scale = 20;
    this.minimumScale = 0.5;
    this.fitted = false;
    this.hideTooltip();
  }

  camera() {
    return this.fitted ? { center: [...this.center], scale: this.scale, minimumScale: this.minimumScale } : null;
  }

  select(id) {
    this.selected = id;
    this.draw();
  }

  hasData() {
    return this.geometry.size > 0 || this.groups.size > 0;
  }

  update({ geometry, snapshot, discoveredTraps }, selected, camera, newRound) {
    this.geometry = geometry;
    this.turn = snapshot?.turnNo;
    this.selected = selected;
    this.arrows = snapshot?.arrows ?? [];
    this.ballPaths = ballPaths(geometry, snapshot?.objects.traps ?? []);
    this.groups = new Map();
    const recentEvents = (snapshot?.trapEvents ?? []).filter((event) => event.point && !event.stationary);
    for (const objects of [...Object.values(snapshot?.objects ?? {}), discoveredTraps, recentEvents]) {
      for (const object of objects) {
        const cell = key(object.point);
        if (!this.groups.has(cell)) this.groups.set(cell, { point: object.point, objects: [] });
        this.groups.get(cell).objects.push(object);
      }
    }

    if (!camera || newRound) this.resetCamera();
    if (camera) {
      this.center = [...camera.center];
      this.scale = camera.scale;
      this.minimumScale = camera.minimumScale;
      this.fitted = true;
    }
    if (newRound) this.inspected = null;
    this.renderCell();
    // Refresh a visible tooltip so disappeared objects cannot linger there either.
    if (this.hover) this.showTooltip(...this.hover);
    if (!this.fitted && this.hasData()) this.fit();
    else this.draw();
  }

  fit() {
    if (!this.hasData() || !this.width || !this.height) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const values of [this.geometry.values(), this.groups.values()]) {
      for (const { point: [x, y] } of values) {
        minX = Math.min(minX, x);
        minY = Math.min(minY, y);
        maxX = Math.max(maxX, x);
        maxY = Math.max(maxY, y);
      }
    }
    this.scale = Math.min(42, this.width / (maxX - minX + 4), this.height / (maxY - minY + 4));
    this.minimumScale = Math.min(0.5, this.scale / 3);
    this.center = [minX / 2 + maxX / 2 + 0.5, minY / 2 + maxY / 2 + 0.5];
    this.fitted = true;
    this.draw();
  }

  screen([x, y]) {
    return [
      (x - this.center[0]) * this.scale + this.width / 2,
      (y - this.center[1]) * this.scale + this.height / 2,
    ];
  }

  world(x, y) {
    return [
      this.center[0] + (x - this.width / 2) / this.scale,
      this.center[1] + (y - this.height / 2) / this.scale,
    ];
  }

  zoom(factor, x = this.width / 2, y = this.height / 2) {
    if (!this.hasData()) return;
    const before = this.world(x, y);
    this.scale = Math.max(this.minimumScale, Math.min(100, this.scale * factor));
    const after = this.world(x, y);
    this.center = this.center.map((coordinate, i) => coordinate + before[i] - after[i]);
    if (this.hover) this.showTooltip(...this.hover);
    this.draw();
  }

  eventPoint(event) {
    const rect = this.canvas.getBoundingClientRect();
    return [event.clientX - rect.left, event.clientY - rect.top];
  }

  startDrag(event) {
    if (event.button !== 0 || this.drag || !this.hasData()) return;
    this.drag = { id: event.pointerId, start: this.eventPoint(event), center: this.center, moved: false };
    this.canvas.setPointerCapture(event.pointerId);
  }

  pointerMove(event) {
    const point = this.eventPoint(event);
    if (this.drag) {
      if (event.pointerId !== this.drag.id) return;
      const offset = point.map((coordinate, i) => coordinate - this.drag.start[i]);
      this.drag.moved ||= Math.hypot(...offset) > 4;
      if (this.drag.moved) {
        this.canvas.classList.add("dragging");
        this.center = this.drag.center.map((coordinate, i) => coordinate - offset[i] / this.scale);
        this.hideTooltip();
        this.draw();
        return;
      }
    }
    this.showTooltip(...point);
  }

  endDrag(event) {
    if (event.pointerId !== this.drag?.id) return;
    if (!this.drag.moved) {
      const cell = this.world(...this.eventPoint(event)).map(Math.floor);
      const mice = this.groups.get(key(cell))?.objects.filter((object) => object.kind === "mice") ?? [];
      if (mice.length) {
        const current = mice.findIndex((mouse) => mouse.id === this.selected);
        this.onMouse(mice[(current + 1) % mice.length].id);
      }
    }
    this.cancelDrag();
  }

  cancelDrag() {
    this.drag = null;
    this.canvas.classList.remove("dragging");
  }

  hideTooltip() {
    this.hover = null;
    this.tooltip.hidden = true;
    this.onHover(null);
  }

  showTooltip(x, y) {
    if (!this.hasData()) return;
    this.hover = [x, y];
    const point = this.world(x, y).map(Math.floor);
    const cell = key(point);
    this.onHover(point);
    const objects = this.groups.get(cell)?.objects ?? [];
    const track = this.ballPathLabel(point);
    this.tooltip.hidden = !objects.length && !track;
    if (this.tooltip.hidden) return;

    this.tooltip.replaceChildren(objectInfo(objects));
    if (track) {
      const label = document.createElement("small");
      label.className = "ball-path-note";
      label.textContent = track;
      this.tooltip.prepend(label);
    }
    const left = Math.max(4, Math.min(x + 14, this.width - this.tooltip.offsetWidth - 8));
    const top = Math.max(4, Math.min(y + 14, this.height - this.tooltip.offsetHeight - 8));
    this.tooltip.style.transform = `translate(${left}px, ${top}px)`;
  }

  renderCell() {
    this.cellPanel.hidden = !this.inspected;
    if (!this.inspected) return;
    const cell = key(this.inspected);
    const geometry = this.geometry.get(cell);
    const objects = this.groups.get(cell)?.objects ?? [];
    this.cellPanel.querySelector("h3").textContent = `Клетка [${this.inspected.join(", ")}]`;
    const kind = geometry?.kind === "walls" ? "Стена" : "Проход";
    const terrain = geometry
      ? `${kind} · ${geometry.seenOn === this.turn ? "текущий обзор" : "разведана ранее"}` : "Неизвестная клетка";
    const track = this.ballPathLabel(this.inspected);
    this.cellPanel.querySelector("p").textContent = track ? `${terrain} · ${track}` : terrain;
    this.cellPanel.querySelector(".cell-objects").replaceChildren(objectInfo(objects));
  }

  draw() {
    const { ctx, width, height, scale } = this;
    if (!width || !height) return;
    ctx.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    this.drawGrid();
    const gap = scale >= 8 ? 1 : 0;
    for (const { point, kind, seenOn } of this.geometry.values()) {
      const [x, y] = this.screen(point);
      if (!this.inView(x, y)) continue;
      ctx.fillStyle = geometryColors[kind][Number(seenOn === this.turn)];
      ctx.fillRect(x, y, scale - gap, scale - gap);
    }
    this.drawBallPaths();
    this.drawArrows();
    if (this.inspected) {
      const [x, y] = this.screen(this.inspected);
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 2;
      ctx.strokeRect(x, y, Math.max(scale - 1, 3), Math.max(scale - 1, 3));
    }
    for (const { point, objects } of this.groups.values()) {
      const [x, y] = this.screen(point);
      if (this.inView(x, y)) this.drawObjects(x, y, objects);
    }
  }

  ballPathLabel(point) {
    let inCorridor = false;
    for (const track of this.ballPaths) {
      const { axis, direction, forward, backward, ahead } = track;
      if (point[1 - axis] !== track.point[1 - axis]) continue;
      const distance = (point[axis] - track.point[axis]) * direction;
      if (distance > 0 && distance <= ahead) return "По направлению шара";
      if (distance >= -backward && distance <= forward) inCorridor = true;
    }
    return inCorridor ? "Коридор шара" : "";
  }

  drawBallPaths() {
    const { ctx, scale } = this;
    const width = Math.min(20, scale * 0.55);
    for (const { point, axis, direction, forward, backward, ahead } of this.ballPaths) {
      const start = point.map((coordinate) => coordinate + 0.5);
      start[axis] -= direction * (backward + 0.5);
      const end = [...start];
      end[axis] += direction * (backward + forward + 1);
      ctx.lineWidth = width;
      ctx.strokeStyle = "rgba(162, 119, 224, 0.40)";
      ctx.beginPath();
      ctx.moveTo(...this.screen(start));
      ctx.lineTo(...this.screen(end));
      ctx.stroke();

      if (!ahead) continue;
      const origin = point.map((coordinate) => coordinate + 0.5);
      const limit = [...origin];
      limit[axis] += direction * (ahead + 0.5);
      ctx.lineWidth = width * 0.55;
      ctx.strokeStyle = "rgba(158, 69, 229, 0.88)";
      ctx.beginPath();
      ctx.moveTo(...this.screen(origin));
      ctx.lineTo(...this.screen(limit));
      ctx.stroke();
    }
  }

  drawArrows() {
    const { ctx, scale } = this;
    const groups = new Map();
    for (const arrow of this.arrows) {
      const route = [key(arrow.start), key(arrow.end)].sort().join("/");
      if (!groups.has(route)) groups.set(route, []);
      groups.get(route).push(arrow);
    }
    for (const arrows of groups.values()) {
      const lanes = arrows.length;
      arrows.forEach(({ start, end, color }, index) => {
        const [x, y] = this.screen([start[0] + 0.5, start[1] + 0.5]);
        const dx = (end[0] - start[0]) * scale;
        const dy = (end[1] - start[1]) * scale;
        const length = Math.hypot(dx, dy);
        const direction = key(start) < key(end) ? 1 : -1;
        const offset = direction * (index - (lanes - 1) / 2) * Math.min(scale / (lanes + 1), 5);
        const margin = Math.min(length * 0.24, scale * 0.48);
        const tip = length - margin;
        const head = Math.min((tip - margin) * 0.55, Math.max(4, Math.min(12, scale * 0.31)));
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(Math.atan2(dy, dx));
        ctx.translate(0, offset);
        ctx.beginPath();
        ctx.moveTo(margin, 0);
        ctx.lineTo(tip, 0);
        ctx.lineTo(tip - head, -head * 0.62);
        ctx.moveTo(tip, 0);
        ctx.lineTo(tip - head, head * 0.62);
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        const weight = Math.max(1.4, Math.min(4, scale * 0.12));
        ctx.strokeStyle = "#182238";
        ctx.lineWidth = weight + 2;
        ctx.stroke();
        ctx.strokeStyle = color;
        ctx.lineWidth = weight;
        ctx.stroke();
        ctx.restore();
      });
    }
  }

  inView(x, y) {
    const margin = Math.max(this.scale, 8);
    return x >= -margin && x <= this.width && y >= -margin && y <= this.height;
  }

  drawGrid() {
    const { ctx, scale, width, height } = this;
    const [x0, y0] = this.screen([0, 0]);
    const step = scale < 10 ? scale * Math.ceil(20 / scale) : scale;
    const gridStep = this.hasData() ? step : 24;
    ctx.strokeStyle = this.hasData() ? "#1e283b" : "#1b2436";
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = x0 % gridStep; x < width; x += gridStep) {
      const line = Math.floor(x) + 0.5;
      ctx.moveTo(line, 0);
      ctx.lineTo(line, height);
    }
    for (let y = y0 % gridStep; y < height; y += gridStep) {
      const line = Math.floor(y) + 0.5;
      ctx.moveTo(0, line);
      ctx.lineTo(width, line);
    }
    ctx.stroke();
  }

  drawObjects(x, y, objects) {
    const { ctx, scale } = this;
    const grouped = new Map();
    for (const object of objects) {
      if (!grouped.has(object.kind)) grouped.set(object.kind, []);
      grouped.get(object.kind).push(object);
    }
    const selected = grouped.get("mice")?.find((mouse) => mouse.id === this.selected);
    if (selected) {
      ctx.strokeStyle = "#a3f1ff";
      ctx.lineWidth = 2;
      ctx.strokeRect(x, y, Math.max(scale - 1, 3), Math.max(scale - 1, 3));
    }

    const markers = [...grouped.values()];
    const columns = Math.ceil(Math.sqrt(markers.length));
    const rows = Math.ceil(markers.length / columns);
    const size = Math.max(2.2, scale * 0.39 / columns);
    markers.forEach((items, i) => {
      const object = (items[0].kind === "mice" && selected) || items[0];
      const left = x + (i % columns + 0.5) * scale / columns;
      const top = y + (Math.floor(i / columns) + 0.5) * scale / rows;
      ctx.save();
      ctx.translate(left, top);
      ctx.scale(size, size);
      if (object.stationary && object.observedOn !== this.turn) ctx.globalAlpha = 0.6;
      marker(ctx, object);
      ctx.restore();

      const number = items.length > 1 ? items.length : object.amount;
      if (Number.isFinite(number) && (scale >= 20 || (object.kind === "mice" && items.length > 1))) {
        ctx.font = "bold 11px system-ui";
        ctx.lineWidth = 3;
        ctx.strokeStyle = "#152030";
        ctx.fillStyle = "#fff";
        const label = String(number);
        ctx.strokeText(label, left + size / 2, top - size / 4);
        ctx.fillText(label, left + size / 2, top - size / 4);
      }
    });
  }
}
