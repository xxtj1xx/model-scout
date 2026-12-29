pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var hub
    readonly property var shell:hub.host
    readonly property bool direct:device.currentIndex===4
    readonly property string target:direct?"CPU":device.currentText
    readonly property var models:hub.models.filter(m=>(!direct || m.format==="GGUF") &&
        m.routes.some(r=>!r.blocked && (target==="Auto" || r.device===target)))
    readonly property var firstModel:models[first.currentIndex]
    readonly property var alternatives:models.filter(m=>m.key!==firstModel?.key)
    readonly property var secondModel:alternatives[second.currentIndex]
    property var runs:[]
    readonly property var run:runs[history.currentIndex]||null
    property bool comparing:false
    property bool deleting:false
    property bool details:false
    property var preview:null
    property string resumeId:""
    readonly property bool busy:worker.running
    function inspect(ref,runId="") {
        if (worker.running) return
        deleting=false
        comparing=false
        worker.send({action:"preview",project:ref.project,id:ref.id},data=>{
            if (!visible) return
            resumeId=runId
            preview=data
        })
    }
    spacing:shell.s(7)
    WorkRequest {
        id:worker
        hub:view.hub
        operation:"model-trials"
        onRunningChanged:if (!running && cancelled && view.visible) Qt.callLater(()=>view.send({action:"list"}))
    }
    function send(payload) {
        deleting=false
        comparing=["compare","resume"].includes(payload.action)
        worker.send(payload,data=>{runs=data.runs;history.currentIndex=0;preview=null;resumeId=""})
    }
    function label(row) {return [row.title,row.quant].filter(Boolean).join(" · ")}
    onVisibleChanged:{
        deleting=false
        if (!visible) {preview=null;resumeId=""}
        if (visible) Qt.callLater(()=>{
            if (!visible || worker.running) return
            const target=hub.replayRequest
            hub.replayRequest=null
            if (target) inspect(target)
            else send({action:"list"})
        })
    }
    RowLayout {
        Ink {text:view.preview?view.shell.t("Replay an accepted fix"):view.shell.t("Local model comparison");font.bold:true;size:16;Layout.fillWidth:true}
        Tap {
            compact:true;visible:!!view.preview && !worker.running
            text:view.shell.t("Cancel")
            onClicked:view.send({action:"list"})
        }
        Tap {
            compact:true;visible:!!view.run && !view.preview
            text:view.details?view.shell.t("Results"):view.shell.t("Run details")
            onClicked:view.details=!view.details
        }
        Tap {
            compact:true;visible:!!view.run?.id && !view.preview;danger:view.deleting;enabled:!worker.running
            text:view.deleting?view.shell.t("Confirm delete"):view.shell.t("Delete")
            onClicked:{if (view.deleting) view.send({action:"delete",id:view.run.id});else view.deleting=true}
        }
        Tap {compact:true;visible:view.deleting;text:view.shell.t("Cancel");onClicked:view.deleting=false}
    }
    Ink {
        Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.shell.muted;size:11
        text:!view.resumeId && view.models.length<2?view.shell.t("This device needs two available chat models. Check Runtime or choose another device."):
            view.preview?view.shell.t("Both models get this original source. Scout checks for an exact match in memory. Other solutions may also work."):
            view.direct?view.shell.t("Direct CPU loads a local GGUF for each task. Results save after every task."):
            view.shell.t("Five fixed JSON tasks, one model at a time. Includes startup time. Defaults stay unchanged.")
    }
    RowLayout {
        enabled:!worker.running
        visible:!view.resumeId
        Selector {id:first;Layout.fillWidth:true;Layout.minimumWidth:0;model:view.models.map(view.label)}
        Selector {id:second;Layout.fillWidth:true;Layout.minimumWidth:0;model:view.alternatives.map(view.label)}
        Selector {id:device;Layout.preferredWidth:view.shell.s(125);model:["Auto","CPU","GPU","NPU",view.shell.t("Direct CPU")]}
    }
    WorkInput {
        visible:!!view.preview
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        shell:view.shell;readOnly:true;text:view.preview?.preview||""
    }
    RowLayout {
        Ink {
            visible:!!view.preview;Layout.fillWidth:true;Layout.minimumWidth:0
            text:view.resumeId?view.run?.models.join(" / ")||"":view.shell.t("Original check")+" · "+(view.preview?.check||"")
        }
        Selector {
            id:history;Layout.fillWidth:true;Layout.minimumWidth:0
            visible:!view.preview
            enabled:!worker.running && count>0
            model:view.runs.map(r=>view.hub.formatDate(r.created)+" · "+(r.replay?view.shell.t("Fix")+" · ":"")+(r.rows.map(m=>m.title).join(" / ")||view.shell.t("Interrupted")))
            onActivated:view.deleting=false
        }
        Tap {
            visible:!view.preview && view.run?.complete===false && !worker.running && !view.run.rows.some(r=>r.stale)
            text:view.shell.t("Resume");active:true
            onClicked:{
                if (view.run.replay) view.inspect(view.run.replay,view.run.id)
                else view.send({action:"resume",id:view.run.id})
            }
        }
        Tap {
            text:worker.running?view.shell.t("Stop"):view.resumeId?view.shell.t("Resume replay"):view.preview?view.shell.t("Run replay"):view.shell.t("Compare")
            enabled:worker.running?view.comparing:!!view.resumeId || (!!view.firstModel && !!view.secondModel)
            solid:true
            onClicked:{
                if (worker.running) worker.stop()
                else if (view.resumeId) view.send({action:"resume",id:view.resumeId,replay:view.preview.ref})
                else view.send({action:"compare",models:[view.firstModel.key,view.secondModel.key],
                                replay:view.preview?.ref,
                                device:view.direct?"CPU":device.currentText,engine:view.direct?"direct":"standard"})
            }
        }
    }
    Ink {
        visible:!view.preview || worker.running
        Layout.fillWidth:true;wrapMode:Text.Wrap;maximumLineCount:3;color:view.run?.reason?view.shell.warn:view.shell.accent
        text:worker.running?worker.status:view.run?.reason||view.run?.verdict||view.shell.t("Choose two installed chat models.")
    }
    C.ScrollView {
        visible:!view.preview
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        clip:true
        contentWidth:availableWidth
        RowLayout {
            width:parent.width
            spacing:view.shell.s(9)
            Repeater {
                model:view.run?.rows||[]
                Rectangle {
                    id:card
                    required property var modelData
                    readonly property var row:modelData
                    Layout.fillWidth:true;Layout.preferredWidth:1;Layout.minimumWidth:0;Layout.alignment:Qt.AlignTop
                    implicitHeight:body.implicitHeight+view.shell.s(22)
                    color:view.shell.surface;radius:view.shell.s(9)
                    border.color:view.shell.track
                    ColumnLayout {
                        id:body
                        anchors.left:parent.left;anchors.right:parent.right;anchors.top:parent.top
                        anchors.margins:view.shell.s(11);spacing:view.shell.s(5)
                        Ink {Layout.fillWidth:true;size:13;font.bold:true;text:card.row.title;elide:Text.ElideMiddle}
                        Ink {
                            Layout.fillWidth:true;size:11;color:view.shell.muted
                            text:[card.row.engine==="direct"?view.shell.t("Direct CPU"):card.row.device,card.row.quant,
                                  card.row.stale?view.shell.t("Stale"):card.row.delta==null?"":(card.row.delta>=0?"+":"")+card.row.delta].filter(Boolean).join(" · ")
                        }
                        RowLayout {
                            Ink {size:20;font.bold:true;color:view.shell.accent;text:card.row.score+" / "+card.row.checks.length}
                            Item {Layout.fillWidth:true}
                            Ink {text:card.row.seconds+" s";size:14}
                        }
                        Meter {Layout.fillWidth:true;fraction:card.row.score/Math.max(1,card.row.checks.length)}
                        Tap {
                            visible:!!card.row.key && !!view.run?.complete && !card.row.stale
                            enabled:!worker.running
                            compact:true;Layout.fillWidth:true
                            text:view.shell.t("Use for a new task")
                            onClicked:view.hub.useTrial(card.row)
                        }
                        Repeater {
                            model:view.details?[]:card.row.checks
                            RowLayout {
                                required property var modelData
                                Ink {text:parent.modelData.passed?"✓":"×";font.bold:true;color:parent.modelData.passed?view.shell.accent:view.shell.warn}
                                Ink {Layout.fillWidth:true;text:parent.modelData.name}
                                Ink {color:view.shell.muted;size:11;text:parent.modelData.seconds==null?"":parent.modelData.seconds+" s"}
                            }
                        }
                        Ink {
                            visible:view.details;Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;lineHeight:1.3
                            text:[card.row.load==null?"":"Load time   "+card.row.load+" s",
                                  card.row.rss?"Peak RSS    "+view.shell.amount(card.row.rss):"",
                                  card.row.minAvailable?"Free RAM ≥  "+view.shell.amount(card.row.minAvailable):"",
                                  card.row.maxTemp?"Peak CPU    "+card.row.maxTemp+" °C":"",
                                  card.row.config?.threads?"Threads     "+card.row.config.threads:"",
                                  card.row.config?.context?"Context     "+card.row.config.context:"",
                                  card.row.config?.cache||card.row.config?.kvCache||"",
                                  card.row.signature||""].filter(Boolean).join("\n")
                        }
                    }
                }
            }
        }
    }
}
