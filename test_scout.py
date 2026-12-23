"""Offline regression tests. Run python -B test_scout.py in this directory."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import catalog
import scout
import engines
import hardware
import local_models
from types import SimpleNamespace


class ScoutTests(unittest.TestCase):
    def setUp(self):
        catalog.CACHE.mkdir(parents=True,exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=catalog.CACHE)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.enterContext(patch.object(catalog, "CACHE", self.data))
        self.enterContext(patch.multiple(scout, DATA=self.data, CACHE=self.data, MEDIA=self.data/"media.json", LIB=self.data/"library.json", STATUS=self.data/"status.json"))

    def machine(self, **changes):
        base = dict(total=24*scout.GIB, free=10*scout.GIB, gpuRam=16*scout.GIB,
                    gpuFree=8*scout.GIB, unified=True,runtimes={"vision":True,"chat":True})
        base.update(changes)
        return base

    def test_verdict(self):
        for size, rank in [(9, 0), (10, 1), (19, 1), (20, 2)]:
            self.assertEqual(hardware.budget(self.machine(),size*scout.GIB,0)["rank"],rank)

    def test_kv(self):
        with patch.object(catalog,"get",return_value=dict(num_hidden_layers=32, num_key_value_heads=8,
                          num_attention_heads=32, hidden_size=4096)):
            self.assertEqual(catalog.kv_estimate({"tags":["base_model:org/base"]}, 0, 100)[0], 4*scout.GIB)
        self.assertEqual(catalog.kv_estimate({}, 3, 100)[0], 0)

    def test_shards_and_display(self):
        files = [dict(rfilename=name+".gguf", size=120) for name in
                 ["model-Q4_K_M-00001-of-00002", "model-Q4_K_M-00002-of-00002",
                  "other-Q8_0-00001-of-00003", "mmproj", "imatrix", "draft-Q4", "dspark-x",
                  "../escape", "<img src='bad'>"]]
        qs = catalog.variants(files)
        self.assertEqual([(q["label"], q["size"]) for q in qs], [("Q4_K_M",240)])
        self.assertFalse(catalog.REPO.fullmatch("user/<img src=x>"))
        self.assertIn("textFormat: Text.PlainText", (catalog.ROOT/"ui/ScoutPanel.qml").read_text())

    def test_cache(self):
        path = self.data/"popular.json"
        catalog.save(path, dict(schema=2, time=500, rows=[{"repo":"org/test"}]))
        with patch.object(catalog,"get",side_effect=OSError), patch.object(catalog,"emit") as emit:
            with patch("time.time",return_value=500+86399):
                catalog.catalog()
                catalog.get.assert_not_called()
                self.assertFalse(emit.call_args.args[0]["stale"])
            with patch("time.time",return_value=500+86400):
                emit.reset_mock()
                catalog.catalog()
                self.assertTrue(emit.call_args_list[0].args[0]["stale"])
                self.assertEqual(emit.call_args_list[0].args[0]["rows"][0]["repo"], "org/test")

    def test_download_deadline(self):
        self.assertEqual(scout.download_deadline(1),900)
        self.assertEqual(scout.download_deadline(scout.GIB+1),2048)
        self.assertEqual(scout.download_deadline(8*scout.GIB),14400)

    def test_install_and_pi(self):
        blob = b"GGUFtest"
        sha = hashlib.sha256(blob).hexdigest()
        q = dict(label="Q4", size=len(blob), files=[["test.gguf",len(blob),sha]])
        row = dict(recipe="",public=True,repo="org/test",sha="a"*40, quants=[q], kv=0, group=0, gated=False, ctx=32768)
        catalog.save(self.data/"popular.json",dict(rows=[row]))
        with patch.object(scout,"urlopen",return_value=BytesIO(b"GGUFfail")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                scout.download(self.data/"bad",q,[[row["repo"],row["sha"]]])
        items = {}
        self.enterContext(patch.object(scout,"revision_info",return_value=dict(siblings=[
            dict(rfilename="test.gguf",size=len(blob),lfs=dict(sha256=sha))])))
        
        with patch.object(scout,"urlopen",return_value=BytesIO(blob)) as get:
            uid = scout.install("popular",row["repo"],row["sha"],0,self.machine(),items)
            self.assertIn("/resolve/"+row["sha"]+"/",get.call_args.args[0].full_url)
        self.assertEqual((self.data/uid/"test.gguf").read_bytes(),blob)
        self.assertEqual(scout.installed()[uid]["engine"], "chat")
        ext = Path.home()/".pi/agent/extensions/model-scout.ts"
        if not ext.is_file() or not scout.shutil.which("node"):
            return
        script = ext.read_text().replace('join(homedir(), ".config/omarchy/plugins/io.github.xxtj1xx.model-scout/data")',
                                         json.dumps(str(self.data))).replace("export default function (pi)", "function register(pi)")
        script += '\nregister({registerProvider: (id, config) => console.log(JSON.stringify([id,config.models]))})'
        result = subprocess.check_output(["node","--input-type=module-typescript","-e",script])
        provider, models = json.loads(result)
        self.assertEqual(provider,"model-scout")
        self.assertEqual(models[0]["baseUrl"],f"http://127.0.0.1:{items[uid]['port']}/v1")
        self.assertEqual(models[0]["id"],items[uid]["id"])


    def test_metadata_policy(self):
        for license in ("mit","apache-2.0","other","unknown","apache-2.0-or-commercial"):
            row = dict(private=False,gated=False,tags=["license:"+license])
            self.assertEqual(catalog.policy(row),license in ("mit","apache-2.0"))
            self.assertFalse(catalog.policy(dict(row,gated="auto")))
            self.assertFalse(catalog.policy(dict(row,private=True)))
        self.assertFalse(catalog.policy(dict(tags=["license:mit"])))

    def test_projector(self):
        def rec(name):
            return dict(rfilename=name,size=3,lfs={"sha256":"a"*64})
        files = [rec("mmproj-Wrong-F16.gguf"),rec("mmproj-Right-F16.gguf"),rec("mmproj-Q8_0.gguf")]
        self.assertEqual(catalog.projector(files,"Right-Q4_K_M.gguf")[0],files[1]["rfilename"])
        self.assertIsNone(catalog.projector(files[:2],"Different-Q4_0.gguf"))
        self.assertIsNone(catalog.projector([dict(files[2],lfs={})],"Right-Q4_0.gguf"))
        self.assertIsNone(catalog.projector([rec("other/mmproj-F16.gguf")],"subdir/Right.gguf"))
        with patch.object(catalog,"get",return_value=dict(sha="b"*40,pipeline_tag="image-text-to-text",
              siblings=files+[rec("Right-Q4_K_M.gguf")],tags=["license:mit"],gated=False,private=False)):
            row = catalog.detail("org/test")
        q = row["quants"][0]
        self.assertEqual(q["size"],6)
        self.assertEqual(len(q["files"]),2)
        self.assertEqual(q["projector"],"mmproj-Right-F16.gguf")

    def test_per_type_verdict(self):
        for group, weights, kv, extra, rank in [
                (0,5,4,0,0),(1,7,4,0,1),(2,10,0,5,1),(3,7,0,1,0),(4,30,0,0,2)]:
            row = dict(group=group,kv=kv*scout.GIB,extra=extra*scout.GIB)
            variants = [dict(peak_ram_gib=weights+extra,peak_gpu_gib=weights)] if extra else None
            plan = hardware.budget(self.machine(), weights*scout.GIB,row["kv"],variants)
            self.assertEqual(plan["rank"],rank)

    def test_recipe_bundles(self):
        for pair in catalog.recipes():
            spec = pair[1]
            def fake(repo,sha):
                artifact = next(a for a in spec["artifacts"] if a["repo"]==repo)
                return dict(id=repo,sha=sha,private=False,gated=False,tags=["license:mit"],
                            siblings=[dict(rfilename=n,size=100,lfs=dict(sha256="3"*64)) for n in artifact["files"]])
            with patch.object(catalog,"revision_info",side_effect=fake):
                row = catalog.bundle(pair)
            q = row["quants"][0]
            self.assertEqual(len(q["files"]),3 if row["group"]==2 else 4)
            self.assertEqual(q["size"],100*len(q["files"]))
            self.assertEqual(len(q["sources"]),len(q["files"]))
            self.assertEqual(row["runtime"],spec["runtime"])

    def mock_spec(self, exe, devices=("render",)):
        return dict(command=[exe],image="local@sha256:"+"a"*64,port=9999,
                    run=dict(devices=list(devices)),gpus=["synthetic"],
                    inputs=dict(key=dict(env="TEST_TOKEN"),model=dict(arg="--models"),
                                text_encoder=dict(arg="--llm"),vae=dict(arg="--vae")))

    def test_hardened_argv(self):
        for kind,exe in zip(("chat","vision","sdcpp","acestep"),
                            ("llama-server","llama-server","sd-server","ace-server")):
            out = SimpleNamespace(returncode=0,stdout="Vulkan0",stderr="no GGUF models found")
            with patch.object(engines,"output",return_value="--mmproj FILE"),patch.object(engines.sp,"run",return_value=out),patch.object(engines.shutil,"which",return_value="podman"):
                engine = engines.probe("demo",dict(vendor="synthetic",family="gpu",render_node="/dev/dri/renderD999"),self.mock_spec(exe))
            engine["inputs"]["model"]["arg"]="--models" if kind=="acestep" else "--diffusion-model"
            item = dict(id="test",port=31415,engine=kind,file="test.gguf",ctx=32768,projector="proj.gguf",
                        recipe="image",roles=dict(model="main",text_encoder="enc",vae="vae"))
            with patch.object(engines,"recipes",return_value={"image":dict(server=dict(args=["--steps","5"]),variant=[{}])}):
                cmd = engines.command(engine,item,self.data)
            for flag in ("--pull=never","--cap-drop=all","--read-only","--security-opt=no-new-privileges",
                         f"127.0.0.1:31415:{engine['port']}",str(self.data)+":/models:ro",engine["key"]):
                self.assertIn(flag,cmd)
            if kind=="vision":
                self.assertEqual(cmd[cmd.index("--mmproj")+1],"/models/proj.gguf")
            if kind=="sdcpp":
                for arg in ("--llm","--vae","--diffusion-model","--steps"):
                    self.assertIn(arg,cmd)
            if kind=="acestep":
                self.assertEqual(cmd[cmd.index("--models")+1],"/models")

    def test_runtime_fail_closed(self):
        with patch.object(engines,"probe",return_value=None):
            self.assertEqual(engines.detect({}),{})
        with patch.object(engines,"output",return_value="found"),patch.object(engines.sp,"run",
             return_value=SimpleNamespace(returncode=0,stdout="CPU only",stderr="")):
            self.assertIsNone(engines.probe("demo",dict(vendor="synthetic",family="mock",render_node="/dev/dri/renderD987"),self.mock_spec("sd-server")))

    def test_backend_devices(self):
        cases = [(["cdi-nvidia"],"CUDA","nvidia.com/gpu=GPU-test"),
                 (["render","kfd"],"ROCm","/dev/kfd"),(["render"],"Vulkan","/dev/dri/renderD997")]
        for devices,backend,node in cases:
            result = SimpleNamespace(returncode=0,stdout=backend+"0",stderr="")
            gpu = dict(vendor="synthetic",family="mock",nvidia_uuid="GPU-test",render_node="/dev/dri/renderD997")
            with patch.object(engines,"output",return_value="image"),patch.object(engines.sp,"run",return_value=result),patch.object(engines.shutil,"which",return_value="podman"):
                runtime = engines.probe("demo",gpu,self.mock_spec("llama-server",devices))
                self.assertEqual(runtime["backend"],backend)
                self.assertIn(node,runtime["args"])

    def test_no_gpu_and_malformed_profile(self):
        for profile in ("", "bad", "{}", '{"gpus":[null,{}]}'):
            with patch.object(engines,"output",return_value=profile):
                self.assertEqual(hardware.summary(hardware.profile())["backend"],"Browse only")

    def test_discrete_vs_shared(self):
        gb = scout.GIB
        variants = [dict(peak_ram_gib=15,peak_gpu_gib=15),dict(peak_ram_gib=4,peak_gpu_gib=9)]
        shared = hardware.budget(self.machine(),9*gb,0,variants)
        self.assertEqual((shared["rank"],shared["host"],shared["variant"]),(1,15*gb,0))
        discrete = hardware.budget(self.machine(unified=False,gpuFree=12*gb),9*gb,0,variants)
        self.assertEqual((discrete["rank"],discrete["host"],discrete["variant"]),(0,4*gb,1))
        for free,capacity,rank in [(5,10,1),(5,7,2),(9,10,0)]:
            plan=hardware.budget(self.machine(unified=False,gpuFree=free*gb,gpuRam=capacity*gb),9*gb,0,variants)
            self.assertEqual(plan["rank"],rank)

    def test_chat_spill_and_extremes(self):
        gb=scout.GIB
        self.assertEqual(hardware.budget(self.machine(total=3*gb,free=gb),2*gb,0)["rank"],2)
        self.assertEqual(hardware.budget(self.machine(total=256*gb,free=128*gb),100*gb,0)["rank"],0)
        self.assertEqual(hardware.budget(self.machine(unified=False),14*gb,0)["rank"],0)
        self.assertEqual(hardware.budget(self.machine(),14*gb,0)["rank"],1)
        self.assertNotEqual(hardware.budget(self.machine(unified=False,gpuFree=None),gb,0)["rank"],0)

    def test_discrete_live_usage(self):
        with patch.object(engines,"output",return_value="2048"):
            self.assertEqual(hardware.free_gpu(dict(unified=False,nvidia_uuid="x"),4*scout.GIB,{}),2*scout.GIB)
        (self.data/"mem_info_vram_used").write_text("200")
        self.assertEqual(hardware.free_gpu(dict(unified=False,sysfs=self.data),1000,{}),800)
        self.assertIsNone(hardware.free_gpu(dict(unified=False),1000,{}))

    def test_authenticated_readiness(self):
        for kind,obj in [("chat",{"data":[{"id":"ok"}]}),("vision",{"data":[{"id":"ok"}]}),
                         ("sdcpp",{"state":"ready"}),("acestep",{"models":dict(lm=1,dit=1,vae=1,embedding=1)})]:
            item=dict(engine=kind,id="ok",port=1)
            with patch.object(engines,"request",side_effect=[(401,b""),(200,json.dumps(obj))]):
                self.assertTrue(engines.ready(item,"test"))
            with patch.object(engines,"request",return_value=(200,b"{}")):
                with self.assertRaises(ValueError):
                    engines.ready(item,"test")
        with patch.object(engines,"request",side_effect=[(403,b""),(200,b'{"models":{"lm":1}}')]):
            self.assertFalse(engines.ready(item,"test"))

    def test_disk_and_restart(self):
        blobs = [b"GGUFok",b"GGUFproj"]
        files = [[str(i)+".gguf",len(b),hashlib.sha256(b).hexdigest()] for i,b in enumerate(blobs)]
        q = dict(files=files,size=sum(map(len,blobs)),label="test")
        row = dict(public=True,gated=False,repo="a/b",recipe="",sha="a"*40,group=1,quants=[q],kv=0,ctx=32768)
        catalog.save(self.data/"popular.json",dict(rows=[row]))
        call = lambda: scout.install("popular","a/b","a"*40,0,self.machine(),{})
        with self.assertRaisesRegex(ValueError,"projector"):
            call()
        q["projector"]="1.gguf"
        catalog.save(self.data/"popular.json",dict(rows=[row]))
        self.enterContext(patch.object(scout,"check_sources",return_value=[("a/b","a"*40)]*2))
        with patch.object(scout.shutil,"disk_usage",return_value=SimpleNamespace(free=1)):
            with self.assertRaisesRegex(ValueError,"disk"):
                call()
        with patch.object(scout,"urlopen",side_effect=[BytesIO(blobs[0]),ConnectionResetError()]):
            with self.assertRaises(ConnectionResetError):
                call()
        self.assertFalse(scout.LIB.exists())
        self.assertFalse(list(self.data.rglob("*.part")))
        with patch.object(scout,"urlopen",return_value=BytesIO(blobs[1])) as get:
            uid=call()
            get.assert_called_once()
        self.assertEqual(scout.installed()[uid]["projector"],"1.gguf")

    def test_backend_install_gates(self):
        for fields in (dict(public=False),dict(gated=True),dict(group=4),dict(kv=10**15)):
            row = dict(repo="a/b",sha="a"*40,public=True,gated=False,recipe="",group=0,
                       quants=[dict(size=3,files=[["a.gguf",3,"a"*64]])],kv=0)
            row.update(fields)
            catalog.save(self.data/"popular.json",dict(rows=[row]))
            with patch.object(scout,"urlopen") as download, self.assertRaises(ValueError):
                scout.install("popular","a/b","a"*40,0,self.machine(),{})
            download.assert_not_called()


    def recommendation_fixture(self,group):
        def make(name, size, downloads):
            quant = dict(label="Q4_K_M",size=size*scout.GIB,files=[["example-Q4_K_M.gguf",size*scout.GIB,"a"*64]])
            if group==1:
                quant["projector"]="mmproj.gguf"
            return dict(repo="example/"+name,group=group,sha="b"*40,kv=0,
                        public=True,gated=False,recipe=name if group>=2 else "",
                        downloads=downloads,likes=100,date="2025-10-10",quants=[quant])
        return [make("Large",9,5000),make("Small",2,500)]

    def pick(self,rows,hw):
        from recommend import recommendation
        group = rows[0]["group"]
        for row in rows:
            for q in row["quants"]:
                q.update(hardware.budget(hw,q["size"],row["kv"]))
        return recommendation(rows,group,hw,hardware.KINDS[group])

    def test_picks_follow_live_memory_in_each_group(self):
        gb=scout.GIB
        for group,kind in enumerate(hardware.KINDS):
            with self.subTest(category=kind):
                rows=self.recommendation_fixture(group)
                hw=self.machine(runtimes={kind:True},disk=100*gb,free=16*gb)
                self.assertEqual(self.pick(rows,hw)["repo"],"example/Large")
                hw.update(total=8*gb,free=3*gb)
                self.assertEqual(self.pick(rows,hw)["repo"],"example/Small")
                hw.update(free=gb)
                later=self.pick(rows,hw)
                self.assertEqual(later["rank"],1)
                self.assertIn("Free memory",later["why"])
                hw.update(total=5*gb)
                empty=self.pick(rows,hw)
                self.assertIn("empty",empty)
                self.assertNotIn("repo",empty)
                self.assertNotIn("rank",empty)

    def test_quant_quality_and_fit_priority(self):
        rows=self.recommendation_fixture(0)
        hw=self.machine(runtimes={"chat":True},disk=100*scout.GIB)
        rows[0]["quants"][0]["label"]="IQ1_S"
        self.assertEqual(self.pick(rows,hw)["repo"],"example/Small")
        rows[0]["quants"][0]["label"]="Q4_K_M"
        self.assertEqual(self.pick(rows,hw)["repo"],"example/Small")
        hw.update(free=scout.GIB*6)
        rows[1]["quants"][0]["label"]="Q3_K_M"
        self.assertEqual(self.pick(rows,hw)["rank"],0)
        rows[1]["quants"].append(dict(rows[1]["quants"][0],label="Q4_K_M"))
        self.assertEqual(self.pick(rows,hw)["index"],1)
        self.assertIn("15%",self.pick(rows,hw)["why"])

    def test_likes_recency_and_install_gates(self):
        rows=self.recommendation_fixture(0)
        hw=self.machine(runtimes={"chat":True},disk=100*scout.GIB,free=16*scout.GIB)
        rows[1].update(downloads=5000,likes=101)
        self.assertEqual(self.pick(rows,hw)["repo"],"example/Small")
        rows[1].update(likes=100,date="2024-01-01")
        self.assertEqual(self.pick(rows,hw)["repo"],"example/Large")
        rows[0]["public"]=False
        rows[1]["gated"]=True
        self.assertIn("empty",self.pick(rows,hw))
        rows[1]["gated"]=False
        hw.update(disk=scout.GIB)
        self.assertIn("disk",self.pick(rows,hw)["empty"])
        hw.update(runtimes={})
        self.assertIn("No runtime",self.pick(rows,hw)["empty"])

    def test_empty_card_has_no_install_control(self):
        ui = (catalog.ROOT/"ui/ScoutPanel.qml").read_text()
        self.assertIn("visible:hero.eligible",ui)
        self.assertIn("enabled:hero.eligible",ui)
        self.assertIn("hero.pick.empty",ui)
        self.assertIn("root.install(hero.pick,hero.pick.index)",ui)
        rows=self.recommendation_fixture(1)
        for row in rows:
            row["quants"][0].pop("projector")
        hw=self.machine(runtimes={"vision":True},disk=100*scout.GIB)
        self.assertIn("empty",self.pick(rows,hw))

    def test_pick_carries_files_and_panel_shows_installed_state(self):
        rows=self.recommendation_fixture(0)
        hw=self.machine(runtimes={"chat":True},disk=100*scout.GIB,free=16*scout.GIB)
        pick=self.pick(rows,hw)
        # The panel matches a pick against Library entries by
        # repo + revision + exact file set, so the pick must carry files.
        self.assertEqual(pick["files"],rows[0]["quants"][0]["files"])
        ui = (catalog.ROOT/"ui/ScoutPanel.qml").read_text()
        self.assertIn("function installedItem(repo,sha,files)",ui)
        self.assertIn("root.installedItem(pick.repo,pick.sha,pick.files)",ui)
        self.assertIn("root.installedItem(info.repo,info.sha,q.files)",ui)
        self.assertIn('"Installed ✓"',ui)
        self.assertIn('"Running ✓"',ui)

    def test_recover_complete_transfer(self):
        blob = b"GGUFverified"
        q = dict(label="pipeline",size=len(blob),files=[["model.gguf",len(blob),hashlib.sha256(blob).hexdigest()]])
        part = self.data/"download.part"
        dest = self.data/"model.gguf"
        for data in (blob,b"GGUFbroken!!",blob[:-1]):
            with self.subTest(data=data):
                dest.unlink(missing_ok=True)
                part.write_bytes(data)
                with patch.object(scout,"urlopen",return_value=BytesIO(blob)) as fetch:
                    scout.download(self.data,q,[("org/model","a"*40)])
                    self.assertEqual(fetch.call_count,int(data!=blob))
                self.assertEqual(dest.read_bytes(),blob)
                self.assertFalse(part.exists())

    def test_deadline_during_blocked_read(self):
        import time
        class Blocked(BytesIO):
            def read(self,n):
                time.sleep(0.6)
                return super().read(n)
        blob = b"GGUFok"
        q = dict(label="test",size=len(blob),files=[["model.gguf",len(blob),hashlib.sha256(blob).hexdigest()]])
        with patch.object(scout,"download_deadline",return_value=.05), patch.object(scout,"urlopen",return_value=Blocked(blob)):
            start=time.monotonic()
            with self.assertRaisesRegex(ValueError,"Download timed out"):
                scout.download(self.data,q,[("org/model","a"*40)])
            self.assertLess(time.monotonic()-start,.5)
        self.assertFalse((self.data/"download.part").exists())
        self.assertFalse((self.data/"model.gguf").exists())

    def test_failed_lookup_never_reports_stopped_or_launches(self):
        uid = "a"*16
        items = {uid:dict(engine="chat")}
        catalog.save(scout.LIB,items)
        for error in (FileNotFoundError(),subprocess.TimeoutExpired("podman",12),
                      subprocess.CalledProcessError(1,"podman")):
            with patch.object(scout.sp,"check_output",side_effect=error):
                self.assertIsNone(scout.library()["items"][uid]["running"])
                with self.assertRaisesRegex(ValueError,"Podman"):
                    scout.start(uid,items,{})
                scout.action("stop",uid)
                self.assertIn("Failed",scout.library()["message"])

    def test_container_lookup(self):
        with patch.object(scout.sp,"check_output") as query:
            query.return_value = ""
            self.assertIsNone(scout.container("test"))
            query.return_value = "a"*64+"\n"
            self.assertEqual(scout.container("test"),"a"*64)
            query.return_value += "b"*64
            with self.assertRaisesRegex(ValueError,"Podman"):
                scout.container("test")

    def test_disk_retry_in_catalog_and_pick(self):
        row = self.recommendation_fixture(0)[0]
        q = row["quants"][0]
        q.update(size=30,files=[["a.gguf",20,"a"*64],["b.gguf",10,"b"*64]])
        hw = self.machine(runtimes={"chat":True},disk=scout.GIB+10,free=16*scout.GIB)
        uid = catalog.install_id(row["repo"],row["sha"],q["files"],"chat")
        with patch.object(catalog,"DATA",self.data/"installed"):
            hardware.present(dict(rows=[row]),hw)
            self.assertEqual(q["blocked"],"Not enough disk")
            folder = catalog.CACHE/uid
            folder.mkdir()
            part = folder/"download.part"
            part.write_bytes(b"x"*19)
            self.assertEqual(catalog.download_bytes(row,q,"chat"),30)
            part.write_bytes(b"x"*20)
            self.assertEqual(catalog.download_bytes(row,q,"chat"),10)
            part.rename(folder/"a.gguf")
            result = hardware.present(dict(rows=[row]),hw)
            self.assertEqual(q["remaining"],10)
            self.assertEqual(q["blocked"],"")
            self.assertEqual(result["picks"][0]["repo"],row["repo"])
            with patch.object(scout.shutil,"disk_usage",return_value=SimpleNamespace(free=hw["disk"])):
                with self.assertRaisesRegex(ValueError,"disk"):
                    scout.download(folder,q,[])
            self.assertFalse((folder/"a.gguf").exists())

    def test_stop_during_install(self):
        import fcntl
        uid="a"*16
        catalog.save(scout.LIB,{uid:dict(engine="chat")})
        with (self.data/"lock").open("w") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            scout.status("Downloading")
            with patch.object(scout,"container",return_value="f"*64),patch.object(scout.sp,"run") as run:
                scout.action("stop",uid)
                self.assertEqual(run.call_count,1)
                self.assertEqual(run.call_args.args[0],["podman","stop","f"*64])
            self.assertEqual(catalog.read(scout.STATUS)["message"],"Downloading")

    def test_missing_shared_telemetry(self):
        self.assertIsNone(hardware.free_gpu(dict(unified=True),4*scout.GIB,{}))
        self.assertEqual(hardware.free_gpu(dict(unified=True),4*scout.GIB,{"GPUActive":0}),4*scout.GIB)

    def test_legacy_cache_refresh(self):
        path=self.data/"popular.json"
        catalog.save(path,dict(schema=1,time=100,rows=[{"repo":"legacy/item"}]))
        published=[]
        with patch.object(catalog,"discover",return_value=[]),patch.object(catalog,"recipes",return_value=[]):
            catalog.catalog(publish=lambda obj: published.append(hardware.present(obj,self.machine())))
        self.assertFalse(any(x.get("rows") for x in published))

    def test_empty_refresh_removes_stale_matches(self):
        path=self.data/"popular.json"
        catalog.save(path,dict(schema=2,time=100,rows=[{"repo":"org/removed"}]))
        messages=[]
        with patch.object(catalog,"discover",return_value=[]),patch.object(catalog,"recipes",return_value=[]):
            catalog.catalog(force=True,publish=messages.append)
        self.assertEqual([o["rows"] for o in messages if "rows" in o][-1],[])
        self.assertFalse(catalog.read(path,{}).get("rows"))

    def test_priority_for_vision_with_projector(self):
        files=[dict(rfilename=n,size=10,lfs=dict(sha256="a"*64))
               for n in ("Mini-Q4_K_M.gguf","mmproj-Mini-F16.gguf")]
        with patch.object(catalog,"get",return_value=dict(sha="c"*40,pipeline_tag="text-generation",
                siblings=files,tags=["license:mit"],private=False,gated=False)):
            row=catalog.detail("org/mini")
        self.assertEqual(row["group"],1)
        self.assertEqual(row["quants"][0]["projector"],"mmproj-Mini-F16.gguf")

    def test_unrelated_projector_is_not_a_match(self):
        other=dict(rfilename="mmproj-Alpha-12B-f16.gguf",size=100,lfs=dict(sha256="b"*64))
        self.assertIsNone(catalog.projector([other],"Alpha-1-Q4_K_M.gguf"))

    def test_runtime_switch_reuses_bundle(self):
        blobs = {"model.gguf":b"GGUFmodel","enc.gguf":b"GGUFenc","vae.safetensors":b"vae"}
        art = dict(repo="org/img",revision="b"*40,files=list(blobs),model="model.gguf",text_encoder="enc.gguf",vae="vae.safetensors")
        specs = [(n,dict(kind="image",runtime=n+"-rt",name="Img",artifacts=[art],variant=[dict(peak_ram_gib=1,peak_gpu_gib=1)]))
                 for n in ("img-cuda","img-vulkan")]
        info = dict(id="org/img",sha="b"*40,private=False,gated=False,tags=["license:mit"],
                    siblings=[dict(rfilename=n,size=len(b),lfs=dict(sha256=hashlib.sha256(b).hexdigest())) for n,b in blobs.items()])
        hw = self.machine(runtimes={"sdcpp":dict(stem="img-vulkan-rt")},disk=100*scout.GIB)
        with patch.object(catalog,"revision_info",return_value=info),patch.object(scout,"revision_info",return_value=info),\
                patch.object(engines,"recipes",return_value=specs):
            row = catalog.bundle(specs[1])
            catalog.save(self.data/"popular.json",dict(schema=2,time=1,rows=[row]))
            uid = hashlib.sha256(json.dumps(["org/img","b"*40,row["quants"][0]["files"],"sdcpp"]).encode()).hexdigest()[:16]
            (self.data/uid).mkdir()
            for n,b in blobs.items():
                (self.data/uid/n).write_bytes(b)
            items = {uid:dict(recipe="img-cuda",roles={},port=1)}
            with patch.object(scout,"urlopen",side_effect=AssertionError("download")):
                self.assertEqual(scout.install("popular","org/img","b"*40,0,hw,items,"img-vulkan"),uid)
        self.assertEqual(catalog.read(scout.MEDIA)[uid]["recipe"],"img-vulkan")
        self.assertEqual(items[uid]["roles"]["model"],"model.gguf")

    def test_reuse_downloaded_weights_and_only_fetch_projector(self):
        uid = "d"*16
        original = self.data/uid
        original.mkdir()
        blob = b"GGUFweights"
        proj = b"GGUFprojector"
        record = ["original.gguf",len(blob),hashlib.sha256(blob).hexdigest()]
        (original/record[0]).write_bytes(blob)
        items = {uid:dict(files=[record],revision="old",recipe="")}
        files = [["renamed.gguf",*record[1:]]]
        self.assertEqual(scout.matching_install(items,files,""),uid)
        files.append(["mmproj.gguf",len(proj),hashlib.sha256(proj).hexdigest()])
        self.assertIsNone(scout.matching_install(items,files,""))
        q = dict(files=files,size=len(blob)+len(proj),label="Q4")
        row = dict(repo="a/b",sha="f"*40)
        index = catalog.local_files(items,self.data)
        self.assertEqual(catalog.download_bytes(row,q,"vision",index),len(proj))
        folder = self.data/"new"
        scout.reuse_files(folder,files,items)
        with patch.object(scout,"urlopen",return_value=BytesIO(proj)) as get:
            scout.download(folder,q,[("a/b","f"*40)]*2)
            get.assert_called_once()
            self.assertTrue(get.call_args.args[0].full_url.endswith("mmproj.gguf"))
        self.assertTrue((folder/"renamed.gguf").samefile(original/record[0]))
        (original/record[0]).unlink()
        self.assertIsNone(scout.matching_install(items,[record],""))

    def test_npu_existing_and_memory_rank(self):
        folder = self.data/"Qwen3-4B"
        folder.mkdir()
        (folder/"model.bin").write_bytes(b"abc")
        models = {key:dict(files=[["model.bin",3,"a"*64]],repo="OpenVINO/Qwen3-"+key+"B",sha="f"*40)
                  for key in ("0.6","1.7","4")}
        with patch.multiple(local_models,MODELS=models,NPU=self.data,DATA=self.data),patch.object(local_models,"probe",return_value=dict(ready=True)):
            result = local_models.inventory(12*scout.GIB)
            self.assertTrue(result["models"][0]["local"])
            self.assertEqual(result["models"][0]["key"],"4")
            self.assertEqual(local_models.inventory(8*scout.GIB)["models"][0]["key"],"1.7")
            self.assertEqual(local_models.inventory(6*scout.GIB)["models"][0]["key"],"0.6")
            self.assertIn("Already",local_models.install("4",None))
            with self.assertRaisesRegex(ValueError,"RAM"):
                local_models.run("4","hello",2*scout.GIB)
            with self.assertRaisesRegex(ValueError,"damaged"):
                local_models.run("4","hello",12*scout.GIB)

    def test_npu_pins_and_unavailable_runtime(self):
        self.assertEqual(set(local_models.MODELS),set(local_models.RAM))
        for model in local_models.MODELS.values():
            self.assertRegex(model["sha"],"^[a-f0-9]{40}$")
            self.assertIn("openvino_model.bin",[f[0] for f in model["files"]])
            for name,size,digest in model["files"]:
                self.assertEqual(Path(name).name,name)
                self.assertGreater(size,0)
                self.assertRegex(digest,"^[a-f0-9]{64}$")
        with patch.object(local_models.sp,"check_output",side_effect=FileNotFoundError()):
            self.assertFalse(local_models.probe()["ready"])

    def test_missing_runtime_profile(self):
        with patch.object(engines,"output",return_value='{"gpus":null}'):
            self.assertEqual(hardware.profile()["runtimes"],{})

if __name__ == "__main__":
    unittest.main()

