#!/usr/bin/env python3
"""Local stand-in for the TapeDeck HTTP API, for working on web/ without the
device. Serves web/index.html and web/setup.html, keeps jobs in memory and
writes each uploaded job to OUTDIR/job-N.tdj.
Usage: mock_server.py [PORT] [OUTDIR] [--tape MM]
POST /mock/tape?mm=24 swaps the "loaded" tape width (to try reprints on another tape)."""
import json, os, sys, time, struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = [a for a in sys.argv[1:] if not a.startswith("--")]
PORT = int(args[0]) if args else 8765
OUT = args[1] if len(args) > 1 else "/tmp"
TAPE = int(sys.argv[sys.argv.index("--tape") + 1]) if "--tape" in sys.argv else 12
LOADED = {"mm": TAPE}
GEOM = {4: 24, 6: 32, 9: 50, 12: 70, 18: 112, 24: 128}
TAPECOL = {"cur": ("#fbfbf6", "#111111", "White", "Black")}
jobs = []  # newest first: dict(id, data, meta)
state = {"next": 1, "done": 0, "labels": 0, "last": 0}

def inspect(data, jid, source):
    pages = struct.unpack_from("<H", data, 10)[0]
    copies = struct.unpack_from("<H", data, 8)[0]
    off, cols, h = 64, 0, 0
    for _ in range(pages):
        w, hh = struct.unpack_from("<HH", data, off)
        off += 4 + w * ((hh + 7) // 8); cols += w; h = max(h, hh)
    return {"id": jid, "title": data[16:64].split(b"\0")[0].decode("utf-8", "replace"), "labels": pages,
            "copies": copies, "tape_mm": data[5], "height": h, "length_mm": round(cols * 25.4 / 180, 1),
            "created": struct.unpack_from("<I", data, 12)[0], "source": source, "printed": 0, "bytes": len(data)}

def fit(meta):
    """Same rule as Printer::fit on the device."""
    made = meta["tape_mm"] or next((w for w in sorted(GEOM) if GEOM[w] >= meta["height"]), 0)
    t = LOADED["mm"]
    if meta["height"] > GEOM[t] or (made and t < made): kind = "too_narrow"
    elif made and t > made: kind = "wider"
    else: kind = "same"
    return made, kind

def fit_msg(made, kind):
    mm = lambda w: "3.5" if w == 4 else str(w)
    if kind == "too_narrow": return "Made for %s mm tape; the %s mm tape loaded is too narrow" % (mm(made), mm(LOADED["mm"]))
    return "Made for %s mm tape, but %s mm is loaded. It will print %s mm tall, centred on the wider tape." % (mm(made), mm(LOADED["mm"]), mm(made))

def listed(meta):
    made, kind = fit(meta)
    return dict(meta, made_for_mm=made, fit=kind, pinned=meta.get("pinned", False))

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"): return self.send(200, open(os.path.join(ROOT, "web/index.html"), "rb").read(), "text/html")
        if p == "/setup": return self.send(200, open(os.path.join(ROOT, "web/setup.html"), "rb").read(), "text/html")
        icons = {"/favicon.svg": ("favicon.svg", "image/svg+xml"), "/favicon.png": ("favicon.png", "image/png"),
                 "/favicon.ico": ("favicon.png", "image/png"), "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png")}
        if p in icons: return self.send(200, open(os.path.join(ROOT, "web", icons[p][0]), "rb").read(), icons[p][1])
        if p == "/api/status":
            return self.send(200, {"state": "ready", "printer": {"product": "PT-D600", "serial": "MOCK", "error": "", "label_held": False},
                "tape": {"width_mm": LOADED["mm"], "print_dots": GEOM[LOADED["mm"]], "dpi": 180, "media": "Laminated",
                         "color_css": TAPECOL["cur"][0], "ink_css": TAPECOL["cur"][1], "color": TAPECOL["cur"][2], "ink": TAPECOL["cur"][3],
                         "colors_confirmed": TAPECOL.get("set", False), "colors_from": "user", "epoch": LOADED["mm"], "color_code": 1, "ink_code": 8},
                "job": {"id": 0, "title": "", "done": 0, "total": 0, "queued": 0, "last_id": state["last"], "last_ok": True,
                        "last_error": "", "jobs_done": state["done"], "labels_done": state["labels"]},
                "device": {"version": "mock", "hostname": "tapedeck", "ip": "127.0.0.1", "ap_mode": False, "ssid": "mock", "rssi": -50,
                           "uptime": 1, "heap": 1, "fs_used": 1024, "fs_total": 1500000, "margin_mm": 2.0, "chain": False, "history_max": 25}})
        if p == "/api/jobs":
            return self.send(200, {"jobs": [listed(j["meta"]) for j in sorted(jobs, key=lambda j: (not j["meta"].get("pinned"), -j["meta"]["id"]))]})
        if p.startswith("/api/jobs/"):
            jid = int(p.split("/")[3])
            for j in jobs:
                if j["meta"]["id"] == jid: return self.send(200, j["data"], "application/x-tapedeck-job")
            return self.send(404, {"ok": False, "error": "no such job"})
        if p == "/api/config":
            return self.send(200, {"ssid": "mock", "hostname": "tapedeck", "has_pass": True, "has_web_pass": False, "has_api_key": False,
                                   "tz": "EST5EDT", "ntp": "pool.ntp.org", "margin_mm": 2, "chain": False, "history_max": 25,
                                   "disp_timeout_s": 600, "brightness": 140})
        if p == "/api/events": return self.send(200, ["mock event"])
        if p == "/api/tape":
            return self.send(200, {"recent": [
                {"name": "Black on Yellow", "tape": 6, "ink": 8, "tape_css": "#f7d417", "ink_css": "#111111", "width_mm": 12, "media": "Laminated", "same_type": True},
                {"name": "Red on White", "tape": 1, "ink": 4, "tape_css": "#fbfbf6", "ink_css": "#d8262c", "width_mm": 12, "media": "Laminated", "same_type": True},
                {"name": "Black on White", "tape": 1, "ink": 8, "tape_css": "#fbfbf6", "ink_css": "#111111", "width_mm": 12, "media": "Non-laminated", "same_type": False}],
                "presets": [{"name": n, "tape": t, "ink": i, "tape_css": tc, "ink_css": ic} for n, t, i, tc, ic in [
                ("Black on White", 1, 8, "#fbfbf6", "#111111"), ("Black on Yellow", 6, 8, "#f7d417", "#111111"),
                ("White on Black", 8, 1, "#1a1a1a", "#ffffff"), ("Red on White", 1, 4, "#fbfbf6", "#d8262c")]]})
        if p == "/api/scan": return self.send(200, {"networks": [{"ssid": "Example", "rssi": -48, "open": False}]})
        self.send(404, b"not found", "text/plain")
    def do_POST(self):
        p = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length", 0)); data = self.rfile.read(n)
        if p in ("/api/print", "/api/save"):
            if data[:4] != b"TDJ1":
                ext = "pbm" if data[:2] == b"P4" else "json"
                fn = os.path.join(OUT, "upload-%d.%s" % (state["next"], ext)); open(fn, "wb").write(data)
                jid = state["next"]; state["next"] += 1
                return self.send(200, {"ok": True, "queued": p == "/api/print" and self.headers.get("X-Print") != "0",
                                       "job": {"id": jid, "title": self.headers.get("X-Title", ext), "labels": 1,
                                               "copies": int(self.headers.get("X-Copies", 1)), "length_mm": 0, "source": ext}})
            jid = state["next"]; state["next"] += 1
            meta = inspect(data, jid, "web")
            jobs.insert(0, {"meta": meta, "data": data})
            open(os.path.join(OUT, "job-%d.tdj" % jid), "wb").write(data)
            state["done"] += 1; state["labels"] += meta["labels"] * meta["copies"]; state["last"] = jid
            return self.send(200, {"ok": True, "queued": True, "job": meta})
        if p.endswith("/print"):
            jid = int(p.split("/")[3])
            meta = next((j["meta"] for j in jobs if j["meta"]["id"] == jid), None)
            if not meta: return self.send(404, {"ok": False, "error": "no such job"})
            made, kind = fit(meta)
            if kind == "too_narrow" or (kind == "wider" and "force=1" not in self.path):
                return self.send(409, {"ok": False, "queued": False, "error": fit_msg(made, kind), "fit": kind,
                                       "needs_confirm": kind == "wider", "made_for_mm": made, "tape_mm": LOADED["mm"], "job": listed(meta)})
            return self.send(200, {"ok": True, "queued": True, "job": listed(meta)})
        if p == "/mock/tape":
            LOADED["mm"] = int(self.path.split("mm=")[1]); return self.send(200, {"ok": True, "mm": LOADED["mm"]})
        if p.endswith("/pin"):
            jid = int(p.split("/")[3])
            for j in jobs:
                if j["meta"]["id"] == jid: j["meta"]["pinned"] = "pin=0" not in self.path
            return self.send(200, {"ok": True})
        if p == "/api/config": return self.send(200, {"ok": True})
        if p == "/api/tape":
            q = dict(x.split("=") for x in data.decode().split("&") if "=" in x)
            css = {1: "#fbfbf6", 6: "#f7d417", 8: "#1a1a1a", 4: "#d8262c"}
            names = {1: "White", 6: "Yellow", 8: "Black", 4: "Red"}
            t, i = int(q.get("tape", 1)), int(q.get("ink", 8))
            TAPECOL["cur"] = (css.get(t, "#fbfbf6"), {8: "#111111", 1: "#ffffff", 4: "#d8262c"}.get(i, "#111111"), names.get(t, "?"), names.get(i, "?"))
            TAPECOL["set"] = True
            return self.send(200, {"ok": True})
        self.send(404, b"not found", "text/plain")
    def do_DELETE(self):
        jid = int(self.path.split("/")[3])
        jobs[:] = [j for j in jobs if j["meta"]["id"] != jid]
        self.send(200, {"ok": True})

print("mock TapeDeck on http://127.0.0.1:%d (tape %d mm), jobs -> %s" % (PORT, TAPE, OUT))
ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
