"""
gateway/server.py -- Nœud G : pont entre le bus TCP temps réel et le navigateur.

    python -m gateway.server                       # mode live : écoute le bus (nœuds A..E lancés à part)
    python -m gateway.server --standalone          # mode autonome : fait tourner le moteur lui-même
    python -m gateway.server --record runs/demo.jsonl

Un seul port HTTP (data/system.json : gateway_http_port, 8765) sert :
  * ws://127.0.0.1:8765/        WebSocket du front (protocole : frontend/design.md §4)
        serveur -> front : hello, snapshot (10 Hz), event (chaque message du bus), ack
        front -> serveur : inject, set_policy, pause, resume, set_speed, reset, scenario
  * http://127.0.0.1:8765/api   API REST JSON en lecture (style json-server) :
        GET /api                         index des ressources
        GET /api/<collection>            stands, flights, scenarios, jobs, nodes, task_sets...
        GET /api/<collection>/<id>       un élément ;  ?champ=valeur filtre, ?_limit=n
        GET /api/doc/<fichier>           un fichier de data/ complet (airport, system...)
        GET /api/state | metrics | hello | events | health      état LIVE
        POST /api/commands               même commande que par WebSocket -> ack

Isolation temps réel (frontend/design.md §4.4) : le thread du bus ne fait que DÉPOSER dans la boucle
asyncio (call_soon_threadsafe). Chaque client a une case « dernier snapshot » (un nouveau remplace
l'ancien non envoyé) et une file d'événements bornée qui jette les plus anciens. Un navigateur lent
ne peut donc jamais ralentir le bus.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import threading
import time
from collections import deque
from typing import Dict, List, Optional, Tuple

from common import data as data_mod
from common.config import POLICIES, default_config, system_settings
from common.messages import INJECTABLE
from common.scenarios import expand_script
from gateway import ws
from net.bus import BusNode, make_msg, origin_of

SYS = system_settings()
BIG_KEYS = ("rotations", "requests", "vehicle_slots", "busy_remaining", "table", "snapshot",
            "features", "models", "candidates")
# destinataire logique des événements du moteur en mode autonome (pour la vue réseau)
STANDALONE_DST = {"FLIGHT_DELAY": "B", "STAND_UNAVAILABLE": "E", "SAFETY_ALERT": "D",
                  "MAINTENANCE_ALERT": "B", "FLIGHT_ADDED": "E", "SECURITY_QUEUE": "B", "JOB_LATE": "D",
                  "RESOURCE_REQUEST": "D", "FLIGHT_DEPARTED": "B", "FLIGHT_MISSED": "B",
                  "RISK_UPDATED": "D", "RESOURCE_GRANTED": "E", "DISPATCH_DECISION": "A",
                  "JOB_STARTED": "B", "JOB_COMPLETED": "B", "VEHICLE_BREAKDOWN": "D"}


# --------------------------------------------------------------------------- #
#  Côté asyncio : clients et diffusion
# --------------------------------------------------------------------------- #
class Client:
    def __init__(self, writer: asyncio.StreamWriter, max_events: int) -> None:
        self.writer = writer
        self.snapshot: Optional[bytes] = None
        self.events: deque = deque(maxlen=max_events)
        self.dropped = 0
        self.wake = asyncio.Event()

    def push_event(self, payload: bytes) -> None:
        if len(self.events) == self.events.maxlen:
            self.dropped += 1
        self.events.append(payload)
        self.wake.set()

    def push_snapshot(self, payload: bytes) -> None:
        self.snapshot = payload                          # remplace l'ancien s'il n'est pas parti
        self.wake.set()


class Hub:
    def __init__(self, max_events: int, record: Optional[str]) -> None:
        self.clients: set = set()
        self.max_events = max_events
        self.hello: Optional[dict] = None
        self.last_snapshot: Optional[dict] = None
        self.last_snapshot_at = 0.0
        self.recent: deque = deque(maxlen=max_events)
        self.counts = {"snapshots": 0, "events": 0}
        self._rec = None
        self._rec_last = 0.0
        if record:
            os.makedirs(os.path.dirname(os.path.abspath(record)), exist_ok=True)
            self._rec = open(record, "w", encoding="utf-8")

    def _record(self, msg: dict, every: float = 0.0) -> None:
        if not self._rec:
            return
        now = time.time()
        if every and now - self._rec_last < every:
            return
        if every:
            self._rec_last = now
        self._rec.write(json.dumps(msg, separators=(",", ":"), ensure_ascii=False) + "\n")

    def set_hello(self, hello: dict) -> None:
        changed = self.hello is None or {k: v for k, v in hello.items() if k != "time_scale"} != \
            {k: v for k, v in self.hello.items() if k != "time_scale"}
        self.hello = hello
        if changed:
            payload = json.dumps(hello, ensure_ascii=False).encode()
            for c in self.clients:
                c.push_event(payload)
            self._record(hello)

    def snapshot(self, snap: dict) -> None:
        self.last_snapshot, self.last_snapshot_at = snap, time.time()
        self.counts["snapshots"] += 1
        payload = json.dumps(snap, separators=(",", ":"), ensure_ascii=False).encode()
        for c in self.clients:
            c.push_snapshot(payload)
        self._record(snap, every=0.5)

    def event(self, ev: dict) -> None:
        self.counts["events"] += 1
        self.recent.append(ev)
        payload = json.dumps(ev, separators=(",", ":"), ensure_ascii=False).encode()
        for c in self.clients:
            c.push_event(payload)
        self._record(ev)

    def sim_now(self) -> float:
        s = self.last_snapshot
        if not s:
            return 0.0
        if s.get("paused"):
            return s["t"]
        return s["t"] + (time.time() - self.last_snapshot_at) * float(s.get("speed", 1.0))


# --------------------------------------------------------------------------- #
#  Backends : bus distribué (live) ou moteur local (standalone)
# --------------------------------------------------------------------------- #
class BusBackend:
    """La gateway est le nœud G du bus. Elle reçoit l'état de E et la copie de tous les messages."""
    mode = "live"

    def __init__(self, hub: Hub, loop: asyncio.AbstractEventLoop) -> None:
        self.cfg = default_config()
        self.hub, self.loop = hub, loop
        self.node = BusNode("G")
        self._seen: deque = deque(maxlen=4000)
        self._seen_set: set = set()
        self.node.on("*", self._on_message)

    def start(self) -> None:
        self.node.start()

    def _on_message(self, msg: dict) -> None:
        if msg["type"] == "STATE_SNAPSHOT" and "snapshot" in msg["data"]:
            snap = msg["data"]["snapshot"]
            meta = snap.pop("meta", None)
            if meta:
                self.loop.call_soon_threadsafe(self.hub.set_hello, meta)
            self.loop.call_soon_threadsafe(self.hub.snapshot, snap)
            return
        self.loop.call_soon_threadsafe(self.hub.event, self._front_event(msg))

    def _front_event(self, msg: dict) -> dict:
        now = time.time()
        d = dict(msg["data"])
        origin = d.pop("origin", None) or {"ts": msg["ts"]}
        for k in BIG_KEYS:
            d.pop(k, None)
        sim_t = d.get("sim_t")
        if sim_t is None:
            sim_t = self.hub.sim_now()
        if msg["id"] in self._seen_set:
            d["quiet"] = True                            # même message vers un 2e destinataire
        else:
            if len(self._seen) == self._seen.maxlen:
                self._seen_set.discard(self._seen[0])
            self._seen.append(msg["id"])
            self._seen_set.add(msg["id"])
        if msg["type"] == "RESOURCE_REQUEST":
            d["quiet"] = True
        return {"kind": "event", "id": msg["id"], "type": msg["type"], "src": msg["src"],
                "dst": msg.get("dst", "G"), "ts": sim_t,
                "latency_ms": round(max(0.0, now - float(origin.get("ts", msg["ts"]))) * 1e3, 3),
                "data": d}

    def _control(self, dsts: List[str], data: dict) -> bool:
        msg = make_msg("CONTROL", "G", data)
        ok = all(self.node.send(d, msg, retries=3) for d in dsts)
        for d in dsts:
            self.hub.event({"kind": "event", "id": msg["id"], "type": "CONTROL", "src": "G", "dst": d,
                            "ts": self.hub.sim_now(), "latency_ms": 0.0, "data": {**data, "quiet": True}})
        return ok

    def command(self, cmd: dict) -> Tuple[bool, Optional[str]]:
        kind = cmd.get("kind")
        if kind == "inject":
            return self._control(["A"], {"action": "inject", "name": cmd["name"], "data": cmd.get("data") or {}}), None
        if kind == "set_policy":
            return self._control(["D", "E"], {"action": "set_policy", "policy": cmd["policy"]}), None
        if kind in ("pause", "resume"):
            return self._control(["E"], {"action": kind}), None
        if kind == "set_speed":
            return self._control(["E"], {"action": "set_speed", "time_scale": float(cmd["time_scale"])}), None
        if kind == "reset":
            d = {"action": "reset"}
            for k in ("seed", "scenario"):
                if k in cmd:
                    d[k] = cmd[k]
            return self._control(["E", "A", "B", "D"], d), None
        if kind == "scenario":
            return self._control(["A"], {"action": "script", "name": cmd.get("name", "tu701")}), None
        return False, f"commande inconnue : {kind!r}"

    def health(self) -> dict:
        n = self.node
        return {"bus": {"received": n.received, "sent": n.sent, "bad_lines": n.bad_lines}}


