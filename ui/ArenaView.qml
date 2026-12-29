pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    property string suite:"reasoning"
    readonly property var suites:["reasoning","coding","writing","vision"]
    readonly property var customSuites:report.customSuites||[]
    property bool showBuilder:false
    readonly property var choices:{
        const result=[]
        for(const m of host.models) {
            if (!m.complete || !(suite==="vision"?m.kind==="vision":["text","vision","npu"].includes(m.kind))) continue
            for(const r of m.routes) if(!r.blocked)result.push({key:m.key,device:r.device,
                name:m.title+(m.quant?" · "+m.quant:"")+" / "+r.device+" / "+m.source})
        }
        return result
    }
    property var picks:[]
    property var report:({})
    property string action:""
    property int section:0
    property string historyKey:""
    property string historyDevice:""
    property bool confirmReset:false
    readonly property bool busy:runner.running
    readonly property var past:(report.history||[]).filter(r=>!historyKey||
        (r.key===historyKey && r.device===historyDevice)).slice(0,120).reverse()
    readonly property bool valid:!!picks.length && picks.every(p=>choices.some(c=>c.key===p.key && c.device===p.device))
    readonly property var available:choices.filter(c=>!picks.some(p=>p.key===c.key && p.device===c.device))
    readonly property var columns:[host.t("Score"),host.t("Checks"),"tok/s",host.t("Memory"),"tok/J"]
    spacing:host.s(host.shortView?6:10)
    function refresh() {if(!busy) run("report")}
    function run(op) {
        if (busy) return
        confirmReset=false;action=op
        if (op!=="report") section=0
        runner.begin({action:op,suite:suite,picks:picks.map(p=>({key:p.key,device:p.device}))})
    }
    function change(task) {
        if (busy || task===suite)return
        suite=task;report={};picks=[];section=0;historyKey="";showBuilder=false
        refresh()
    }
    function add(n) {
        if (!busy && picks.length<4 && available[n]) picks=picks.concat([available[n]])
    }
    function metric(n) {return n==null?"—":Number(n).toFixed(1)}
    RunProcess {
        id:runner;host:view.host;operation:"arena"
        onResultReady:data=>{
            view.report=data
            if(view.action==="save-suite") {
                view.showBuilder=false
                const slug=suiteSlug.text.trim().toLowerCase()
                if (slug && !view.suites.includes(slug)) view.suite=slug
            }
            if(view.action==="run")view.host.rescan()
        }
        onFinished:success=>{
            if (!success && view.action==="run") view.host.rescan()
        }
    }
    RowLayout {
        Ink {text:view.host.t("Model Arena");font.bold:true;size:17;Layout.fillWidth:true}
        Repeater {
            model:[view.host.t("Reasoning"),view.host.t("Coding"),view.host.t("Writing"),view.host.t("Vision")]
            Tap {
                required property string modelData
                required property int index
                text:modelData;active:view.suites[index]===view.suite
                compact:view.host.narrow;enabled:!view.busy
                onClicked:view.change(view.suites[index])
            }
        }
        Selector {
            visible:view.customSuites.length>0
            Layout.preferredWidth:view.host.s(view.host.narrow?110:140)
            enabled:!view.busy
            model:[view.host.t("Custom suite…")].concat(view.customSuites.map(s=>s.name))
            currentIndex:view.suites.includes(view.suite)?0:Math.max(0,view.customSuites.findIndex(s=>s.id===view.suite)+1)
            onActivated:index=>{if(index>0)view.change(view.customSuites[index-1].id)}
        }
        Tap {
            text:"+ "+view.host.t("Suite");compact:true;active:view.showBuilder;enabled:!view.busy
            onClicked:view.showBuilder=!view.showBuilder
        }
        Tap {
            visible:!view.suites.includes(view.suite)
            text:view.host.t("Delete suite");danger:true;compact:true;enabled:!view.busy
            onClicked:{
                view.action="delete-suite"
                runner.begin({action:"delete-suite",id:view.suite})
                view.suite="reasoning"
            }
        }
    }
    ColumnLayout {
        visible:view.showBuilder
        Layout.fillWidth:true
        spacing:view.host.s(5)
        RowLayout {
            Field {id:suiteSlug;Layout.preferredWidth:view.host.s(150);placeholderText:view.host.t("suite-id (lowercase)");maximumLength:32}
            Selector {
                id:checkMode
                Layout.preferredWidth:view.host.s(108)
                model:["exact","contains","regex","json"]
            }
            Item {Layout.fillWidth:true}
            Tap {
                text:view.host.t("Save suite");solid:true
                enabled:!view.busy && !!suiteSlug.text.trim() && !!q1Prompt.text.trim() && !!q2Prompt.text.trim()
                onClicked:{
                    const slug=suiteSlug.text.trim().toLowerCase()
                    view.action="save-suite"
                    runner.begin({
                        action:"save-suite",id:slug,name:slug,
                        questions:[
                            {prompt:q1Prompt.text.trim(),expected:q1Expected.text.trim(),check:checkMode.currentText},
                            {prompt:q2Prompt.text.trim(),expected:q2Expected.text.trim(),check:checkMode.currentText}
                        ]
                    })
                }
            }
        }
        RowLayout {
            Field {id:q1Prompt;Layout.fillWidth:true;placeholderText:view.host.t("Question 1 prompt");maximumLength:1000}
            Field {id:q1Expected;Layout.preferredWidth:view.host.s(160);placeholderText:view.host.t("Expected 1");maximumLength:300}
        }
        RowLayout {
            Field {id:q2Prompt;Layout.fillWidth:true;placeholderText:view.host.t("Question 2 prompt");maximumLength:1000}
            Field {id:q2Expected;Layout.preferredWidth:view.host.s(160);placeholderText:view.host.t("Expected 2");maximumLength:300}
        }
    }
    RowLayout {
        Selector {
            id:selector
            Layout.fillWidth:true;Layout.minimumWidth:0
            enabled:!view.busy && !!view.available.length && view.picks.length<4
            model:view.available.map(p=>p.name)
            displayText:!view.available.length?view.host.t("No more compatible local devices"):currentText
        }
        Tap {
            text:"+ "+view.host.t("Add")+"  "+view.picks.length+"/4";enabled:selector.enabled && selector.currentIndex>=0
            onClicked:view.add(selector.currentIndex)
        }
        Tap {
            text:view.busy && view.action==="run"?view.host.t("Stop"):view.host.t("Run Arena")
            enabled:view.busy?view.action==="run":view.valid && !view.host.testing && !view.host.benchmarking && !view.host.busy && !view.host.activeJobs.length
            solid:!view.busy;danger:view.busy && view.action==="run"
            onClicked:if(view.busy)runner.stop();else view.run("run")
        }
    }
    GridLayout {
        columns:2;columnSpacing:view.host.s(7);rowSpacing:view.host.s(4)
        visible:!!view.picks.length
        Repeater {
            model:view.picks
            Tap {
                required property var modelData
                required property int index
                Layout.fillWidth:true;Layout.preferredWidth:1;Layout.minimumWidth:0
                compact:true
                enabled:!view.busy
                text:(index+1)+"   "+modelData.name+"   ×"
                onClicked:view.picks=view.picks.filter((p,i)=>i!==index)
            }
        }
    }
    Ink {
        Layout.fillWidth:true;size:11;wrapMode:Text.Wrap
        text:runner.status || (!view.picks.length || view.valid?view.host.t("Four fixed checks per model. Each model runs separately with a cooldown between runs."):
              view.host.t("Remove unavailable contenders and try again."))
        color:runner.status?view.host.accent:view.host.muted
    }
    Ink {visible:!!text;Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.warn;text:view.report.errors?.join("   /   ")||"";size:11}
    RowLayout {
        Repeater {
            model:[view.host.t("Leaderboard"),view.host.t("History"),view.host.t("Scoring")]
            Tap {
                required property string modelData
                required property int index
                text:modelData;active:view.section===index;compact:true
                onClicked:{view.section=index;view.confirmReset=false;if(index===1)view.historyKey=""}
            }
        }
        Item {Layout.fillWidth:true}
        Tap {text:view.host.t("Refresh");compact:true;enabled:!view.busy;onClicked:view.refresh()}
        Tap {
            text:view.confirmReset?view.host.t("Confirm reset"):view.host.t("Reset suite");compact:true
            danger:true;visible:!!view.report.history?.length;enabled:!view.busy
            onClicked:if(view.confirmReset)view.run("reset");else view.confirmReset=true
        }
        Tap {text:view.host.t("Cancel");visible:view.confirmReset;compact:true;onClicked:view.confirmReset=false}
    }
    StackLayout {
        currentIndex:view.section
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        ColumnLayout {
            Layout.minimumHeight:0
            RowLayout {
                Layout.rightMargin:view.host.s(18);Layout.leftMargin:view.host.s(10)
                Ink {Layout.fillWidth:true;text:view.host.t("Model / device");size:11;color:view.host.muted}
                Repeater {
                    model:view.columns
                    Ink {
                        required property string modelData
                        text:modelData;size:11;color:view.host.muted
                        Layout.preferredWidth:view.host.s(view.host.narrow?73:96);horizontalAlignment:Text.AlignRight
                    }
                }
            }
            ListView {
                Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumHeight:0;clip:true
                model:view.report.leaders||[];spacing:view.host.s(5)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:Rectangle {
                    id:leader
                    required property var modelData
                    required property int index
                    width:ListView.view.width-view.host.s(10);height:view.host.s(62)
                    radius:view.host.s(7);color:index===0 || showPast.containsMouse?view.host.highlight:view.host.surface
                    RowLayout {
                        anchors.fill:parent;anchors.margins:view.host.s(10)
                        ColumnLayout {
                            Layout.fillWidth:true;Layout.minimumWidth:0
                            Ink {Layout.fillWidth:true;font.bold:true;text:(leader.index+1)+"   "+leader.modelData.title+"  ·  "+leader.modelData.device}
                            Ink {
                                Layout.fillWidth:true;size:10;color:view.host.muted
                                text:[leader.modelData.quant,leader.modelData.mode,view.host.date(leader.modelData.at)].filter(Boolean).join("  /  ")
                            }
                        }
                        Repeater {
                            model:[view.metric(leader.modelData.score),leader.modelData.quality+"%",view.metric(leader.modelData.tps),
                                leader.modelData.memory?view.host.amount(leader.modelData.memory):"—",view.metric(leader.modelData.efficiency)]
                            Ink {
                                required property string modelData
                                required property int index
                                Layout.preferredWidth:view.host.s(view.host.narrow?73:96);horizontalAlignment:Text.AlignRight
                                text:modelData;font.bold:index===0;size:index===0?15:11;color:index===0?view.host.accent:view.host.fg
                            }
                        }
                    }
                    MouseArea {
                        id:showPast;anchors.fill:parent;hoverEnabled:true;cursorShape:Qt.PointingHandCursor
                        onClicked:{view.historyKey=leader.modelData.key;view.historyDevice=leader.modelData.device;view.section=1}
                    }
                }
                Ink {
                    visible:!parent.count;anchors.centerIn:parent
                    width:parent.width;horizontalAlignment:Text.AlignHCenter;wrapMode:Text.Wrap;color:view.host.muted
                    text:view.host.t("Add up to four model and device pairs, then run a suite to see scores here.")
                }
            }
            Ink {visible:!!view.report.leaders?.length;Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;size:11;text:view.host.t("Select a row to compare its runs across setups. A dash means unavailable.")}
        }
        ColumnLayout {
            Layout.minimumHeight:0
            Trend {
                id:chart
                Layout.fillWidth:true;Layout.preferredHeight:view.host.s(view.host.shortView?74:114)
                host:view.host;rows:view.past;metric:"tps";unit:" tok/s";chronological:false
                label:row?row.title+" / "+row.device:view.host.t("History")
            }
            Ink {
                Layout.fillWidth:true;visible:!!chart.row;size:11;color:view.host.muted
                text:chart.row?[chart.row.mode,chart.row.system,chart.row.runtime,chart.row.setup,
                    chart.row.checks?.map(v=>v?"✓":"×").join(" ")].filter(Boolean).join("   /   "):""
            }
            ListView {
                Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumHeight:0;clip:true
                model:view.past.slice().reverse();spacing:view.host.s(8)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:pastRun
                    required property var modelData
                    width:ListView.view.width-view.host.s(10)
                    Ink {Layout.fillWidth:true;text:pastRun.modelData.title+" · "+pastRun.modelData.device}
                    Ink {text:pastRun.modelData.mode;color:view.host.muted;size:11}
                    Ink {text:view.metric(pastRun.modelData.tps)+" tok/s";color:view.host.accent}
                    Ink {text:pastRun.modelData.quality+"%"}
                    Ink {text:view.host.date(pastRun.modelData.at);size:11;color:view.host.muted}
                }
            }
        }
        Flickable {
            id:rules
            clip:true;Layout.minimumHeight:0;contentHeight:instructions.implicitHeight
            C.ScrollBar.vertical:C.ScrollBar {}
            ColumnLayout {
                id:instructions;width:rules.width-view.host.s(12);spacing:view.host.s(9)
                Ink {
                    Layout.fillWidth:true;wrapMode:Text.Wrap
                    text:view.host.t("The score weights passed checks at 50%, relative speed at 25%, memory at 15% and energy efficiency at 10%. A missing metric is excluded for every contender. Speed and memory scores are relative to the best measurement in this suite.")
                }
                Ink {
                    Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                    text:view.host.t("Checks test answer format and specific constraints. Generated code is never executed. Memory is the larger of peak process RSS and reported GPU buffers. Efficiency uses whole-machine battery discharge. Each setup shows its latest run.")
                }
                Repeater {
                    model:view.report.questions||[]
                    Ink {required property string modelData;required property int index;Layout.fillWidth:true;wrapMode:Text.Wrap;text:(index+1)+".  "+modelData}
                }
            }
        }
    }
}
