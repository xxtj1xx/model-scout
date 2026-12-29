pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    property int section:0
    property string output:""
    property string detail:""
    property string activeOp:"knowledge"
    property string activePipelineId:"builtin-polish"
    property string selectedCollection:""
    property var searchHits:[]
    property var peerResult:null
    readonly property var collections:host.board.knowledge||[]
    readonly property var pipes:host.board.pipelines||[]
    readonly property var fleetInfo:host.board.fleet||({peers:[],servePeers:false,fleetAuto:false})
    readonly property var studioInfo:host.board.studio||({ocrReady:false,clipReady:false,speechReady:false,media:[]})
    readonly property var voiceInfo:host.board.voice||({vadReady:false,ttsReady:false,ffmpegReady:false})
    readonly property var copilotInfo:host.board.copilot||({windowReady:false,journalReady:false})
    readonly property var trainingInfo:host.board.training||({runs:[],abLast:null,trainerReady:false})
    readonly property var brokerInfo:host.board.broker||({tokens:[],presets:["Embeddings & RAG","Chat only","Agent (Read-only)","Full Studio"]})
    property string issuedToken:""
    property string swarmOutput:""
    readonly property var activeLossRows:{
        const rs=trainingInfo.runs||[]
        for (const r of rs) if (r.lossPoints && r.lossPoints.length) return r.lossPoints
        return []
    }
    readonly property var adapterInfo:host.board.adapters||({adapters:[],bindings:{},datasets:[]})
    readonly property var jobRows:host.board.jobs||[]
    readonly property var advisorInfo:host.board.advisor||({candidates:[],suites:[]})
    readonly property var memoryInfo:host.board.memory||({enabled:false,count:0,items:[]})
    readonly property var obsInfo:host.board.observability||({enabled:false,totalRuns:0,totalTokens:0,warmRate:0,errorRate:0,estimatedWh:0,models:[]})
    readonly property var profileInfo:host.board.profiles||({active:"",profiles:[]})
    readonly property var packRows:host.board.packs||[]
    property var doctorResult:null
    readonly property string mcpConfigJson:JSON.stringify(host.board.mcp||({}),null,2)
    property var advisorResult:null
    property var inspectedJob:null
    property string agentOutput:""
    property string councilOutput:""
    readonly property string firstGgufKey:{
        const m=host.models.find(x=>x.complete && x.format==="GGUF" && ["text","vision"].includes(x.kind))
        return m?m.key:""
    }
    readonly property string bindingSummary:{
        const b=adapterInfo.bindings||{}
        return Object.keys(b).map(k=>k+" ("+b[k].length+")").join("  ·  ")
    }
    readonly property bool busy:worker.running || sel.running
    function formatJobDetail(j) {
        if (!j) return ""
        const parts=[j.title+"  ·  "+j.status+(j.sandbox?"  ·  "+j.sandbox:"")+(j.reason?"  ·  "+j.reason:"")]
        if (j.outputs && j.outputs.length) {
            parts.push("")
            for (const o of j.outputs) parts.push("["+o.target+"]\n"+o.text)
        }
        if (j.audit && j.audit.length) {
            parts.push("")
            for (const a of j.audit) parts.push("#"+a.step+" "+a.action+" · "+a.status+(a.note?" · "+a.note:""))
        }
        return parts.join("\n")
    }
    spacing:host.s(host.shortView?6:10)

    function fromSelection(pipelineId) {
        section=1
        activePipelineId=pipelineId
        sel.begin({})
    }
    function runOp(op,req) {
        if (busy) return
        activeOp=op
        worker.operation=op
        detail=""
        if (op==="pipelines" && req.action==="run") output=""
        if (op==="agent" && req.action==="run") agentOutput=""
        if (op==="council" && req.action==="run") councilOutput=""
        if (op==="swarm" && req.action==="run") swarmOutput=""
        worker.begin(req)
    }

    RunProcess {
        id:trainingCancel
        host:view.host
        operation:"training"
        onFinished:success=>{
            if (!success) view.detail=status
            view.host.rescan()
        }
    }
    RunProcess {
        id:worker
        host:view.host
        operation:"knowledge"
        onDelta:piece=>{
            if (view.activeOp==="agent") view.agentOutput+=piece
            else if (view.activeOp==="council") view.councilOutput+=piece
            else if (view.activeOp==="swarm") view.swarmOutput+=piece
            else view.output+=piece
        }
        onResultReady:data=>{
            if (view.activeOp==="knowledge" || view.activeOp==="graph") {
                if (data.sources) {
                    view.searchHits=data.sources
                    if (data.graphExpanded) view.detail=view.host.t("Graph expanded")+": +"+data.graphExpanded
                }
                else view.host.rescan()
            } else if (view.activeOp==="pipelines") {
                if (data.final!==undefined) view.output=data.final
                else view.host.rescan()
            } else if (view.activeOp==="studio" || view.activeOp==="desktop" || view.activeOp==="voice" || view.activeOp==="copilot") {
                if (data.text!==undefined) view.output=data.text
                else if (data.path) view.detail=view.host.t("Saved audio")+" · "+data.path
                else if (data.stopped) view.detail=view.host.t("Stopped speech playback")
                else view.host.rescan()
            } else if (view.activeOp==="agent") {
                if (data.answer!==undefined) view.agentOutput=data.answer
                view.detail=view.host.t("Agent steps")+": "+(data.steps?data.steps.length:0)
            } else if (view.activeOp==="memory" || view.activeOp==="observability") {
                view.host.rescan()
            } else if (view.activeOp==="profiles" || view.activeOp==="packs") {
                if (data.applied) view.detail=view.host.t("Applied profile")+" · "+data.applied
                else if (data.path) view.detail=view.host.t("Exported backup")+" · "+data.path
                else if (data.restored!==undefined) view.detail=view.host.t("Restored files")+": "+data.restored
                view.host.rescan()
            } else if (view.activeOp==="doctor") {
                view.doctorResult=data
                view.detail=view.host.t("Doctor")+": "+data.passed+" pass · "+data.warnings+" warn · "+data.failed+" fail"
            } else if (view.activeOp==="council") {
                if (data.final!==undefined) view.councilOutput=data.final
                view.detail=view.host.t("Council")+": "+(data.agreement||"")+(data.synthesisModel?" · "+data.synthesisModel:"")
                view.host.rescan()
            } else if (view.activeOp==="fleet" || view.activeOp==="cluster") {
                view.peerResult=data
                if (data.message) view.detail=data.message
                else if (data.flags) view.detail=view.host.t("RPC plan")+": "+(data.flags.join(" ")||view.host.t("Local only"))
                else if (data.results) view.detail=view.host.t("Fan-out completed")+": "+data.results.length+" ("+data.elapsedSeconds+" s)"
                else if (data.warm!==undefined) view.detail=view.host.t(data.warm?"Pre-warmed":"Available but not loaded")+": "+(data.title||data.model)
                view.host.rescan()
            } else if (view.activeOp==="advisor") {
                view.advisorResult=data
                view.detail=data.verdict||""
            } else if (view.activeOp==="training") {
                if (data.verdict) view.detail=data.verdict
                else if (data.kept!==undefined) view.detail=view.host.t("Distilled")+": "+data.kept+"/"+data.total
                view.host.rescan()
            } else if (view.activeOp==="swarm") {
                if (data.final!==undefined) view.swarmOutput=data.final
                view.detail=view.host.t("Swarm")+": "+(data.verdict||"")+" · "+(data.steps||0)+" "+view.host.t("steps")
                view.host.rescan()
            } else if (view.activeOp==="broker") {
                if (data.token) view.issuedToken=data.token
                view.host.rescan()
            } else if (view.activeOp==="adapters" || view.activeOp==="jobs") {
                if (data.recipe) view.detail=view.host.t("Saved recipe")+" · "+data.recipe
                else if (data.path) view.detail=view.host.t("Saved dataset")+" · "+data.path
                else if (data.job) {
                    view.inspectedJob=data.job
                    view.detail=data.job.title+" · "+data.job.status+(data.job.reason?" · "+data.job.reason:"")
                }
                view.host.rescan()
            }
        }
        onFinished:success=>{
            if (!success) view.detail=status
        }
    }
    RunProcess {
        id:sel
        host:view.host
        operation:"selection"
        onResultReady:data=>{
            pipeInput.text=data.text||""
        }
    }

    GridLayout {
        Layout.fillWidth:true
        columns:view.host.narrow?5:8
        columnSpacing:view.host.s(4)
        rowSpacing:view.host.s(4)
        enabled:!view.busy
        Tap {text:view.host.t("Knowledge");compact:true;active:view.section===0;onClicked:view.section=0}
        Tap {text:view.host.t("Pipelines");compact:true;active:view.section===1;onClicked:view.section=1}
        Tap {text:view.host.t("Multimodal");compact:true;active:view.section===2;onClicked:view.section=2}
        Tap {text:view.host.t("Fleet");compact:true;active:view.section===3;onClicked:view.section=3}
        Tap {text:view.host.t("Adapters");compact:true;active:view.section===4;onClicked:view.section=4}
        Tap {text:view.host.t("Jobs");compact:true;active:view.section===5;onClicked:view.section=5}
        Tap {text:view.host.t("Agent");compact:true;active:view.section===6;onClicked:view.section=6}
        Tap {text:view.host.t("Memory");compact:true;active:view.section===7;onClicked:view.section=7}
        Tap {text:view.host.t("Council");compact:true;active:view.section===8;onClicked:view.section=8}
        Tap {text:view.host.t("Profiles");compact:true;active:view.section===9;onClicked:view.section=9}
        Tap {text:view.host.t("Voice");compact:true;active:view.section===10;onClicked:view.section=10}
        Tap {text:view.host.t("Co-Pilot");compact:true;active:view.section===11;onClicked:view.section=11}
        Tap {text:view.host.t("Training");compact:true;active:view.section===12;onClicked:view.section=12}
        Tap {text:view.host.t("Swarm");compact:true;active:view.section===13;onClicked:view.section=13}
        Tap {text:view.host.t("Broker");compact:true;active:view.section===14;onClicked:view.section=14}
    }
    RowLayout {
        visible:view.busy
        Ink {Layout.fillWidth:true;color:view.host.accent;text:worker.status}
        Tap {text:view.host.t("Stop");danger:true;compact:true;onClicked:worker.stop()}
    }

    StackLayout {
        currentIndex:view.section
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        // 0: Knowledge Collections
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Local Knowledge Collections");size:17;font.bold:true}
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Index folders of PDFs, notes or code in local SQLite (FTS5 + vectors) for fast offline search.")}
            RowLayout {
                Field {id:colName;Layout.preferredWidth:view.host.s(170);placeholderText:view.host.t("Collection name");maximumLength:60}
                Field {id:colPath;Layout.fillWidth:true;placeholderText:view.host.t("Absolute folder or file path");maximumLength:4096}
                Tap {
                    text:view.host.t("Index folder");solid:true
                    enabled:!view.busy && !!colName.text.trim() && !!colPath.text.trim()
                    onClicked:view.runOp("knowledge",{action:"create",name:colName.text.trim(),paths:[colPath.text.trim()]})
                }
            }
            RowLayout {
                visible:view.collections.length>0
                Field {id:colQuery;Layout.fillWidth:true;placeholderText:view.host.t("Test hybrid search across selected collection");maximumLength:1000}
                Tap {
                    text:view.host.t("Search");enabled:!view.busy && !!view.selectedCollection && !!colQuery.text.trim()
                    onClicked:view.runOp("knowledge",{action:"search",id:view.selectedCollection,query:colQuery.text.trim(),limit:5})
                }
                Tap {
                    text:view.host.t("Graph search");compact:true;enabled:!view.busy && !!view.selectedCollection && !!colQuery.text.trim()
                    onClicked:view.runOp("graph",{action:"search",id:view.selectedCollection,query:colQuery.text.trim(),limit:5,hops:1})
                }
            }
            ListView {
                Layout.fillWidth:true;Layout.preferredHeight:view.host.s(120);clip:true
                model:view.collections;spacing:view.host.s(5)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:colRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Tap {
                        text:colRow.modelData.name;compact:true
                        active:view.selectedCollection===colRow.modelData.id
                        onClicked:view.selectedCollection=colRow.modelData.id
                    }
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:colRow.modelData.files+" "+view.host.t("files")+"  ·  "+colRow.modelData.chunks+" "+view.host.t("chunks")+"  ·  "+colRow.modelData.backend}
                    Tap {text:view.host.t("Use in Chat");compact:true;enabled:!view.busy;onClicked:view.host.openCollectionChat(colRow.modelData.id)}
                    Tap {text:view.host.t("Reindex");compact:true;enabled:!view.busy;onClicked:view.runOp("knowledge",{action:"reindex",id:colRow.modelData.id})}
                    Tap {text:view.host.t("Delete");compact:true;danger:true;enabled:!view.busy;onClicked:view.runOp("knowledge",{action:"delete",id:colRow.modelData.id})}
                }
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.searchHits;spacing:view.host.s(8)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:ColumnLayout {
                    id:hitRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {Layout.fillWidth:true;font.bold:true;color:view.host.accent;text:hitRow.modelData.name+"  ·  "+view.host.t("Page")+" "+hitRow.modelData.page}
                    Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;size:12;text:hitRow.modelData.text}
                }
            }
        }
        // 1: Composable Pipelines
        ColumnLayout {
            spacing:view.host.s(8)
            RowLayout {
                Ink {Layout.fillWidth:true;text:view.host.t("Desktop Pipelines");size:17;font.bold:true}
                Tap {text:view.host.t("Edit pipelines");compact:true;onClicked:view.host.openWork(6)}
            }
            ListView {
                Layout.fillWidth:true;Layout.preferredHeight:view.host.s(110);clip:true
                model:view.pipes;spacing:view.host.s(5)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:pipeRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Tap {
                        text:pipeRow.modelData.title;compact:true
                        active:view.activePipelineId===pipeRow.modelData.id
                        onClicked:view.activePipelineId=pipeRow.modelData.id
                    }
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:pipeRow.modelData.steps.length+" "+view.host.t("steps")}
                    Tap {
                        text:pipeRow.modelData.showInBar?view.host.t("Pinned"):view.host.t("Pin to bar")
                        compact:true;active:!!pipeRow.modelData.showInBar;enabled:!view.busy
                        onClicked:view.runOp("pipelines",{action:"pin",id:pipeRow.modelData.id,showInBar:!pipeRow.modelData.showInBar})
                    }
                }
            }
            Field {id:pipeInput;Layout.fillWidth:true;placeholderText:view.host.t("Input text for selected pipeline…");maximumLength:6000}
            RowLayout {
                Item {Layout.fillWidth:true}
                Tap {
                    text:view.host.t("Run pipeline");solid:true
                    enabled:!view.busy && !!view.activePipelineId && !!pipeInput.text.trim()
                    onClicked:view.runOp("pipelines",{action:"run",id:view.activePipelineId,input:pipeInput.text.trim()})
                }
            }
            Response {Layout.fillWidth:true;Layout.fillHeight:true;host:view.host;partial:view.output;status:worker.status}
        }
        // 2: Multimodal Studio
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Multimodal Studio");size:17;font.bold:true}
            RowLayout {
                Field {id:mediaPath;Layout.fillWidth:true;placeholderText:view.host.t("Local PNG/JPEG for OCR or MP4/WebM clip path");maximumLength:4096}
                Tap {
                    text:view.host.t("Extract text");enabled:!view.busy && view.studioInfo.ocrReady && !!mediaPath.text.trim()
                    onClicked:view.runOp("studio",{action:"ocr",image:mediaPath.text.trim()})
                }
                Tap {
                    text:view.host.t("Clipboard OCR");compact:true;enabled:!view.busy && view.studioInfo.ocrReady
                    onClicked:view.runOp("desktop",{action:"clipboard-ocr"})
                }
                Tap {
                    text:view.host.t("Region OCR");compact:true;enabled:!view.busy && view.studioInfo.ocrReady
                    onClicked:view.runOp("desktop",{action:"region-ocr"})
                }
            }
            RowLayout {
                Field {id:clipQuestion;Layout.fillWidth:true;placeholderText:view.host.t("Question about sampled video clip frames");maximumLength:1000}
                Tap {
                    text:view.host.t("Analyze clip");enabled:!view.busy && view.studioInfo.clipReady && !!mediaPath.text.trim() && !!clipQuestion.text.trim()
                    onClicked:view.runOp("studio",{action:"clip-qa",video:mediaPath.text.trim(),question:clipQuestion.text.trim()})
                }
            }
            RowLayout {
                Field {id:ttsText;Layout.fillWidth:true;placeholderText:view.host.t("Synthesize text to a WAV file in Music…");maximumLength:8000}
                Tap {
                    text:view.host.t("Save WAV");enabled:!view.busy && view.studioInfo.speechReady && !!ttsText.text.trim()
                    onClicked:view.runOp("studio",{action:"speech-batch",text:ttsText.text.trim()})
                }
            }
            Response {Layout.fillWidth:true;Layout.fillHeight:true;host:view.host;partial:view.output;status:worker.status}
        }
        // 3: Private Fleet
        ColumnLayout {
            spacing:view.host.s(8)
            RowLayout {
                Ink {text:view.host.t("Private Fleet");size:17;font.bold:true;Layout.fillWidth:true}
                Tap {
                    text:view.host.t("Serve peers")+": "+(view.fleetInfo.servePeers?view.host.t("On"):view.host.t("Off"))
                    compact:true;active:!!view.fleetInfo.servePeers;enabled:!view.busy
                    onClicked:view.runOp("fleet",{action:"set-policy",servePeers:!view.fleetInfo.servePeers})
                }
                Tap {
                    text:view.host.t("Auto route")+": "+(view.fleetInfo.fleetAuto?view.host.t("On"):view.host.t("Off"))
                    compact:true;active:!!view.fleetInfo.fleetAuto;enabled:!view.busy
                    onClicked:view.runOp("fleet",{action:"set-policy",fleetAuto:!view.fleetInfo.fleetAuto})
                }
                Tap {
                    text:view.host.t("Probe peers");compact:true;enabled:!view.busy && view.fleetInfo.peers.length>0
                    onClicked:view.runOp("fleet",{action:"probe"})
                }
            }
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Tailscale (100.64.x) and private LAN IPs only. Mutual 256-bit keys; zero mDNS or public internet discovery.")}
            RowLayout {
                Field {id:peerName;Layout.preferredWidth:view.host.s(130);placeholderText:view.host.t("Peer name");maximumLength:48}
                Field {id:peerHost;Layout.fillWidth:true;placeholderText:view.host.t("Private LAN or Tailscale IP");maximumLength:253}
                Field {id:peerPort;Layout.preferredWidth:view.host.s(80);text:"43114";maximumLength:5}
                Tap {
                    text:view.host.t("Add peer");solid:true
                    enabled:!view.busy && !!peerName.text.trim() && !!peerHost.text.trim()
                    onClicked:view.runOp("fleet",{action:"add",name:peerName.text.trim(),host:peerHost.text.trim(),port:parseInt(peerPort.text)||43114})
                }
            }
            RowLayout {
                visible:!!view.peerResult?.key
                Field {
                    Layout.fillWidth:true;readOnly:true
                    text:view.peerResult?.key||""
                }
                Ink {size:11;color:view.host.accent;text:view.host.t("Pairing key (copy to peer)")}
                Tap {text:view.host.t("Dismiss");compact:true;onClicked:view.peerResult=null}
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.fleetInfo.peers||[];spacing:view.host.s(6)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:ColumnLayout {
                    id:peerRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    spacing:view.host.s(3)
                    RowLayout {
                        Ink {font.bold:true;text:peerRow.modelData.name}
                        Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:peerRow.modelData.host+":"+peerRow.modelData.port+(peerRow.modelData.status?.online?"  ·  "+view.host.t("Online"):"  ·  "+view.host.t("Offline"))}
                        Tap {text:view.host.t("Remove");danger:true;compact:true;enabled:!view.busy;onClicked:view.runOp("fleet",{action:"remove",id:peerRow.modelData.id})}
                    }
                    Repeater {
                        model:peerRow.modelData.status?.models||[]
                        RowLayout {
                            id:remoteModel
                            required property var modelData
                            Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:"  ↳ "+remoteModel.modelData.title+"  ·  "+view.host.amount(remoteModel.modelData.size)}
                            Tap {
                                text:view.host.t("Pre-warm");compact:true;enabled:!view.busy
                                onClicked:view.runOp("cluster",{action:"prewarm",peer:peerRow.modelData.id,model:remoteModel.modelData.key})
                            }
                            Tap {
                                text:view.host.t("Pull");compact:true;enabled:!view.busy
                                onClicked:view.runOp("fleet",{action:"pull",peer:peerRow.modelData.id,model:remoteModel.modelData.key})
                            }
                        }
                    }
                }
            }
            RowLayout {
                Field {id:fanoutInput;Layout.fillWidth:true;placeholderText:view.host.t("Parallel prompts separated by semicolons…");maximumLength:2000}
                Tap {
                    text:view.host.t("Fan-out");compact:true;enabled:!view.busy && !!fanoutInput.text.trim()
                    onClicked:view.runOp("cluster",{action:"fanout",prompts:fanoutInput.text.trim()})
                }
                Tap {
                    text:view.host.t("RPC split");compact:true;enabled:!view.busy
                    onClicked:view.runOp("cluster",{action:"rpc-plan"})
                }
            }
        }
        // 4: LoRA Adapters & Fine-Tune Prep
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("LoRA Adapters");size:17;font.bold:true}
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Import verified .gguf LoRA adapters to apply with --lora-scaled without duplicating base weights.")}
            RowLayout {
                Field {id:adapterTitle;Layout.preferredWidth:view.host.s(150);placeholderText:view.host.t("Adapter name");maximumLength:60}
                Field {id:adapterPath;Layout.fillWidth:true;placeholderText:view.host.t("Absolute path to LoRA .gguf file");maximumLength:4096}
                Tap {
                    text:view.host.t("Import adapter");solid:true
                    enabled:!view.busy && !!adapterPath.text.trim()
                    onClicked:view.runOp("adapters",{action:"import",path:adapterPath.text.trim(),title:adapterTitle.text.trim()})
                }
            }
            RowLayout {
                Ink {size:11;color:view.host.muted;text:view.host.t("Bind target")}
                Selector {
                    id:bindPersona
                    Layout.preferredWidth:view.host.s(120)
                    model:["Developer","Assistant","Editor","Tutor","Custom"]
                }
                Selector {
                    id:bindScale
                    Layout.preferredWidth:view.host.s(80)
                    model:["0.5","0.75","1.0","1.25"];currentIndex:1
                }
                Ink {Layout.fillWidth:true;size:11;color:view.host.accent;text:view.bindingSummary;elide:Text.ElideRight}
                Tap {
                    visible:!!view.bindingSummary
                    text:view.host.t("Unbind persona");compact:true;enabled:!view.busy
                    onClicked:view.runOp("adapters",{action:"bind",targetKind:"persona",targetId:bindPersona.currentText,adapters:[]})
                }
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.adapterInfo.adapters||[];spacing:view.host.s(6)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:adRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {font.bold:true;text:adRow.modelData.title}
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:view.host.amount(adRow.modelData.size)+(adRow.modelData.present?"  ·  "+view.host.t("Verified"):"  ·  "+view.host.t("Missing"))}
                    Tap {
                        text:view.host.t("Bind");compact:true;enabled:!view.busy && !!adRow.modelData.present
                        onClicked:view.runOp("adapters",{action:"bind",targetKind:"persona",targetId:bindPersona.currentText,adapters:[{id:adRow.modelData.id,scale:parseFloat(bindScale.currentText)}]})
                    }
                    Tap {text:view.host.t("Remove");danger:true;compact:true;enabled:!view.busy;onClicked:view.runOp("adapters",{action:"remove",id:adRow.modelData.id})}
                }
            }
            RowLayout {
                Field {id:datasetName;Layout.preferredWidth:view.host.s(160);placeholderText:view.host.t("Dataset name");maximumLength:40}
                Tap {
                    text:view.host.t("Curate saved chats");compact:true;enabled:!view.busy && !!datasetName.text.trim()
                    onClicked:view.runOp("adapters",{action:"curate",name:datasetName.text.trim(),chatIds:[]})
                }
                Item {Layout.fillWidth:true}
            }
            RowLayout {
                visible:!!(view.adapterInfo.datasets&&view.adapterInfo.datasets.length)
                spacing:view.host.s(6)
                Repeater {
                    model:(view.adapterInfo.datasets||[]).slice(0,3)
                    Tap {
                        required property var modelData
                        text:view.host.t("Export recipe")+" · "+modelData.name;compact:true
                        enabled:!view.busy && !!view.firstGgufKey
                        onClicked:view.runOp("adapters",{action:"recipe",dataset:modelData.name,model:view.firstGgufKey})
                    }
                }
            }
        }
        // 5: Sandboxed Autonomous Jobs & Quantization Advisor
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Sandboxed Jobs");size:17;font.bold:true}
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Workspace jobs run in read-only, network-isolated bubblewrap sandboxes and pause below battery or thermal limits.")}
            RowLayout {
                Field {id:jobTitle;Layout.preferredWidth:view.host.s(150);placeholderText:view.host.t("Job title");maximumLength:60}
                Field {id:jobWorkspace;Layout.fillWidth:true;placeholderText:view.host.t("Project directory inside home");maximumLength:4096}
                Tap {
                    text:view.host.t("Create job");solid:true
                    enabled:!view.busy && !!jobTitle.text.trim() && !!jobWorkspace.text.trim()
                    onClicked:view.runOp("jobs",{action:"create",kind:"repo-audit",title:jobTitle.text.trim(),workspace:jobWorkspace.text.trim(),minBattery:25,maxTemp:78})
                }
            }
            ListView {
                Layout.fillWidth:true;Layout.preferredHeight:view.host.s(110);clip:true
                model:view.jobRows;spacing:view.host.s(6)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:jobRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {font.bold:true;text:jobRow.modelData.title}
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:jobRow.modelData.status+(jobRow.modelData.sandbox?"  ·  "+jobRow.modelData.sandbox:"")+(jobRow.modelData.reason?"  ·  "+jobRow.modelData.reason:"")}
                    Tap {text:view.host.t("Inspect");compact:true;enabled:!view.busy;onClicked:view.runOp("jobs",{action:"detail",id:jobRow.modelData.id})}
                    Tap {text:view.host.t("Cancel");compact:true;enabled:jobRow.modelData.status==="running"||view.busy;onClicked:view.host.act(["job-cancel",jobRow.modelData.id])}
                    Tap {text:view.host.t("Run");compact:true;enabled:!view.busy;onClicked:view.runOp("jobs",{action:"run",id:jobRow.modelData.id})}
                    Tap {text:view.host.t("Delete");danger:true;compact:true;enabled:!view.busy;onClicked:view.runOp("jobs",{action:"delete",id:jobRow.modelData.id})}
                }
            }
            Response {
                visible:!!view.inspectedJob
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:view.host.s(70)
                host:view.host
                partial:view.formatJobDetail(view.inspectedJob)
                status:worker.status
            }
            Item {visible:!view.inspectedJob;Layout.fillHeight:true}
            RowLayout {
                visible:view.advisorInfo.candidates.length>=2
                Selector {
                    id:advA
                    Layout.preferredWidth:view.host.s(view.host.narrow?120:155)
                    model:view.advisorInfo.candidates.map(c=>c.title)
                    currentIndex:0
                }
                Selector {
                    id:advB
                    Layout.preferredWidth:view.host.s(view.host.narrow?120:155)
                    model:view.advisorInfo.candidates.map(c=>c.title)
                    currentIndex:view.advisorInfo.candidates.length>1?1:0
                }
                Ink {Layout.fillWidth:true;font.bold:true;elide:Text.ElideRight;text:view.advisorResult?view.advisorResult.verdict:view.host.t("Quantization Advisor")}
                Tap {
                    text:view.host.t("Analyze");compact:true;enabled:!view.busy && advA.currentIndex!==advB.currentIndex
                    onClicked:view.runOp("advisor",{action:"analyze",suite:"coding",keys:[view.advisorInfo.candidates[advA.currentIndex].key,view.advisorInfo.candidates[advB.currentIndex].key]})
                }
                Tap {
                    text:view.host.t("Run sweep");compact:true;solid:true;enabled:!view.busy && advA.currentIndex!==advB.currentIndex
                    onClicked:view.runOp("advisor",{action:"sweep",suite:"coding",keys:[view.advisorInfo.candidates[advA.currentIndex].key,view.advisorInfo.candidates[advB.currentIndex].key]})
                }
            }
        }
        // 6: Sandboxed ReAct Agent & Local MCP Server
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Local Agent & MCP");size:17;font.bold:true}
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Runs bounded read-only tool loops inside bubblewrap. MCP stdio config connects external clients to Scout.")}
            RowLayout {
                Field {id:agentPrompt;Layout.fillWidth:true;placeholderText:view.host.t("Ask the agent to inspect a workspace or collection…");maximumLength:4000}
                Tap {
                    text:view.host.t("Run agent");solid:true
                    enabled:!view.busy && !!agentPrompt.text.trim()
                    onClicked:view.runOp("agent",{action:"run",prompt:agentPrompt.text.trim(),workspace:agentWs.text.trim(),max_steps:4})
                }
            }
            Field {id:agentWs;Layout.fillWidth:true;placeholderText:view.host.t("Optional read-only workspace folder inside home");maximumLength:4096}
            Response {Layout.fillWidth:true;Layout.fillHeight:true;host:view.host;partial:view.agentOutput;status:worker.status}
            Ink {Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;size:10;color:view.host.muted;text:"MCP stdio: "+view.mcpConfigJson;maximumLineCount:3}
        }
        // 7: Opt-In Episodic Memory Vault
        ColumnLayout {
            spacing:view.host.s(8)
            RowLayout {
                Ink {text:view.host.t("Memory Vault");size:17;font.bold:true;Layout.fillWidth:true}
                Tap {
                    text:view.host.t("Memory")+": "+(view.memoryInfo.enabled?view.host.t("On"):view.host.t("Off"))
                    compact:true;active:!!view.memoryInfo.enabled;enabled:!view.busy
                    onClicked:view.runOp("memory",{action:"toggle",enabled:!view.memoryInfo.enabled})
                }
                Tap {
                    text:view.host.t("Wipe");danger:true;compact:true;enabled:!view.busy && view.memoryInfo.count>0
                    onClicked:view.runOp("memory",{action:"wipe"})
                }
            }
            RowLayout {
                Field {id:memTopic;Layout.preferredWidth:view.host.s(150);placeholderText:view.host.t("Topic");maximumLength:80}
                Field {id:memFact;Layout.fillWidth:true;placeholderText:view.host.t("Fact or preference to remember locally");maximumLength:1200}
                Tap {
                    text:view.host.t("Save note");solid:true
                    enabled:!view.busy && !!memTopic.text.trim() && !!memFact.text.trim()
                    onClicked:{
                        view.runOp("memory",{action:"remember",topic:memTopic.text.trim(),fact:memFact.text.trim()})
                        memTopic.clear();memFact.clear()
                    }
                }
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.memoryInfo.items||[];spacing:view.host.s(6)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:memRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {font.bold:true;color:memRow.modelData.pinned?view.host.accent:view.host.fg;text:memRow.modelData.topic}
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:memRow.modelData.fact;elide:Text.ElideRight}
                    Tap {text:memRow.modelData.pinned?view.host.t("Unpin"):view.host.t("Pin");compact:true;enabled:!view.busy;onClicked:view.runOp("memory",{action:"pin",id:memRow.modelData.id,pinned:!memRow.modelData.pinned})}
                    Tap {text:view.host.t("Forget");danger:true;compact:true;enabled:!view.busy;onClicked:view.runOp("memory",{action:"forget",id:memRow.modelData.id})}
                }
            }
        }
        // 8: Multi-Model Consensus Council & Observability
        ColumnLayout {
            spacing:view.host.s(8)
            RowLayout {
                Ink {text:view.host.t("Consensus Council");size:17;font.bold:true;Layout.fillWidth:true}
                Selector {
                    id:councilMode
                    Layout.preferredWidth:view.host.s(115)
                    model:["judge","verify","consensus"]
                }
            }
            RowLayout {
                Field {id:councilPrompt;Layout.fillWidth:true;placeholderText:view.host.t("Ask multiple local models to judge, verify or agree…");maximumLength:3000}
                Tap {
                    text:view.host.t("Run Council");solid:true
                    enabled:!view.busy && !!councilPrompt.text.trim()
                    onClicked:view.runOp("council",{action:"run",mode:councilMode.currentText,prompt:councilPrompt.text.trim()})
                }
            }
            Response {Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:view.host.s(90);host:view.host;partial:view.councilOutput;status:worker.status}
            RowLayout {
                Ink {text:view.host.t("Observability")+": "+view.obsInfo.totalRuns+" "+view.host.t("runs")+"  ·  "+view.obsInfo.warmRate+"% "+view.host.t("warm")+"  ·  "+view.obsInfo.totalTokens+" "+view.host.t("tokens");size:11;color:view.host.muted;Layout.fillWidth:true}
                Tap {
                    text:view.obsInfo.enabled?view.host.t("Metrics: On"):view.host.t("Metrics: Off")
                    compact:true;active:!!view.obsInfo.enabled;enabled:!view.busy
                    onClicked:view.runOp("observability",{action:"toggle",enabled:!view.obsInfo.enabled})
                }
                Tap {
                    text:view.host.t("Clear");compact:true;enabled:!view.busy && view.obsInfo.totalRuns>0
                    onClicked:view.runOp("observability",{action:"clear"})
                }
            }
        }
        // 9: Workspace Profiles, Extension Packs & Scout Doctor
        ColumnLayout {
            spacing:view.host.s(7)
            RowLayout {
                Ink {text:view.host.t("Workspace Profiles & Doctor");size:17;font.bold:true;Layout.fillWidth:true}
                Tap {text:view.host.t("Export backup");compact:true;enabled:!view.busy;onClicked:view.runOp("profiles",{action:"export"})}
                Tap {text:view.host.t("Run Doctor");solid:true;compact:true;enabled:!view.busy;onClicked:view.runOp("doctor",{live:true})}
            }
            RowLayout {
                spacing:view.host.s(5)
                Repeater {
                    model:(view.profileInfo.profiles||[]).slice(0,4)
                    Tap {
                        required property var modelData
                        text:modelData.name;compact:true;active:view.profileInfo.active===modelData.id;enabled:!view.busy
                        onClicked:view.runOp("profiles",{action:"apply",id:modelData.id})
                    }
                }
            }
            RowLayout {
                Field {id:profName;Layout.preferredWidth:view.host.s(155);placeholderText:view.host.t("Save current profile name");maximumLength:48}
                Tap {text:view.host.t("Save profile");compact:true;enabled:!view.busy && !!profName.text.trim();onClicked:{view.runOp("profiles",{action:"save",name:profName.text.trim()});profName.clear()}}
                Field {id:bundlePath;Layout.fillWidth:true;placeholderText:view.host.t("Backup bundle .tar.gz path");maximumLength:4096}
                Tap {text:view.host.t("Import");compact:true;enabled:!view.busy && !!bundlePath.text.trim();onClicked:view.runOp("profiles",{action:"import",path:bundlePath.text.trim()})}
            }
            RowLayout {
                spacing:view.host.s(6)
                Ink {text:view.host.t("Packs")+":";size:11;color:view.host.muted}
                Repeater {
                    model:view.packRows
                    Tap {
                        required property var modelData
                        text:(modelData.installed?"✓ ":"+ ")+modelData.title;compact:true;active:!!modelData.installed;enabled:!view.busy
                        onClicked:view.runOp("packs",modelData.installed?{action:"uninstall",id:modelData.id}:{action:"install",target:modelData.id})
                    }
                }
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.doctorResult?view.doctorResult.checks:[];spacing:view.host.s(4)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:docRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {
                        font.bold:true
                        color:docRow.modelData.status==="pass"?view.host.accent:(docRow.modelData.status==="fail"?view.host.warn:view.host.muted)
                        text:docRow.modelData.status.toUpperCase()
                    }
                    Ink {font.bold:true;text:docRow.modelData.title}
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:docRow.modelData.detail;elide:Text.ElideRight}
                }
            }
        }
        // 10: Live Voice & Meeting Assistant
        ColumnLayout {
            spacing:view.host.s(8)
            RowLayout {
                Ink {text:view.host.t("Live Voice & Meeting Notes");size:17;font.bold:true;Layout.fillWidth:true}
                Tap {
                    text:view.host.t("VAD Listen");solid:true;compact:true
                    enabled:!view.busy && view.voiceInfo.vadReady
                    onClicked:view.runOp("voice",{action:"vad-listen",seconds:30})
                }
                Tap {
                    text:view.host.t("Stop audio");compact:true
                    onClicked:view.host.act(["voice-barge"])
                }
            }
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Hands-free PCM silence detection, sentence-streamed Kokoro TTS with barge-in, and ephemeral segmented meeting summaries.")}
            RowLayout {
                Field {id:meetingPath;Layout.fillWidth:true;placeholderText:view.host.t("Local WAV/MP3/M4A/OGG recording path");maximumLength:4096}
                Tap {
                    text:view.host.t("Transcribe & Summarize");compact:true
                    enabled:!view.busy && view.voiceInfo.vadReady && view.voiceInfo.ffmpegReady && !!meetingPath.text.trim()
                    onClicked:view.runOp("voice",{action:"meeting",path:meetingPath.text.trim(),segmentSeconds:30,summarize:true})
                }
            }
            Response {Layout.fillWidth:true;Layout.fillHeight:true;host:view.host;partial:view.output;status:worker.status}
        }
        // 11: Wayland Active-Window Co-Pilot & Live Log Watcher
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Wayland Co-Pilot & Log Watcher");size:17;font.bold:true}
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Strictly on-demand: captures only the focused window ephemerally (never recorded in background) and analyzes bounded local log tails.")}
            RowLayout {
                Field {id:winQuestion;Layout.fillWidth:true;placeholderText:view.host.t("Optional question about the active window…");maximumLength:1000}
                Tap {
                    text:view.host.t("Inspect window");solid:true;compact:true
                    enabled:!view.busy && view.copilotInfo.windowReady
                    onClicked:view.runOp("copilot",{action:"window-qa",question:winQuestion.text.trim(),callouts:false})
                }
                Tap {
                    text:view.host.t("Region callouts");compact:true
                    enabled:!view.busy && view.copilotInfo.windowReady
                    onClicked:view.runOp("copilot",{action:"window-qa",question:winQuestion.text.trim(),callouts:true})
                }
            }
            RowLayout {
                Field {id:logPath;Layout.fillWidth:true;placeholderText:view.host.t("Local .log/.txt build log path");maximumLength:4096}
                Tap {
                    text:view.host.t("Analyze log");compact:true
                    enabled:!view.busy && !!logPath.text.trim()
                    onClicked:view.runOp("copilot",{action:"log-analyze",path:logPath.text.trim(),alert:true})
                }
            }
            Response {Layout.fillWidth:true;Layout.fillHeight:true;host:view.host;partial:view.output;status:worker.status}
        }
        // 12: Local Training Monitor, Distillation & A/B Diff Lab
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Training, Distillation & A/B Lab");size:17;font.bold:true}
            RowLayout {
                Field {id:distillName;Layout.preferredWidth:view.host.s(150);placeholderText:view.host.t("Student dataset slug");maximumLength:40}
                Selector {
                    id:distillSuite
                    Layout.preferredWidth:view.host.s(120)
                    model:["coding","reasoning","writing"]
                }
                Tap {
                    text:view.host.t("Distill verified");solid:true;compact:true
                    enabled:!view.busy && !!distillName.text.trim()
                    onClicked:view.runOp("training",{action:"distill",name:distillName.text.trim(),suite:distillSuite.currentText})
                }
                Item {Layout.fillWidth:true}
            }
            RowLayout {
                visible:(view.adapterInfo.adapters||[]).length>0 && !!view.firstGgufKey
                Selector {
                    id:abAdapter
                    Layout.preferredWidth:view.host.s(160)
                    model:(view.adapterInfo.adapters||[]).map(a=>a.title)
                }
                Tap {
                    text:view.host.t("Run A/B diff");compact:true
                    enabled:!view.busy
                    onClicked:view.runOp("training",{action:"ab-compare",model:view.firstGgufKey,adapterId:view.adapterInfo.adapters[abAdapter.currentIndex].id,suite:distillSuite.currentText})
                }
                Ink {Layout.fillWidth:true;size:11;color:view.host.accent;text:view.trainingInfo.abLast?view.trainingInfo.abLast.verdict:"";elide:Text.ElideRight}
            }
            Ink {
                Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;color:view.host.muted
                visible:!view.trainingInfo.trainerReady
                text:view.host.t("LoRA training requires llama-finetune with --lora-out, --lora-r and --epochs")
            }
            RowLayout {
                visible:trainingDataset.count>0 && trainingModel.count>0
                Selector {
                    id:trainingDataset
                    Layout.fillWidth:true
                    model:(view.adapterInfo.datasets||[]).map(d=>d.name)
                }
                Selector {
                    id:trainingModel
                    Layout.fillWidth:true
                    readonly property var bases:view.host.models.filter(m=>m.complete && m.format==="GGUF" && m.kind==="text")
                    model:bases.map(m=>m.title)
                }
                Tap {
                    text:view.host.t("Queue training");compact:true
                    enabled:!view.busy && trainingDataset.currentIndex>=0 && trainingModel.currentIndex>=0
                    onClicked:view.runOp("training",{action:"create",dataset:trainingDataset.currentText,model:trainingModel.bases[trainingModel.currentIndex].key})
                }
            }
            Trend {
                visible:view.activeLossRows.length>0
                Layout.fillWidth:true;Layout.preferredHeight:view.host.s(120)
                host:view.host;rows:view.activeLossRows;metric:"loss";label:view.host.t("Training loss");chronological:false
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.trainingInfo.runs||[];spacing:view.host.s(5)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:runRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {font.bold:true;text:runRow.modelData.title}
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:runRow.modelData.status+(runRow.modelData.reason?"  ·  "+runRow.modelData.reason:"")}
                    Tap {
                        visible:["queued","paused","failed"].includes(runRow.modelData.status)
                        text:view.host.t("Run");compact:true
                        enabled:view.trainingInfo.trainerReady && !view.busy && !trainingCancel.running
                        onClicked:view.runOp("training",{action:"run",id:runRow.modelData.id})
                    }
                    Tap {
                        text:view.host.t("Cancel");compact:true
                        enabled:!trainingCancel.running && ["running","queued","paused"].includes(runRow.modelData.status)
                        onClicked:trainingCancel.begin({action:"cancel",id:runRow.modelData.id})
                    }
                }
            }
        }
        // 13: Sandboxed 3-Role Local Swarm
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Sandboxed Local Swarm");size:17;font.bold:true}
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Bounded 3-role pipeline: Researcher gathers Knowledge Graph & workspace facts, Builder drafts in read-only bwrap, Verifier audits the answer.")}
            RowLayout {
                Field {id:swarmPrompt;Layout.fillWidth:true;placeholderText:view.host.t("Task for Researcher → Builder → Verifier…");maximumLength:4000}
                Tap {
                    text:view.host.t("Run Swarm");solid:true;compact:true
                    enabled:!view.busy && !!swarmPrompt.text.trim()
                    onClicked:view.runOp("swarm",{action:"run",prompt:swarmPrompt.text.trim(),workspace:swarmWs.text.trim(),collection:view.selectedCollection})
                }
            }
            Field {id:swarmWs;Layout.fillWidth:true;placeholderText:view.host.t("Optional read-only workspace folder inside home");maximumLength:4096}
            Response {Layout.fillWidth:true;Layout.fillHeight:true;host:view.host;partial:view.swarmOutput;status:worker.status}
        }
        // 14: Zero-Trust Capability Broker
        ColumnLayout {
            spacing:view.host.s(8)
            Ink {text:view.host.t("Zero-Trust Capability Broker");size:17;font.bold:true}
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Issue least-privilege local API tokens with scopes, rate limits and workspace confinement. Only SHA-256 hashes are saved on disk.")}
            RowLayout {
                Field {id:tokName;Layout.preferredWidth:view.host.s(155);placeholderText:view.host.t("Client name");maximumLength:48}
                Selector {
                    id:tokPreset
                    Layout.preferredWidth:view.host.s(165)
                    model:view.brokerInfo.presets||["Embeddings & RAG","Chat only","Agent (Read-only)","Full Studio"]
                }
                Tap {
                    text:view.host.t("Issue token");solid:true;compact:true
                    enabled:!view.busy && !!tokName.text.trim() && (!tokRoot.visible || !!tokRoot.text.trim())
                    onClicked:{view.runOp("broker",{action:"create",name:tokName.text.trim(),preset:tokPreset.currentText,allowedWorkspace:tokRoot.visible?tokRoot.text.trim():""});tokName.clear()}
                }
                Item {Layout.fillWidth:true}
            }
            Field {
                id:tokRoot;visible:tokPreset.currentText==="Project status"
                Layout.fillWidth:true;maximumLength:4096
                placeholderText:view.host.t("Exact indexed project folder for read-only status")
            }
            RowLayout {
                visible:!!view.issuedToken
                Field {Layout.fillWidth:true;readOnly:true;text:view.issuedToken}
                Ink {size:11;color:view.host.accent;text:view.host.t("Copy now (shown once)")}
                Tap {text:view.host.t("Dismiss");compact:true;onClicked:view.issuedToken=""}
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.brokerInfo.tokens||[];spacing:view.host.s(6)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:tokRow
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {font.bold:true;text:tokRow.modelData.name}
                    Ink {Layout.fillWidth:true;size:11;color:view.host.muted;text:tokRow.modelData.prefix+"…  ·  "+(tokRow.modelData.scopes||[]).join(", ")+"  ·  "+tokRow.modelData.ratePerMinute+"/min";elide:Text.ElideRight}
                    Tap {text:view.host.t("Revoke");danger:true;compact:true;enabled:!view.busy;onClicked:view.runOp("broker",{action:"revoke",id:tokRow.modelData.id})}
                }
            }
        }
    }
    Ink {visible:!!view.detail;Layout.fillWidth:true;color:view.host.muted;size:11;text:view.detail;wrapMode:Text.Wrap}
}
