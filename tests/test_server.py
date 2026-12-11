import json, os, shutil, socket, tempfile, threading, time, unittest, urllib.error, urllib.request
from datetime import date, timedelta
from pathlib import Path
from tests.test_vault import NOTE
from luckyos import vault as V

class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp()); cls.vault = cls.tmp / "v"
        (cls.vault / "luckyOS").mkdir(parents=True)
        (cls.vault / "luckyOS/habits.md").write_text(NOTE)
        os.environ.update(LUCKYOS_VAULT=str(cls.vault), LUCKYOS_NO_GIT="1", LUCKYOS_STATE=str(cls.tmp / "q.json"), LUCKYOS_DELAY="0.1", LUCKYOS_MEDIA_DIR=str(cls.tmp / "movies"))
        (cls.tmp / "movies/ready").mkdir(parents=True); (cls.tmp / "movies/ready/a.mp4").write_bytes(b"0123456789")
        (cls.tmp / "movies/secret.txt").write_text("no")
        import server; cls.server = server
        cls.httpd = server.make_server(0); cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.httpd.shutdown(); cls.httpd.server_close(); shutil.rmtree(cls.tmp)

    def req(self, path, body=None, ctype="application/json", headers=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": ctype, **(headers or {})})
        try:
            with urllib.request.urlopen(r) as resp: return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            with e: return e.code, e.read()

    def test_page_and_state(self):
        s, b = self.req("/"); self.assertEqual(s, 200)
        s, b = self.req("/api/state"); self.assertEqual(s, 200, b); st = json.loads(b)
        self.assertIn(st["routine"], ("a", "b")); self.assertTrue(st["groups"])
        self.assertEqual(len(st["oneoffs"]), 2)

    def test_tick_then_flush_to_vault(self):
        t = self.server.today().isoformat()
        s, b = self.req("/api/day", {"date": t, "done": {"alpha": 1, "gamma": 2}, "note": "hi", "routine": "a"})
        self.assertEqual(s, 200, b); st = json.loads(b)
        self.assertEqual(st["routine"], "a"); self.assertEqual(st["week"]["weekly"][0]["sum"], 2)
        s, b = self.req("/api/sync", {}); self.assertEqual(s, 200)
        self.assertIn("✓ Alpha", (self.vault / f"{V.DAILY}/{t}.md").read_text())

    def test_pipeline_read_change_flush(self):
        from tests.test_pipeline import NOTE as PN
        (self.vault / "Pipe.md").write_text(PN)
        s, b = self.req("/api/pipeline?path=Pipe.md"); self.assertEqual(s, 200, b); d = json.loads(b)
        self.assertEqual([l["id"] for l in d["leads"]], ["acme", "bolt"])
        ops = [{"kind": "log", "lead": "acme", "date": "2026-12-08", "who": "me", "what": "Sent the offer"},
               {"kind": "next", "lead": "acme", "next": "", "due": ""}]
        s, b = self.req("/api/pipeline", {"path": "Pipe.md", "ops": ops}); self.assertEqual(s, 200, b)
        self.assertEqual(json.loads(b)["leads"][0]["next"], "")   # seen before it's written
        s, b = self.req("/api/pipeline", {"path": "Pipe.md", "ops": [{"kind": "stage", "lead": "gone", "stage": "sent"}]}); self.assertEqual(s, 409, b)
        s, b = self.req("/api/pipeline", {"path": "Pipe.md", "ops": [{"kind": "stage", "lead": "acme", "stage": "won"}]}); self.assertEqual(s, 400, b)
        s, _ = self.req("/api/pipeline", {"path": "Pipe.md", "ops": ops}, headers={"Origin": "http://evil.example"}); self.assertEqual(s, 403)
        self.req("/api/sync", {})
        t = (self.vault / "Pipe.md").read_text()
        self.assertIn("| 2026-12-08 | acme | me | Sent the offer |", t); self.assertIn("| acme | Ana | Acme | talking |  |  |", t)

    def test_home_note_and_art(self):
        (self.vault / "Map.md").write_text("---\ntype: knowledge\n---\n\n# Map\n\nSee [[AGENTS]].\n")
        home = self.vault / "luckyOS/home.md"
        home.write_text("# Home\n\n## Panels\n\n| Panel | Line | Picture | Opens |\n| --- | --- | --- | --- |\n"
                        "| Lock-in | Show up | a.jpg | checklist |\n| System map | All of it | b.jpg | Map.md |\n\n"
                        "## Pictures\n\n| Picture | Title | Artist |\n| --- | --- | --- |\n| a.jpg | Stag | Bellows |\n")
        art = self.vault / "luckyOS/art"; art.mkdir(exist_ok=True); (art / "a.jpg").write_bytes(b"\xff\xd8x")
        s, b = self.req("/api/home"); self.assertEqual(s, 200, b); d = json.loads(b)
        self.assertEqual([p["id"] for p in d["panels"]], ["lock-in", "system-map"])
        self.assertEqual(d["panels"][0]["artist"], "Bellows"); self.assertEqual(d["panels"][1]["opens"], "Map.md")
        self.assertEqual(d["panels"][0]["tabs"], [{"id": "lock-in", "name": "Lock-in", "opens": "checklist"}]); self.assertFalse(d["panels"][0]["hidden"])
        home.write_text(home.read_text().replace("| Panel | Line | Picture | Opens |\n| --- | --- | --- | --- |", "| Panel | Line | Picture | Opens | Tabs | Show |\n| --- | --- | --- | --- | --- | --- |")
                        .replace("| Lock-in | Show up | a.jpg | checklist |", "| Today | Show up | a.jpg | checklist | Plan=Map.md; Habits=checklist; broken |  |")
                        .replace("| System map | All of it | b.jpg | Map.md |", "| System map | All of it | b.jpg | Map.md |  | hidden |"))
        d = json.loads(self.req("/api/home")[1]); t = d["panels"][0]
        self.assertEqual([(x["id"], x["opens"]) for x in t["tabs"]], [("plan", "Map.md"), ("habits", "checklist")])
        self.assertEqual(t["opens"], "Map.md"); self.assertTrue(d["panels"][1]["hidden"])
        home.write_text(home.read_text().replace("| Panel | Line | Picture | Opens | Tabs | Show |\n| --- | --- | --- | --- | --- | --- |", "| Panel | Line | Picture | Opens |\n| --- | --- | --- | --- |")
                        .replace("| Today | Show up | a.jpg | checklist | Plan=Map.md; Habits=checklist; broken |  |", "| Lock-in | Show up | a.jpg | checklist |")
                        .replace("| System map | All of it | b.jpg | Map.md |  | hidden |", "| System map | All of it | b.jpg | Map.md |"))
        s, b = self.req("/art/a.jpg"); self.assertEqual((s, b), (200, b"\xff\xd8x"))
        for bad in ("/art/..%2F..%2FMap.md", "/art/missing.jpg", "/art/../luckyOS%20home.md"):
            s, _ = self.req(bad); self.assertEqual(s, 404, bad)
        s, b = self.req("/api/note?path=Map.md"); d = json.loads(b)
        self.assertTrue(d["md"].startswith("# Map")); self.assertNotIn("type: knowledge", d["md"])
        s, b = self.req("/api/note?path=..%2F..%2Fetc%2Fpasswd"); self.assertIn("missing", json.loads(b))
        self.assertIsNone(self.server.note_path("nope/missing"))
        self.assertEqual(self.server.note_path("Map").name, "Map.md")

    def test_media(self):
        s, b = self.req("/media/ready/a.mp4"); self.assertEqual((s, b), (200, b"0123456789"))
        s, b = self.req("/media/ready/a.mp4", headers={"Range": "bytes=2-5"}); self.assertEqual((s, b), (206, b"2345"))
        s, b = self.req("/media/ready/a.mp4", headers={"Range": "bytes=-3"}); self.assertEqual((s, b), (206, b"789"))
        for bad in ("/media/secret.txt", "/media/..%2F..%2Fetc%2Fpasswd", "/media/ready/none.mp4", "/media/../q.json"):
            s, _ = self.req(bad); self.assertEqual(s, 404, bad)

    def test_oneoff(self):
        s, b = self.req("/api/oneoff", {"label": "Task one", "done": True}); self.assertEqual(s, 200, b)
        self.req("/api/sync", {})
        self.assertIn("- [x] Task one ✅", (self.vault / "luckyOS/habits.md").read_text())
        s, _ = self.req("/api/oneoff", {"label": "nope", "done": True}); self.assertEqual(s, 400)

    def test_task_tick_in_note(self):
        n = self.vault / "Deck.md"; n.write_text("# Deck\n\n- [ ] **Send plan** to Sam\n- [x] Old one ✅ 2026-12-01\n")
        s, b = self.req("/api/task", {"path": "Deck.md", "n": 0, "text": "**Send plan** to Sam", "done": True}); self.assertEqual(s, 200, b)
        self.assertIn("[x] **Send plan**", json.loads(b)["md"]); self.req("/api/sync", {})
        self.assertRegex(n.read_text(), r"- \[x\] \*\*Send plan\*\* to Sam ✅ \d{4}-\d{2}-\d{2}")
        s, b = self.req("/api/task", {"path": "Deck.md", "n": 1, "text": "Old one", "done": False}); self.assertEqual(s, 200, b); self.req("/api/sync", {})
        self.assertIn("- [ ] Old one\n", n.read_text())
        s, _ = self.req("/api/task", {"path": "Deck.md", "n": 0, "text": "nope", "done": True}); self.assertEqual(s, 409)
        c = self.vault / "Crlf.md"; c.write_bytes(b"# C\r\n\r\n- [ ] win\r\n")
        s, b = self.req("/api/task", {"path": "Crlf.md", "n": 0, "text": "win", "done": True}); self.assertEqual(s, 200, b); self.req("/api/sync", {})
        self.assertTrue(c.read_bytes().startswith(b"# C\r\n\r\n- [x] win ")); self.assertTrue(c.read_bytes().endswith(b"\r\n"))
        s, _ = self.req("/api/task", {"path": "../x.md", "text": "Old one", "done": True}); self.assertEqual(s, 400)

    def test_add_task_then_tick_it(self):
        n = self.vault / "Today.md"; n.write_text("# Today\n\n## Morning\n\n- [ ] one\n\n## Later\n\n- [ ] two\n")
        s, b = self.req("/api/task/add", {"path": "Today.md", "heading": "Morning", "text": "new  one"}); self.assertEqual(s, 200, b)
        self.assertIn("- [ ] one\n- [ ] new one\n", json.loads(b)["md"])
        s, _ = self.req("/api/task/add", {"path": "Today.md", "heading": "Morning", "text": "new one"}); self.assertEqual(s, 409)
        s, _ = self.req("/api/task/add", {"path": "Today.md", "heading": "Nope", "text": "x"}); self.assertEqual(s, 409)
        s, _ = self.req("/api/task/add", {"path": "Today.md", "heading": "Morning", "text": "  "}); self.assertEqual(s, 400)
        s, b = self.req("/api/task", {"path": "Today.md", "n": 1, "text": "new one", "done": True}); self.assertEqual(s, 200, b)
        self.req("/api/sync", {})
        self.assertRegex(n.read_text(), r"- \[ \] one\n- \[x\] new one ✅ \d{4}-\d{2}-\d{2}\n\n## Later\n\n- \[ \] two\n$")

    def test_surrogate_note_rejected_before_queue(self):
        t = self.server.today().isoformat(); before = self.server.STORE.pending()
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/day", headers={"Content-Type": "application/json"},
            data=b'{"date": "' + t.encode() + b'", "done": {}, "note": "bad \\ud800 x"}')
        try: urllib.request.urlopen(r).close(); code = 200
        except urllib.error.HTTPError as e:
            with e: code = e.code
        self.assertEqual(code, 400); self.assertEqual(self.server.STORE.pending(), before)
        s, _ = self.req("/api/day", {"date": t, "done": {}, "note": "bell \x07"}); self.assertEqual(s, 400)

    def test_malformed_block_still_answers(self):
        d = self.server.today() - timedelta(days=1)
        p = self.vault / V.DAILY / f"{d.isoformat()}.md"; p.parent.mkdir(exist_ok=True)
        for block in ('{"done": ["alpha"], "routine": ["x"]}', '{"done": {"alpha": "y", "beta": 2}, "note": 5}'):
            p.write_text(f"# x\n\n{V.START} {block} -->\n{V.END}\n")
            s, b = self.req(f"/api/state?date={d.isoformat()}"); self.assertEqual(s, 200, b)

    def test_task_works_with_broken_habits_note_and_errors_are_json(self):
        h = self.vault / "luckyOS/habits.md"; good = h.read_text()
        n = self.vault / "T.md"; n.write_text("- [ ] one\n")
        try:
            h.write_text(good.replace('"id": "alpha", ', ""))   # a habit without an id
            s, b = self.req("/api/oneoff", {"label": "Task one", "done": True})
            self.assertEqual(s, 500, b); self.assertNotIn(b"unknown one-off", b); json.loads(b)
            h.write_text("no json here")
            s, b = self.req("/api/task", {"path": "T.md", "n": 0, "text": "one", "done": True}); self.assertEqual(s, 200, b)
        finally:
            h.write_text(good)

    def test_vault_page_is_sandboxed(self):
        d = self.vault / "Proj"; d.mkdir(exist_ok=True)
        (d / "Deck.html").write_text("<!doctype html><p>deck</p><script>1</script>")
        r = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/page?path=Proj%2FDeck.html"); b = r.read(); csp = r.headers["Content-Security-Policy"]; r.close()
        self.assertIn(b"<p>deck</p>", b)
        self.assertTrue(csp.startswith("sandbox allow-scripts "), csp); self.assertNotIn("allow-same-origin", csp)
        self.assertIn("connect-src 'none'", csp)
        self.assertNotIn(b"luckyOS</a>", b)   # framed: no back button
        s, b = self.req("/page?path=Proj%2FDeck.html&full=1"); self.assertEqual(s, 200)
        self.assertIn(b'<a href="/#home" target="_self"', b)   # on its own: a way home
        out = self.tmp / "out.html"; out.write_text("secret")
        (self.vault / "Leak.html").symlink_to(out)
        (self.vault / ".obsidian").mkdir(exist_ok=True); (self.vault / ".obsidian/x.html").write_text("x")
        (self.vault / "Map2.md").write_text("# m")
        for bad in ("Leak.html", ".obsidian/x.html", "..%2Fout.html", "Map2.md", "Proj%2FMissing.html", ""):
            s, b = self.req("/page?path=" + bad); self.assertEqual(s, 404, bad); self.assertNotIn(b"secret", b)

    def test_note_paths_stay_in_the_vault(self):
        (self.vault / "Real.md").write_text("# r\n")
        for bad in ("*", "R*", "Re?l", "[R]eal"):
            self.assertIsNone(self.server.note_path(bad), bad)
        out = self.tmp / "secret.md"; out.write_text("secret")
        (self.vault / "Leak.md").symlink_to(out)
        (self.vault / ".trash").mkdir(exist_ok=True); (self.vault / ".trash/Gone.md").write_text("x")
        self.assertIsNone(self.server.note_path("Leak")); self.assertIsNone(self.server.note_path("Gone"))
        s, b = self.req("/api/note?path=Leak"); self.assertNotIn(b"secret", b)
        self.assertEqual(self.server.note_path("Real").name, "Real.md")

    def test_security_headers_and_same_site(self):
        r = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/"); html = r.read().decode(); csp = r.headers["Content-Security-Policy"]; r.close()
        nonce = csp.split("'nonce-")[1].split("'")[0]
        self.assertIn(f'<script nonce="{nonce}">', html); self.assertIn("object-src 'none'", csp)
        art = self.vault / "luckyOS/art"; art.mkdir(parents=True, exist_ok=True)
        (art / "x.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>')
        r = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/art/x.svg"); self.assertTrue(r.headers["Content-Security-Policy"].startswith("sandbox")); r.close()
        s, _ = self.req("/open?target=today"); self.assertEqual(s, 405)
        s, _ = self.req("/api/sync", {}, headers={"Origin": "https://evil.example"}); self.assertEqual(s, 403)
        s, _ = self.req("/api/sync", {}, headers={"Sec-Fetch-Site": "cross-site"}); self.assertEqual(s, 403)
        s, _ = self.req("/api/sync", {}, headers={"Origin": f"http://localhost:{self.port}", "Sec-Fetch-Site": "same-origin"}); self.assertEqual(s, 200)
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/sync", data=b"x", headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(r)
        self.assertEqual(e.exception.code, 415); e.exception.close()

    def test_bad_content_length_answers_fast(self):
        for length, code in (("-1", b"400"), ("abc", b"400"), ("999999", b"413")):
            with socket.create_connection(("127.0.0.1", self.port), timeout=2) as c:
                t0 = time.time()
                c.sendall(f"POST /api/sync HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: {length}\r\n\r\n".encode())
                self.assertIn(code, c.recv(200)); self.assertLess(time.time() - t0, 1)
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as c:
            c.sendall(b"POST /api/sync HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n\r\n")
            self.assertIn(b"411", c.recv(200))

    def test_two_tabs_ticking_different_habits_both_stick(self):
        t = (self.server.today() - timedelta(days=2)).isoformat()
        self.req("/api/day", {"date": t, "done": {"alpha": 1}})
        self.req("/api/day", {"date": t, "done": {"gamma": 2}})            # the other tab never saw alpha
        self.req("/api/day", {"date": t, "note": "from tab two"})
        st = json.loads(self.req(f"/api/state?date={t}")[1])
        self.assertEqual(st["done"], {"alpha": 1, "gamma": 2}); self.assertEqual(st["note"], "from tab two")
        self.req("/api/day", {"date": t, "done": {"alpha": 0}})
        self.assertEqual(json.loads(self.req(f"/api/state?date={t}")[1])["done"], {"gamma": 2})

    def test_rejects(self):
        t = self.server.today()
        for bad in ({"date": t.isoformat(), "done": {"alpha": True}}, {"date": t.isoformat(), "done": {"x": 1}},
                    {"date": (t + timedelta(days=1)).isoformat(), "done": {}}, {"date": "2020-01-01", "done": {}},
                    {"date": "garbage", "done": {}}, {"date": t.isoformat(), "routine": "party"}):
            s, _ = self.req("/api/day", bad); self.assertEqual(s, 400, bad)
        s, _ = self.req("/api/day", {"date": t.isoformat()}, ctype="text/plain"); self.assertEqual(s, 415)
        s, _ = self.req("/img/../../server.py"); self.assertEqual(s, 404)

if __name__ == "__main__": unittest.main()
