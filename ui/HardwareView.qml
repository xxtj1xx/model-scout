pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

Flickable {
    id:view
    required property var host
    readonly property var info:host.sensors
    readonly property var hw:host.hw
    readonly property var engines:hw.native||({})
    readonly property var npu:hw.local?.device||({})
    readonly property var prefs:host.board.prefs||({})
    readonly property var fixes:host.board.fixes||[]
    readonly property var runtimes:hw.runtimes||[]
    clip:true
    boundsBehavior:Flickable.StopAtBounds
    contentHeight:body.implicitHeight
    C.ScrollBar.vertical:C.ScrollBar {}
    function reading(value,unit) {return value==null?"—":Number(value).toFixed(1)+unit}
    function capability(name,ready,detail) {return {name:name,ready:!!ready,detail:detail}}
    ColumnLayout {
        id:body
        width:view.width-view.host.s(12)
        spacing:view.host.s(13)
        RowLayout {
            Ink {text:view.host.t("Live hardware");size:17;font.bold:true}
            Item {Layout.fillWidth:true}
            Ink {
                color:view.info.low || view.info.hot?view.host.warn:view.host.muted
                text:(view.info.hot?view.host.t("Warm")+"  ·  ":"")+
                     (view.info.battery!=null ? view.info.status+" "+view.info.battery+"%":"")+
                     (view.info.watts ? "  ·  "+view.reading(view.info.watts," W"):"")
            }
        }
        RowLayout {
            spacing:view.host.s(9)
            Repeater {
                model:[
                    {chip:"CPU",name:view.info.cpu,val:view.info.cpuLoad,label:"CPU load",temp:view.info.cpuTemp,
                     detail:(view.info.threads||"—")+" "+view.host.t("threads")},
                    {chip:"GPU",name:view.hw.gpu,val:view.info.gpuLoad,label:view.info.gpuActivity||"GPU load",temp:view.info.gpuTemp,
                     detail:view.info.gpuMHz!=null?view.info.gpuMHz+" MHz":view.hw.backend},
                    {chip:"NPU",name:view.npu.name,val:view.info.npuLoad,label:"NPU load",temp:view.info.npuTemp,
                     detail:view.info.npuMHz!=null?view.info.npuMHz+" MHz":""}
                ]
                Rectangle {
                    id:chip
                    required property var modelData
                    Layout.fillWidth:true;Layout.preferredWidth:1
                    implicitHeight:view.host.s(130)
                    radius:view.host.s(9);color:view.host.surface
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:view.host.s(13)
                        RowLayout {
                            Ink {text:chip.modelData.chip;font.bold:true;color:view.host.accent}
                            Item {Layout.fillWidth:true}
                            Ink {text:chip.modelData.temp!=null?view.reading(chip.modelData.temp," °C"):"";color:view.host.muted;size:11}
                        }
                        Ink {text:chip.modelData.name||"—";Layout.fillWidth:true;size:11;elide:Text.ElideMiddle}
                        RowLayout {
                            Ink {text:view.reading(chip.modelData.val,"%");size:19;font.bold:true}
                            Item {Layout.fillWidth:true}
                            Ink {text:chip.modelData.detail||"";color:view.host.muted;size:11}
                        }
                        Meter {Layout.fillWidth:true;fraction:(chip.modelData.val||0)/100}
                        Ink {text:chip.modelData.val!=null?view.host.t(chip.modelData.label):view.host.t("No utilization sensor");size:10;color:view.host.muted}
                    }
                }
            }
        }
        RowLayout {
            Ink {text:view.host.t("Available RAM");font.bold:true}
            Meter {Layout.fillWidth:true;fraction:view.info.total?view.info.available/view.info.total:0}
            Ink {text:view.host.amount(view.info.available)+" / "+view.host.amount(view.info.total)}
        }
        RowLayout {
            Ink {text:view.hw.unified?view.host.t("Shared GPU memory"):view.host.t("Free VRAM");font.bold:true}
            Meter {Layout.fillWidth:true;fraction:view.hw.gpuRam?(view.hw.gpuFree||0)/view.hw.gpuRam:0}
            Ink {text:view.host.amount(view.hw.gpuFree)+" / "+view.host.amount(view.hw.gpuRam)}
        }
        Ink {
            Layout.fillWidth:true;color:view.host.muted;size:11;wrapMode:Text.Wrap
            text:view.host.t("Shared memory is counted once. GT awake measures time outside GPU idle. Battery watts cover the whole machine.")
        }
        Rectangle {Layout.fillWidth:true;implicitHeight:1;color:view.host.track}
        RowLayout {
            Ink {text:view.host.t("Runtime compatibility");size:14;font.bold:true}
            Item {Layout.fillWidth:true}
            Tap {
                text:view.host.t("Export diagnostics")
                enabled:!view.host.busy
                onClicked:view.host.confirm(view.host.t("Save a local hardware report?"),
                    view.host.t("Writes JSON to Downloads with runtime flags, memory totals and model counts. Excludes prompts, paths, keys and model names."),
                    view.host.t("Save report"),["export"])
            }
        }
        GridLayout {
            columns:view.host.narrow?1:2
            Layout.fillWidth:true
            rowSpacing:view.host.s(7);columnSpacing:view.host.s(18)
            Repeater {
                model:[
                    view.capability("llama.cpp · CPU",view.engines.cpu,view.engines.version),
                    view.capability("llama.cpp · GPU",view.engines.gpu,view.engines.gpu),
                    view.capability("OpenVINO · NPU",view.npu.ready,"GenAI"),
                    view.capability("Whisper · NPU",view.npu.whisper,"GenAI + FFmpeg"),
                    view.capability("Chat server",view.runtimes.includes("chat"),view.hw.backend),
                    view.capability("Vision server",view.runtimes.includes("vision"),"mmproj"),
                    view.capability("Images",view.runtimes.includes("sdcpp"),"sd.cpp"),
                    view.capability("Music",view.runtimes.includes("acestep"),"ACE-Step"),
                    view.capability("Local speech",view.hw.local?.speech?.length,(view.hw.local?.speech||[]).map(m=>m.key).join(" / "))
                ]
                RowLayout {
                    required property var modelData
                    id:runtime
                    Layout.fillWidth:true;Layout.preferredWidth:1
                    Ink {text:runtime.modelData.ready?"✓":"○";color:runtime.modelData.ready?view.host.accent:view.host.warn}
                    Ink {text:view.host.t(runtime.modelData.name);Layout.fillWidth:true}
                    Ink {text:runtime.modelData.ready?(runtime.modelData.detail||view.host.t("Ready")):view.host.t("Unavailable");color:view.host.muted;size:11}
                }
            }
        }
        Repeater {
            model:view.fixes
            RowLayout {
                id:fix
                required property var modelData
                Ink {text:fix.modelData.title;Layout.fillWidth:true}
                Tap {
                    text:view.host.t("Repair")
                    enabled:view.host.online && !view.host.busy
                    onClicked:view.host.confirm(fix.modelData.title+"?",fix.modelData.detail,view.host.t("Continue"),["fix",fix.modelData.id])
                }
            }
        }
        Rectangle {Layout.fillWidth:true;implicitHeight:1;color:view.host.track}
        Ink {text:view.host.t("Privacy and updates");font.bold:true;size:14}
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("Offline mode");font.bold:true}
                Ink {text:view.host.t("Use local models and cached results. Disable searches, downloads and update checks.");Layout.fillWidth:true;color:view.host.muted;size:11;wrapMode:Text.Wrap}
            }
            Tap {
                active:!view.host.online;text:view.host.online?view.host.t("Off"):view.host.t("On")
                enabled:!view.host.busy
                onClicked:view.host.act(["preference","online",view.host.online?"off":"on"])
            }
        }
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("Check model updates on open");font.bold:true}
                Ink {text:view.host.t("Once a day, check managed model repositories on Hugging Face. Installation stays manual.");Layout.fillWidth:true;color:view.host.muted;size:11;wrapMode:Text.Wrap}
            }
            Tap {
                active:!!view.prefs.autoUpdates;text:view.prefs.autoUpdates?view.host.t("On"):view.host.t("Off")
                enabled:view.host.online && !view.host.busy
                onClicked:view.host.act(["preference","autoUpdates",view.prefs.autoUpdates?"off":"on"])
            }
        }
    }
}