class StandaloneBackend:
    """Mode autonome : la gateway fait tourner le moteur (sans les nœuds A..E)."""
    mode = "standalone"

    def __init__(self, hub: Hub, loop: asyncio.AbstractEventLoop, scenario: str, seed: int,
                 policy: Optional[str], speed: Optional[float]) -> None:
        from sim.runner import EngineRunner
        self.cfg = default_config()
        self.hub, self.loop = hub, loop
        self._ids = iter(range(1, 10**12))
        self.runner = EngineRunner(seed=seed, scenario=scenario, policy=policy, dispatch_mode="local",
                                   scripted_events=True, config=self.cfg, on_tick=self._tick,
                                   on_reset=self._on_reset, time_scale=speed)
        self._hello_sent = False

    def start(self) -> None:
        self.loop.call_soon_threadsafe(self.hub.set_hello, self.runner.hello(self.mode))
        self.runner.start()

    def _on_reset(self, runner) -> None:
        self.loop.call_soon_threadsafe(self.hub.set_hello, runner.hello(self.mode))

    def _tick(self, runner, events: List[dict]) -> None:
        for ev in events:
            d = dict(ev["data"])
            if ev["type"] == "RESOURCE_REQUEST":
                d["quiet"] = True
            front = {"kind": "event", "id": next(self._ids), "type": ev["type"], "src": ev["src"],
                     "dst": STANDALONE_DST.get(ev["type"], "E"), "ts": ev["ts"], "latency_ms": 0.0, "data": d}
            self.loop.call_soon_threadsafe(self.hub.event, front)
        self.loop.call_soon_threadsafe(self.hub.snapshot, runner.snapshot())

    def command(self, cmd: dict) -> Tuple[bool, Optional[str]]:
        if cmd.get("kind") == "scenario":
            ap = self.runner.ap
            try:
                for t, typ, data in expand_script(self.cfg, ap.plan, cmd.get("name", "tu701"), ap.t):
                    ap.schedule_event(t, typ, data)
            except ValueError as exc:
                return False, str(exc)
            return True, None
        if cmd.get("kind") == "set_policy":
            ok, err = self.runner.command(cmd)
            if ok:
                self.hub.event({"kind": "event", "id": next(self._ids), "type": "DISPATCH_DECISION", "src": "G",
                                "dst": "D", "ts": self.runner.t, "latency_ms": 0.0,
                                "data": {"decision": "SET_POLICY", "policy": cmd["policy"]}})
            return ok, err
        return self.runner.command(cmd)

    def health(self) -> dict:
        return {"engine": self.runner.timing()}


