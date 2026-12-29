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
    readonly property var api:host.board.api||({})
    readonly property var tuning:host.board.tuning||({})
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
            Ink {text:view.host.t("Scout performance");font.bold:true;Layout.fillWidth:true}
            Modes {host:view.host}
        }
        Ink {
            Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;color:view.host.muted
            text:(view.hw.threads||4)+" "+view.host.t("text threads")+"   /   "+view.host.t("New runs below")+" "+
                (view.hw.limit||85)+" °C.  "+view.host.t("Modes affect local runs in Scout. Your system power profile stays unchanged.")
        }
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("Cool mode");font.bold:true}
                Ink {
                    text:view.host.t("Use up to two llama.cpp text threads and prefer the NPU. Hold new tests at 78 °C or above. Running jobs continue.")
                    Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;color:view.host.muted
                }
            }
            Tap {
                active:view.host.cool
                text:active?view.host.t("On"):view.host.t("Off")
                enabled:!view.host.busy
                Accessible.name:view.host.t("Cool mode")
                onClicked:view.host.act(["preference","coolMode",view.host.cool?"off":"on"])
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
            Ink {Layout.fillWidth:true;text:view.host.t("Local chat API");font.bold:true;size:15}
            Ink {text:view.api.stopping?view.host.t("Stopping…"):view.api.active?view.host.t("Active"):view.host.t("Inactive");color:view.api.active?view.host.accent:view.host.muted}
            Tap {
                text:view.api.active?view.host.t("Stop API"):view.host.t("Start API")
                enabled:!view.host.busy && !view.api.stopping
                onClicked:if(view.api.active)view.host.act(["api","stop"])
                    else view.host.confirm(view.host.t("Start the local chat API?"),
                        view.host.t("Apps with the local key can run text prompts on this machine. The service listens on loopback and stays active after closing the panel until you stop it."),
                        view.host.t("Start API"),["api","start"])
            }
        }
        Ink {
            Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;size:11;color:view.host.muted
            text:(view.api.active?view.api.url+"   ·   "+view.host.t("Key file")+"  "+view.api.keyFile+"\n":"")+
                (view.api.pi?view.host.t("Restart Pi after starting the API. Select model-scout-api/auto in text-only mode."):
                   view.host.t("Optional Pi extension included. Only text chat is supported."))
        }
        Ink {
            visible:!!view.api.lastError?.message
            Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;color:view.host.warn
            text:view.api.lastError?view.host.t("Last API error")+"  ·  "+view.api.lastError.message:""
        }
        Rectangle {Layout.fillWidth:true;implicitHeight:1;color:view.host.track}
        Ink {text:view.host.t("Preferences & privacy");size:15;font.bold:true}
        Repeater {
            model:[
                ["learn",view.host.t("Learn from completed runs"),view.host.t("Use the last 250 local model and task choices to improve suggestions. No prompts are saved. Turning this off clears the counts.")],
                ["keepSensors",view.host.t("Keep hardware history"),view.host.t("Store up to 720 readings locally while the panel is open. Process names are excluded. Turning this off clears the saved readings.")],
                ["bar",view.host.t("Status in the bar"),view.host.t("Show CPU temperature and active Scout workloads beside the telescope.")]
            ]
            RowLayout {
                id:option
                required property var modelData
                ColumnLayout {
                    Layout.fillWidth:true
                    Ink {text:option.modelData[1];font.bold:true}
                    Ink {text:option.modelData[2];Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;color:view.host.muted}
                }
                Tap {
                    active:!!view.tuning[option.modelData[0]];enabled:!view.host.busy
                    text:active?view.host.t("On"):view.host.t("Off")
                    Accessible.name:option.modelData[1]
                    onClicked:view.host.act(["tuning",option.modelData[0],active?"off":"on"])
                }
            }
        }
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("Comparison votes")+"  ·  "+(view.host.personal.votes||0);font.bold:true}
                Ink {
                    Layout.fillWidth:true;color:view.host.personal.error?view.host.warn:view.host.muted;size:11;wrapMode:Text.Wrap
                    text:view.host.personal.error||view.host.t("Only the task and model identifiers are saved with a vote. Manage saved prompts in Playground.")
                }
            }
            Tap {
                text:view.host.t("Reset votes")
                enabled:!view.host.busy && !!view.host.personal.votes
                onClicked:view.host.confirm(view.host.t("Reset comparison votes?"),
                    view.host.t("Forget all model preferences learned from votes. Favorites, task defaults, prompts and benchmarks stay in place."),
                    view.host.t("Reset votes"),["reset-votes"],true)
            }
        }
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
        Rectangle {Layout.fillWidth:true;implicitHeight:1;color:view.host.track}
        Ink {text:view.host.t("Context & acceleration");font.bold:true;size:15}
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("Context window");font.bold:true}
                Ink {text:view.host.t("Maximum context tokens for llama.cpp sessions, clamped automatically to available RAM.");Layout.fillWidth:true;color:view.host.muted;size:11;wrapMode:Text.Wrap}
            }
            Selector {
                Layout.preferredWidth:view.host.s(110)
                model:["4096","8192","16384","32768"]
                currentIndex:[4096,8192,16384,32768].indexOf(view.tuning.context||4096)
                enabled:!view.host.busy
                onActivated:index=>view.host.act(["tuning","context",String([4096,8192,16384,32768][index])])
            }
        }
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("KV cache format");font.bold:true}
                Ink {text:view.host.t("Quantized KV cache lowers memory pressure at long context lengths.");Layout.fillWidth:true;color:view.host.muted;size:11;wrapMode:Text.Wrap}
            }
            Selector {
                Layout.preferredWidth:view.host.s(110)
                model:["f16","q8_0","q4_0"]
                currentIndex:["f16","q8_0","q4_0"].indexOf(view.tuning.kvCache||"f16")
                enabled:!view.host.busy
                onActivated:index=>view.host.act(["tuning","kvCache",["f16","q8_0","q4_0"][index]])
            }
        }
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("Speculative draft decoding");font.bold:true}
                Ink {text:view.host.t("Pair a smaller matching GGUF from the same model family when available.");Layout.fillWidth:true;color:view.host.muted;size:11;wrapMode:Text.Wrap}
            }
            Tap {
                active:!!view.tuning.speculative;text:view.tuning.speculative?view.host.t("On"):view.host.t("Off")
                enabled:!view.host.busy
                onClicked:view.host.act(["tuning","speculative",view.tuning.speculative?"off":"on"])
            }
        }
        RowLayout {
            ColumnLayout {
                Layout.fillWidth:true
                Ink {text:view.host.t("Smart complexity routing");font.bold:true}
                Ink {text:view.host.t("Classify prompt complexity locally and pick fast NPU/small models for summaries or strong models for code and reasoning.");Layout.fillWidth:true;color:view.host.muted;size:11;wrapMode:Text.Wrap}
            }
            Tap {
                active:!!view.tuning.smartRouting;text:view.tuning.smartRouting?view.host.t("On"):view.host.t("Off")
                enabled:!view.host.busy
                onClicked:view.host.act(["tuning","smartRouting",view.tuning.smartRouting?"off":"on"])
            }
        }
    }
}
