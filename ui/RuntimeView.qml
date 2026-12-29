pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var hub
    readonly property var shell:hub.host
    property var info:({})
    property bool byModel:false
    readonly property var options:info.choices||["system"]
    spacing:shell.s(9)
    function scan() {
        request.send({action:"inspect"},data=>{
            info=data
            runtimeChoice.currentIndex=Math.max(0,options.indexOf(info.active))
        })
    }
    onVisibleChanged:if (visible && !info.features) Qt.callLater(()=>{if (visible) scan()})
    WorkRequest {id:request;hub:view.hub;operation:"runtime"}
    RowLayout {
        Ink {text:view.shell.t("Runtime health");size:18;font.bold:true;Layout.fillWidth:true}
        Tap {
            compact:true;text:view.shell.t("Features");active:!view.byModel
            onClicked:view.byModel=false
        }
        Tap {
            compact:true;text:view.shell.t("Models");active:view.byModel
            onClicked:view.byModel=true
        }
        Tap {compact:true;text:view.shell.t("Check");enabled:!request.running;onClicked:view.scan()}
    }
    Ink {
        Layout.fillWidth:true;size:12;color:view.shell.muted
        text:request.running?request.status:view.shell.t("Active runtime") +"  ·  "+(view.info.active||"…")
    }
    ListView {
        id:features
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        model:(view.byModel?view.info.models:view.info.features)||[]
        clip:true;spacing:view.shell.s(4)
        C.ScrollBar.vertical:C.ScrollBar {}
        delegate:Rectangle {
            id:row
            required property var modelData
            width:features.width-view.shell.s(10)
            height:Math.max(view.shell.s(40),details.implicitHeight+view.shell.s(14))
            radius:view.shell.s(6);color:view.shell.surface
            RowLayout {
                anchors.fill:parent;anchors.margins:view.shell.s(8)
                Ink {text:row.modelData.ready?"●":"○";color:row.modelData.ready?view.shell.accent:view.shell.warn}
                Ink {
                    Layout.preferredWidth:row.width*.29;size:12;font.bold:true
                    text:row.modelData.title||row.modelData.name;elide:Text.ElideMiddle
                }
                Ink {
                    id:details;Layout.fillWidth:true;size:12;wrapMode:Text.Wrap
                    text:row.modelData.detail;color:view.shell.muted
                }
            }
        }
    }
    RowLayout {
        Ink {text:view.shell.t("Recovery");font.bold:true;Layout.fillWidth:true}
        Tap {text:view.shell.t("Setup & repairs");compact:true;onClicked:view.shell.page=4}
        Tap {
            text:view.shell.t("Undo");compact:true;enabled:!!view.info.canUndo && !request.running
            onClicked:request.send({action:"undo"},()=>{view.shell.rescan();Qt.callLater(view.scan)})
        }
    }
    RowLayout {
        Selector {id:runtimeChoice;Layout.preferredWidth:view.shell.s(100);model:view.options;enabled:device.currentIndex!==2}
        Selector {id:device;Layout.preferredWidth:view.shell.s(80);model:["CPU","GPU","NPU"]}
        Selector {
            id:base
            Layout.fillWidth:true;Layout.minimumWidth:0
            readonly property var candidates:view.hub.models.filter(m=>(m.kind==="npu")===(device.currentIndex===2))
            model:candidates.map(m=>m.title)
        }
        Tap {
            text:view.shell.t("Test & save");compact:true;solid:true
            enabled:!request.running && base.currentIndex>=0
            onClicked:request.send({action:"verify",device:device.currentText,model:base.candidates[base.currentIndex].key,runtime:runtimeChoice.currentText},()=>Qt.callLater(view.scan))
        }
    }
    RowLayout {
        readonly property var saved:(view.info.snapshots||[]).find(s=>s.device===device.currentText)
        Ink {
            Layout.fillWidth:true;size:11;color:view.shell.muted
            text:parent.saved?[parent.saved.title,parent.saved.runtime,view.hub.formatDate(parent.saved.at)].join(" · "):view.shell.t("Save a recovery point after a local inference test.")
        }
        Tap {
            text:view.shell.t("Restore");compact:true;enabled:!!parent.saved && !request.running
            onClicked:request.send({action:"restore",device:device.currentText},()=>{view.shell.rescan();Qt.callLater(view.scan)})
        }
    }
}