# --------------------------------------------------------------------------- #
#  Validation des commandes (front -> gateway)
# --------------------------------------------------------------------------- #
def validate_command(cmd: dict, cfg) -> Optional[str]:
    if not isinstance(cmd, dict):
        return "objet JSON attendu"
    kind = cmd.get("kind")
    if kind == "inject":
        if cmd.get("name") not in INJECTABLE:
            return f"événement non injectable : {cmd.get('name')!r} (attendu : {list(INJECTABLE)})"
        d = cmd.get("data")
        if not isinstance(d, dict):
            return "inject : 'data' doit être un objet"
        if "rotation" in d and not str(d["rotation"]).startswith("R"):
            return f"rotation invalide : {d['rotation']!r}"
        if "stand" in d and d["stand"] not in cfg.stands:
            return f"stand inconnu : {d['stand']!r}"
    elif kind == "set_policy":
        if cmd.get("policy") not in POLICIES:
            return f"politique inconnue : {cmd.get('policy')!r}"
    elif kind == "set_speed":
        try:
            ts = float(cmd.get("time_scale"))
        except (TypeError, ValueError):
            return "set_speed : time_scale numérique attendu"
        if not 0.5 <= ts <= 1200:
            return "set_speed : time_scale hors de [0.5, 1200]"
    elif kind == "reset":
        if "scenario" in cmd and cmd["scenario"] not in cfg.scenarios:
            return f"scénario inconnu : {cmd['scenario']!r} (attendu : {list(cfg.scenarios)})"
    elif kind == "scenario":
        if cmd.get("name", "tu701") not in cfg.scripts:
            return f"script inconnu : {cmd.get('name')!r}"
    elif kind not in ("pause", "resume"):
        return f"commande inconnue : {kind!r}"
    return None


