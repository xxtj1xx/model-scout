pragma ComponentBehavior: Bound
import qs.Commons as Commons
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

Item {
    readonly property var popupColors: Commons.Color.popups
    id: root
    property var shell: null
    property var manifest: null
    property bool opened: false
    readonly property string dir: {
        const url=String(Qt.resolvedUrl("../"))
        return url.startsWith("file://") ? decodeURIComponent(url.slice(7)) :
            Quickshell.env("HOME")+"/.config/omarchy/plugins/io.github.xxtj1xx.model-scout/"
    }
    readonly property var helper: ["python3","-B",dir+"desk.py"]
    Commons.Translations { id:strings; directory:Qt.resolvedUrl("../i18n") }
    function t(key) { return strings.t(key,key) }
    function s(n) { return Commons.Style.space(n) }
    readonly property real gib:1073741824
    readonly property color fg:popupColors.text
    readonly property color bg:popupColors.background
    readonly property color accent:Commons.Color.accent
    readonly property color warn:Qt.tint(Commons.Color.warning,Qt.rgba(fg.r,fg.g,fg.b,.22))
    readonly property color muted:Qt.tint(bg,Qt.rgba(fg.r,fg.g,fg.b,.7))
    readonly property color track:Qt.tint(bg,Qt.rgba(fg.r,fg.g,fg.b,.115))
    readonly property color surface:Qt.tint(bg,Qt.rgba(fg.r,fg.g,fg.b,.047))
    readonly property color highlight:Qt.tint(bg,Qt.rgba(accent.r,accent.g,accent.b,.09))
    readonly property bool narrow:card.width<s(845)
    readonly property bool shortView:card.height<s(660)
    property int page:6
    property var timeline:[]
    property bool updateNotice:false
    readonly property string mode:hw.mode||(cool?"Eco":"Balanced")
    readonly property var alternate:board.alternatives?.[device]?.[goal]||null
    function record(reading) {
        const stamp=reading.at||Math.floor(Date.now()/1000)
        const entry={at:stamp,cpuTemp:reading.cpuTemp,gpuTemp:reading.gpuTemp,npuTemp:reading.npuTemp,
                     cpuLoad:reading.cpuLoad,watts:reading.watts}
        timeline=timeline.filter(r=>r.at<stamp).concat([entry]).slice(-720)
    }
    function openChat(key="",target="Auto") {
        page=7
        if (!chat.busy) chat.select(key,target)
    }
    function openCollectionChat(cid) {
        page=7
        if (!chat.busy) { chat.collectionId=cid; chat.focusDraft() }
    }
    function manage(key="") {page=9;if (!manager.busy) manager.choose(key)}
    function openWork(index) {
        work.open(index)
        page=11
    }
    function resumeReview(task) {
        work.reviewId=task.id
        work.projectId=task.project
        work.open(4)
        page=11
        work.getProjects()
    }
    function reviewUpdates() {page=1;collection.section=1}
    function acceptPaths(paths) {
        if(!paths.length) return
        if(paths.some(p=>/\.gguf$/i.test(p))) {
            if(manager.busy || paths.length>2 || !paths.every(p=>/\.gguf$/i.test(p))) {
                notify(t("Drop the first GGUF shard and an optional projector"),true);return
            }
            page=9
            manager.attach(paths)
        } else if(!chat.busy) {
            page=7
            for (const p of paths) chat.attach(p)
        } else notify(t("Wait for the current action"),true)
    }
    function hint(q) {
        const parts=[]
        if (q.contextHint) parts.push(count(q.contextHint)+" "+t("context"))
        if (q.speedHint) parts.push("≈ "+q.speedHint.tps+" tok/s · "+q.speedHint.device+" · "+q.speedHint.samples+" "+t("local references"))
        return parts.join("  ·  ")
    }
    property int group:-1
    property bool fits:false
    property bool started:false
    property bool refreshOnOpen:true
    property var board:({})
    property var hw:({})
    property var sensors:({})
    property var models:[]
    property var lib:({items:{}})
    property var db:({rows:[]})
    property var trending:({rows:[],skipped:[],error:""})
    readonly property bool trendsLoading:trends.running
    property var jobs:[]
    property var choices:({})
    property var expanded:null
    property var review:null
    property var personal:({})
    readonly property var defaults:board.defaultOptions?.[goal]||[]
    readonly property string preferred:personal.defaults?.[goal]||""
    readonly property var defaultModels:defaults.map(k=>modelFor(k)).filter(m=>!!m)
    readonly property bool missingDefault:!!preferred && !defaults.includes(preferred)
    function favorite(key) { return !!personal.favorites?.includes(key) }
    function focusPanel() { card.forceActiveFocus() }
    function openTemplates(text) { shelf.open(text) }
    function clearPopups() {
        alert=null;expanded=null;review=null
        controller.previewArgs=null
        if (shelf.visible) shelf.dismiss()
    }
    onReviewChanged:if (!review && opened) focusPanel()
    property var pending:null
    property var alert:null
    property string scope:""
    property string progress:""
    property string message:""
    property bool failure:false
    property string device:"Auto"
    property string goal:"balanced"
    property string libraryKey:""
    property bool pendingScan:false
    property bool pendingRefresh:false
    readonly property bool cool:!!board.prefs?.coolMode
    property bool updateChecked:false
    property bool serverPending:false
    property bool stopPending:false
    readonly property bool online:board.prefs?.online!==false
    readonly property bool busy:controller.running || manager.busy
    readonly property bool testing:play.busy || chat.busy
    readonly property bool benchmarking:bench.busy || arena.busy
    readonly property var activeJobs:jobs.filter(j=>["queued","checking","downloading","pausing","cancelling","committing"].includes(j.state))
    readonly property var tabs:[t("Discover"),t("Library"),t("Playground"),t("Benchmarks"),t("Hardware"),t("Downloads"),t("Home"),t("Chat"),t("Arena"),t("Manage"),t("Studio"),t("Work")]
    readonly property var navOrder:[6,0,1,7,2,8,10,11,3,4]
    readonly property var groups:[t("Text / Code"),t("Vision"),t("Image"),t("Music"),t("Speech")]
    readonly property var devices:["Auto","CPU","GPU","NPU"]
    readonly property var localSpeech:(hw.local?.speech||[]).concat((hw.local?.models||[]).filter(m=>m.kind==="transcribe" && m.local))
    readonly property var engines:["chat","vision","sdcpp","acestep","speech"]
    readonly property var goals:["balanced","coding","reasoning","fastest","battery","private","downloaded","npu","image","vision","speech","transcribe","music","summarize"]
    readonly property var goalLabels:[t("Best overall"),t("Coding"),t("Reasoning"),t("Fastest measured"),t("Battery saver"),t("Private offline"),t("Downloaded"),t("Intel NPU"),t("Image generation"),t("Vision"),t("Text to speech"),t("Transcription"),t("Music"),t("Summarize")]
    readonly property var verdicts:[t("Fits now"),t("Free memory first"),t("Over budget")]
    readonly property var suggestion:board.picks?.[device]?.[goal] || null
    readonly property var chosen:modelFor(suggestion?.key)
    readonly property var best:board.best?.[device]?.[goal] || null
    readonly property var localIndex:{
        let index={}
        for (let m of models) {
            if (!m.complete || !m.hashes?.length || m.hashes.length!==m.files) continue
            const signature=m.hashes.map(f=>f[0]+"-"+f[1]).sort().join("|")
            if (!index[signature]) index[signature]=m
        }
        return index
    }
    function gb(n) { return ((n||0)/gib).toLocaleString(Qt.locale(),'f',2) }
    function amount(n) {
        if (n===undefined || n===null) return "—"
        if (n===0) return "0 B"
        if (n<1048576) return (n/1024).toFixed(1)+" KiB"
        return n<gib ? (n/1048576).toFixed(1)+" MiB" : gb(n)+" GiB"
    }
    function count(n) { return Number(n||0).toLocaleString(Qt.locale(),'f',0) }
    function date(n) { return n ? Qt.formatDateTime(new Date(n*1000),"MMM d, hh:mm") : "—" }
    function modelFor(key) { return models.find(m=>m.key===key) || null }
    function testLine(m) {
        const r=m?.tested
        if (!r) return ""
        if (r.reason) return t("Failed its test")
        return (r.ok?t("Tested ✓"):t("Weak answers"))+"  ·  "+r.tps.toFixed(1)+" tok/s  ·  "+r.correct+"/"+r.checks
    }
    function testAll() {page=3;bench.testAll()}
    function usable(m) { return !!m && m.routes.some(r=>!r.blocked) }
    function routeLabel(m) { return m.routes.map(r=>r.device).join(" / ") || t("Inventory only") }
    function kindLabel(kind) {
        const labels={text:"Text",vision:"Vision",npu:"Text",speech:"Text to speech",transcribe:"Transcription",
                      embedding:"Embeddings",reranker:"Reranking",image:"Image",music:"Music",weights:"Weights"}
        return t(labels[kind] || "Model")
    }
    function available(n) {
        const native=n<2 && !!hw.native?.cpu && (n===0 || !!hw.native?.vision)
        if (device==="CPU") return native
        return !!hw.runtimes?.includes(engines[n]) || (native && (device==="Auto" || !!hw.native?.gpu))
    }
    function costs(row,q) {
        if (q.device>0 && !hw.unified) return amount(q.host)+" RAM + "+amount(q.device)+" VRAM"
        if (row.recipe) return amount(q.host)+" peak · "+amount(q.device)+" GPU"
        return amount(q.size)+" weights · "+amount(q.host)+" incl. KV"
    }
    function installedItem(repo,sha,files) {
        if (!files?.length || files.some(f=>!f[2])) return null
        return localIndex[files.map(f=>f[1]+"-"+f[2]).sort().join("|")] || null
    }
    function hasWeights(q) {
        const f=q.files?.[0]
        return !!f?.[2] && models.some(m=>m.complete && m.hashes.some(h=>h[0]===f[1] && h[1]===f[2]))
    }
    function selected(row) {
        let idx=choices[row.repo+"|"+row.recipe]
        if (idx!==undefined && row.quants[idx] && (!fits || !row.quants[idx].blocked)) return idx
        let i=row.quants.findIndex(q=>installedItem(row.repo,row.sha,q.files))
        if (i<0) i=row.quants.findIndex(q=>hasWeights(q) && !q.blocked)
        if (i<0 && row.recommended!==undefined && !row.quants[row.recommended]?.blocked) i=row.recommended
        if (i<0) i=row.quants.findIndex(q=>/Q4_K_M/i.test(q.label) && !q.blocked && q.rank===0)
        if (i<0) i=row.quants.findIndex(q=>!q.blocked && q.rank===0)
        if (i<0) i=row.quants.findIndex(q=>!q.blocked)
        return Math.max(0,i)
    }
    function install(row,index,key=db.key,target=device) {
        const q=row.quants ? row.quants[index] : row
        const item=installedItem(row.repo,row.sha,q.files)
        if (item) { showLibrary(item.key); return }
        act(["preview","download",key,row.repo,row.sha,String(index),row.recipe,q.fingerprint||"",target])
    }
    function storage() {collection.section=2; page=1}
    function showLibrary(key="") { collection.focusModel(key); page=1 }
    function useModel(key,d="Auto",task="balanced") {
        const m=modelFor(key)
        if (m && ["music","image"].includes(m.kind)) { showLibrary(key); return }
        if (testing) { page=2; return }
        play.selectModel(key,d,task)
        page=2
    }
    function benchmark(key,d="Auto") { bench.selectModel(key,d);page=3 }
    function selectDevice(d) {
        if (device===d) return
        let old=device
        device=d
        if (d==="NPU") { goal="npu";group=-1 }
        else {
            if (goal==="npu") goal="balanced"
            if (old!==d) load(scope,false,"cache")
        }
    }
    function selectGoal(value) {
        goal=value
        if (value==="npu") { selectDevice("NPU"); return }
        if (device==="NPU" && ["image","vision","speech","music"].includes(value)) selectDevice("Auto")
        group=({"coding":0,"reasoning":0,"image":2,"vision":1,"music":3,"speech":4,"transcribe":4})[value] ?? -1
    }
    function open(payload) {
        // Already open, perhaps on another workspace, so bring it forward.
        if (opened) ToplevelManager.toplevels.values.find(w=>w.appId==="org.quickshell" && w.title===win.title)?.activate()
        opened=true
        let request=payload
        if (typeof request==="string") {
            try {request=JSON.parse(request)} catch(e) {request={action:request}}
        }
        const action=request?.action
        if (action==="region-ocr") {
            page=10
            studio.section=2
            studio.runOp("desktop",{action:"region-ocr"})
        }
        if (action==="window-qa") {
            page=10
            studio.section=11
            studio.runOp("copilot",{action:"window-qa"})
        }
        if (action==="hardware") page=4
        if (typeof action==="string" && action.startsWith("pipeline:")) {
            page=10
            studio.fromSelection(action.slice(9))
        }
        if (["chat","explain","summarize","rewrite"].includes(action)) {
            page=7
            if (action!=="chat") chat.fromSelection(action)
        }
        refreshOnOpen=true
        updateChecked=false
        rescan()
        Qt.callLater(()=>{if (page===0 && search.visible) search.forceActiveFocus();else if(page===7) chat.focusDraft();else card.forceActiveFocus()})
    }
    function close() { opened=false;clearPopups() }
    function dismiss() {
        if (shell) shell.hide("io.github.xxtj1xx.model-scout")
        else close()
    }
    function notify(text,error=false) {
        message=text; failure=error
        expiry.restart()
    }
    function confirm(title,detail,label,args,danger=false) {
        alert={title:title,detail:detail,label:label,args:args,danger:danger}
        cancelAlert.forceActiveFocus()
    }
    function rescan(refresh=false) {
        if (dashboard.running) {pendingScan=true;pendingRefresh=pendingRefresh||refresh;return}
        dashboard.command=helper.concat(refresh?["dashboard","refresh"]:["dashboard"])
        dashboard.running=true
    }
    function load(q,refresh=false,mode="") {
        if (catalog.running) {pending={query:q,refresh:refresh,mode:mode};return}
        if (q!==scope) {db={rows:[]}; choices={};scope=q;group=-1}
        expanded=null
        progress=online && mode!=="cache" ? t("Checking Hugging Face…") : t("Reading local catalog…")
        catalog.command=helper.concat(["browse",q,refresh?"refresh":mode,device==="NPU"?"Auto":device])
        catalog.running=true
    }
    function loadTrending(refresh=false) {
        if (trends.running) return
        trends.command=helper.concat(refresh?["trending","refresh"]:["trending"])
        trends.running=true
    }
    function act(args) {
        if (args[0]==="start" && activeJobs.length) {
            notify(t("Pause active downloads before starting a server"),true)
            return
        }
        if (args[0]==="stop" || args[0]==="start") {
            if (args[0]==="stop") stopPending=true; else serverPending=true
            Quickshell.execDetached(helper.concat(args))
            notify(args[0]==="stop"?t("Stopping server…"):t("Starting server…"))
            serverDelay.restart()
        } else if (!controller.running) {
            controller.operation=args[0]
            controller.previewArgs=args[0]==="preview"?args.slice(1):null
            controller.command=helper.concat(args)
            controller.running=true
            notify(t("Working…"))
        } else notify(t("Wait for the current action"),true)
    }
    function setJobs(items) {
        const finished=activeJobs.some(a=>items.some(i=>i.id===a.id &&
                      ["complete","cancelled","error"].includes(i.state)))
        jobs=items
        if (finished) {rescan();load(scope,false,"cache")}
    }
    function ingest(data) {
        if (data.error) { notify(data.error,true); return }
        board=data;personal=data.personal||{};hw=data.hw; lib=data.lib; models=data.models; sensors=hw.sensors
        jobs=data.downloads
        if (!timeline.length && data.trend?.length) timeline=data.trend
        record(sensors)
        if (updateNotice) {
            updateNotice=false
            if (data.updates?.rows?.length) Quickshell.execDetached(["omarchy-notification-send","--app-name","Model Scout",
                t("Model Scout"),String(data.updates.rows.length)+" "+t("updates to review in Library")])
        }
        if (!started || refreshOnOpen) {
            started=true;refreshOnOpen=false
            load(scope,false)
            loadTrending()
        }
        if (!updateChecked && online && data.prefs.autoUpdates && !busy &&
            Date.now()/1000-(data.updates.at||0)>86400) {updateChecked=true;updateNotice=true;act(["updates"])}
    }
    onPageChanged:if (opened) {
        clearPopups();focusPanel()
        if(page===6 && refreshOnOpen) rescan()
        if(page===8) arena.refresh()
        if(page===7) chat.focusDraft()
    }
    readonly property var filteredRows:{
        let needle=search.text.trim().toLowerCase()
        return db.rows.filter(r=>(group<0 || r.group===group) && (!fits||r.quants.some(q=>!q.blocked))
            && (goal!=="downloaded" || r.quants.some(q=>hasWeights(q)))
            && (needle===scope.toLowerCase() || (r.repo+" "+(r.title||"")+" "+r.task+" "+r.license).toLowerCase().includes(needle)))
    }
    readonly property var results:{
        if (!db.picks || goal==="downloaded" || search.text.trim().toLowerCase()!==scope.toLowerCase()) return filteredRows
        let result=[]
        for (let i=0;i<groups.length;i++) {
            if (group>=0 && i!==group) continue
            const members=filteredRows.filter(row=>row.group===i)
            if (!members.length && group<0) continue
            result.push({group:i,card:true,pick:db.picks[i]})
            result.push(...members)
        }
        return result
    }

    Process {
        id:dashboard
        stdout:SplitParser { onRead: line=>root.ingest(JSON.parse(line)) }
        onExited:code=>{
            if(code) root.notify(root.t("Scan failed · retry"),true)
            if (root.pendingScan) {
                const refresh=root.pendingRefresh
                root.pendingScan=false;root.pendingRefresh=false
                Qt.callLater(()=>root.rescan(refresh))
            }
        }
    }
    Process {
        id:catalog
        stdout:SplitParser {
            onRead:line=>{
                const data=JSON.parse(line)
                if (data.rows) {
                    root.db=data
                    root.progress=data.stale && !data.retained && root.online ? root.t("Cached results") :
                              data.partial ? root.t("Some metadata unavailable") : ""
                } else root.progress=data.error||data.progress||""
            }
        }
        onExited:code=>{
            if (code) root.progress=root.t("Catalog unavailable")
            if (root.pending) {
                const next=root.pending;root.pending=null
                Qt.callLater(()=>root.load(next.query,next.refresh,next.mode))
            }
        }
    }
    Process {
        id:trends
        stdout:SplitParser {onRead:line=>{
            const data=JSON.parse(line)
            root.trending=data.trending||{rows:[],skipped:[],error:data.error||""}
        }}
    }
    Process {
        id:controller
        property string operation:""
        property var previewArgs:null
        stdout:SplitParser {
            onRead:line=>{
                const data=JSON.parse(line)
                root.notify(data.error||data.message||data.progress||"",!!data.error)
                if (data.error && controller.operation==="verify") root.rescan()
                if (data.error && controller.operation==="vote") play.rated=false
                if (data.error && controller.operation==="updates") root.updateNotice=false
                if (data.error || data.progress) return
                if (data.preview) {
                    if (root.opened && controller.previewArgs) {
                        root.expanded=null
                        root.review={args:controller.previewArgs,data:data.preview}
                        if (data.preview.match) root.rescan()
                    }
                    controller.previewArgs=null
                    return
                }
                if (data.personal) root.personal=data.personal
                if (["download","upgrade","repair","npu"].includes(controller.operation)) root.page=5
                if (["download","upgrade","repair","npu","control"].includes(controller.operation)) {
                    queue.running=true
                    afterJob.restart()
                } else {
                    if (controller.operation==="preference" && controller.command.includes("online")) {
                        root.pending=null
                        if (catalog.running) catalog.running=false
                        root.refreshOnOpen=true
                    }
                    root.rescan()
                    if (["remove","restore","purge","clear_part","verify","tuning"].includes(controller.operation)) root.load(root.scope,false,"cache")
                }
            }
        }
        onExited:code=>{
            if (code) {
                if (operation==="vote") play.rated=false
                root.notify(root.t("Operation failed · check Hardware"),true)
            }
        }
    }
    Process {
        id:queue
        command:root.helper.concat(["queue"])
        stdout:SplitParser { onRead:line=>{
            const data=JSON.parse(line)
            if (data.downloads) root.setJobs(data.downloads)
        }}
    }
    Process {
        id:library
        command:root.helper.concat(["library"])
        stdout:SplitParser { onRead:line=>{
            let data=JSON.parse(line)
            if (data.error) {root.notify(data.error,true);return}
            root.lib=data
            if (!data.busy && !data.stopping) {
                root.serverPending=false;root.stopPending=false
                root.notify(data.message||"",!!data.message?.startsWith("Failed"))
                root.rescan()
            }
        }}
    }
    Process {
        id:sample
        command:root.helper.concat(["sensors"])
        stdout:SplitParser {onRead:line=>{
            const data=JSON.parse(line)
            if (data.error) return
            const prev=root.hw.sensors||{}
            root.sensors=data
            root.record(data)
            const warm=row=>Math.max(row.cpuTemp||0,row.gpuTemp||0,row.npuTemp||0)>=(root.cool?78:(root.hw.limit||85))
            const changed=["hot","low","unplugged","throttle"].some(k=>prev[k]!==data[k]) ||
                  warm(prev)!==warm(data)
            if ((changed || Math.abs((prev.available||0)-data.available)>root.gib) &&
                !dashboard.running && !root.testing && !root.benchmarking) root.rescan()
        }}
    }
    Timer { id:expiry;interval:9500;onTriggered:root.message="" }
    Timer { id:serverDelay;interval:800;onTriggered:library.running=true }
    Timer { id:afterJob;interval:1800;onTriggered:{queue.running=true;root.rescan()} }
    Timer { interval:1200;running:root.opened && !!root.activeJobs.length;repeat:true;onTriggered:queue.running=true }
    Timer { interval:1700;running:root.opened && (!!root.lib.busy || root.serverPending || root.stopPending);repeat:true;onTriggered:library.running=true }
    Timer {
        interval:[4,6].includes(root.page)?5500:20000
        running:root.opened && root.started
        repeat:true
        onTriggered:if (!sample.running) {
            sample.command=root.helper.concat([4,6].includes(root.page)?["sensors","detail"]:["sensors"])
            sample.running=true
        }
    }
    Timer {interval:1600;repeat:true;running:root.opened && !!root.board.api?.stopping;onTriggered:root.rescan()}

    component Label: Ink {textFormat: Text.PlainText}
    component Action: Tap {}
    component Cell: Loader {
        required property var modelData
        required property int index
        property var row:modelData
        property bool heading:index===0 || root.results[index-1]?.group!==row.group
    }
    // An ordinary window, so the compositor tiles, moves and closes it like any app.
    FloatingWindow {
        id:win
        visible:root.opened
        title:"Model Scout"
        color:root.bg
        implicitWidth:root.s(1110)
        implicitHeight:root.s(832)
        onVisibleChanged:if(!visible && root.opened) root.dismiss()
        Rectangle {
            id:card
            // A tile can be any size. Below the smallest layout that works, shrink it whole.
            readonly property real fit:Math.min(1,parent.width/root.s(640),parent.height/root.s(614))||1
            width:parent.width/fit
            height:parent.height/fit
            scale:fit
            transformOrigin:Item.TopLeft
            color:root.bg
            clip:true
            focus:true
            Keys.onEscapePressed:{
                if(root.alert) root.alert=null
                else if(shelf.visible) shelf.dismiss()
                else if(root.review) root.review=null
                else if(root.expanded) root.expanded=null
                else root.dismiss()
            }
            Keys.onPressed:event=>{
                if (!root.alert && !shelf.visible && !root.review && event.modifiers&Qt.ControlModifier && event.key>=Qt.Key_0 && event.key<=Qt.Key_9) {
                    root.page=event.key===Qt.Key_0?9:event.key-Qt.Key_1;event.accepted=true
                }
            }
            DropArea {
                anchors.fill:parent
                enabled:!root.alert && !root.review && !root.expanded && !shelf.visible
                onEntered:drag=>{drag.accepted=drag.hasUrls}
                onDropped:drop=>{
                    const paths=[]
                    for(const item of drop.urls) {
                        const url=String(item)
                        if(!url.startsWith("file:///")) {root.notify(root.t("Choose local files"),true);return}
                        try {paths.push(decodeURIComponent(url.slice(7)))} catch(e){return}
                    }
                    root.acceptPaths(paths)
                    drop.acceptProposedAction()
                }
            }
            ColumnLayout {
                anchors.fill:parent
                anchors.margins:root.s(root.shortView?14:22)
                spacing:root.s(root.shortView?9:13)
                enabled:!root.alert && !root.expanded && !shelf.visible && !root.review
                RowLayout {
                    spacing:root.s(9)
                    Ink {text:"󰭎";size:24;color:root.accent}
                    Ink {text:"Model Scout";size:19;font.bold:true}
                    Ink {objectName:"releaseVersion";text:root.manifest?.version || "";size:11;color:root.muted;visible:!root.narrow}
                    Item {Layout.fillWidth:true}
                    Ink {visible:!!root.board.api?.active;color:root.accent;text:"● API"}
                    Ink {visible:root.cool && root.page!==6;color:root.accent;text:root.t("Cool mode")}
                    Ink {visible:!root.online;color:root.warn;text:root.t("Offline")}
                    Ink {
                        visible:root.started && !root.narrow
                        color:root.muted
                        text:root.amount(root.sensors.available)+" "+root.t("free RAM")
                    }
                    Tap {
                        text:(root.activeJobs.length?"↓ "+root.activeJobs.length+" ":"↓ ")+root.t("Downloads")
                        active:root.page===5
                        onClicked:root.page=5
                    }
                    Tap {
                        text:dashboard.running?root.t("Scanning…"):root.t("Rescan")
                        enabled:!dashboard.running
                        onClicked:{root.rescan(true);if (root.started) root.load(root.scope,false,"cache")}
                    }
                    Tap {text:"✕";subtle:true;Accessible.name:root.t("Close");onClicked:root.dismiss()}
                }
                RowLayout {
                    spacing:root.s(3)
                    Repeater {
                        model:root.navOrder
                        Tap {
                            id:nav
                            required property int modelData
                            Layout.fillWidth:true
                            Layout.minimumWidth:root.s(40)
                            text:(root.narrow && modelData===3?root.t("Bench"):root.tabs[modelData])+
                                (modelData===1 && root.models.length && !root.narrow?"  "+root.models.length:"")
                            active:root.page===modelData || (modelData===1 && root.page===9)
                            subtle:true
                            compact:root.narrow
                            onClicked:root.page=modelData
                        }
                    }
                }
                Rectangle { Layout.fillWidth:true; implicitHeight:1; color:root.track }
                StackLayout {
                    id:pages
                    Layout.fillWidth:true
                    Layout.fillHeight:true
                    Layout.minimumHeight:0
                    currentIndex:root.page
                    clip:true
                    ColumnLayout {
                        id:discover
                        spacing:root.s(10)
                        Layout.minimumHeight:0
                        RowLayout {
                            spacing:root.s(6)
                            Ink {text:root.t("Optimize for");visible:!root.narrow;color:root.muted}
                            Selector {
                                Layout.preferredWidth:root.s(196)
                                model:root.goalLabels
                                currentIndex:root.goals.indexOf(root.goal)
                                onActivated:index=>root.selectGoal(root.goals[index])
                            }
                            Selector {
                                id:defaultPicker
                                Layout.preferredWidth:root.s(root.narrow?172:246)
                                Layout.minimumWidth:0
                                visible:!!root.defaultModels.length || !!root.preferred
                                enabled:!root.busy
                                Accessible.name:root.t("Task default")
                                model:[root.t("Auto pick")].concat(root.defaultModels.map(m=>(root.favorite(m.key)?"★ ":"")+m.title+(m.quant?" · "+m.quant:"")+" / "+m.source))
                                currentIndex:root.missingDefault?-1:root.defaults.indexOf(root.preferred)+1
                                displayText:root.missingDefault?root.t("Default unavailable"):
                                    root.preferred?root.t("Default")+" · "+(root.modelFor(root.preferred)?.title||""):root.t("Set default…")
                                onActivated:index=>root.act(["default",root.goal,index>0?root.defaults[index-1]:""])
                            }
                            Item {Layout.fillWidth:true}
                            Repeater {
                                model:root.devices
                                Tap {
                                    required property string modelData
                                    text:modelData
                                    active:root.device===modelData
                                    onClicked:root.selectDevice(modelData)
                                }
                            }
                        }
                        Rectangle {
                            Layout.fillWidth:true
                            implicitHeight:root.s(root.shortView?74:90)
                            color:root.highlight
                            radius:root.s(9)
                            RowLayout {
                                anchors.fill:parent
                                anchors.margins:root.s(14)
                                ColumnLayout {
                                    spacing:root.s(3)
                                    Layout.fillWidth:true
                                    Ink {
                                        color:root.accent
                                        text:root.t("LOCAL PICK")+(root.suggestion?"   /   "+root.suggestion.device:"")
                                        font.bold:true;size:10;font.letterSpacing:1.2
                                    }
                                    Ink {
                                        Layout.fillWidth:true
                                        text:root.chosen ? root.chosen.title+"  "+root.chosen.quant :
                                            !root.started ? root.t("Scanning your machine…") :
                                            root.goal==="fastest" ? root.t("Benchmark a model to measure speed") : root.t("No local match for this selection")
                                        elide:Text.ElideMiddle;size:root.shortView?14:17;font.bold:true
                                    }
                                    Ink {
                                        Layout.fillWidth:true
                                        color:root.muted;size:11
                                        text:root.suggestion ? root.suggestion.why+"  ·  "+root.amount(root.suggestion.host)+" RAM" :
                                             root.device==="NPU" ? root.hw.local?.device.name || "" : root.t("Try Auto or browse available downloads below.")
                                    }
                                }
                                Tap {
                                    visible:!!root.chosen || root.goal==="fastest"
                                    solid:true
                                    text:!root.chosen ? root.t("Benchmarks") : ["image","music"].includes(root.chosen.kind)?root.t("Library"):root.t("Try model")+"  →"
                                    onClicked:{
                                        if (!root.chosen) root.page=3
                                        else root.useModel(root.chosen.key,root.suggestion.device,root.goal)
                                    }
                                }
                            }
                        }

                        RowLayout {
                            visible:root.device!=="NPU"
                            spacing:root.s(7)
                            Field {
                                id:search
                                Layout.fillWidth:true
                                maximumLength:100
                                placeholderText:root.online?root.t("Filter models or press Enter to search Hugging Face"):root.t("Filter cached models")
                                onAccepted:root.load(text.trim())
                                onTextEdited:if (!text.trim() && (root.scope||root.pending)) root.load("")
                            }
                            Tap {text:root.t("Search HF");visible:root.online;enabled:!catalog.running;onClicked:root.load(search.text.trim())}
                            Tap {text:(root.fits?"☑":"☐")+" "+root.t("Fits my machine");active:root.fits;onClicked:root.fits=!root.fits}
                            Tap {text:"↻";enabled:!catalog.running;Accessible.name:root.t("Refresh catalog");onClicked:root.load(root.scope,true)}
                        }
                        RowLayout {
                            visible:root.device!=="NPU"
                            spacing:root.s(3)
                            Repeater {
                                model:[root.t("All")].concat(root.groups)
                                Tap {
                                    required property int index
                                    required property string modelData
                                    text:modelData;active:root.group===index-1;subtle:true;compact:true
                                    onClicked:root.group=index-1
                                }
                            }
                            Item {Layout.fillWidth:true}
                            Ink {
                                visible:!root.narrow
                                text:root.filteredRows.length+" "+root.t("results")+(root.db.time?"  ·  "+root.date(root.db.time):"")
                                color:root.muted;size:11
                            }
                        }
                        Flickable {
                            id:localList
                            Layout.fillWidth:true
                            Layout.fillHeight:root.device==="NPU"
                            Layout.minimumHeight:0
                            Layout.preferredHeight:root.device==="NPU"?1:Math.min(root.s(root.shortView?150:245),localBody.implicitHeight)
                            visible:root.device==="NPU" || (root.group===4 && !!root.localSpeech.length)
                            clip:true
                            boundsBehavior:Flickable.StopAtBounds
                            contentHeight:localBody.implicitHeight
                            Controls.ScrollBar.vertical:Controls.ScrollBar {}
                            ColumnLayout {
                                id:localBody
                                width:localList.width-root.s(11)
                                spacing:root.s(9)
                                Ink {text:root.device==="NPU"?root.hw.local?.device.name||root.t("Checking NPU…"):root.t("Local speech");color:root.muted}
                                Repeater {
                                    model:root.device==="NPU"?root.hw.local?.models||[]:root.group===4?root.localSpeech:[]
                                    Rectangle {
                                        id:localRow
                                        required property var modelData
                                        required property int index
                                        Layout.fillWidth:true
                                        implicitHeight:root.s(63)
                                        radius:root.s(7);color:root.surface
                                        RowLayout {
                                            anchors.fill:parent;anchors.margins:root.s(13)
                                            ColumnLayout {
                                                Layout.fillWidth:true
                                                Ink {
                                                    Layout.fillWidth:true;font.bold:true;size:13
                                                    text:localRow.modelData.title+(localRow.modelData.kind==="transcribe" ? " · "+root.t("Transcribe on NPU") : "")
                                                }
                                                Ink {
                                                    Layout.fillWidth:true
                                                    text:(localRow.modelData.issue || (localRow.modelData.local ? root.t("Downloaded ✓") : root.t("OpenVINO bundle")))+
                                                        (localRow.modelData.ram?"  ·  "+root.amount(localRow.modelData.size)+"  ·  "+localRow.modelData.ram+" GiB RAM":"")+
                                                        (localRow.modelData.ready===false?"  ·  "+root.t("Runtime unavailable"):
                                                         !localRow.modelData.fits?"  ·  "+root.t("Free memory first"):"")
                                                    color:localRow.modelData.fits?root.muted:root.warn;size:11
                                                }
                                            }
                                            Tap {
                                                text:localRow.modelData.issue?root.t("Library"):localRow.modelData.local?root.t("Use"):root.t("Download")+" ↓"
                                                enabled:!root.busy && (!!localRow.modelData.issue ||
                                                    ((localRow.modelData.local || root.online) && localRow.modelData.ready!==false &&
                                                     (root.device!=="NPU" || !!root.hw.local?.device.ready)))
                                                onClicked:{
                                                    let m=localRow.modelData
                                                    if (m.issue) root.showLibrary("npu-"+m.key)
                                                    else if (!m.local) root.act(["preview","npu",m.key])
                                                    else if (m.ram) root.useModel("npu-"+m.key,"NPU",m.kind==="transcribe"?"transcribe":"balanced")
                                                    else root.useModel(m.key,"CPU",m.key==="kokoro"?"speech":"transcribe")
                                                }
                                            }
                                        }
                                    }
                                }
                                Ink {
                                    visible:root.device==="NPU"
                                    Layout.fillWidth:true
                                    text:root.t("Ask NPU runs locally. The first prompt may take a few minutes to compile.")
                                    color:root.muted;wrapMode:Text.WordWrap
                                }
                            }
                        }
                        ListView {
                            id:list
                            visible:root.device!=="NPU"
                            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                            boundsBehavior:Flickable.StopAtBounds
                            clip:true
                            model:visible?root.results:[]
                            Controls.ScrollBar.vertical:Controls.ScrollBar {}
                            onModelChanged:positionViewAtBeginning()
                            delegate:Cell {
                                width:list.width-root.s(11)
                                sourceComponent:modelData.card?recommendation:entry
                            }
                            Ink {
                                anchors.centerIn:parent;visible:!list.count
                                color:root.muted
                                text:catalog.running?root.t("Reading catalog…"):root.t("No matches · try another search or filter")
                            }
                        }
                    }
                    LibraryView {id:collection;host:root;Layout.minimumHeight:0}
                    PlaygroundView {id:play;host:root;Layout.minimumHeight:0}
                    BenchView {id:bench;host:root;Layout.minimumHeight:0}
                    HardwareView {id:hardwareView;host:root;Layout.minimumHeight:0}
                    DownloadsView {id:downloadsView;host:root;Layout.minimumHeight:0}
                    HomeView {id:home;host:root;Layout.minimumHeight:0}
                    ChatView {id:chat;host:root;Layout.minimumHeight:0}
                    ArenaView {id:arena;host:root;Layout.minimumHeight:0}
                    StorageView {id:manager;host:root;Layout.minimumHeight:0}
                    StudioView {id:studio;host:root;Layout.minimumHeight:0}
                    WorkView {id:work;host:root;Layout.minimumHeight:0}
                }
                Rectangle {Layout.fillWidth:true;implicitHeight:1;color:root.track}
                RowLayout {
                    Layout.fillWidth:true
                    Ink {
                        Layout.fillWidth:true
                        size:11
                        color:root.message && root.failure ? root.warn:root.muted
                        text:root.message || ((root.serverPending || root.stopPending) && root.lib.message) ||
                            (root.page===0 && root.progress) || (root.activeJobs.length?root.activeJobs[0].message+" · "+root.activeJobs[0].title:"") ||
                            (root.board.updates?.rows.length?root.board.updates.rows.length+" "+root.t("updates to review in Library"):"") ||
                            root.t("Ctrl 1–9  ·  Switch tabs     Esc  ·  Close")
                    }
                    Ink {
                        size:11
                        text:(root.sensors.cpuTemp?root.sensors.cpuTemp+" °C  ·  ":"")+
                            (root.sensors.battery!=null?root.sensors.battery+"%  ·  ":"")+(root.hw.backend||"")
                        color:root.sensors.hot || root.sensors.low?root.warn:root.muted
                    }
                }
            }
            Rectangle {
                visible:!!root.expanded
                anchors.fill:parent;anchors.margins:root.s(3);color:root.bg;radius:root.s(11)
                MouseArea {anchors.fill:parent}
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:root.s(22);spacing:root.s(12)
                    RowLayout {
                        Ink {Layout.fillWidth:true;text:root.expanded?.title || root.expanded?.repo || "";font.bold:true;size:16;elide:Text.ElideMiddle}
                        Tap {text:root.t("Back")+"  Esc";onClicked:root.expanded=null}
                    }
                    Ink {text:root.t("Select a variant. Existing files are reused and verified.");color:root.muted}
                    Ink {
                        visible:!!root.expanded?.advice;Layout.fillWidth:true;color:root.accent
                        text:root.t("Recommended")+"  ·  "+(root.expanded?.advice||"")
                    }
                    ListView {
                        Layout.fillWidth:true;Layout.fillHeight:true;clip:true
                        model:root.expanded?.quants||[]
                        Controls.ScrollBar.vertical:Controls.ScrollBar {}
                        delegate:Rectangle {
                            id:option
                            required property var modelData
                            required property int index
                            width:ListView.view.width-root.s(12)
                            height:optionBody.implicitHeight+root.s(24)
                            radius:root.s(6)
                            color:pick.containsMouse?root.highlight:"transparent"
                            Column {
                                id:optionBody
                                width:parent.width-root.s(24);spacing:root.s(4);anchors.centerIn:parent
                                RowLayout {
                                    width:parent.width
                                    Ink {
                                        Layout.fillWidth:true
                                        text:option.modelData.label+"  ·  "+root.amount(option.modelData.size)
                                        font.bold:true
                                    }
                                    Ink {
                                        text:root.installedItem(root.expanded?.repo,root.expanded?.sha,option.modelData.files)?root.t("Downloaded ✓"):
                                            root.hasWeights(option.modelData)?root.t("Weights ✓")+"  ·  "+root.amount(option.modelData.remaining)+" "+root.t("remaining"):
                                            option.modelData.blocked || root.verdicts[option.modelData.rank]
                                        color:option.modelData.blocked ? root.warn:root.accent
                                    }
                                }
                                Repeater {
                                    model:option.modelData.files
                                    Ink {required property var modelData;width:optionBody.width;text:modelData[0]+"  ·  "+root.amount(modelData[1]);elide:Text.ElideMiddle;color:root.muted;size:11}
                                }
                                Ink {text:root.expanded?root.costs(root.expanded,option.modelData):"";color:root.muted}
                                Ink {width:parent.width;text:root.hint(option.modelData);visible:!!text;color:root.accent;size:11}
                            }
                            MouseArea {
                                id:pick;anchors.fill:parent;hoverEnabled:true;cursorShape:Qt.PointingHandCursor
                                onClicked:{
                                    let next=Object.assign({},root.choices)
                                    next[root.expanded.repo+"|"+root.expanded.recipe]=option.index
                                    if (option.modelData.blocked) root.fits=false
                                    root.choices=next;root.expanded=null
                                }
                            }
                        }
                    }
                }
            }
            PromptShelf {
                id:shelf
                anchors.fill:parent;anchors.margins:root.s(3)
                host:root
                onChosen:text=>play.applyTemplate(text)
            }
            TransferReview {
                anchors.fill:parent;anchors.margins:root.s(3)
                host:root
            }
            Rectangle {
                anchors.fill:parent
                radius:card.radius
                color:"#88000000"
                visible:!!root.alert
                MouseArea {anchors.fill:parent;onClicked:root.alert=null}
                Rectangle {
                    anchors.centerIn:parent
                    width:Math.min(root.s(510),parent.width-root.s(40))
                    height:confirmBody.implicitHeight+root.s(46)
                    radius:root.s(12);color:root.bg;border.color:root.track
                    MouseArea {anchors.fill:parent}
                    ColumnLayout {
                        id:confirmBody
                        width:parent.width-root.s(46)
                        anchors.centerIn:parent;spacing:root.s(14)
                        Ink {text:root.alert?.title||"";size:17;font.bold:true;Layout.fillWidth:true;wrapMode:Text.WordWrap}
                        Ink {text:root.alert?.detail||"";color:root.muted;Layout.fillWidth:true;wrapMode:Text.Wrap}
                        RowLayout {
                            Item {Layout.fillWidth:true}
                            Tap {id:cancelAlert;text:root.t("Back");onClicked:root.alert=null}
                            Tap {
                                solid:true;danger:!!root.alert?.danger
                                text:root.alert?.label||""
                                onClicked:{const args=root.alert.args;root.alert=null;root.act(args)}
                            }
                        }
                    }
                }
            }
        }
    }

    Component {
        id:recommendation
        Column {
            id:hero
            readonly property var row:(parent as Cell).row
            readonly property var pick:row.pick||({})
            readonly property bool eligible:pick.rank===0 || pick.rank===1
            readonly property var installed:root.installedItem(pick.repo,pick.sha,pick.files)
            spacing:root.s(7)
            Ink {
                width:parent.width
                height:root.s(22)
                text:root.groups[hero.row.group].toUpperCase()+"   /   "+root.t("CATALOG")
                color:root.muted;size:10;font.bold:true;font.letterSpacing:1.1
            }
            Rectangle {
                width:parent.width
                height:body.implicitHeight+root.s(24)
                color:root.surface
                radius:root.s(8)
                border.color:root.track
                RowLayout {
                    id:body
                    anchors.centerIn:parent
                    width:parent.width-root.s(26)
                    spacing:root.s(13)
                    ColumnLayout {
                        spacing:root.s(4)
                        Layout.fillWidth:true
                        Ink {
                            visible:hero.eligible;Layout.fillWidth:true
                            font.bold:true;elide:Text.ElideMiddle
                            text:"★  "+(hero.pick.name||"")
                        }
                        Ink {
                            Layout.fillWidth:true
                            text:hero.pick.why || hero.pick.empty || root.t("No fitting model")
                            color:root.muted;size:11
                        }
                    }
                    ColumnLayout {
                        visible:hero.eligible;spacing:root.s(4)
                        Ink {text:hero.eligible?hero.pick.label+"  ·  "+root.amount(hero.pick.size):"";size:11}
                        Ink {text:hero.eligible?root.verdicts[hero.pick.rank]:"";color:hero.pick.rank===1?root.warn:root.accent;size:11}
                    }
                    Tap {
                        visible:hero.eligible
                        enabled:hero.eligible && (!!hero.installed || (root.online && !root.busy))
                        text:hero.installed ? (hero.installed.running ? "Running ✓" : "Installed ✓") :
                            hero.pick.files && root.hasWeights(hero.pick) ? root.t("Add")+" "+root.amount(hero.pick.remaining) : root.t("Download")+" ↓"
                        active:true
                        onClicked:root.install(hero.pick,hero.pick.index)
                    }
                }
            }
            Item {width:1;height:root.s(1)}
        }
    }
    Component {
        id:entry
        Column {
            id:line
            readonly property var info:(parent as Cell).row
            readonly property int choice:root.selected(info)
            readonly property var q:info.quants[choice]
            readonly property var installed:root.installedItem(info.repo,info.sha,q.files)
            readonly property bool local:root.hasWeights(q)
            readonly property bool anyLocal:info.quants.some(v=>root.hasWeights(v))
            spacing:root.s(6)
            Item {width:1;height:root.s(2)}
            RowLayout {
                width:parent.width
                Ink {
                    Layout.fillWidth:true;size:13;font.bold:true;elide:Text.ElideMiddle
                    text:line.info.title||line.info.repo
                }
                Ink {
                    visible:line.anyLocal
                    text:line.local?root.t("Downloaded ✓"):root.t("Other variant downloaded")
                    color:root.accent;size:11
                }
                Ink {
                    text:!root.available(line.info.group)?root.t("Browse only"):root.verdicts[line.q.rank]
                    size:11;color:line.q.rank===0?root.fg:root.warn
                }
            }
            RowLayout {
                width:parent.width
                spacing:root.s(9)
                Tap {
                    text:line.q.label.slice(0,18)+(line.q.projector?" + proj":"")+" ▾"
                    compact:true
                    onClicked:root.expanded=line.info
                }
                Ink {
                    Layout.fillWidth:true;size:11;color:root.muted
                    text:root.costs(line.info,line.q)
                }
                Ink {
                    visible:!!line.q.blocked && !line.installed
                    text:line.q.blocked || "";color:root.muted;size:11
                }
                Tap {
                    visible:!!line.installed || !line.q.blocked || line.q.blocked==="Not enough disk"
                    active:!!line.installed
                    compact:true
                    enabled:!!line.installed || (root.online && !root.busy && (!line.q.blocked || line.q.blocked==="Not enough disk"))
                    text:line.installed ? (line.installed.running?"Running ✓":"Installed ✓"):
                        line.q.blocked?root.t("Review"):line.local?root.t("Add")+" "+root.amount(line.q.remaining):root.t("Download")+" ↓"
                    onClicked:root.install(line.info,line.choice)
                }
            }
            RowLayout {
                width:parent.width
                visible:!!line.info.advice
                Ink {
                    Layout.fillWidth:true
                    text:(line.info.recommended===line.choice?root.t("Recommended"):
                        root.t("Recommended")+" · "+line.info.quants[line.info.recommended]?.label)+
                        (root.hint(line.q)?"   /   "+root.hint(line.q):"")
                    color:root.accent;size:11
                }
                Tap {
                    visible:line.q.smaller!==undefined;compact:true;subtle:true
                    text:root.t("Smaller")+" · "+(line.info.quants[line.q.smaller]?.label||"")
                    onClicked:{
                        let next=Object.assign({},root.choices)
                        next[line.info.repo+"|"+line.info.recipe]=line.q.smaller
                        root.choices=next
                    }
                }
            }
            RowLayout {
                width:parent.width
                Ink {
                    Layout.fillWidth:true
                    text:(line.info.public?root.t("Open"):root.t("Restricted"))+" · "+line.info.license+"   ↓ "+root.count(line.info.downloads)+"   ♥ "+root.count(line.info.likes)+"   "+line.info.date+"   "+line.info.basis
                    color:root.muted;size:10
                }
                Meter {
                    Layout.preferredWidth:root.s(94);implicitHeight:root.s(3)
                    fraction:root.hw.free?Math.max(line.q.host/root.hw.free,line.q.device/Math.max(1,root.hw.gpuFree||0)):0
                }
            }
            Item {width:1;height:root.s(1)}
            Rectangle {width:parent.width;height:1;color:root.track}
        }
    }
}
