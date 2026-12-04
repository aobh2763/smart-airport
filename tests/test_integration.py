"""Tests d'intégration : gateway (WebSocket + API JSON) et système distribué A..E complet."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from types import SimpleNamespace

import pytest

from common.data import ROOT
from gateway.client import WSClient


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _wait_port(port, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


@pytest.fixture
def standalone_gateway():
    port = _free_port()
    p = subprocess.Popen([sys.executable, "-m", "gateway.server", "--standalone", "--port", str(port),
                          "--duration", "20", "--speed", "120"], cwd=ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert _wait_port(port)
    yield port
    p.terminate()
    p.wait(timeout=5)


def test_gateway_websocket_protocol(standalone_gateway):
    c = WSClient(port=standalone_gateway)
    first = c.recv()
    assert first["kind"] == "hello" and first["labels"]["S3"] == "G12"
    assert first["mode"] == "standalone" and "layout" in first
    snaps = 0
    c.send({"kind": "set_policy", "policy": "MARGIN", "req": 7})
    c.send({"kind": "set_policy", "policy": "NOPE", "req": 8})
    acks = {}
    end = time.time() + 5
    while time.time() < end and (len(acks) < 2 or snaps < 3):
        m = c.recv()
        if m["kind"] == "snapshot":
            snaps += 1
            assert {"t", "rotations", "vehicles", "aircraft", "stands", "metrics", "wall_ts"} <= set(m)
            assert "layout" not in m
        elif m["kind"] == "ack":
            acks[m["req"]] = m
    c.close()
    assert snaps >= 3
    assert acks[7]["ok"] is True
    assert acks[8]["ok"] is False and "politique" in acks[8]["error"]


def test_gateway_rest_api(standalone_gateway):
    base = f"http://127.0.0.1:{standalone_gateway}/api"
    get = lambda path: json.loads(urllib.request.urlopen(base + path, timeout=5).read())
    assert "flights" in get("")["collections"]
    tu = get("/flights/TU701")
    assert tu["stand"] == "S3" and tu["connecting_pax"] == 35
    assert [s["id"] for s in get("/stands?gate=G12")] == ["S3"]
    assert get("/doc/system")["realtime"]["safety_deadline_ms"] == 50
    time.sleep(0.5)
    assert get("/state")["kind"] == "snapshot"
    req = urllib.request.Request(base + "/commands", data=json.dumps({"kind": "pause"}).encode(), method="POST")
    assert json.loads(urllib.request.urlopen(req, timeout=5).read())["ok"] is True


def test_distributed_system_end_to_end(tmp_path):
    """Les 5 processus réels : événements de A appliqués par E, chaîne IA, décisions de D."""
    from net import launcher
    args = SimpleNamespace(duration=9.0, scenario="final", policy="AI", speed=120.0, seed=1,
                           gateway=False, record=None)
    log_dir = str(tmp_path / "logs")
    launcher.launch(args, log_dir, load=1)
    a = launcher.analyse(launcher.load_logs(log_dir))
    assert a["applied"]["FLIGHT_DELAY"], "E n'a pas appliqué le retard de A"
    assert a["risk_chain"].get("FLIGHT_DELAY"), "chaîne A -> B -> C -> D absente"
    assert a["dispatch_rtt"], "aucune file de véhicules décidée par D"
    assert a["final"] and a["timing"]["ticks"] > 50
    assert max(a["infer_ms"]) < 200
    for r in a["stopped"]:
        assert r["bad"] == 0 and r["failures"] == 0
