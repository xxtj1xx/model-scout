import QtQuick
import QtTest
import Quickshell
import "Fixture.js" as Fixture

Item {
    id:host
    width:Fixture.size[0]
    height:Fixture.size[1]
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
            compare(p.page,6)
            p.page=0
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
            wait(60) // Let the new page finish its layout before clicking by position.
        }
        function toBottom(view) {view.contentY=Math.max(0,view.contentHeight-view.height); wait(20)}
        function scrollTo(view,target) {
            wait(70)
            const y=target.mapToItem(view.contentItem,0,0).y
            view.contentY=Math.max(0,Math.min(view.contentHeight-view.height,y-view.height/2))
            wait(35)
        }
        function test_release_header_tracks_manifest() {
            const label=findChild(p.panel,"releaseVersion")
            verify(!!label)
            p.manifest={version:"3.2.0"}
            compare(label.text,p.manifest.version)
            p.manifest={version:"3.2.1"}
            compare(label.text,p.manifest.version)
        }
        function test_cool_mode_and_explicit_rescan() {
            click("Rescan")
            compare(args(p.scan),["dashboard","refresh"])
            result(p.scan,Fixture.testData.board)
            tab(4)
            wait(30)
            const toggle=findButton(p.settingsView,"Off")
            scrollTo(p.settingsView,toggle)
            mouseClick(toggle)
            wait(30)
            compare(args(p.control),["preference","coolMode","on"])
            result(p.control,{message:"Preferences saved"})
            const next=copy(Fixture.testData.board)
            next.prefs.coolMode=true
            result(p.scan,next)
            verify(p.cool)
            const data=copy(next.hw.sensors)
            data.cpuTemp=79
            result(p.sampler,data)
            verify(p.scan.running)
        }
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
            const request=["download","popular",data.picks[0].repo,data.picks[0].sha,"0","","abc123","CPU"]
            compare(args(p.control),["preview"].concat(request))
            result(p.control,{preview:{title:"Orchid 8B",source:"user/repo",revision:"abc123",license:"Apache 2.0",
                files:[{name:"model.gguf",size:1073741824,remaining:0,status:"Reuse"},{name:"vision.gguf",size:536870912,remaining:536870912,status:"Download"}],
                total:1610612736,reusable:1073741824,copies:0,partial:0,remaining:536870912,required:1610612736,free:2147483648,fits:true}})
            compare(p.page,0)
            verify(!p.control.running)
            compare(p.review.args,request)
            screenshot("review")
            click("Queue download")
            compare(p.review,null)
            compare(args(p.control),request)
            result(p.control,{message:"Queued"})
            compare(p.page,5)
            verify(p.queueTest.running)
        }
        function test_review_storage_existing_and_navigation() {
            const card=p.db.picks[0]
            p.install(card,0)
            result(p.control,{preview:{title:"Large download",files:[],fits:false,required:2048,free:1024}})
            click("Storage")
            compare(p.page,1)
            compare(p.collectionView.section,2)
            verify(!p.control.running)
            tab(0)
            p.install(card,0)
            result(p.control,{preview:{title:"Paused download",files:[],fits:true,existing:"paused"}})
            click("Open Downloads")
            compare(p.page,5)
            verify(!p.control.running)
            tab(0)
            p.install(card,0)
            tab(1)
            result(p.control,{preview:{title:"Late response",files:[],fits:true}})
            verify(!p.review)
            compare(p.page,1)
        }
        function test_defaults_and_favorites() {
            const prefs={favorites:[],defaults:{balanced:"smol"},ratings:{},votes:0}
            verify(p.defaultTest.visible)
            p.defaultTest.activated(2)
            compare(args(p.control),["default","balanced","smol"])
            result(p.control,{personal:prefs})
            compare(p.preferred,"smol")
            compare(p.defaultTest.currentIndex,2)
            p.defaultTest.activated(0)
            compare(args(p.control),["default","balanced",""])
            prefs.defaults={}
            result(p.control,{personal:prefs})
            p.selectGoal("fastest")
            verify(!p.defaultTest.visible)
            p.showLibrary("smol")
            wait(40)
            click("☆")
            compare(args(p.control),["favorite","smol","on"])
            prefs.favorites=["smol"]
            result(p.control,{personal:prefs})
            click("★ Favorites")
            compare(p.collectionView.rows.length,1)
            compare(p.collectionView.chosen.key,"smol")
            screenshot("favorites")
            click("★")
            compare(args(p.control),["favorite","smol","off"])
            prefs.favorites=[]
            result(p.control,{personal:prefs})
            compare(p.collectionView.rows.length,0)
            p.showLibrary("code")
            compare(p.collectionView.chosen.key,"code")
            verify(!p.collectionView.favoritesOnly)
        }
        function test_review_opens_new_external_match() {
            const card=p.db.picks[0]
            p.install(card,0)
            result(p.control,{preview:{title:"External",files:[],match:"smol",fits:true}})
            click("Open Library")
            compare(p.page,1)
            compare(p.collectionView.chosen.key,"smol")
            verify(!p.control.running)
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
        function test_model_running_in_another_app() {
            const rows=copy(p.models),m=rows[1]
            m.outside={context:65536};m.streamed=11*1024*1024*1024
            m.routes.forEach(r=>r.blocked="Already running in another app")
            p.models=rows
            p.page=0;wait(20)
            p.showLibrary(m.key);wait(30)
            verify(!!findText(p.panel,"Running now in another app  ·  64K context"))
            verify(!!findText(p.panel,p.amount(m.streamed)+" read from disk as needed, not kept in RAM"))
            verify(!!findText(p.panel,"Running ✓"))
            verify(!findButton(p.panel,"Try model")?.enabled)
        }
        function test_best_model_and_test_all() {
            const board=copy(Fixture.testData.board),m=board.models[5]
            board.best={Auto:{balanced:{key:m.key,device:"GPU",host:20*1024*1024*1024,why:"22.0 tok/s measured"}}}
            board.models[1].tested={ok:true,device:"GPU",tps:22,correct:8,checks:9,reason:""}
            board.models[2].tested={ok:false,device:"GPU",tps:0,reason:"Could not load"}
            p.ingest(copy(board));p.page=6;wait(60)
            verify(!!findText(p.homeTest,"BEST ON THIS MACHINE   /   GPU"))
            verify(!!findText(p.homeTest,"Close other models first  ·  20.00 GiB RAM  ·  22.0 tok/s measured  ·  Fits right now: Qwen3 4B"))
            verify(!!findButton(p.homeTest,"Use smaller now  →"))
            verify(!!findText(p.homeTest,"Tested ✓  ·  22.0 tok/s  ·  8/9"))
            m.outside={context:32768}
            p.ingest(copy(board));wait(60)
            screenshot("best")
            click("Details  →",p.homeTest)
            compare(p.page,1)
            p.testAll();wait(60)
            compare(p.page,3)
            compare(args(p.benchView.testerTest),["checkup"])
            verify(!!findText(p.panel,"2 / 4 models tested on this machine"))
            result(p.benchView.testerTest,{result:{done:[{}],failed:[{title:"Bad",quant:"Q4",reason:"Could not load"}],skipped:[],stopped:""}})
            wait(40);screenshot("tested")
            verify(!!findText(p.panel,"Bad Q4: Could not load"))
        }
        function test_trending_for_this_machine() {
            compare(args(p.trendTest),["trending"])
            const gb=1024*1024*1024,mine=p.models[1]
            const row={repo:"org/New-9B-GGUF",sha:"d".repeat(40),recipe:"",name:"New-9B",index:2,label:"Q4_K_M",size:6*gb,
                host:8*gb,rank:1,slow:false,downloads:1200,fingerprint:"feed",files:[["n.gguf",6*gb,"e".repeat(64)]],local:""}
            result(p.trendTest,{trending:{time:1798000300,error:"",rows:[row,{name:"Mine",repo:"org/Mine",downloads:5,local:mine.key}],
                skipped:[{name:"Huge-700B",why:"Too big for this machine"}]}})
            p.page=6;wait(60)
            verify(!!findText(p.homeTest,"New-9B"))
            verify(!!findText(p.homeTest,"Q4_K_M  ·  "+p.amount(8*gb)+" RAM  ·  "+p.amount(6*gb)+" download  ·  free memory first"))
            verify(!!findText(p.homeTest,"Also trending, not for this machine:  Huge-700B (Too big for this machine)"))
            const get=findButton(p.homeTest,"Download ↓")
            scrollTo(p.homeTest,get);screenshot("trending");mouseClick(get);wait(30)
            compare(args(p.control),["preview","download","trending",row.repo,row.sha,"2","","feed","CPU"])
            const have=findButton(p.homeTest,"You have this ✓")
            scrollTo(p.homeTest,have);mouseClick(have);wait(30)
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
        function test_prioritize_waiting_transfers() {
            const first=copy(p.jobs[0])
            first.state="queued"
            const other=copy(first)
            other.id="2".repeat(16)
            p.jobs=[first,other]
            tab(5)
            wait(40)
            verify(!findButton(p.panel,"↑").enabled)
            click("↓")
            compare(args(p.control),["control",first.id,"later"])
            result(p.control,{message:"Updated"})
            result(p.queueTest,{downloads:[other,first]})
            compare(p.queueView.waiting,[other.id,first.id])
        }
        function test_prompt_library_requires_save() {
            p.useModel("npu-4","NPU")
            const play=p.playView
            play.promptBox.text="Private exercise"
            wait(30)
            click("Prompts")
            const shelf=p.shelfTest
            const w=shelf.workerTest
            compare(args(w),["prompts"])
            compare(JSON.parse(w.sent),{action:"list"})
            result(w,{result:{entries:[]}})
            verify(!findButton(shelf,"Save current prompt").enabled)
            shelf.nameBox.text="My local prompt"
            click("Save current prompt",shelf)
            compare(JSON.parse(w.sent),{action:"save",name:"My local prompt",text:"Private exercise"})
            verify(!JSON.stringify(w.command).includes("Private"))
            const saved={id:"abcdef0123456789",name:"My local prompt",text:"Private exercise"}
            result(w,{result:{entries:[saved]}})
            compare(shelf.entries.length,1)
            screenshot("shelf")
            click("Delete",shelf)
            verify(!w.running)
            click("Confirm delete",shelf)
            compare(JSON.parse(w.sent),{action:"delete",id:saved.id})
            result(w,{result:{entries:[]}})
            const starter=shelf.selected.text
            click("Use prompt",shelf)
            verify(!shelf.visible)
            compare(shelf.draft,"")
            compare(play.promptBox.text,starter)
            verify(!play.busy)
            click("Prompts")
            result(w,{result:{entries:[saved]}})
            keyClick(Qt.Key_Escape)
            verify(!shelf.visible)
            compare(shelf.entries.length,0)
            compare(play.promptBox.text,starter)
        }
        function blindComparison() {
            p.useModel("npu-4","NPU")
            const play=p.playView
            play.promptBox.text="What is special about prime numbers?"
            wait(35)
            click("☐ Compare")
            click("☐ Blind")
            click("Run both")
            const w=play.workerTest
            const a=JSON.parse(w.sent)
            verify(play.concealed)
            verify(!play.optionA.visible && !play.optionB.visible)
            json(w,{progress:"Loading Secret model"})
            json(w,{delta:"First draft"})
            compare(play.resultA.partial,"")
            verify(!findText(p.panel,"First draft"))
            result(w,{result:{title:"Secret model",device:"NPU",key:a.key,text:"A prime number has exactly two positive divisors.",signature:"sigA",tps:18.4,ttft:100,seconds:0.4}})
            tryCompare(w,"running",true)
            verify(play.resultA.waiting)
            verify(!findText(p.panel,"A prime number has exactly two positive divisors."))
            const b=JSON.parse(w.sent)
            verify(b.key!==a.key)
            compare(b.text,a.text)
            result(w,{result:{title:"Other model",device:"GPU",key:b.key,text:"A prime is greater than one and divisible only by itself and one. For example, 7 is prime.",signature:"sigB",tps:54,ttft:150,seconds:0.8}})
            verify(!play.busy)
            verify(play.concealed && play.canVote)
            verify(!play.resultB.waiting)
            verify(!findText(p.panel,"A  ·  Secret model  ·  NPU"))
            verify(!!findText(p.panel,"A prime number has exactly two positive divisors."))
            return [a,b]
        }
        function test_blind_vote_and_reset() {
            const pair=blindComparison()
            screenshot("blind")
            click("Prefer B")
            compare(args(p.control),["vote","balanced",pair[1].key,"sigB",pair[0].key,"sigA"])
            verify(!p.playView.concealed && !p.playView.canVote)
            compare(p.playView.optionA.caption,pair[0].key===p.playView.optionA.chosen.key?"A":"B")
            compare(p.playView.optionB.caption,pair[0].key===p.playView.optionB.chosen.key?"A":"B")
            compare(p.playView.optionA.x<p.playView.optionB.x,p.playView.optionA.caption==="A")
            verify(!findButton(p.panel,"Prefer A"))
            result(p.control,{personal:{votes:1}})
            tab(4)
            wait(50)
            toBottom(p.settingsView)
            click("Reset votes",p.settingsView)
            tryVerify(()=>!!p.alert)
            verify(!p.control.running)
            click("Reset votes",p.alertBox)
            compare(args(p.control),["reset-votes"])
        }
        function test_rejected_vote_can_be_retried() {
            blindComparison()
            click("Prefer A")
            result(p.control,{error:"Model changed"})
            verify(!p.playView.rated)
            verify(p.playView.canVote)
            verify(p.failure)
        }
        function test_blind_reveal_without_vote() {
            blindComparison()
            click("Reveal")
            verify(!p.playView.concealed)
            verify(!!findText(p.panel,"A  ·  Secret model  ·  NPU"))
            verify(!p.control.running)
            click("Clear")
            verify(!p.playView.canVote)
            compare(p.playView.pair.length,0)
        }
        function test_blind_cancel_or_failed_model() {
            p.useModel("npu-4","NPU")
            const v=p.playView
            v.promptBox.text="Test failure"
            wait(30)
            click("☐ Compare")
            click("☐ Blind")
            click("Run both")
            result(v.workerTest,{error:"Not enough memory"})
            verify(!v.busy && !v.concealed && !v.canVote)
            compare(v.pair.length,0)
            compare(v.resultA.status,"Not enough memory")
            click("Run both")
            click("Stop")
            verify(!v.busy && !v.concealed && !v.canVote)
            compare(v.pair.length,0)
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
            compare(JSON.parse(v.workerTest.sent),{key:"smol",device:"CPU",benchmark:true,repeats:1,allDevices:false})
            p.useModel("npu-4","NPU")
            p.playView.promptBox.text="Hold"
            verify(!findButton(p.panel,"Ask NPU").enabled)
            result(v.workerTest,{result:{at:1800000000,title:"Measured",device:"CPU",tps:48.7}})
            verify(!v.busy)
            verify(v.last.includes("48.7"))
            verify(findButton(p.panel,"Ask NPU").enabled)
        }
        function test_device_sweep_and_export() {
            p.benchmark("smol","GPU")
            wait(40)
            const v=p.benchView
            v.repeatTest.activated(1)
            compare(v.repeats,3)
            click("☐ All devices")
            verify(v.allDevices)
            click("Run benchmark")
            const w=v.workerTest
            compare(JSON.parse(w.sent),{key:"smol",device:"Auto",benchmark:true,repeats:3,allDevices:true})
            verify(!findButton(p.panel,"Export CSV").enabled)
            const cpu=copy(v.records[1]),gpu=copy(v.records[0])
            cpu.at=1800000000
            gpu.at=1800000000.001
            for(let r of [cpu,gpu]) {
                r.repeats=3;r.minTps=r.tps-2;r.maxTps=r.tps+3
            }
            gpu.comparedAt=cpu.at
            gpu.summary="CPU 48.7 tok/s   /   GPU 61.3 tok/s"
            result(w,{result:gpu})
            const next=copy(Fixture.testData.board)
            next.benchmarks=[gpu,cpu].concat(next.benchmarks)
            result(p.scan,next)
            compare(v.a.at,gpu.at)
            compare(v.b.at,cpu.at)
            verify(v.last.includes("CPU 48.7") && v.last.includes("GPU 61.3"))
            screenshot("sweep")
            click("Export CSV")
            verify(!p.control.running)
            click("Save CSV",p.alertBox)
            compare(args(p.control),["csv"])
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
            compare(args(p.control),["preview","upgrade","def","b"])
            result(p.control,{preview:{title:"Upgrade",files:[],fits:true}})
            compare(p.review.args,["upgrade","def","b"])
            keyClick(Qt.Key_Escape)
            verify(!p.review)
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
            scrollTo(p.settingsView,findButton(p.settingsView,"Export diagnostics"))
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
        function test_home_navigation_and_profile() {
            tab(6)
            wait(60)
            const home=p.homeTest
            compare(home.traceTest.metric,"cpuTemp")
            compare(home.traceTest.points.length,31)
            compare(home.traceTest.value,"55.0 °C")
            compare(p.timeline.length,31)
            screenshot("home")
            click("Battery",home)
            compare(home.traceTest.metric,"watts")
            click("Eco",home)
            compare(args(p.control),["tuning","mode","Eco"])
            result(p.control,{message:"Saved"})
            const data=copy(Fixture.testData.board)
            data.hw.mode="Eco";data.prefs.coolMode=true;data.hw.limit=78
            result(p.scan,data)
            compare(p.mode,"Eco")
            click("Start chat  →",home)
            compare(p.page,7)
            compare(p.chatTest.pickerTest.key,"npu-4")
        }
        function test_dashboard_alternatives_updates_and_history() {
            const data=copy(Fixture.testData.board)
            data.alternatives={Auto:{balanced:{key:"code",device:"GPU",saved:1073741824}}}
            data.updates.rows=[{repo:"local/test",revision:"test",key:"test"}]
            p.ingest(data)
            tab(6)
            click("Try smaller")
            compare(p.chatTest.pickerTest.key,"code")
            tab(6)
            click("1 available updates")
            compare(p.page,1)
            compare(p.collectionView.section,1)
            tab(3)
            click("Trend")
            verify(p.benchView.showGraph)
            compare(p.benchView.trend.length,1)
            screenshot("trend")
        }
        function test_chat_multiturn_and_explicit_save() {
            tab(7)
            const c=p.chatTest
            const w=c.workerTest
            c.draftTest.text="How can I compare local models?"
            click("Send  ↑")
            compare(args(w),["conversation"])
            verify(p.testing)
            compare(JSON.parse(w.sent).messages,[{role:"user",content:"How can I compare local models?"}])
            json(w,{delta:"Use "})
            compare(c.response,"Use ")
            result(w,{result:{text:"Use Arena to compare up to four local models on the same set of questions.",title:"Qwen3 4B",device:"NPU",sources:[]}})
            compare(c.turns.length,2)
            verify(c.dirty)
            verify(!c.savedId)
            compare(c.draftTest.text,"")
            result(p.scan,Fixture.testData.board)
            c.draftTest.text="How are they scored?"
            c.draftTest.forceActiveFocus()
            keyClick(Qt.Key_Return,Qt.ControlModifier)
            wait(30)
            compare(JSON.parse(w.sent).messages.length,3)
            result(w,{result:{text:"The score combines passed checks, speed, memory use and battery efficiency. Missing metrics are excluded for all contenders.",title:"Qwen3 4B",device:"NPU"}})
            compare(c.turns.length,4)
            screenshot("chat")
            click("Saved chats")
            compare(JSON.parse(w.sent).action,"list")
            result(w,{result:{entries:[]}})
            click("Save chat")
            compare(JSON.parse(w.sent).messages.length,4)
            const entry={title:"Model comparison",id:"aaaaaaaaaaaaaaaa",at:1798000600}
            result(w,{result:{saved:entry.id,entries:[entry]}})
            compare(c.savedId,entry.id)
            verify(!c.dirty)
            click("Delete",c)
            verify(!!c.pending && !w.running)
            click("Confirm",c)
            compare(JSON.parse(w.sent).action,"delete")
            result(w,{result:{entries:[]}})
            verify(!c.savedId && c.dirty)
            click("New chat")
            verify(!!c.pending)
            click("Cancel",c)
            compare(c.turns.length,4)
            click("New chat")
            click("Confirm",c)
            compare(c.turns.length,0)
        }
        function test_chat_sources_vision_and_draft_recovery() {
            p.acceptPaths(["/tmp/guide.pdf","/tmp/readme.md","/tmp/guide.pdf","/tmp/example.png"])
            wait(40)
            const c=p.chatTest
            const w=c.workerTest
            compare(p.page,7)
            compare(c.docs,["/tmp/guide.pdf","/tmp/readme.md"])
            compare(c.pickerTest.chosen.kind,"vision")
            c.draftTest.text="Where can I see the score?"
            click("Search files")
            compare(JSON.parse(w.sent).query,c.draftTest.text)
            result(w,{result:{sources:[{name:"guide.pdf",page:3,text:"Open the Arena tab.",offset:0,matched:true}]}})
            compare(c.section,3)
            click("Conversation")
            click("Send  ↑")
            compare(JSON.parse(w.sent).image,"/tmp/example.png")
            compare(JSON.parse(w.sent).documents.length,2)
            click("Stop",c)
            compare(c.turns.length,0)
            compare(c.draftTest.text,"Where can I see the score?")
            verify(!c.busy)
            click("Files · 3")
            click("Detach",c)
            verify(!c.picture)
            verify(c.docs.length===2)
        }
        function test_selection_and_voice_drafts() {
            const c=p.chatTest
            const w=c.workerTest
            p.open('{"action":"summarize"}')
            wait(40)
            compare(p.page,7)
            compare(args(c.selectionTest),["selection"])
            result(c.selectionTest,{result:{text:"Selected text"}})
            verify(c.draftTest.text.includes("Selected text"))
            verify(!w.running)
            click("Record")
            compare(JSON.parse(w.sent).action,"listen")
            result(w,{result:{text:"Voice draft"}})
            verify(c.draftTest.text.endsWith("Voice draft"))
            click("Voice replies")
            click("Send  ↑")
            result(w,{result:{title:"Orchid",device:"CPU",text:"Reply"}})
            tryVerify(()=>w.running)
            compare(JSON.parse(w.sent).action,"speak")
            compare(JSON.parse(w.sent).text,"Reply")
            result(w,{result:{played:true}})
            verify(!c.busy)
        }
        function test_arena_selection_history_and_reset() {
            tab(8)
            const a=p.arenaTest
            const w=a.workerTest
            wait(30)
            compare(JSON.parse(w.sent).action,"report")
            result(w,{result:{leaders:[],history:[],questions:["Test question"]}})
            for (let i=0;i<4;i++) {a.add(0);wait(10)}
            compare(a.picks.length,4)
            verify(a.valid)
            click("Run Arena")
            const req=JSON.parse(w.sent)
            compare(req.picks.length,4)
            compare(req.suite,"reasoning")
            verify(p.benchmarking)
            let records=Fixture.testData.board.benchmarks.map((row,i)=>Object.assign({},row,{memory:row.rss,
                score:94-i*12,quality:100-i*25,efficiency:2.3+i,checks:[true,false,true,true]}))
            result(w,{result:{leaders:records,history:records,errors:[]}})
            verify(!p.benchmarking)
            screenshot("arena")
            click("History",a)
            compare(a.past.length,3)
            click("Reset suite")
            verify(!w.running)
            click("Confirm reset")
            compare(JSON.parse(w.sent).action,"reset")
            result(w,{result:{leaders:[],history:[]}})
            click("Vision",a)
            compare(a.picks.length,0)
            verify(a.choices.every(c=>c.key==="smol"))
        }
        function test_storage_review_and_stale_preview() {
            const m=p.managerTest
            const w=m.workerTest
            p.acceptPaths(["/tmp/mmproj-F16.gguf","/tmp/model.gguf"])
            wait(30)
            compare(p.page,9)
            compare(m.sourceTest.text,"/tmp/model.gguf")
            compare(m.projectorTest.text,"/tmp/mmproj-F16.gguf")
            click("Review import")
            compare(JSON.parse(w.sent).action,"import-plan")
            result(w,{result:{token:"one",bytes:3333,title:"model.gguf",count:2}})
            click("Import",m)
            compare(JSON.parse(w.sent).token,"one")
            result(w,{error:"Files changed"})
            compare(m.message,"Files changed")
            verify(!m.plan)
            click("Duplicates")
            click("Find duplicates")
            result(w,{result:{groups:[{names:["Qwen / first.gguf","Qwen / copy.gguf"],bytes:2048,savings:2048}],token:"two",savings:2048}})
            screenshot("storage")
            click("Optimize storage")
            compare(JSON.parse(w.sent).action,"optimize")
            compare(JSON.parse(w.sent).token,"two")
            result(w,{result:{message:"Done",released:2048}})
            verify(!m.plan)
        }
        function test_move_empty_destination_and_token() {
            p.manage("0123456789abcdef")
            wait(35)
            const m=p.managerTest
            const w=m.workerTest
            compare(m.section,1)
            click("Review move")
            compare(JSON.parse(w.sent).destination,"")
            result(w,{result:{token:"move",bytes:2147483648,title:"Orchid 8B",target:"~/Models/Scout"}})
            click("Move and verify")
            compare(JSON.parse(w.sent).token,"move")
            result(w,{result:{message:"Moved",key:"0123456789abcdef"}})
            compare(p.page,1)
            compare(p.libraryKey,"0123456789abcdef")
        }
        function test_api_requires_confirmation() {
            tab(4)
            const button=findButton(p.settingsView,"Start API")
            scrollTo(p.settingsView,button)
            mouseClick(button)
            wait(30)
            verify(!p.control.running)
            compare(p.alert.args,["api","start"])
            click("Start API",p.alertBox)
            compare(args(p.control),["api","start"])
            result(p.control,{message:"Started"})
            const data=copy(Fixture.testData.board)
            data.api={active:true,keyFile:"~/.local/state/model-scout/api/key",url:"http://127.0.0.1:31902/v1"}
            result(p.scan,data)
            scrollTo(p.settingsView,findButton(p.settingsView,"Stop API"))
            click("Stop API")
            compare(args(p.control),["api","stop"])
        }
        function test_workbench() {
            click("Work")
            compare(p.page,11)
            const desk=p.workTest
            const probe=desk.runtimeTest.requestTest
            tryCompare(probe,"running",true)
            result(probe,{result:{active:"system",choices:["system"],features:[
                {name:"CPU inference",ready:true,detail:"llama.cpp · system"},
                {name:"GPU inference",ready:true,detail:"Vulkan0"},
                {name:"NPU inference",ready:true,detail:"Intel AI Boost"},
                {name:"Speech",ready:true,detail:"Whisper and Kokoro"},
                {name:"Isolated tests",ready:true,detail:"Bubblewrap"},
                {name:"LoRA CLI",ready:false,detail:"Check adapter export support"}
            ],models:[{title:"Qwen Coder",ready:true,detail:"CPU, GPU"}]}})
            verify(!!findText(desk,"CPU inference"))
            screenshot("runtime")
            click("Models",desk)
            verify(!!findText(desk,"Qwen Coder"))
            click("Calibration",desk)
            const tune=desk.tuneTest
            const sample={device:"GPU",unit:"tok/s",tps:12.3,rss:4000000000,ttft:155,correct:2,checks:2,temperature:58,config:{context:4096,threads:4,kvCache:"f16",gpuLayers:99}}
            result(tune.requestTest,{result:{active:"Off",runs:[{profile:"Fast",model:tune.key,rows:[sample],default:sample,candidate:sample,selected:sample,errors:[]}]}})
            verify(!!findButton(tune,"Use profile"))
            screenshot("calibration")
            click("Use profile",tune)
            compare(JSON.parse(tune.requestTest.sent).action,"activate")
            result(tune.requestTest,{result:{active:"Fast",runs:[]}})
            click("Queue",desk)
            const queue=desk.jobsViewTest
            result(queue.requestTest,{result:{jobs:[]}})
            click("New job",queue)
            queue.promptsTest.text="One\nTwo"
            click("Add to queue",queue)
            compare(JSON.parse(queue.requestTest.sent).prompts,["One","Two"])
            result(queue.requestTest,{result:{jobs:[{id:"ab123456",kind:"batch",status:"running",done:1,total:2,priority:1,persistent:0}]}})
            screenshot("queue")
            click("Pause",queue)
            compare(JSON.parse(queue.requestTest.sent).action,"pause")
            result(queue.requestTest,{result:{jobs:[]}})
            click("Projects",desk)
            const projects=desk.projectsViewTest
            const project={id:"project1",name:"Studio",files:36,root:"~/Work/studio",watching:false,head:"f712835",synced:1751000000,exclude:[]}
            result(projects.requestTest,{result:{projects:[project]}})
            projects.queryTest.text="What changed in routing?"
            click("Preview",projects)
            const source={id:"s1",label:"lib/routing.py:17–24",digest:"6e3cc78001",path:"lib/routing.py"}
            result(projects.requestTest,{result:{sources:[source],version:"ver",preview:"Project excerpts\n\n[1] lib/routing.py\n\nQuestion\nWhat changed in routing?"}})
            screenshot("projects")
            click("Ask locally",projects)
            compare(JSON.parse(projects.requestTest.sent).sources,["s1"])
            result(projects.requestTest,{result:{text:"Routing changed [1]."}})
            click("Start task",projects)
            const review=desk.reviewTest
            const worker=review.requestTest
            tryCompare(worker,"running",true)
            result(worker,{result:{reviews:[],checks:["Python tests"]}})
            compare(review.goalTest.text,"What changed in routing?")
            review.goalTest.text="Fix routing"
            click("Local dictation",review)
            result(review.micTest,{result:{text:"Keep fallback enabled."}})
            compare(review.goalTest.text,"Fix routing Keep fallback enabled.")
            click("Files · Auto",review)
            result(worker,{result:{paths:["lib/routing.py","tests/test_routing.py"]}})
            click("+  lib/routing.py",review)
            screenshot("review-sources")
            click("Done",review)
            click("Save & preview",review)
            compare(JSON.parse(worker.sent).paths,["lib/routing.py"])
            const plan={id:"r1",title:"Fix routing",goal:review.goalTest.text,status:"planned",paths:["lib/routing.py"],selected:[],
                        engine:"standard",modelKey:"",generation:"gen",planVersion:"token1",
                        preview:"FILE lib/routing.py\ndef select_target(profile):\n    return profile.preferred"}
            result(worker,{result:{reviews:[plan],review:plan}})
            screenshot("task")
            click("Check original",review)
            compare(JSON.parse(worker.sent).check,"Python tests")
            plan.original={outcome:"failed",check:"Python tests",output:"FAIL test_preferred_missing\nAssertionError: None != 'CPU'"}
            result(worker,{result:{reviews:[plan],review:plan}})
            screenshot("baseline")
            click("Back to task",review)
            click("Draft changes",review)
            compare(JSON.parse(worker.sent).generation,"gen")
            const file="lib/routing.py"
            const draft={id:"r1",title:"Fix routing",status:"draft",paths:[file],selected:[],
                         model:"Qwen Coder",device:"CPU",
                         changes:{"lib/routing.py":"--- lib/routing.py\n+++ lib/routing.py\n@@ -21,2 +21,2 @@\n def select_target(profile):\n-    return profile.preferred\n+    return profile.preferred or profile.default"},
                         edits:{"lib/routing.py":{before:"def select_target(profile):\n    return profile.preferred",after:"def select_target(profile):\n    return profile.preferred or profile.default"}}}
            result(worker,{result:{reviews:[draft],review:draft}})
            click("Run check",review)
            compare(JSON.parse(worker.sent).selected,[file])
            const passed=Object.assign({},draft,{status:"passed",selected:[file],approval:"token",
                baseline:{outcome:"failed",output:"FAIL test_preferred_missing"},test:{check:"Python tests",output:"Ran 14 tests. OK"}})
            result(worker,{result:{reviews:[passed],review:passed}})
            screenshot("review")
            click("Diff",review)
            verify(!!findText(review,"+    return profile.preferred or profile.default"))
            screenshot("diff")
            click("Included · 1",review)
            verify(!findButton(review,"Apply · 1"))
            click("Excluded · 0",review)
            click("Apply · 1",review)
            verify(!worker.running)
            click("Confirm Apply · 1",review)
            compare(JSON.parse(worker.sent).confirmed,true)
            const applied=Object.assign({},passed,{status:"applied"})
            result(worker,{result:{reviews:[applied],review:applied}})
            verify(!!findText(review,"Undo · 1"))
            click("Handoff",review)
            compare(JSON.parse(worker.sent).action,"handoff")
            result(worker,{result:{title:"Fix missing fallback",summary:"Studio · applied\nTask 89237856d27fba12\n\nModel · Qwen Coder · CPU\nApplied · lib/routing.py\nOriginal · Python tests · failed\nProposal · Python tests · passed · 14 tests run\n\nNext · Keep the changes or undo"}})
            verify(!!findButton(desk,"Copy handoff"))
            click("Include title",desk)
            screenshot("handoff")
            click("Back to review",desk)
            tryCompare(worker,"running",true)
            result(worker,{result:{reviews:[applied],review:applied,checks:["Python tests"]}})
            click("Compare this fix",review)
            const trials=desk.trialsTest
            tryCompare(trials.requestTest,"running",true)
            const ref={id:"r1",project:"project1",version:"saved"}
            compare(JSON.parse(trials.requestTest.sent).action,"preview")
            result(trials.requestTest,{result:{ref,check:"Python tests",preview:"Task\nFix routing\n\nFILE lib/routing.py\ndef select_target(profile):\n    return profile.preferred"}})
            screenshot("replay")
            click("Run replay",trials)
            compare(JSON.parse(trials.requestTest.sent).replay,ref)
            const targets=JSON.parse(trials.requestTest.sent).models
            verify(targets[0]!==targets[1])
            verify(!trials.requestTest.sent.includes("return profile"))
            result(trials.requestTest,{result:{runs:[{created:1751000000,replay:ref,rows:[],verdict:"Both reproduced the fix"}]}})
            verify(!!findText(trials,"Both reproduced the fix"))
            click("Compare",trials)
            const row={key:"code",title:"Qwen2.5 Coder 7B",device:"CPU",engine:"direct",score:4,load:2,seconds:6,rss:2048576000,
                checks:["Boundary","Migration","References","Recall","Tool arguments"].map((name,i)=>({name,passed:i!==3,seconds:0.8}))}
            result(trials.requestTest,{result:{runs:[{complete:true,created:1751000000,rows:[row,Object.assign({},row,{key:"smol",title:"SmolVLM2"})],verdict:"Tied on correctness"}]}})
            verify(!!findText(trials,"Tied on correctness"))
            screenshot("trials")
            click("Run details",trials)
            click("Use for a new task",trials)
            tryCompare(worker,"running",true)
            result(worker,{result:{reviews:[applied],checks:["Python tests"]}})
            compare(review.selectedKey,"code")
            verify(review.direct)
            compare(review.goalTest.text,"")
            click("Queue",desk)
            tryCompare(queue.requestTest,"running",true)
            const recording={id:"recording",kind:"recording",status:"completed",done:2,total:2,priority:1,persistent:0}
            result(queue.requestTest,{result:{jobs:[recording]}})
            click("Details",queue)
            const segments=[{index:0,label:"[00:00–01:00]",text:"Keep fallback enabled."},{index:1,label:"[01:00–02:00]",text:"Test the new profile."}]
            result(queue.requestTest,{result:{job:Object.assign({},recording,{outputs:segments})}})
            screenshot("recording")
            click("[01:00–02:00]   Test the new profile.",queue)
            click("Use as task",queue)
            tryCompare(worker,"running",true)
            result(worker,{result:{reviews:[],checks:["Python tests"]}})
            compare(review.goalTest.text,"[01:00–02:00] Test the new profile.")
            click("Flows",desk)
            const flow=desk.flowTest
            const runner=flow.requestTest
            tryCompare(runner,"running",true)
            result(runner,{result:{pipelines:[]}})
            flow.nameTest.text="Project handoff"
            flow.templateTest.text="Extract the decisions from {{input}}"
            click("Add step",flow)
            flow.templateTest.text="Write a task for each decision in {{prev}}"
            click("Earlier",flow)
            click("Later",flow)
            screenshot("pipeline-editor")
            click("Save copy",flow)
            const saved=JSON.parse(runner.sent)
            compare(saved.steps[0].template,"Extract the decisions from {{input}}")
            compare(saved.steps.length,2)
            result(runner,{result:{saved:"flow1",pipelines:[Object.assign({},saved,{id:"flow1"})]}})
            click("Try it",flow)
            flow.inputTest.text="We decided to use the smaller model."
            click("Preview step",flow)
            compare(JSON.parse(runner.sent).action,"preview")
            result(runner,{result:{prompt:"Extract the decisions from We decided to use the smaller model.",version:"step1"}})
            click("Run step",flow)
            compare(JSON.parse(runner.sent).version,"step1")
            result(runner,{result:{output:"Use the smaller model."}})
            click("Preview step",flow)
            compare(JSON.parse(runner.sent).previous,"Use the smaller model.")
            result(runner,{result:{prompt:"Write a task for each decision in Use the smaller model.",version:"step2"}})
            screenshot("pipeline-step")
            click("Run step",flow)
            result(runner,{result:{output:"Compare the smaller model with our live profile."}})
            verify(flow.finished)
        }
        function test_studio_tabs_and_pipeline_summon() {
            p.open('{"action":"pipeline:builtin-polish"}')
            wait(40)
            compare(p.page,10)
            const s=p.studioTest
            compare(s.section,1)
            verify(s.selTest.running)
            result(s.selTest,{result:{text:"Draft line"}})
            click("Knowledge",s)
            compare(s.section,0)
            click("Multimodal",s)
            compare(s.section,2)
            click("Fleet",s)
            compare(s.section,3)
            click("Adapters",s)
            compare(s.section,4)
            click("Jobs",s)
            compare(s.section,5)
            click("Agent",s)
            compare(s.section,6)
            click("Memory",s)
            compare(s.section,7)
            click("Council",s)
            compare(s.section,8)
            click("Profiles",s)
            compare(s.section,9)
            click("Voice",s)
            compare(s.section,10)
            click("Co-Pilot",s)
            compare(s.section,11)
            click("Training",s)
            compare(s.section,12)
            click("Swarm",s)
            compare(s.section,13)
            click("Broker",s)
            compare(s.section,14)
            tab(8)
            result(p.arenaTest.workerTest,{result:{leaders:[],history:[],questions:[],suites:["reasoning"],customSuites:[]}})
            click("+ Suite",p.arenaTest)
            verify(p.arenaTest.visible)
            click("+ Suite",p.arenaTest)
            p.openCollectionChat("abc123456789")
            compare(p.page,7)
            compare(p.chatTest.collectionId,"abc123456789")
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