# --------------------------------------------------------------------------- #
#  Serveur HTTP / WebSocket
# --------------------------------------------------------------------------- #
class Server:
    def __init__(self, hub: Hub, backend, host: str, port: int) -> None:
        self.hub, self.backend, self.host, self.port = hub, backend, host, port
        self.cfg = default_config()

    async def run_command(self, cmd: dict) -> dict:
        req = cmd.get("req", 0)
        err = validate_command(cmd, self.cfg)
        if err:
            return {"kind": "ack", "req": req, "ok": False, "error": err}
        loop = asyncio.get_running_loop()
        ok, err = await loop.run_in_executor(None, self.backend.command, cmd)   # n'attend pas le bus dans la boucle
        return {"kind": "ack", "req": req, "ok": bool(ok), **({"error": err} if err else {})}

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        req = await ws.read_request(reader)
        if req is None:
            writer.close()
            return
        try:
            if req.is_websocket:
                await self.websocket(req, reader, writer)
            else:
                writer.write(await self.http(req))
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    # -- WebSocket -------------------------------------------------------------
    async def websocket(self, req, reader, writer) -> None:
        writer.write(ws.handshake(req))
        await writer.drain()
        client = Client(writer, self.hub.max_events)
        self.hub.clients.add(client)
        if self.hub.hello:
            client.push_event(json.dumps(self.hub.hello, ensure_ascii=False).encode())
        if self.hub.last_snapshot:
            client.push_snapshot(json.dumps(self.hub.last_snapshot, ensure_ascii=False).encode())
        sender = asyncio.create_task(self._sender(client))
        try:
            while True:
                op, payload = await ws.read_frame(reader)
                if op == 0x8:                                       # close
                    writer.write(ws.frame(payload[:2], 0x8))
                    break
                if op == 0x9:                                       # ping -> pong
                    writer.write(ws.frame(payload, 0xA))
                    continue
                if op != 0x1:
                    continue
                try:
                    cmd = json.loads(payload.decode("utf-8"))
                except ValueError:
                    ack = {"kind": "ack", "req": 0, "ok": False, "error": "JSON invalide"}
                else:
                    ack = await self.run_command(cmd)
                client.push_event(json.dumps(ack, ensure_ascii=False).encode())
        except (ConnectionError, asyncio.IncompleteReadError, ValueError):
            pass
        finally:
            self.hub.clients.discard(client)
            sender.cancel()

    async def _sender(self, c: Client) -> None:
        while True:
            await c.wake.wait()
            c.wake.clear()
            while c.events:
                c.writer.write(ws.frame(c.events.popleft()))
            if c.snapshot is not None:
                snap, c.snapshot = c.snapshot, None
                c.writer.write(ws.frame(snap))
            await c.writer.drain()

    # -- REST JSON ----------------------------------------------------------------
    async def http(self, req) -> bytes:
        if req.method == "OPTIONS":
            return ws.http_response(204, b"")
        parts = [p for p in req.path.split("/") if p]
        if req.method == "POST" and parts == ["api", "commands"]:
            try:
                cmd = json.loads(req.body.decode("utf-8") or "{}")
            except ValueError:
                return ws.http_response(400, {"error": "JSON invalide"})
            ack = await self.run_command(cmd)
            return ws.http_response(200 if ack["ok"] else 400, ack)
        if req.method != "GET":
            return ws.http_response(405, {"error": "méthode non autorisée"})
        if not parts or parts == ["api"]:
            return ws.http_response(200, self.index())
        if parts[0] != "api":
            return ws.http_response(404, {"error": "voir /api"})
        if req.query.get("reload"):
            data_mod.reload()
        live = {"state": lambda: self.hub.last_snapshot, "hello": lambda: self.hub.hello,
                "metrics": lambda: (self.hub.last_snapshot or {}).get("metrics"),
                "events": lambda: list(self.hub.recent)[-int(req.query.get("_limit", 100)):],
                "health": self.health}
        name = parts[1] if len(parts) > 1 else ""
        if name in live and len(parts) == 2:
            val = live[name]()
            return ws.http_response(200 if val is not None else 503,
                                    val if val is not None else {"error": "pas encore de données"})
        if name == "doc" and len(parts) == 3:
            docs = data_mod.documents()
            return ws.http_response(200, docs[parts[2]]) if parts[2] in docs else \
                ws.http_response(404, {"error": f"document inconnu (attendu : {list(docs)})"})
        cols = data_mod.collections()
        if name not in cols:
            return ws.http_response(404, {"error": f"ressource inconnue : {name!r}", "index": "/api"})
        items = cols[name]
        if len(parts) == 3:
            for it in items:
                if str(it.get("id")) == parts[2]:
                    return ws.http_response(200, it)
            return ws.http_response(404, {"error": f"{name}/{parts[2]} introuvable"})
        filt = {k: v for k, v in req.query.items() if not k.startswith("_") and k != "reload"}
        items = [it for it in items if all(str(it.get(k)) == v for k, v in filt.items())]
        if "_limit" in req.query:
            items = items[:int(req.query["_limit"])]
        return ws.http_response(200, items)

    def index(self) -> dict:
        base = f"http://{self.host}:{self.port}"
        return {"name": "AI Smart Airport -- gateway", "mode": self.backend.mode,
                "websocket": f"ws://{self.host}:{self.port}/",
                "collections": {k: f"{base}/api/{k}" for k in data_mod.collections()},
                "documents": {k: f"{base}/api/doc/{k}" for k in data_mod.FILES},
                "live": {k: f"{base}/api/{k}" for k in ("state", "metrics", "hello", "events", "health")},
                "commands": f"POST {base}/api/commands"}

    def health(self) -> dict:
        return {"mode": self.backend.mode, "clients": len(self.hub.clients),
                "dropped_events": sum(c.dropped for c in self.hub.clients),
                "snapshot_age_s": round(time.time() - self.hub.last_snapshot_at, 3) if self.hub.last_snapshot else None,
                "counts": dict(self.hub.counts), **self.backend.health()}


