export function entries(value) {
  return Array.isArray(value) ? value : [];
}

export function record(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function position(value) {
  if (Array.isArray(value) && Number.isSafeInteger(value[0]) && Number.isSafeInteger(value[1])) {
    return [value[0], value[1]];
  }
  return null;
}

export function key([x, y]) {
  return `${x},${y}`;
}

export function identifier(value) {
  if (typeof value === "string" && value.trim()) return value;
  return Number.isSafeInteger(value) ? String(value) : null;
}

export const objectLabels = {
  mice: "Своя мышь",
  enemy: "Противник",
  coins: "Монеты",
  cheese: "Сыр",
  traps: "Шар",
  bags: "Мешок",
  boots: "Сапоги",
  belts: "Пояс",
  armors: "Броня",
  caps: "Кепка",
};

export const trapEventLabels = {
  hatch: "Люк",
  teleport: "Вход в телепорт",
  ball: "Столкновение с шаром",
};

export const facingLabels = { up: "↑ Вверх", down: "↓ Вниз", left: "← Влево", right: "→ Вправо" };

const ballDirections = { up: [1, -1], down: [1, 1], left: [0, -1], right: [0, 1] };
const BALL_STEPS = 6;

function openCells(geometry, origin, axis, direction) {
  const point = [...origin];
  point[axis] += direction;
  let count = 0;
  while (geometry.get(key(point))?.kind === "cells") {
    count++;
    point[axis] += direction;
  }
  return count;
}

export function ballPaths(geometry, balls) {
  const paths = [];
  for (const { point, data } of balls) {
    const facing = data?.facing;
    if (typeof facing !== "string" || !Object.hasOwn(ballDirections, facing)) continue;
    const [axis, direction] = ballDirections[facing];
    const forward = openCells(geometry, point, axis, direction);
    const backward = openCells(geometry, point, axis, -direction);
    if (forward || backward) {
      paths.push({ point, axis, direction, forward, backward, ahead: Math.min(forward, BALL_STEPS) });
    }
  }
  return paths;
}

export function fieldText(value) {
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function equipmentText(equipment) {
  const labels = { boots: "сапоги", belt: "пояс", belts: "пояс", armor: "броня", armors: "броня", cap: "кепка", caps: "кепка" };
  if (Array.isArray(equipment)) {
    return equipment.map((item) => typeof item === "string" && Object.hasOwn(labels, item)
      ? labels[item] : fieldText(item)).join(", ") || "Пусто";
  }
  if (record(equipment)) {
    return Object.entries(equipment).filter(([, value]) => value != null && value !== false)
      .map(([name, value]) => {
        const label = Object.hasOwn(labels, name) ? labels[name] : name;
        return value === true ? label : `${label} (${fieldText(value)})`;
      }).join(", ") || "Пусто";
  }
  return fieldText(equipment);
}

export function mouseFields({ hp, speed, pocket, equipment, facing, dashCooldown, immunityTurns }) {
  return [
    ["HP", hp], ["Скорость", speed], ["Монеты", pocket?.coins], ["Сыр", pocket?.cheese],
    ["Взгляд", typeof facing === "string" && Object.hasOwn(facingLabels, facing) ? facingLabels[facing] : facing],
    ["Экипировка", equipment == null ? null : equipmentText(equipment)],
    ["До рывка, ходов", dashCooldown], ["Иммунитет, ходов", immunityTurns],
  ].filter(([, value]) => value != null);
}

function readTrapEvent(event, turnNo) {
  const type = identifier(event?.type);
  const knownType = type !== null && Object.hasOwn(trapEventLabels, type);
  return {
    raw: event,
    type,
    label: knownType ? trapEventLabels[type] : "Срабатывание ловушки",
    kind: type === "hatch" || type === "teleport" ? type : "trapEvent",
    stationary: type === "hatch" || type === "teleport",
    point: position(event?.position),
    mouseId: identifier(event?.mouseId),
    turn: turnNo > 0 ? turnNo - 1 : null,
    observedOn: turnNo,
  };
}

export function readSnapshot(data) {
  if (!record(data) || typeof data.roundId !== "string" || !data.roundId.trim() ||
      !Number.isSafeInteger(data.turnNo) || data.turnNo < 0) {
    return null;
  }

  const objects = {};
  for (const kind of Object.keys(objectLabels)) {
    objects[kind] = [];
    for (const item of entries(data[kind])) {
      const isMouse = kind === "mice" || kind === "enemy";
      // Keep accepting the explicit tuple, position and x/y variants from earlier snapshots.
      const point = isMouse ? position(item?.position)
        : position(item) ?? position(item?.position) ?? position([item?.x, item?.y]);
      const id = identifier(item?.id);
      if (!point || (kind === "mice" && id === null)) continue;
      const amount = Array.isArray(item) ? item[2] : item?.amount;
      objects[kind].push({ kind, point, id, amount, data: item });
    }
  }

  return {
    roundId: data.roundId,
    turnNo: data.turnNo,
    nextTurnIn: Number.isFinite(data.nextTurnIn) && data.nextTurnIn >= 0 ? data.nextTurnIn : null,
    cells: entries(data.cells).map(position).filter(Boolean),
    walls: entries(data.walls).map(position).filter(Boolean),
    objects,
    moves: entries(data.moves).filter(record),
    trapEvents: entries(data.trapEvents)
      .filter((event) => record(event) || Array.isArray(event) || typeof event === "string")
      .map((event) => readTrapEvent(event, data.turnNo)),
  };
}

const MAX_ROUNDS = 2;
const MAX_TURNS = 900;
const mouseColors = ["#55d4f4", "#9beb86", "#f7d469", "#caa7ff", "#ffae76", "#81b7ff", "#f4a9dd"];

function latestAt(revisions, turn) {
  for (let i = revisions.length - 1; i >= 0; i--) {
    if (revisions[i].turn <= turn) return revisions[i].value;
  }
  return null;
}

function addRevision(revisions, revision, oldestTurn) {
  revisions.push(revision);
  while (revisions.length > 1 && revisions[1].turn <= oldestTurn) revisions.shift();
}

function lastMovement(previous, snapshot) {
  if (!previous || previous.turnNo + 1 !== snapshot.turnNo) return [];
  const positions = new Map(snapshot.moves.map((move) => [identifier(move.mouseId), position(move.position)]));
  for (const mouse of snapshot.objects.mice) positions.set(mouse.id, mouse.point);
  return previous.objects.mice.flatMap(({ id, point, color }) => {
    const end = positions.get(id);
    return end && key(point) !== key(end) ? [{ start: point, end, color }] : [];
  });
}

class RoundHistory {
  constructor(id) {
    this.id = id;
    this.frames = [];
    this.cells = new Map();
    this.traps = new Map();
    this.colors = new Map();
  }

  add({ cells, walls, ...snapshot }) {
    const previous = this.frames.at(-1);
    if (this.frames.length === MAX_TURNS) this.frames.shift();
    const { turnNo } = snapshot;
    const oldestTurn = this.frames[0]?.turnNo ?? turnNo;
    const visible = new Uint32Array(cells.length + walls.length);
    let offset = 0;
    // Keep a single record per cell and store only changes to its kind. Frames
    // carry compact indices of cells seen on that turn.
    for (const [kind, points] of [["cells", cells], ["walls", walls]]) {
      for (const point of points) {
        const cell = key(point);
        if (!this.cells.has(cell)) {
          this.cells.set(cell, { point, index: this.cells.size, kinds: [] });
        }
        const { index, kinds } = this.cells.get(cell);
        if (kinds.at(-1)?.value !== kind) addRevision(kinds, { turn: turnNo, value: kind }, oldestTurn);
        visible[offset++] = index;
      }
    }

    for (const event of snapshot.trapEvents) {
      if (!event.stationary || !event.point) continue;
      const cell = `${event.kind}:${key(event.point)}`;
      if (!this.traps.has(cell)) this.traps.set(cell, []);
      addRevision(this.traps.get(cell), { turn: turnNo, value: event }, oldestTurn);
    }

    const used = new Set(snapshot.objects.mice.map(({ id }) => this.colors.get(id)));
    for (const mouse of snapshot.objects.mice) {
      if (!this.colors.has(mouse.id)) {
        const color = mouseColors.find((item) => !used.has(item)) ?? `hsl(${(this.colors.size * 137.5) % 360} 80% 75%)`;
        this.colors.set(mouse.id, color);
      }
      mouse.color = this.colors.get(mouse.id);
      used.add(mouse.color);
    }

    this.frames.push({
      ...snapshot,
      visible,
      camera: previous?.camera ?? null,
      missed: previous ? turnNo - previous.turnNo - 1 : 0,
      arrows: lastMovement(previous, snapshot),
    });
  }

  view(frame) {
    const geometry = new Map();
    const visible = new Set(frame.visible);
    for (const [cell, { point, index, kinds }] of this.cells) {
      const kind = latestAt(kinds, frame.turnNo);
      if (kind) geometry.set(cell, { point, kind, seenOn: visible.has(index) ? frame.turnNo : null });
    }
    const discoveredTraps = [...this.traps.values()].map((events) => latestAt(events, frame.turnNo)).filter(Boolean);
    return { snapshot: frame, geometry, discoveredTraps };
  }
}

export class Arena {
  rounds = [];

  get latest() {
    return this.rounds.at(-1)?.frames.at(-1) ?? null;
  }

  reset() {
    this.rounds = [];
  }

  round(id) {
    return this.rounds.find((round) => round.id === id);
  }

  locate(frame) {
    const round = this.round(frame?.roundId);
    return { round, index: round?.frames.indexOf(frame) ?? -1 };
  }

  step(frame, offset) {
    const { round, index } = this.locate(frame);
    if (index < 0) return null;
    const next = round.frames[index + offset];
    if (next) return next;
    const adjacent = this.rounds[this.rounds.indexOf(round) + offset];
    return adjacent?.frames.at(offset < 0 ? -1 : 0) ?? null;
  }

  view(frame) {
    return this.round(frame?.roundId)?.view(frame) ?? { snapshot: null, geometry: new Map(), discoveredTraps: [] };
  }

  update(snapshot) {
    const previous = this.latest;
    const newRound = previous?.roundId !== snapshot.roundId;
    if (newRound) {
      if (this.round(snapshot.roundId)) return "older";
      if (this.rounds.length === MAX_ROUNDS) this.rounds.shift();
      this.rounds.push(new RoundHistory(snapshot.roundId));
    } else if (snapshot.turnNo <= previous.turnNo) {
      return snapshot.turnNo === previous.turnNo ? "repeat" : "older";
    }
    this.rounds.at(-1).add(snapshot);
    return newRound ? "round" : "turn";
  }
}
