pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

Flickable {
    id:view
    required property var host
    readonly property var info:host.sensors
    readonly property var activity:info.activity||host.board.activity||{}
    readonly property var active:activity.active||[]
    readonly property var jobs:activity.queue||{}
    readonly property var task:host.board.recent
    readonly property var drives:activity.drives||{}
    readonly property string driveStatus:drives.missing?host.t("Reconnect model drive"):
        drives.glimmer===false?host.t("Glimmer SSD offline"):drives.glimmer?host.t("Glimmer SSD ready"):
        drives.connected?host.t("Model drive ready"):""
    function workload(r) {
        return [host.modelFor(r.key)?.title||host.t("Local inference"),r.device,r.profile,
                r.background?host.t("Queue"):""].filter(Boolean).join(" · ")
    }
    readonly property var hw:host.hw
    readonly property var pick:host.suggestion
    readonly property var local:host.chosen
    readonly property var bestModel:host.best?.key!==pick?.key?host.modelFor(host.best?.key):null
    readonly property var lead:bestModel||local
    readonly property var untested:host.models.filter(m=>["text","vision","npu"].includes(m.kind) && !m.tested && host.usable(m))
    function leadLine() {
        if (!bestModel) return ""
        const now=bestModel.outside?host.t("Already running in another app"):
            warm?host.t("Waiting for the machine to cool"):
            host.t("Close other models first")+"  ·  "+host.amount(host.best.host)+" RAM"
        return [now,host.best.why,local?host.t("Fits right now")+": "+local.title:""].filter(Boolean).join("  ·  ")
    }
    readonly property var alt:host.modelFor(host.alternate?.key)
    readonly property var cards:host.models.filter(m=>m.complete && !!m.routes.length)
        .sort((a,b)=>Number(!!b.outside)-Number(!!a.outside) || Number(host.favorite(b.key))-Number(host.favorite(a.key)) ||
              Number(host.usable(b))-Number(host.usable(a))).slice(0,host.narrow?4:6)
    readonly property var trends:host.trending
    function trendLine(m) {
        if (m.index===undefined) return host.count(m.downloads)+" "+host.t("downloads")
        if (m.local) return host.t("Best size here")+"  ·  "+m.label+"  ·  "+host.amount(m.host)+" RAM"
        return [m.label,host.amount(m.host)+" RAM",host.amount(m.size)+" "+host.t("download"),
                m.slow?host.t("slower replies"):"",m.rank===1?host.t("free memory first"):""].filter(Boolean).join("  ·  ")
    }
    readonly property var outside:host.models.filter(m=>!!m.outside)
    readonly property var consumers:info.consumers||[]
    readonly property int issues:host.models.filter(m=>!m.complete || m.issue).length
    readonly property int updates:host.board.updates?.rows?.length||0
    readonly property int regressions:host.board.regressions?.length||0
    readonly property var traces:[["cpuTemp","CPU"," °C"],["gpuTemp","GPU"," °C"],["npuTemp","NPU"," °C"],
                                 ["watts",host.t("Battery")," W"],["cpuLoad",host.t("CPU load"),"%"]]
    property int metric:0
    property int windowSize:90
    readonly property bool warm:Math.max(info.cpuTemp||0,info.gpuTemp||0,info.npuTemp||0)>=(hw.limit||85)
    clip:true
    contentHeight:body.implicitHeight
    boundsBehavior:Flickable.StopAtBounds
    C.ScrollBar.vertical:C.ScrollBar {}
    function start(m,d="Auto") {
        if(["text","vision","npu"].includes(m.kind)) host.openChat(m.key,d)
        else host.useModel(m.key,d,host.goal)
    }
    ColumnLayout {
        id:body
        width:view.width-view.host.s(12)
        spacing:view.host.s(view.host.shortView?10:14)
        RowLayout {
            Ink {text:view.host.t("Overview");font.bold:true;size:19}
            Ink {
                Layout.fillWidth:true;color:view.host.muted;size:11
                text:view.host.narrow?"":view.host.models.length+" "+view.host.t("models")+
                    "  /  "+view.host.amount(view.host.board.usage?.managed)+" "+view.host.t("managed")
            }
            Tap {
                visible:!!(view.jobs.queued||view.jobs.running||view.jobs.paused)
                compact:true
                text:view.host.t("Queue")+" · "+((view.jobs.queued||0)+(view.jobs.running||0)+(view.jobs.paused||0))
                onClicked:view.host.openWork(2)
            }
            Modes {host:view.host}
        }
        RowLayout {
            visible:!!view.outside.length
            Ink {
                Layout.fillWidth:true;elide:Text.ElideRight;font.bold:true;color:view.host.accent
                text:view.host.t("Running now in another app")+"  ·  "+view.outside.map(m=>[m.title,m.quant].filter(Boolean).join(" ")).join("  /  ")
            }
            Tap {compact:true;text:view.host.t("Details");onClicked:view.host.showLibrary(view.outside[0].key)}
        }
        RowLayout {
            visible:view.active.length>0 || !!view.driveStatus || !!view.jobs.reason || view.activity.active===null
            Ink {
                Layout.fillWidth:true;elide:Text.ElideMiddle;size:11
                text:[view.active.length?view.active.map(view.workload).join("  /  "):
                      view.activity.active===null?view.host.t("Local session starting"):view.hw.native?.runtime,
                      view.jobs.reason].filter(Boolean).join(" · ")
            }
            Ink {
                visible:!!view.driveStatus;size:11
                color:view.drives.missing||view.drives.glimmer===false?view.host.warn:view.host.muted
                text:view.driveStatus
            }
        }
        RowLayout {
            Ink {
                Layout.fillWidth:true;elide:Text.ElideRight;textFormat:Text.PlainText
                text:view.task?[view.task.name,view.task.jobStatus||view.task.status,view.task.title].join(" · "):
                    view.host.t("Find code, draft a fix and review the changes locally.")
            }
            Tap {
                active:!!view.task;compact:true
                text:!view.task?view.host.t("Project work"):view.task.jobStatus && !["completed","cancelled","expired"].includes(view.task.jobStatus)?
                    view.host.t("View queue"):view.task.status==="planned"?view.host.t("Continue task"):
                    ["blocked","failed","skipped"].includes(view.task.status)?view.host.t("Inspect check"):view.host.t("Continue review")
                onClicked:{
                    if (!view.task) view.host.openWork(3)
                    else if (view.task.jobStatus && !["completed","cancelled","expired"].includes(view.task.jobStatus)) view.host.openWork(2)
                    else view.host.resumeReview(view.task)
                }
            }
        }
        Rectangle {
            Layout.fillWidth:true
            implicitHeight:hero.implicitHeight+view.host.s(30)
            radius:view.host.s(10);color:view.host.highlight
            RowLayout {
                id:hero
                anchors.verticalCenter:parent.verticalCenter
                x:view.host.s(17);width:parent.width-x*2;spacing:view.host.s(14)
                ColumnLayout {
                    Layout.fillWidth:true;Layout.minimumWidth:0
                    spacing:view.host.s(5)
                    Ink {
                        color:view.host.accent;font.bold:true;size:10;font.letterSpacing:1.2
                        text:view.bestModel?view.host.t("BEST ON THIS MACHINE")+"   /   "+view.host.best.device:
                            view.host.t("LOCAL PICK")+(view.pick?"   /   "+view.pick.device:"")
                    }
                    Ink {
                        size:view.host.narrow?17:21;font.bold:true;Layout.fillWidth:true
                        text:view.lead?view.lead.title+(view.lead.quant?"   ·   "+view.lead.quant:""):
                            !view.host.started?view.host.t("Scanning your machine…"):
                            view.warm?view.host.t("Waiting for the machine to cool"):view.host.t("No local match for this selection")
                    }
                    Ink {
                        Layout.fillWidth:true;wrapMode:Text.Wrap;maximumLineCount:3
                        size:11;color:view.host.muted
                        text:view.bestModel?view.leadLine():view.pick?view.pick.why+"  ·  "+view.host.amount(view.pick.host)+" RAM":
                            view.warm?view.host.t("New runs can start below")+" "+view.hw.limit+" °C":
                            view.host.t("Browse compatible models or drop a GGUF here to import it.")
                    }
                }
                ColumnLayout {
                    Layout.preferredWidth:view.host.s(178)
                    Selector {
                        Layout.fillWidth:true
                        model:view.host.goalLabels;currentIndex:view.host.goals.indexOf(view.host.goal)
                        onActivated:index=>view.host.selectGoal(view.host.goals[index])
                    }
                    Tap {
                        Layout.fillWidth:true;solid:true
                        text:view.bestModel?(view.bestModel.outside || !view.local?view.host.t("Details")+"  →":view.host.t("Use smaller now")+"  →"):
                            !view.local?view.host.t("Discover"):["text","vision","npu"].includes(view.local.kind)?
                            view.host.t("Start chat")+"  →":view.host.t("Open model")+"  →"
                        onClicked:if(view.bestModel && (view.bestModel.outside || !view.local)) view.host.showLibrary(view.bestModel.key)
                            else if(view.local)view.start(view.local,view.pick.device);else view.host.page=0
                    }
                }
            }
        }
        RowLayout {
            visible:!!view.alt || !!view.issues || !!view.updates || !!view.regressions
            Ink {visible:!!view.alt;Layout.fillWidth:true;text:view.host.t("Smaller")+"   "+(view.alt?.title||"")+"   ·   "+view.host.amount(view.host.alternate?.saved)+" "+view.host.t("less storage");color:view.host.muted;size:11}
            Tap {visible:!!view.alt;text:view.host.t("Try smaller");compact:true;onClicked:view.start(view.alt,view.host.alternate.device)}
            Item {visible:!view.alt;Layout.fillWidth:true}
            Tap {visible:!!view.regressions;text:view.regressions+" "+view.host.t("speed regressions");danger:true;compact:true;onClicked:view.host.page=3}
            Tap {visible:!!view.issues;text:view.issues+" "+view.host.t("need attention");danger:true;compact:true;onClicked:view.host.showLibrary(view.host.models.find(m=>!m.complete||m.issue)?.key)}
            Tap {visible:!!view.updates;text:view.updates+" "+view.host.t("available updates");active:true;compact:true;onClicked:view.host.reviewUpdates()}
        }
        RowLayout {
            spacing:view.host.s(10)
            Rectangle {
                Layout.fillWidth:true;Layout.preferredWidth:2
                implicitHeight:view.host.s(view.host.shortView?165:202)
                color:view.host.surface;radius:view.host.s(9)
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:view.host.s(12)
                    RowLayout {
                        Repeater {
                            model:view.traces
                            Tap {
                                required property int index
                                required property var modelData
                                text:modelData[1];compact:true;subtle:true;active:view.metric===index
                                onClicked:view.metric=index
                            }
                        }
                        Item {Layout.fillWidth:true}
                        Tap {
                            visible:!view.host.narrow
                            text:view.windowSize===90?view.host.t("Recent"):view.host.t("All")
                            compact:true;onClicked:view.windowSize=view.windowSize===90?720:90
                        }
                    }
                    Trend {
                        id:trace
                        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                        host:view.host;rows:view.host.timeline.slice(-view.windowSize)
                        metric:view.traces[view.metric][0];label:view.traces[view.metric][1];unit:view.traces[view.metric][2]
                        ceiling:view.metric<=2?100:view.metric===4?100:0
                        line:view.warm && view.metric<3?view.host.warn:view.host.accent
                    }
                    Ink {
                        Layout.fillWidth:true;size:10;color:view.host.muted
                        text:view.host.t("New runs below")+" "+(view.hw.limit||85)+" °C  ·  "+
                             (view.hw.threads||4)+" "+view.host.t("text threads")+"  ·  "+view.host.amount(view.info.available)+" "+view.host.t("free RAM")
                    }
                }
            }
            Rectangle {
                Layout.fillWidth:true;Layout.preferredWidth:1
                implicitHeight:view.host.s(view.host.shortView?165:202)
                color:view.host.surface;radius:view.host.s(9)
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:view.host.s(14);spacing:view.host.s(5)
                    RowLayout {
                        Ink {text:view.host.t("CPU activity");font.bold:true;Layout.fillWidth:true}
                        Ink {text:view.info.cpuLoad!=null?view.info.cpuLoad+"%":"—";color:view.host.accent}
                    }
                    Ink {Layout.fillWidth:true;size:10;color:view.host.muted;text:view.host.t("Your processes · % of one core")}
                    Ink {
                        visible:!view.consumers.length;Layout.fillWidth:true;size:11;color:view.host.muted
                        text:view.info.consumers?view.host.t("No active processes sampled"):view.host.t("Sampling while open…")
                    }
                    Repeater {
                        model:view.consumers.slice(0,view.host.shortView?3:5)
                        RowLayout {
                            id:consumer
                            required property var modelData
                            Ink {Layout.fillWidth:true;text:consumer.modelData.name;size:11}
                            Meter {Layout.preferredWidth:view.host.s(view.host.narrow?36:80);fraction:consumer.modelData.percent/100}
                            Ink {text:consumer.modelData.percent+"%";size:11}
                        }
                    }
                    Item {Layout.fillHeight:true}
                    Tap {
                        Layout.fillWidth:true;compact:true;subtle:true
                        text:view.host.t("Hardware & settings")+"  →";onClicked:view.host.page=4
                    }
                }
            }
        }
        RowLayout {
            Ink {text:view.host.t("Trending for this machine");font.bold:true;size:15;Layout.fillWidth:true}
            Ink {
                visible:!!view.trends.time && !view.host.narrow;size:11;color:view.host.muted
                text:"Hugging Face  ·  "+view.host.date(view.trends.time)
            }
            Tap {
                text:"↻";compact:true;enabled:view.host.online && !view.host.trendsLoading
                Accessible.name:view.host.t("Refresh trending models")
                onClicked:view.host.loadTrending(true)
            }
        }
        Ink {
            Layout.fillWidth:true;visible:!!text;wrapMode:Text.Wrap;size:11;color:view.host.muted
            text:view.trends.error?view.host.t(view.trends.error):view.trends.rows.length?"":
                view.host.trendsLoading||!view.trends.time?view.host.t("Checking what fits this machine…"):
                view.host.t("Nothing trending fits this machine right now.")
        }
        Rectangle {
            Layout.fillWidth:true;visible:!!view.trends.rows.length
            implicitHeight:trendList.implicitHeight+view.host.s(16)
            color:view.host.surface;radius:view.host.s(9)
            ColumnLayout {
                id:trendList
                anchors.verticalCenter:parent.verticalCenter
                x:view.host.s(14);width:parent.width-x*2;spacing:view.host.s(2)
                Repeater {
                    model:view.trends.rows
                    RowLayout {
                        id:trend
                        required property int index
                        required property var modelData
                        Layout.topMargin:view.host.s(5);Layout.bottomMargin:view.host.s(5);spacing:view.host.s(11)
                        Ink {text:trend.index+1;color:view.host.accent;font.bold:true;size:13;Layout.preferredWidth:view.host.s(14)}
                        ColumnLayout {
                            Layout.fillWidth:true;Layout.minimumWidth:0;spacing:view.host.s(2)
                            Ink {Layout.fillWidth:true;font.bold:true;size:13;text:trend.modelData.name}
                            Ink {
                                Layout.fillWidth:true;size:11;color:view.host.muted;wrapMode:Text.Wrap;maximumLineCount:3
                                text:view.trendLine(trend.modelData)
                            }
                        }
                        Tap {
                            compact:true;active:!!trend.modelData.local
                            enabled:!!trend.modelData.local || (view.host.online && !view.host.busy)
                            text:trend.modelData.local?view.host.t("You have this")+" ✓":view.host.t("Download")+" ↓"
                            onClicked:trend.modelData.local?view.host.showLibrary(trend.modelData.local):
                                view.host.install(trend.modelData,trend.modelData.index,"trending","CPU")
                        }
                    }
                }
            }
        }
        Ink {
            Layout.fillWidth:true;visible:!!view.trends.skipped?.length;wrapMode:Text.Wrap;size:11;color:view.host.muted
            text:view.host.t("Also trending, not for this machine")+":  "+
                (view.trends.skipped||[]).map(m=>m.name+" ("+view.host.t(m.why)+")").join("  ·  ")
        }
        RowLayout {
            Ink {text:view.host.t("Ready in your library");font.bold:true;size:15;Layout.fillWidth:true}
            Tap {
                visible:!!view.untested.length;compact:true;active:true
                text:view.host.t("Test")+" "+view.untested.length;Accessible.name:view.host.t("Test all models")
                onClicked:view.host.testAll()
            }
            Tap {text:view.host.t("Manage storage");compact:true;onClicked:view.host.manage()}
            Tap {text:view.host.t("All models")+"  →";compact:true;subtle:true;onClicked:view.host.showLibrary()}
        }
        Ink {
            Layout.fillWidth:true;visible:view.host.started && !view.cards.length
            text:view.host.t("Use Discover to download your first compatible model.");color:view.host.muted
        }
        GridLayout {
            columns:view.host.narrow?2:3
            columnSpacing:view.host.s(10);rowSpacing:columnSpacing
            Repeater {
                model:view.cards
                Rectangle {
                    id:tile
                    required property var modelData
                    readonly property var ready:modelData.routes.filter(r=>!r.blocked)
                    Layout.fillWidth:true;Layout.preferredWidth:1
                    implicitHeight:view.host.s(106)
                    color:view.host.surface;radius:view.host.s(9)
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:view.host.s(12);spacing:view.host.s(5)
                        RowLayout {
                            Ink {Layout.fillWidth:true;font.bold:true;size:13;text:(view.host.favorite(tile.modelData.key)?"★  ":"")+tile.modelData.title}
                            Ink {text:view.host.amount(tile.modelData.size);size:10;color:view.host.muted}
                        }
                        Ink {
                            Layout.fillWidth:true;size:11;color:(tile.ready.length && tile.modelData.tested?.ok!==false)||tile.modelData.outside?view.host.accent:view.host.warn
                            text:tile.modelData.outside?view.host.t("Running ✓"):tile.ready.length?view.host.testLine(tile.modelData)||tile.ready.map(r=>r.device+" ✓").join("    "):tile.modelData.routes[0].blocked
                        }
                        RowLayout {
                            Ink {Layout.fillWidth:true;text:view.host.kindLabel(tile.modelData.kind)+(tile.modelData.quant?" · "+tile.modelData.quant:"");color:view.host.muted;size:11}
                            Tap {compact:true;subtle:true;text:view.host.t("Details");onClicked:view.host.showLibrary(tile.modelData.key)}
                            Tap {compact:true;text:view.host.t("Use");enabled:!!tile.ready.length;onClicked:view.start(tile.modelData)}
                        }
                    }
                }
            }
        }
    }
}
