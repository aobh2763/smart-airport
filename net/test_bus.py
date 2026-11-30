"""Tests du bus TCP : pytest net/test_bus.py   (ports éphémères, pas de conflit avec 9001..9005)"""
import socket
import threading
import time

import pytest

from net.bus import BusNode, make_msg, validate, encode, decode, origin_of


def free_ports(n=2):
    socks = [socket.socket() for _ in range(n)]
    for s in socks:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


def mk(names=("A", "B")):
    ports = dict(zip(names, free_ports(len(names))))
    return ports, {n: BusNode(n, ports=ports) for n in names}


def wait_for(cond, timeout=3.0):
    t = time.time() + timeout
    while time.time() < t:
        if cond():
            return True
        time.sleep(0.005)
    return False


def test_enveloppe_roundtrip_et_validation():
    m = make_msg("FLIGHT_DELAY", "A", {"rotation": "R1", "delay_min": 25})
    assert decode(encode(m)) == m
    assert encode(m).endswith(b"\n") and encode(m).count(b"\n") == 1
    for bad in ({}, {**m, "type": "NOPE"}, {**m, "src": "Z"}, {**m, "id": "x"}, {**m, "data": []}):
        with pytest.raises(ValueError):
            validate(bad)


def test_ids_uniques_par_noeud():
    ids = {make_msg("FLIGHT_DELAY", s)["id"] for s in "AB" for _ in range(50)}
    assert len(ids) == 100


def test_envoi_reception():
    ports, n = mk()
    got = []
    n["B"].on("FLIGHT_DELAY", got.append)
    n["A"].start(); n["B"].start()
    try:
        for i in range(200):
            assert n["A"].send("B", make_msg("FLIGHT_DELAY", "A", {"i": i}))
        assert wait_for(lambda: len(got) == 200)
        assert [m["data"]["i"] for m in got] == list(range(200))        # ordre conservé
    finally:
        for x in n.values():
            x.stop()


def test_reconnexion_apres_arret_du_pair():
    ports, n = mk()
    got = []
    n["B"].on("*", got.append)
    n["A"].start(); n["B"].start()
    assert n["A"].send("B", make_msg("FLIGHT_DELAY", "A", {"i": 1}))
    assert wait_for(lambda: len(got) == 1)
    n["B"].stop()                                                         # le pair tombe
    b2 = BusNode("B", ports=ports)
    b2.on("*", got.append)
    threading.Timer(0.3, b2.start).start()                                # et revient 300 ms après
    try:
        # le 1er envoi peut partir dans une socket morte (limite de TCP sans acquittement) :
        # on envoie une série, la reconnexion doit rétablir le flux
        for i in range(2, 12):
            n["A"].send("B", make_msg("FLIGHT_DELAY", "A", {"i": i}))
            time.sleep(0.05)
        assert wait_for(lambda: any(m["data"]["i"] == 11 for m in got))
        assert n["A"].reconnects >= 1
    finally:
        n["A"].stop(); b2.stop()


def test_ligne_invalide_ignoree_connexion_conservee():
    ports, n = mk()
    got = []
    n["B"].on("FLIGHT_DELAY", got.append)
    n["B"].start()
    try:
        s = socket.create_connection(("127.0.0.1", ports["B"]))
        s.sendall(b"pas du json\n")
        s.sendall(b'{"id":1,"type":"NOPE","src":"A","ts":1.0,"data":{}}\n')
        s.sendall(encode(make_msg("FLIGHT_DELAY", "A", {"ok": True})))
        assert wait_for(lambda: len(got) == 1)
        assert n["B"].bad_lines == 2
        s.close()
    finally:
        n["B"].stop()


def test_message_fragmente_tcp():
    ports, n = mk()
    got = []
    n["B"].on("FLIGHT_DELAY", got.append)
    n["B"].start()
    try:
        raw = encode(make_msg("FLIGHT_DELAY", "A", {"x": 1}))
        s = socket.create_connection(("127.0.0.1", ports["B"]))
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        for i in range(0, len(raw), 7):                                   # morceaux de 7 octets
            s.sendall(raw[i:i + 7]); time.sleep(0.002)
        assert wait_for(lambda: len(got) == 1)
        s.close()
    finally:
        n["B"].stop()


def test_origin_of():
    m = make_msg("FLIGHT_DELAY", "A")
    o = origin_of(m)
    assert o["id"] == m["id"] and o["type"] == "FLIGHT_DELAY"
    m2 = make_msg("PREDICT_REQUEST", "B", {"origin": o})
    assert origin_of(m2) == o
