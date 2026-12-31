# SPDX-License-Identifier: Apache-2.0
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "musekit"))
import desktop
import cli
import download
import engine
import metrics
import models
import monitor
import rebuild
import reports
import runtime
import transport

DATA = b"placeholder weights"
ITEM = models.File("example/repo", "a"*40, "example.gguf", len(DATA), hashlib.sha256(DATA).hexdigest())


class Directory(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory(prefix="Muse test ")
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name).resolve()


class Response(io.BytesIO):
    def __init__(self, data, status=200, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}

    def geturl(self):
        return ITEM.url


class Downloads(Directory):
    def test_resume_and_reuse(self):
        requests = []
        def fetch(req, timeout):
            requests.append(req.get_header("Range"))
            if len(requests) == 1:
                return Response(DATA[:5])
            return Response(DATA[5:], 206, {"Content-Range": f"bytes 5-{len(DATA)-1}/{len(DATA)}"})
        with contextlib.redirect_stderr(io.StringIO()):
            path = download.collect(self.folder, ITEM, open_url=fetch, sleep=lambda _:None)
            download.collect(self.folder, ITEM, open_url=fetch)
        self.assertEqual(requests, [None, "bytes=5-"])
        self.assertEqual(path.read_bytes(), DATA)
        self.assertEqual(set(self.folder.iterdir()), {path})
        self.assertEqual(runtime.weights(self.folder, ITEM), path)
        self.assertEqual(runtime.weights(path, ITEM), path)
        (self.folder/"STOP").touch()
        with self.assertRaisesRegex(monitor.Halt, "drive"):
            runtime.weights(path, ITEM)

    def test_bad_digest_is_never_installed(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(ValueError, "Checksum"):
            download.collect(self.folder, ITEM, open_url=lambda *a,**kw:Response(DATA[::-1]))
        self.assertFalse((self.folder/ITEM.name).exists())

    def test_range_must_be_honored(self):
        partial = self.folder/("."+ITEM.name+".part")
        partial.write_bytes(DATA[:5])
        with self.assertRaisesRegex(ValueError, "range"):
            download.collect(self.folder, ITEM, open_url=lambda *a,**kw:Response(DATA))
        self.assertEqual(partial.read_bytes(),DATA[:5])

    def test_linked_partial(self):
        donor = self.folder/"other"
        donor.write_bytes(b"keep")
        (self.folder/("."+ITEM.name+".part")).symlink_to(donor)
        with self.assertRaises(ValueError):
            download.collect(self.folder,ITEM, open_url=lambda *a,**kw:self.fail())
        self.assertEqual(donor.read_bytes(), b"keep")

    def test_hosts(self):
        for url in ("http://huggingface.co/", "https://hf.co.example.org", "https://user@hf.co/",
                    "https://fakehf.co/", "https://huggingface.co:8080/"):
            self.assertFalse(transport.trusted(url))
        self.assertTrue(transport.trusted(ITEM.url))


class Assembly(Directory):
    def test_plan(self):
        plan, delta, patch_data = rebuild.inputs()
        report = rebuild.sel.report(rebuild.bridge.route(plan,patch_data))
        self.assertEqual((len(plan["rows"]),len(delta)), (731,104))
        self.assertEqual(rebuild.core.TARGET,models.MIXED.identity)
        self.assertEqual(report["requests"],584)
        self.assertEqual(report["selected"],10766721248)
        self.assertEqual(report["target_bytes"],models.MIXED.size)

    def test_resume(self):
        out = self.folder/"release.gguf"
        with self.assertRaises(KeyboardInterrupt):
            with rebuild.workspace(out,False,lambda:None) as (candidate, journal, n):
                self.assertEqual(n,0)
                candidate.write(DATA)
                journal.write(b".")
                raise KeyboardInterrupt()
        self.assertFalse(out.exists())
        with rebuild.workspace(out,True,lambda:None) as (candidate, journal, n):
            self.assertEqual(n,1)
            self.assertEqual(candidate.read(),DATA)
        self.assertEqual(out.read_bytes(),DATA)
        self.assertEqual(set(self.folder.iterdir()),{out})
        with self.assertRaises(ValueError):
            with rebuild.workspace(out,False,lambda:None):
                self.fail()

    def test_result_identities(self):
        r = json.loads((ROOT/"RESULTS.json").read_bytes())
        q = r["commonsenseqa"]
        before, after = r["bf16"], r["mixed"]
        self.assertEqual((after["bytes"],after["sha256"]),models.MIXED.identity)
        self.assertEqual(r["chat"]["draft_bytes"],models.DRAFT.size)
        self.assertEqual(round(100*(1-after["bytes"]/before["bytes"]),2),80.72)
        self.assertEqual(round(after["correct"]*100/before["correct"],1),97.6)
        self.assertEqual(after["correct"]-before["correct"],q["improved"]-q["worsened"])
        self.assertEqual(q["questions"],320)
        self.assertIsNone(before["chat"])
        self.assertEqual(r["chat"]["context"],metrics.CONTEXT)


class Watch:
    def __init__(self):
        self.reason = self.until = None
        self.stop = Event()
        self.host = dict(chip="Apple M5",ram_mib=24576,macos="27.0")
        self.start = dict(headroom_mib=16500,swap_mib=20,ac=True)
        self.peak = dict(rss_mib=42,footprint_mib=43,swap_growth_mib=0,pressure=1,
                         thermal=0,sampled_on_battery=False)

    def tick(self, **kw):
        pass

    def watch(self, child):
        self.stop.wait(10)


class ResourceTests(Directory):
    def test_gguf_pin(self):
        data = b"GGUF\x03\x00\x00\x00" + b"fixture"*100
        p = self.folder/"small.gguf"
        p.write_bytes(data)
        expected = {"tiny":(len(data), hashlib.sha256(data).hexdigest())}
        seen = []
        with patch.object(monitor,"MIB",10):
            key, stamp = monitor.pin(p,expected,lambda:None,seen.append)
        self.assertEqual(key,"tiny")
        self.assertEqual(stamp,monitor.stamp(p))
        self.assertTrue(seen and seen==sorted(set(seen)) and max(seen)<100)
        p.write_bytes(data[:-1]+b"!")
        with self.assertRaisesRegex(ValueError,"checksum"):
            monitor.pin(p,expected,lambda:None)

    def test_app_arguments(self):
        args=cli.parser().parse_args(["app","target.gguf","--draft","other/draft.gguf"])
        self.assertEqual(args.model,Path("target.gguf"))
        self.assertEqual(args.draft,Path("other/draft.gguf"))
        args=cli.parser().parse_args(["probe","test","--draft"])
        self.assertEqual(args.draft,"")

    def test_ten_continuous_minutes(self):
        w = SimpleNamespace(off_since=None,peak={})
        monitor.Monitor.power(w,False,10)
        monitor.Monitor.power(w,False,609.99)
        monitor.Monitor.power(w,True,610)
        monitor.Monitor.power(w,False,615)
        with self.assertRaisesRegex(monitor.Halt,"power"):
            monitor.Monitor.power(w,False,1215)

    def test_interactive_headroom(self):
        def reject(_):
            raise monitor.Halt("headroom")
        w = SimpleNamespace(limit=16*metrics.GIB,admission=reject)
        with patch.object(runtime,"note") as note:
            runtime.budget(w,models.MIXED.size,True)
            note.assert_called_once()
        for size,interactive in [(models.MIXED.size,False),(w.limit,True)]:
            with self.assertRaisesRegex(monitor.Halt,"headroom"):
                runtime.budget(w,size,interactive)

    def test_report(self):
        record = runtime.header(Watch(),"0.9.0","large","none")
        record["result"]="headroom"
        file=self.folder/"headroom.json"
        metrics.write(file,record)
        self.assertEqual(file.stat().st_mode & 0o077,0)
        self.assertEqual(reports.read(file),record)
        with self.assertRaises(FileExistsError):
            metrics.write(file,record)
        bad=self.folder/"bad.json"
        bad.write_text(json.dumps({**record,"message":"private"}))
        with self.assertRaises(ValueError):
            reports.read(bad)
        summary=reports.summarize([file,file,bad])
        self.assertEqual((summary["accepted"],summary["duplicates"],summary["rejected_positions"]),(1,1,[3]))
        self.assertNotIn("private",reports.display(summary))

    def test_no_incomplete_or_hidden_turn(self):
        value=b'data: {"choices":[{"delta":{"reasoning_content":"private"}}]}\n\n'
        out=[]
        with self.assertRaisesRegex(monitor.Halt,"stream"):
            runtime.stream(io.BytesIO(value),runtime.NOW(),out.append)
        self.assertFalse(out)

    def test_session(self):
        w=Watch()
        found=[]
        def intercept(path,**kwargs):
            self.assertEqual(path.stat().st_mode&0o077,0)
            found.append((path,json.loads(path.read_text())))
            w.stop.set()
        with patch("builtins.print",side_effect=intercept), patch.object(runtime,"note"):
            runtime.serve(18233,"u"*43,w)
        self.assertFalse(found[0][0].exists())
        self.assertEqual(found[0][1]["base_url"],"http://127.0.0.1:18233/v1")


@unittest.skipUnless(sys.platform=="darwin","requires the macOS sandbox")
class LocalService(Directory):
    def test_launcher(self):
        template=Path(__file__).with_name("stub_server.py").resolve()
        server=self.folder/"stub"
        import shlex
        server.write_text("#!/bin/sh\nexec "+shlex.join([sys.executable,"-IBS",str(template)])+' "$@"\n')
        server.chmod(0o700)
        self.assertEqual(engine.version(str(server), runtime.clean()), "0.9.0")
        model = self.folder/"tiny.gguf"
        model.write_bytes(DATA)
        for draft in (None,model):
            w=Watch()
            record=runtime.header(w,"0.9.0","large","meta" if draft else "none")
            with runtime.service(server,"large",model,draft,w) as (port,key,load):
                record["load_s"]=load
                with contextlib.redirect_stderr(io.StringIO()):
                    runtime.probe(port,key,w,record)
                record["result"]="ok"
                wire=json.dumps(metrics.validate(record))
                for forbidden in ["Hidden.", "Answer.", str(model),key,metrics.PROMPTS[0]]:
                    self.assertNotIn(forbidden,wire)
                with patch.object(desktop,"send") as push:
                    cancel=Event()
                    answer=desktop.turn(port,key,w,[runtime.one("hi")],cancel)
                    self.assertEqual(answer,{"role":"assistant","content":"Answer."})
                    for prompt in ("short","full"):
                        self.assertIsNone(desktop.turn(port,key,w,[runtime.one(prompt)],cancel))
                    cancel.set()
                    self.assertIsNone(desktop.turn(port,key,w,[runtime.one("hi")],cancel))
                    self.assertNotIn("Hidden.",str(push.call_args_list))
            with socket.socket() as test:
                self.assertNotEqual(test.connect_ex((runtime.HOST,port)),0)
