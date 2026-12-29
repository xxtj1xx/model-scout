pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var hub
    readonly property var shell:hub.host
    readonly property var bases:shell.models.filter(m=>m.complete && ["text","vision","npu","transcribe"].includes(m.kind))
    readonly property string key:bases[base.currentIndex]?.key||""
    property var runs:[]
    property string activeProfile:"Off"
    readonly property var report:runs.find(r=>r.model===key && r.profile===profile.currentText)
    property bool measuring:false
    spacing:shell.s(8)
    function update(data) {runs=data.runs||[];activeProfile=data.active||"Off"}
    function refresh() {request.send({action:"list"},update)}
    function metric(m) {
        if (!m) return "—"
        return m.device+"  ·  "+m.tps+" "+m.unit+"  ·  "+m.correct+"/"+m.checks
    }
    onVisibleChanged:if (visible) Qt.callLater(()=>{if (visible && !request.running) refresh()})
    WorkRequest {
        id:request;hub:view.hub;operation:"calibrate"
        onRunningChanged:if (!running) view.measuring=false
    }
    RowLayout {
        Ink {Layout.fillWidth:true;size:18;font.bold:true;text:view.shell.t("Hardware calibration")}
        Ink {size:12;text:view.shell.t("Active")+"  ·  "+view.activeProfile;color:view.shell.accent}
        Tap {
            compact:true;text:view.shell.t("Disable");enabled:view.activeProfile!=="Off" && !request.running
            onClicked:request.send({action:"activate",profile:"Off"},data=>{view.update(data);view.shell.rescan()})
        }
    }
    Ink {
        Layout.fillWidth:true;size:12;color:view.shell.muted;wrapMode:Text.Wrap
        text:view.shell.t("Run fixed local prompts on compatible devices. This can take several minutes. Speech tests use a synthetic sample.")
    }
    RowLayout {
        Selector {id:base;Layout.fillWidth:true;Layout.minimumWidth:0;model:view.bases.map(m=>m.title);enabled:!request.running}
        Selector {id:device;Layout.preferredWidth:view.shell.s(82);model:["Auto","CPU","GPU","NPU"];enabled:!request.running}
        Selector {id:profile;Layout.preferredWidth:view.shell.s(97);model:["Fast","Quiet","Battery"];enabled:!request.running}
        Tap {
            text:view.measuring?view.shell.t("Stop"):view.shell.t("Measure")
            solid:true;compact:true;enabled:!!view.key && (!request.running || view.measuring)
            onClicked:{
                if (view.measuring) {request.stop();return}
                view.measuring=true
                request.send({action:"run",model:view.key,profile:profile.currentText,device:device.currentText},data=>{
                    view.runs=[data.report].concat(view.runs.filter(r=>r.model!==data.report.model||r.profile!==data.report.profile))
                })
            }
        }
    }
    Ink {
        Layout.fillWidth:true;color:view.shell.accent;wrapMode:Text.Wrap
        text:request.running?request.status:!view.report?view.shell.t("No measurements for this selection."):
            view.report.stale?view.shell.t("Hardware, runtime or weights changed. Measure again."):
            (view.report.fallback?view.shell.t("Default retained"):view.shell.t("Selected"))+"  ·  "+view.metric(view.report.selected)
    }
    ListView {
        id:list
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
        model:view.report?.rows||[]
        spacing:view.shell.s(4)
        C.ScrollBar.vertical:C.ScrollBar {}
        delegate:Rectangle {
            id:result
            required property var modelData
            readonly property var m:modelData
            readonly property var c:m.config
            width:list.width-view.shell.s(10);height:view.shell.s(59)
            radius:view.shell.s(6);color:view.shell.surface
            ColumnLayout {
                anchors.fill:parent;anchors.margins:view.shell.s(7);spacing:2
                RowLayout {
                    Ink {font.bold:true;size:12;text:view.metric(result.m);Layout.fillWidth:true}
                    Ink {size:11;color:view.shell.accent;text:(result.m.ttft!==null?result.m.ttft+" ms":"")+"  "+(result.m.watts?result.m.watts+" W":"")+"  "+(result.m.temperature?result.m.temperature+" °C":"")}
                }
                Ink {
                    Layout.fillWidth:true;color:view.shell.muted;size:11
                    text:(result.m.rss?view.shell.amount(result.m.rss)+" peak  ·  ":"")+
                        (result.m.device==="NPU"?"OpenVINO":result.m.unit==="words/s"?"Whisper":
                        result.c.context+" ctx  ·  "+result.c.kvCache+"  ·  "+result.c.threads+" threads  ·  "+result.c.gpuLayers+" GPU layers"+
                        (result.c.speculative?"  ·  "+view.shell.t("built-in draft"):"")+
                        (result.c.cores?"  ·  "+view.shell.t("cores")+" "+result.c.cores:""))
                }
            }
        }
    }
    Ink {
        Layout.fillWidth:true;visible:!!view.report && !!view.report.errors?.length
        text:view.report?.errors?.[0]||"";color:view.shell.warn;size:11;wrapMode:Text.Wrap;maximumLineCount:2
    }
    Ink {
        Layout.fillWidth:true;visible:!!view.report && profile.currentIndex===2 && !view.report.selected.watts
        text:view.shell.t("Power unavailable. Quiet scoring was used instead.");size:11;color:view.shell.warn
    }
    RowLayout {
        visible:!!view.report
        ColumnLayout {
            Layout.fillWidth:true
            Ink {text:view.shell.t("Held-out default")+"  ·  "+view.metric(view.report?.default);size:12}
            Ink {text:view.shell.t("Held-out candidate")+"  ·  "+view.metric(view.report?.candidate);size:12}
        }
        Tap {
            text:view.shell.t("Use profile");enabled:!request.running && !!view.report && !view.report.stale
            onClicked:request.send({action:"activate",profile:profile.currentText},data=>{view.update(data);view.shell.rescan()})
        }
    }
}
