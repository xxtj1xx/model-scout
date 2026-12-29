pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    readonly property bool busy:runner.running||tester.running
    readonly property var records:host.board.benchmarks||[]
    property real leftTime:0
    property real rightTime:0
    property int repeats:1
    property bool compareDevices:false
    readonly property bool multiple:(choice.item?.routes?.length||0)>1
    readonly property bool allDevices:multiple && compareDevices
    property string warning:""
    property bool nextRight:false
    property bool showGraph:false
    readonly property var trend:records.filter(r=>r.key===a?.key && r.device===a?.device).slice(0,120).reverse()
    readonly property var a:records.find(r=>r.at===leftTime)||records[0]||null
    readonly property var b:records.find(r=>r.at===rightTime && r.at!==a?.at)||
                              records.find(r=>r.at!==a?.at && (r.key!==a?.key || r.device!==a?.device))||null
    property string last:""
    spacing:host.s(10)
    function selectModel(key,device) {
        if (!busy) choice.select(key,device)
    }
    function compare(r) {
        if (showGraph) {leftTime=r.at;return}
        if (r.at===a?.at || r.at===b?.at) {nextRight=r.at===a?.at;return}
        if (nextRight) rightTime=r.at
        else leftTime=r.at
        nextRight=!nextRight
    }
    function firstSupported() {
        const m=choice.candidates.find(x=>view.host.usable(x))
        if (m && !choice.item) choice.select(m.key)
    }
    readonly property var testable:host.models.filter(m=>m.complete && ["text","vision","npu"].includes(m.kind))
    readonly property int tested:testable.filter(m=>!!m.tested).length
    property var report:null
    function testAll() {
        if (busy || host.testing || host.benchmarking) return
        last="";warning="";report=null
        tester.begin({again:testable.length>0 && tested===testable.length})
    }
    function reportText(r) {
        const part=(rows,label)=>rows.length?rows.length+" "+host.t(label):""
        return [part(r.done,"passed or measured"),part(r.failed,"failed"),part(r.skipped,"skipped"),r.stopped].filter(Boolean).join("  ·  ")||
            host.t("Everything was already tested")
    }
    onVisibleChanged:if (visible) firstSupported()
    RunProcess {
        id:runner
        host:view.host
        onResultReady:data=>{
            view.rightTime=data.comparedAt||view.a?.at||0;view.leftTime=data.at
            view.warning=data.warning||""
            view.last=data.title+"  ·  "+(data.summary||data.device+"  ·  "+data.tps.toFixed(1)+" tok/s")
            if (view.warning) view.host.notify(view.warning,true)
        }
        onFinished:success=>{
            if (!success) view.warning=status
            view.host.rescan()
        }
    }
    RunProcess {
        id:tester
        host:view.host;operation:"checkup"
        onResultReady:data=>{view.report=data;view.last=view.reportText(data)}
        onFinished:success=>{
            if (!success) view.warning=status
            view.host.rescan()
        }
    }
    RowLayout {
        Ink {
            Layout.fillWidth:true;font.bold:true
            text:view.tested+" / "+view.testable.length+" "+view.host.t("models tested on this machine")
        }
        Tap {
            text:tester.running?view.host.t("Stop"):view.testable.length && view.tested===view.testable.length?
                view.host.t("Test again"):view.host.t("Test all models")
            solid:true;enabled:tester.running || (!view.busy && !view.host.testing && !view.host.benchmarking)
            onClicked:tester.running?tester.stop():view.testAll()
        }
    }
    Ink {
        visible:!!text;Layout.fillWidth:true;wrapMode:Text.Wrap;maximumLineCount:4;size:11;color:view.host.warn
        text:view.report?view.report.failed.concat(view.report.skipped).map(r=>r.title+" "+r.quant+": "+r.reason).join("  /  "):""
    }
    RowLayout {
        Ink {text:view.host.t("Benchmarks");font.bold:true;size:17}
        Tap {text:view.host.t("Trend");active:view.showGraph;compact:true;enabled:!!view.records.length;onClicked:view.showGraph=!view.showGraph}
        Item {Layout.fillWidth:true}
        Selector {
            id:repeatPicker
            Layout.preferredWidth:view.host.s(112)
            model:[view.host.t("1 run"),view.host.t("3 runs"),view.host.t("5 runs")]
            enabled:!view.busy
            currentIndex:[1,3,5].indexOf(view.repeats)
            onActivated:index=>view.repeats=[1,3,5][index]
        }
        Tap {
            text:(view.allDevices?"☑ ":"☐ ")+view.host.t("All devices")
            enabled:view.multiple && !view.busy
            active:view.allDevices
            onClicked:view.compareDevices=!view.compareDevices
        }
        Tap {
            text:view.host.t("Export CSV")
            enabled:!!view.records.length && !view.busy && !view.host.busy
            onClicked:view.host.confirm(view.host.t("Export benchmark history?"),
                view.host.t("Save a CSV with model names, dates and measurements to Downloads. It excludes prompts, replies and local file paths."),
                view.host.t("Save CSV"),["csv"])
        }
    }
    RowLayout {
        RunPicker {
            id:choice
            host:view.host;benchmark:true;autoAllowed:false;allDevices:view.allDevices
            onKeyChanged:view.compareDevices=false
            Layout.fillWidth:true
            enabled:!view.busy
            onCandidatesChanged:if (view.visible) Qt.callLater(view.firstSupported)
        }
        Tap {
            text:runner.running?view.host.t("Stop"):view.host.t("Run benchmark")
            solid:true
            Layout.alignment:Qt.AlignTop
            enabled:runner.running || (!view.busy && (view.allDevices?view.host.usable(choice.item):choice.valid) && !view.host.testing && !view.host.benchmarking)
            onClicked:{
                if (runner.running) runner.stop()
                else {
                    view.last="";view.warning=""
                    runner.begin({benchmark:true,device:view.allDevices?"Auto":choice.device,key:choice.key,
                                  repeats:view.repeats,allDevices:view.allDevices})
                }
            }
        }
    }
    Ink {
        Layout.fillWidth:true
        color:view.busy?view.host.accent:view.warning?view.host.warn:view.host.muted
        size:11
        wrapMode:Text.WordWrap;maximumLineCount:2
        text:view.busy?(tester.running?tester.status:runner.status):view.warning||view.last||
            (view.repeats>1?view.host.t("Median speed and range per device. More runs take longer and use more battery."):
            view.host.t("Fixed prompt and nine answer checks per run. Power is a whole-device battery reading."))
    }
    ColumnLayout {
        visible:view.showGraph && !!view.records.length
        Trend {
            id:graph
            Layout.fillWidth:true;Layout.preferredHeight:view.host.s(view.host.shortView?100:160)
            host:view.host;rows:view.trend;metric:"tps";unit:" tok/s";chronological:false
            label:row?row.title+" / "+row.device:view.host.t("History")
        }
        Ink {
            Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;color:view.host.muted
            text:graph.row?[graph.row.mode,graph.row.system,graph.row.runtime,graph.row.setup,
                graph.row.current===false?view.host.t("Previous setup"):""].filter(Boolean).join("   /   "):""
        }
        Ink {text:view.host.t("Pick a run in History to see its model and device across setups.");color:view.host.muted;size:11}
    }
    RowLayout {
        visible:!view.showGraph || !view.records.length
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
                        Ink {text:"tok/s"+(tile.dataRow.repeats>1?"  × "+tile.dataRow.repeats:"");color:view.host.muted}
                        Item {Layout.fillWidth:true}
                        Ink {
                            text:tile.dataRow.current===false?view.host.t("Previous setup"):
                                tile.dataRow.repeats>1?tile.dataRow.minTps.toFixed(1)+"–"+tile.dataRow.maxTps.toFixed(1):tile.dataRow.quant||""
                            size:11;color:view.host.muted
                        }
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
                Ink {text:historyRow.modelData.device+(historyRow.modelData.repeats>1?"  × "+historyRow.modelData.repeats:"");color:view.host.muted}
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
