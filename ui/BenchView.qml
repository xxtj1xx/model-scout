pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    readonly property bool busy:runner.running
    readonly property var records:host.board.benchmarks||[]
    property int leftTime:0
    property int rightTime:0
    property bool nextRight:false
    readonly property var a:records.find(r=>r.at===leftTime)||records[0]||null
    readonly property var b:records.find(r=>r.at===rightTime && r.at!==a?.at)||
                              records.find(r=>r.at!==a?.at && (r.key!==a?.key || r.device!==a?.device))||null
    property string last:""
    spacing:host.s(10)
    function selectModel(key,device) {
        if (!busy) choice.select(key,device)
    }
    function compare(r) {
        if (r.at===a?.at || r.at===b?.at) {nextRight=r.at===a?.at;return}
        if (nextRight) rightTime=r.at
        else leftTime=r.at
        nextRight=!nextRight
    }
    function firstSupported() {
        const m=choice.candidates.find(x=>view.host.usable(x))
        if (m && !choice.item) choice.select(m.key)
    }
    onVisibleChanged:if (visible) firstSupported()
    RunProcess {
        id:runner
        host:view.host
        onResultReady:data=>{
            view.rightTime=view.a?.at||0;view.leftTime=data.at
            view.last=data.title+"  ·  "+data.device+"  ·  "+data.tps.toFixed(1)+" tok/s"
        }
        onFinished:success=>{if (success) view.host.rescan();else view.last=status}
    }
    RowLayout {
        Ink {text:view.host.t("Benchmarks");font.bold:true;size:17}
        Item {Layout.fillWidth:true}
        Ink {
            text:view.host.t("One fixed prompt + three answer checks")
            color:view.host.muted;size:11
        }
    }
    RowLayout {
        RunPicker {
            id:choice
            host:view.host;benchmark:true;autoAllowed:false
            Layout.fillWidth:true
            enabled:!view.busy
            onCandidatesChanged:if (view.visible) Qt.callLater(view.firstSupported)
        }
        Tap {
            text:view.busy?view.host.t("Stop"):view.host.t("Run benchmark")
            solid:true
            Layout.alignment:Qt.AlignTop
            enabled:view.busy || (choice.valid && !view.host.testing)
            onClicked:{
                if (view.busy) runner.stop()
                else {
                    view.last=""
                    runner.begin({benchmark:true,device:choice.device,key:choice.key})
                }
            }
        }
    }
    Ink {
        Layout.fillWidth:true
        color:view.busy?view.host.accent:view.host.muted
        size:11
        text:view.busy?runner.status:view.last || view.host.t("Choose two runs below to compare. Power is a whole-device battery reading.")
    }
    RowLayout {
        Layout.fillWidth:true;spacing:view.host.s(12)
        Repeater {
            model:[view.a,view.b]
            Rectangle {
                id:tile
                required property var modelData
                required property int index
                property var dataRow:modelData||({})
                property string slot:index===0?"A":"B"
                Layout.fillWidth:true;Layout.preferredWidth:1
                implicitHeight:metrics.implicitHeight+view.host.s(26)
                radius:view.host.s(9)
                color:view.host.surface
                border.color:view.nextRight===(index===1)?view.host.accent:view.host.track
                ColumnLayout {
                    id:metrics
                    anchors.centerIn:parent
                    width:parent.width-view.host.s(28)
                    spacing:view.host.s(view.host.shortView?4:7)
                    RowLayout {
                        Tap {
                            text:tile.slot;compact:true
                            active:view.nextRight===(tile.index===1)
                            onClicked:view.nextRight=tile.index===1
                        }
                        Ink {
                            Layout.fillWidth:true;elide:Text.ElideMiddle;font.bold:true
                            text:tile.dataRow.title||view.host.t("Choose a run")
                        }
                        Ink {text:tile.dataRow.device||"";color:view.host.accent;font.bold:true}
                    }
                    RowLayout {
                        Ink {text:tile.modelData?tile.dataRow.tps.toFixed(1):"—";font.bold:true;size:22}
                        Ink {text:"tok/s";color:view.host.muted}
                        Item {Layout.fillWidth:true}
                        Ink {text:tile.dataRow.current===false?view.host.t("Previous setup"):tile.dataRow.quant||"";size:11;color:view.host.muted}
                    }
                    Meter {
                        Layout.fillWidth:true
                        fraction:tile.modelData?tile.dataRow.tps/Math.max(1,view.a?.tps||0,view.b?.tps||0):0
                    }
                    Repeater {
                        model:[
                            [view.host.t("First token"),tile.dataRow.ttft!=null?Math.round(tile.dataRow.ttft)+" ms":"—"],
                            [view.host.t("Load time"),tile.modelData?tile.dataRow.load+" s":"—"],
                            [view.host.t("Peak process RAM"),view.host.amount(tile.dataRow.rss)],
                            [view.host.t("GPU buffers"),view.host.amount(tile.dataRow.gpuBuffers)],
                            [view.host.t("Correct / exact format"),tile.modelData?tile.dataRow.correct+"/"+tile.dataRow.checks+"  ·  "+tile.dataRow.exact+"/"+tile.dataRow.checks:"—"],
                            [view.host.t("Battery / CPU temp"),(tile.dataRow.watts?tile.dataRow.watts+" W":"—")+"  ·  "+(tile.dataRow.temperature?tile.dataRow.temperature+" °C":"—")]]
                        RowLayout {
                            id:stat
                            required property var modelData
                            Ink {text:stat.modelData[0];color:view.host.muted;Layout.fillWidth:true;size:11}
                            Ink {text:stat.modelData[1];size:11}
                        }
                    }
                }
            }
        }
    }
    Ink {
        text:view.host.t("HISTORY")+"   /   "+view.records.length
        font.bold:true;color:view.host.muted;size:10;font.letterSpacing:1.1
    }
    ListView {
        id:runs
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        clip:true;model:view.records;spacing:view.host.s(4)
        C.ScrollBar.vertical:C.ScrollBar {}
        delegate:Rectangle {
            id:historyRow
            required property var modelData
            property string slot:modelData.at===view.a?.at?"A":modelData.at===view.b?.at?"B":""
            width:runs.width-view.host.s(12);height:view.host.s(38)
            radius:view.host.s(5)
            color:hit.containsMouse||slot?view.host.highlight:view.host.surface
            RowLayout {
                anchors.fill:parent;anchors.leftMargin:view.host.s(11);anchors.rightMargin:anchors.leftMargin
                spacing:view.host.s(13)
                Ink {text:historyRow.slot||"·";color:view.host.accent;font.bold:true}
                Ink {Layout.fillWidth:true;text:historyRow.modelData.title+"  "+historyRow.modelData.quant;elide:Text.ElideMiddle}
                Ink {text:historyRow.modelData.device;color:view.host.muted}
                Ink {text:historyRow.modelData.tps.toFixed(1)+" tok/s";font.bold:true}
                Ink {text:view.host.date(historyRow.modelData.at);color:view.host.muted;size:11}
            }
            MouseArea {
                id:hit;anchors.fill:parent;hoverEnabled:true;cursorShape:Qt.PointingHandCursor
                onClicked:view.compare(historyRow.modelData)
            }
        }
        Ink {
            visible:!runs.count
            anchors.centerIn:parent
            text:view.host.t("Run a benchmark to compare measured performance.")
            color:view.host.muted
        }
    }
}
