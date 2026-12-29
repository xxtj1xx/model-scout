pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var hub
    readonly property var shell:hub.host
    property var jobs:[]
    property bool composing:false
    property bool persist:false
    property bool retainLink:false
    property var detail:null
    readonly property var kinds:["batch","benchmark","calibration","index","transcribe","training","recording"]
    readonly property string kind:kinds[typeChoice.currentIndex]||"batch"
    readonly property bool media:["transcribe","recording"].includes(kind)
    readonly property var targets:kind==="index"?(shell.board.knowledge||[]):kind==="training"?(shell.board.training?.runs||[]).filter(r=>["queued","paused","failed"].includes(r.status)):hub.models
    readonly property bool active:jobs.some(j=>["running","queued","pausing","cancelling"].includes(j.status))
    spacing:shell.s(8)
    function refresh() {
        if (request.running) return
        if (detail) request.send({action:"detail",id:detail.id},data=>{if (detail) detail=data.job},true)
        else request.send({action:"list"},data=>{jobs=data.jobs},true)
    }
    function run(action,id,priority=1) {
        request.send({action:action,id:id,priority:priority},data=>{jobs=data.jobs;detail=null})
    }
    function submit() {
        const target=targets[modelChoice.currentIndex]||{}
        const spec={action:"enqueue",kind:kind,model:target.key||"",target:target.id||"",profile:tune.currentText,
                    device:device.currentText,path:source.text.trim(),link:retainLink,priority:priority.currentIndex,persist:persist}
        if (kind==="batch") spec.prompts=prompts.text.split("\n").map(p=>p.trim()).filter(Boolean)
        request.send(spec,data=>{
            prompts.text="";source.text="";composing=false;persist=false;retainLink=false;jobs=data.jobs
        })
    }
    function format(record) {
        if (!record) return ""
        return [record.reason||"",record.error||"",record.progress||"",
            ...(record.outputs||[]).map((r,i)=>String(i+1)+". "+(r.text||JSON.stringify(r,null,2)))].filter(Boolean).join("\n\n")
    }
    onVisibleChanged:if (visible) Qt.callLater(refresh)
    Timer {
        running:view.visible && !view.composing && (view.active || !!view.detail && ["running","queued"].includes(view.detail.status))
        interval:1800;repeat:true;onTriggered:view.refresh()
    }
    WorkRequest {id:request;operation:"work-queue";hub:view.hub}
    RowLayout {
        Ink {Layout.fillWidth:true;text:view.shell.t("Background queue");size:18;font.bold:true}
        Tap {
            visible:!view.composing && !view.detail;compact:true;text:view.shell.t("Refresh")
            onClicked:view.refresh()
        }
        Tap {
            visible:!view.composing && !view.detail;compact:true;text:view.shell.t("Recover")
            enabled:!request.running;onClicked:view.run("recover","")
        }
        Tap {
            compact:true;solid:!view.composing && !view.detail
            text:view.composing||view.detail?view.shell.t("Back"):view.shell.t("New job")
            onClicked:{
                if (view.detail) {view.detail=null;view.refresh()}
                else view.composing=!view.composing
            }
        }
    }
    ColumnLayout {
        visible:view.composing
        Layout.fillWidth:true;Layout.fillHeight:true
        RowLayout {
            Selector {
                id:typeChoice;Layout.preferredWidth:view.shell.s(146)
                model:[view.shell.t("Batch prompts"),view.shell.t("Benchmark"),view.shell.t("Calibration"),view.shell.t("Reindex"),view.shell.t("Transcribe"),view.shell.t("Training"),view.shell.t("Long recording")]
            }
            Selector {
                id:modelChoice;Layout.fillWidth:true;Layout.minimumWidth:0
                visible:!view.media
                model:view.targets.map(m=>m.title||m.name)
            }
            Field {id:source;visible:view.media;Layout.fillWidth:true;placeholderText:view.shell.t("Local recording path");maximumLength:4096}
            Selector {id:device;visible:["batch","benchmark","calibration"].includes(view.kind);Layout.preferredWidth:view.shell.s(83);model:["Auto","CPU","GPU","NPU"]}
        }
        RowLayout {
            Selector {
                id:priority;Layout.preferredWidth:view.shell.s(147)
                model:[view.shell.t("Low priority"),view.shell.t("Normal priority"),view.shell.t("High priority")];currentIndex:1
            }
            Selector {id:tune;visible:view.kind==="calibration";Layout.preferredWidth:view.shell.s(120);model:["Fast","Quiet","Battery"]}
            Item {Layout.fillWidth:true}
            Tap {
                visible:view.kind==="recording";active:view.retainLink;compact:true
                text:view.shell.t("Keep audio link")
                onClicked:view.retainLink=!view.retainLink
            }
            Tap {text:view.shell.t("Keep after reboot");active:view.persist;compact:true;onClicked:view.persist=!view.persist}
        }
        Ink {
            Layout.fillWidth:true;size:12;color:view.shell.muted;wrapMode:Text.Wrap
            text:view.persist?view.shell.t("Inputs and results use private disk storage. Inputs are removed on completion."):
                view.shell.t("Temporary inputs and results stay in volatile storage. Indexes, adapters and benchmark records follow their own retention settings.")
        }
        Ink {
            visible:view.kind==="recording";Layout.fillWidth:true;wrapMode:Text.Wrap;size:12
            text:view.shell.t("Up to 2 hours or 512 MiB. Search one-minute segments and resume after a pause. Playback needs the original file and a retained link.")
        }
        WorkInput {id:prompts;visible:view.kind==="batch";shell:view.shell;Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;hint:view.shell.t("One prompt per line, up to 256 prompts")}
        Ink {
            Layout.fillWidth:true;wrapMode:Text.Wrap
            visible:!view.media && !view.targets.length
            text:view.kind==="training"?view.shell.t("Queue a training run in Studio first."):view.shell.t("No matching items available.")
        }
        Item {visible:view.kind!=="batch";Layout.fillHeight:true}
        Tap {
            Layout.alignment:Qt.AlignRight;solid:true
            text:view.shell.t("Add to queue")
            enabled:!request.running && (view.media?!!source.text.trim():modelChoice.currentIndex>=0 && (view.kind!=="batch"||!!prompts.text.trim()))
            onClicked:view.submit()
        }
    }
    ColumnLayout {
        visible:!!view.detail;Layout.fillHeight:true;Layout.fillWidth:true
        Ink {Layout.fillWidth:true;text:view.detail?[view.detail.kind,view.detail.status,view.detail.done+"/"+view.detail.total].join("  ·  "):"";font.bold:true}
        WorkInput {
            shell:view.shell;visible:view.detail?.kind!=="recording"
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;readOnly:true
            text:visible?view.format(view.detail):""
        }
        RecordingView {
            visible:view.detail?.kind==="recording"
            hub:view.hub;job:visible?view.detail:null
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        }
        Tap {
            visible:view.detail?.kind==="review-draft" && !!view.detail?.outputs[0]
            text:view.shell.t("Open review");active:true
            onClicked:view.shell.resumeReview(view.detail.outputs[0])
        }
    }
    ListView {
        id:queue
        visible:!view.composing && !view.detail
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        clip:true;spacing:view.shell.s(7);model:view.jobs
        C.ScrollBar.vertical:C.ScrollBar {}
        Ink {
            visible:!queue.count;anchors.centerIn:parent;width:parent.width*.86;wrapMode:Text.Wrap
            horizontalAlignment:Text.AlignHCenter;color:view.shell.muted
            text:view.shell.t("No background jobs. Add a batch or a benchmark and keep working while it runs.")
        }
        delegate:Rectangle {
            id:row
            required property var modelData
            readonly property var job:modelData
            readonly property bool live:["running","queued"].includes(job.status)
            readonly property bool canResume:["interrupted","paused","failed"].includes(job.status)
            width:queue.width-view.shell.s(9);height:view.shell.s(89)
            color:view.shell.surface;radius:view.shell.s(7)
            ColumnLayout {
                anchors.fill:parent;anchors.margins:view.shell.s(8);spacing:view.shell.s(4)
                RowLayout {
                    Ink {font.bold:true;Layout.fillWidth:true;text:row.job.kind+" · "+row.job.status+"  "+row.job.done+"/"+row.job.total}
                    Tap {text:view.shell.t("Details");compact:true;onClicked:request.send({action:"detail",id:row.job.id},data=>{view.detail=data.job})}
                    Tap {visible:row.live;compact:true;text:view.shell.t("Pause");onClicked:view.run("pause",row.job.id)}
                    Tap {visible:row.canResume;compact:true;text:row.job.resumeMode==="continue"?view.shell.t("Resume"):view.shell.t("Restart");onClicked:view.run("resume",row.job.id)}
                    Tap {visible:row.live||row.canResume;compact:true;text:view.shell.t("Cancel");onClicked:view.run("cancel",row.job.id)}
                    Tap {visible:!row.live&&!["pausing","cancelling"].includes(row.job.status);compact:true;danger:true;text:view.shell.t("Forget");onClicked:view.run("forget",row.job.id)}
                }
                RowLayout {
                    Ink {Layout.fillWidth:true;size:11;color:view.shell.muted;text:row.job.reason||[view.hub.formatDate(row.job.created),row.job.persistent?view.shell.t("On disk"):view.shell.t("Temporary"),row.job.id.slice(0,6)].join("  ·  ")}
                    Tap {visible:row.live;compact:true;subtle:true;text:[view.shell.t("Low priority"),view.shell.t("Normal priority"),view.shell.t("High priority")][row.job.priority];onClicked:view.run("priority",row.job.id,(row.job.priority+1)%3)}
                }
                Rectangle {
                    Layout.fillWidth:true;implicitHeight:3;color:view.shell.track
                    Rectangle {height:parent.height;width:parent.width*row.job.done/Math.max(1,row.job.total);color:view.shell.accent}
                }
            }
        }
    }
}
