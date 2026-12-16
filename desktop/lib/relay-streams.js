"use strict";

const BOX = "";

// [""] = a Box (one bare stream); [cell ids] = Cell mode; null = could not tell yet, ask again later.
function streamPlan(status, body) {
  if (status === 404) return [BOX];
  if (status < 200 || status >= 300 || !body || typeof body !== "object") return null;
  if (!Array.isArray(body.cells)) return [BOX];
  const accounts = Array.isArray(body.accounts) ? body.accounts : [];
  return [...new Set(accounts.map((a) => a && a.cell).filter((c) => typeof c === "string" && c))].sort();
}

function streamPath(cell) {
  return cell === BOX ? "/events?scope=all" : `/events?scope=all&cell=${encodeURIComponent(cell)}`;
}

class RelayStreams {
  constructor({ readCells, makeClient, log = () => {}, replanMs = 15 * 60000, retryMs = 30000, setTimer = setTimeout, clearTimer = clearTimeout }) {
    this.readCells = readCells;
    this.makeClient = makeClient;
    this.log = log;
    this.replanMs = replanMs;
    this.retryMs = retryMs;
    this.setTimer = setTimer;
    this.clearTimer = clearTimer;
    this.clients = new Map();
    this.actor = undefined;
    this.running = false;
    this.gen = 0;
    this.timer = null;
  }

  keys() {
    return [...this.clients.keys()];
  }

  restart() {
    this.stop();
    this.running = true;
    return this.replan();
  }

  stop() {
    this.running = false;
    this.actor = undefined;
    this.gen++;
    this.clearTimer(this.timer);
    this.timer = null;
    for (const c of this.clients.values()) c.stop();
    this.clients.clear();
  }

  kick() {
    for (const c of this.clients.values()) c.kick();
    if (this.running) return this.replan();
  }

  async replan() {
    const gen = ++this.gen;
    this.clearTimer(this.timer);
    this.timer = null;
    let status = 0;
    let plan = null;
    let actor = null;
    try {
      const resp = await this.readCells();
      status = resp && resp.status;
      const body = resp && resp.body;
      plan = streamPlan(status, body);
      if (body && typeof body.actor === "string" && body.actor) actor = body.actor;
    } catch (err) {
      this.log(`[relay-streams] cell map read failed: ${err && err.message}`);
    }
    if (!this.running || gen !== this.gen) return;
    if (status === 401 || status === 403) {
      for (const c of this.clients.values()) c.stop();
      this.clients.clear();
      this.actor = undefined;
    } else if (plan) {
      this.apply(plan, actor);
    }
    this.timer = this.setTimer(() => this.replan(), plan ? this.replanMs : this.retryMs);
  }

  apply(plan, actor = null) {
    if (this.actor !== undefined && actor !== null && this.actor !== actor) {
      for (const c of this.clients.values()) c.stop();
      this.clients.clear();
    }
    if (actor !== null) this.actor = actor;
    const want = new Set(plan);
    for (const [key, c] of this.clients) {
      if (!want.has(key)) {
        c.stop();
        this.clients.delete(key);
      }
    }
    for (const key of plan) {
      if (this.clients.has(key)) continue;
      const c = this.makeClient(streamPath(key));
      this.clients.set(key, c);
      c.start();
    }
  }
}

module.exports = { RelayStreams, streamPlan, streamPath };