async def amain(args) -> None:
    cfg = default_config()
    loop = asyncio.get_running_loop()
    hub = Hub(int(SYS["gateway"]["event_queue"]), args.record)
    if args.standalone:
        backend = StandaloneBackend(hub, loop, args.scenario, args.seed, args.policy, args.speed)
    else:
        backend = BusBackend(hub, loop)
    server = Server(hub, backend, cfg.host, args.port or cfg.ws_port)
    bind = os.environ.get("SA_GATEWAY_BIND", cfg.host)       # 0.0.0.0 dans le conteneur Docker
    srv = await asyncio.start_server(server.handle, bind, server.port, limit=1 << 20)
    backend.start()
    print(f"[gateway] mode {backend.mode} : ws://{cfg.host}:{server.port}/  ·  API http://{cfg.host}:{server.port}/api",
          flush=True)
    if args.duration:
        await asyncio.sleep(args.duration)
        return
    async with srv:
        await srv.serve_forever()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Gateway WebSocket + API JSON du projet AI Smart Airport")
    ap.add_argument("--standalone", action="store_true", help="fait tourner le moteur sans les nœuds A..E")
    ap.add_argument("--scenario", default="tu701", help="scénario (mode autonome)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--policy", default=None)
    ap.add_argument("--speed", type=float, default=None, help="time_scale initial (mode autonome)")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--record", default=None, help="enregistre les messages envoyés au front (JSONL)")
    ap.add_argument("--duration", type=float, default=0.0, help="s ; 0 = jusqu'à Ctrl+C (tests)")
    args = ap.parse_args(argv)
    try:
        asyncio.run(amain(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
