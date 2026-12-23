import QtQuick
import QtTest
import Quickshell
import "Fixture.js" as Fixture

Item {
    id:host
    width:Fixture.compact ? 752 : 1110
    height:Fixture.compact ? 614 : 910
    Component { id:subject;ScoutPanel {anchors.fill:parent} }
    TestCase {
        name:"ScoutPanel"
        when:windowShown
        property var p
        function copy(obj) {return JSON.parse(JSON.stringify(obj))}
        function init() {
            p=createTemporaryObject(subject,host)
            verify(!!p)
            p.open({})
            p.scan.stdout.read(JSON.stringify(Fixture.testData.board))
            p.scan.finish()
            p.hub.stdout.read(JSON.stringify(Fixture.testData.catalog))
            p.hub.finish()
            wait(45)
        }
        function findText(item,text) {
            if (!item||!item.visible) return null
            if (item.text===text) return item
            for (let i=0;i<item.children.length;i++) {
                let child=findText(item.children[i],text)
                if(child) return child
            }
            return null
        }
        function button(label) {
            const item=findText(p.panel,label)
            verify(!!item,"No visible control named "+label)
            return item
        }
        function findButton(item,label) {
            if (!item || !item.visible) return null
            if (item.text===label && typeof item.clicked==="function") return item
            for (let i=0;i<item.children.length;i++) {
                const result=findButton(item.children[i],label)
                if (result) return result
            }
            return null
        }
        function click(label,scope) {
            const target=findButton(scope||p.panel,label)
            verify(!!target,"No button named "+label)
            verify(target.enabled,label+" disabled")
            mouseClick(target);wait(20)
        }
        function json(proc,data) {proc.stdout.read(JSON.stringify(data));wait(10)}
        function result(proc,data) {json(proc,data);proc.finish();wait(35)}
        function args(proc) {return Array.from(proc.command).slice(3)}
        function tab(i) {
            p.panel.forceActiveFocus()
            keyClick(Qt.Key_1+i,Qt.ControlModifier)
            tryCompare(p,"page",i)
        }
        function toBottom(view) {view.contentY=Math.max(0,view.contentHeight-view.height); wait(20)}
        function test_keyboard_and_close() {
            for (let i=1;i<6;i++) tab(i)
            tab(0)
            click("Q4_K_M ▾")
            verify(!!p.expanded)
            p.panel.forceActiveFocus()
            keyClick(Qt.Key_Escape)
            compare(p.expanded,null)
            verify(p.opened)
            click("✕")
            verify(!p.opened)
            p.open({})
            p.dismiss()
            verify(!p.opened)
        }
        function test_groups_and_filter() {
            compare(p.filteredRows.length,6)
            for (let i=0;i<5;i++) {
                click(p.groups[i])
                compare(p.group,i)
                verify(p.filteredRows.length>0)
                compare(p.results[0].card,true)
                verify(p.filteredRows.every(r=>r.group===i))
            }
            click("All")
            p.input.text="Granite"
            compare(p.results.length,1)
            verify(p.filteredRows[0].repo.includes("Granite"))
            p.input.clear()
            click("☐ Fits my machine")
            verify(!p.filteredRows.some(r=>r.group===4))
            click("☑ Fits my machine")
            compare(p.filteredRows.length,6)
        }
        function test_rapid_search_and_clear() {
            p.input.text="Granite"
            click("Search HF")
            compare(p.scope,"Granite")
            verify(p.hub.running)
            p.input.clear()
            p.input.textEdited()
            compare(p.pending.query,"")
            p.hub.finish()
            tryCompare(p,"scope","")
            verify(p.hub.running)
            result(p.hub,Fixture.testData.catalog)
            compare(p.results.length,11)
        }
        function test_download_targets_and_fingerprint() {
            click("CPU")
            compare(p.device,"CPU")
            result(p.hub,Fixture.testData.catalog)
            const data=copy(Fixture.testData.catalog)
            data.picks[0].fingerprint="abc123"
            p.db=data
            wait(30)
            click("Download ↓")
            compare(args(p.control),["download","popular",data.picks[0].repo,data.picks[0].sha,"0","","abc123","CPU"])
            result(p.control,{message:"Queued"})
            compare(p.page,5)
            verify(p.queueTest.running)
        }
        function test_downloaded_weights_across_revisions() {
            const data=copy(Fixture.testData.board)
            const item=data.models[1]
            const row=p.db.rows[0]
            const q=row.quants[1]
            item.hashes=[[q.files[0][1],q.files[0][2]]]
            item.revision="old-revision"
            item.repo="other/path"
            p.ingest(data)
            wait(30)
            compare(p.selected(row),1)
            compare(p.installedItem(row.repo,row.sha,q.files).key,item.key)
            verify(!!findText(p.panel,"Downloaded ✓"))
            click("Installed ✓")
            compare(p.page,1)
            compare(p.collectionView.chosen.key,item.key)
            verify(!p.control.running)
            tab(0)
            const next=copy(data)
            next.models[1].running=true
            next.models[1].hashes=[[row.quants[0].files[0][1],row.quants[0].files[0][2]]]
            p.ingest(next);wait(45)
            compare(p.selected(row),0)
            click("Running ✓")
            compare(p.page,1)
            verify(!p.control.running)
        }
        function test_partial_projector_not_complete() {
            const data=copy(Fixture.testData.board)
            const row=copy(p.db.rows[0])
            const q=row.quants[0]
            data.models[1].hashes=[[q.files[0][1],q.files[0][2]]]
            q.files.push(["mmproj.gguf",1234,"x"])
            p.ingest(data)
            verify(p.hasWeights(q))
            compare(p.installedItem(row.repo,row.sha,q.files),null)
            p.selectGoal("downloaded")
            compare(p.results.length,6)
            data.models[1].complete=false
            p.models=copy(data.models)
            compare(p.results.length,0)
        }
        function test_npu_and_speech_routes() {
            click("NPU")
            compare(p.goal,"npu")
            click("Use")
            compare(p.playView.optionA.key,"npu-4")
            compare(p.playView.optionA.device,"NPU")
            tab(0)
            click("GPU")
            compare(p.goal,"balanced")
            click("Speech")
            click("Use")
            compare(p.playView.optionA.key,"kokoro")
            compare(p.playView.optionA.device,"CPU")
            verify(!findButton(p.panel,"☐ Compare").enabled)
            verify(!!findButton(p.panel,"Save WAV"))
            p.useModel("whisper","CPU","transcribe")
            verify(!!findButton(p.panel,"Transcribe"))
        }
        function test_source_and_model_filters() {
            p.showLibrary("smol")
            const v=p.collectionView
            wait(30)
            compare(v.chosen.title,"SmolVLM2-2.2B-Instruct")
            v.source="Ollama"
            compare(v.rows.length,1)
            compare(v.chosen.key,"code")
            verify(!findButton(p.panel,"Remove"))
            v.source=""
            v.filterBox.text="whisper"
            compare(v.rows.length,1)
            compare(v.chosen.key,"whisper")
            v.filterBox.text="missing-model"
            compare(v.chosen,null)
            verify(!!findText(p.panel,"No matching local models"))
        }
        function test_unknown_server_and_stop_during_install() {
            const data=copy(Fixture.testData.board)
            data.models[1].running=null
            p.ingest(data)
            p.showLibrary(data.models[1].key)
            wait(35)
            toBottom(p.collectionView.detailView)
            click("Retry")
            verify(p.scan.running)
            data.models[1].running=true
            data.lib.busy=true
            result(p.scan,data)
            toBottom(p.collectionView.detailView)
            click("Stop")
            compare(Quickshell.last.slice(-2),["stop",data.models[1].key])
            verify(p.stopPending)
            verify(!findButton(p.panel,"Remove").enabled)
            compare(p.page,1)
        }
        function test_library_actions_require_confirmation() {
            const m=p.models[1]
            p.showLibrary(m.key)
            wait(30)
            toBottom(p.collectionView.detailView)
            click("Remove")
            compare(p.alert.args,["remove",m.key,m.signature])
            verify(!p.control.running)
            click("Back",p.alertBox)
            verify(!p.alert)
            verify(!p.control.running)
            click("Repair")
            click("Repair",p.alertBox)
            compare(args(p.control),["repair",m.key])
            result(p.control,{error:"No connection"})
            verify(p.failure)
            compare(p.page,1)
        }
        function test_queue_controls_and_cancel_confirmation() {
            tab(5)
            click("Resume")
            compare(args(p.control),["control",p.jobs[0].id,"resume"])
            result(p.control,{message:"Resumed"})
            const jobs=copy(p.jobs)
            jobs[0].state="downloading";jobs[0].speed=2014356;jobs[0].eta=140
            result(p.queueTest,{downloads:jobs})
            click("Pause")
            compare(args(p.control),["control",p.jobs[0].id,"pause"])
            result(p.control,{message:"Paused"})
            click("Cancel")
            verify(!p.control.running)
            click("Cancel transfer",p.alertBox)
            compare(args(p.control),["control",p.jobs[0].id,"cancel"])
            result(p.control,{message:"Cancelled"})
            jobs[0].state="cancelled"
            result(p.queueTest,{downloads:jobs})
            click("Clear")
            compare(args(p.control)[2],"clear")
        }
        function test_comparison_runs_in_sequence() {
            p.useModel("npu-4","NPU")
            wait(25)
            const v=p.playView
            v.promptBox.text="Test prompt"
            click("☐ Compare")
            verify(v.different)
            click("Run both")
            const w=v.workerTest
            compare(JSON.parse(w.sent).text,"Test prompt")
            compare(JSON.parse(w.sent).key,"npu-4")
            verify(!JSON.stringify(w.command).includes("Test prompt"))
            verify(v.busy)
            json(w,{delta:"First"})
            compare(v.resultA.partial,"First")
            result(w,{result:{title:"First",device:"NPU",text:"First answer"}})
            tryCompare(w,"running",true)
            compare(JSON.parse(w.sent).text,"Test prompt")
            verify(JSON.parse(w.sent).key!=="npu-4")
            result(w,{result:{title:"Second",device:"GPU",text:"Second answer"}})
            verify(!v.busy)
            compare(v.resultA.result.text,"First answer")
            compare(v.resultB.result.text,"Second answer")
            screenshot("compare")
            click("Clear")
            compare(v.resultA.result,null)
            compare(v.resultB.result,null)
            compare(v.promptBox.text,"")
        }
        function test_stop_skips_comparison_b() {
            p.useModel("smol","GPU","vision")
            const v=p.playView
            v.promptBox.text="Describe"
            v.picture.text="/tmp/example.png"
            wait(25)
            v.promptBox.forceActiveFocus()
            keyClick(Qt.Key_Return,Qt.ControlModifier)
            wait(30)
            verify(v.busy)
            compare(JSON.parse(v.workerTest.sent).image,"/tmp/example.png")
            click("Stop")
            verify(!v.busy)
            p.useModel("npu-4","NPU")
            wait(25)
            click("☐ Compare")
            v.promptBox.text="Compare"
            click("Run both")
            click("Stop")
            verify(!v.busy)
            compare(v.current,0)
        }
        function test_benchmarks_and_workload_exclusion() {
            p.benchmark("smol","CPU")
            wait(35)
            const v=p.benchView
            const last=v.records[2]
            v.compare(last)
            compare(v.a.at,last.at)
            click("Run benchmark")
            verify(v.busy)
            compare(JSON.parse(v.workerTest.sent),{key:"smol",device:"CPU",benchmark:true})
            p.useModel("npu-4","NPU")
            p.playView.promptBox.text="Hold"
            verify(!findButton(p.panel,"Ask NPU").enabled)
            result(v.workerTest,{result:{at:1800000000,title:"Measured",device:"CPU",tps:48.7}})
            verify(!v.busy)
            verify(v.last.includes("48.7"))
            verify(findButton(p.panel,"Ask NPU").enabled)
        }
        function test_storage_and_updates() {
            const data=copy(Fixture.testData.board)
            data.orphans=[{key:"abc",size:100,stamp:"stamp"}]
            data.updates.rows=[{key:"def",repo:"a/b",quant:"Q5",size:10,original:"a",revision:"b",reason:"New"}]
            p.ingest(data)
            p.storage()
            wait(30)
            click("Delete")
            compare(p.alert.args,["clear_part","abc","stamp"])
            keyClick(Qt.Key_Escape)
            verify(!p.alert)
            click("Updates · 1")
            click("Review")
            compare(p.alert.args,["upgrade","def","b"])
            verify(!p.control.running)
        }
        function test_offline_and_diagnostics() {
            const data=copy(Fixture.testData.board)
            data.prefs.online=false
            p.ingest(data)
            verify(!p.online)
            verify(!findButton(p.panel,"Search HF"))
            verify(!findButton(p.panel,"Download ↓").enabled)
            tab(4)
            toBottom(p.settingsView)
            click("Export diagnostics")
            compare(p.alert.args,["export"])
            click("Save report",p.alertBox)
            compare(args(p.control),["export"])
        }
        function screenshot(name) {
            if (!Fixture.screenshots) return
            wait(100)
            grabImage(p.panel).save(Fixture.screenshots+"/"+name+".png")
        }
        function test_pages() {
            for (let i=0;i<6;i++) {
                p.page=i
                wait(20)
                compare(p.page,i)
                screenshot(["discover","library","playground","benchmarks","hardware","downloads"][i])
            }
            p.page=0
            click("NPU")
            compare(p.device,"NPU")
            screenshot("npu")
        }
    }
}
