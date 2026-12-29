pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    property int section:0
    property string key:""
    property string action:""
    property var plan:null
    property var request:null
    property string message:""
    readonly property bool busy:worker.running
    readonly property bool canStart:!busy && !host.busy && !host.testing && !host.benchmarking && !host.activeJobs.length
    readonly property bool checking:["scan","import-plan","move-plan"].includes(action)
    readonly property var models:host.models.filter(m=>m.managed && m.complete)
    readonly property var chosen:models.find(m=>m.key===key)||null
    readonly property var sections:[host.t("Import GGUF"),host.t("Move model"),host.t("Duplicates")]
    spacing:host.s(10)
    function clear() {plan=null;message="";request=null}
    function choose(id) {
        clear()
        section=id?1:0
        key=id
        target.clear()
    }
    function attach(paths) {
        clear();section=0
        const files=paths.slice().sort((a,b)=>Number(/mmproj/i.test(a))-Number(/mmproj/i.test(b)))
        source.text=files[0];projector.text=files[1]||""
    }
    function run(req) {
        if (!canStart) return
        clear()
        action=req.action
        request=req
        worker.begin(req)
    }
    function apply() {
        if (!plan || !request)return
        const next=Object.assign({},request,{action:["import","move","optimize"][section],token:plan.token})
        run(next)
    }
    RunProcess {
        id:worker;host:view.host;operation:"storage"
        onResultReady:data=>{
            if (view.checking) {
                view.plan=data
                Qt.callLater(()=>{scroll.contentY=0})
            } else {
                view.message=data.message+(data.released?" · "+view.host.amount(data.released):"")
                view.host.notify(view.message)
                view.host.rescan()
                view.host.load(view.host.scope,false,"cache")
                if (data.key && view.visible) view.host.showLibrary(data.key)
            }
        }
        onFinished:success=>{
            if(!success) {
                view.message=status
                if (!view.checking) view.host.rescan()
            }
        }
    }
    RowLayout {
        Tap {text:"←  "+view.host.t("Library");subtle:true;onClicked:view.host.page=1}
        Ink {text:view.host.t("Manage storage");size:17;font.bold:true;Layout.fillWidth:true}
        Ink {text:view.host.amount(view.host.hw.disk)+" "+view.host.t("disk free");color:view.host.muted;size:11}
        Tap {text:view.host.t("Recovery");compact:true;onClicked:view.host.storage()}
    }
    RowLayout {
        enabled:!view.busy
        Repeater {
            model:view.sections
            Tap {
                required property string modelData
                required property int index
                text:modelData;active:view.section===index
                onClicked:{view.clear();view.section=index}
            }
        }
        Item {Layout.fillWidth:true}
    }
    Flickable {
        id:scroll
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        clip:true;contentHeight:body.implicitHeight;boundsBehavior:Flickable.StopAtBounds
        C.ScrollBar.vertical:C.ScrollBar {}
        ColumnLayout {
            id:body
            width:scroll.width-view.host.s(12);spacing:view.host.s(12)
            ColumnLayout {
                visible:view.section===0 && !view.plan
                enabled:!view.busy
                Ink {
                    Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                    text:view.host.t("Drop a GGUF here or paste a path. Scout finds its other shards and checks for existing weights before making a verified copy. Your original stays in place.")
                }
                Field {id:source;Layout.fillWidth:true;maximumLength:4096;placeholderText:view.host.t("Path to chat weights or first shard")}
                Field {id:projector;Layout.fillWidth:true;maximumLength:4096;placeholderText:view.host.t("Optional matching vision projector · mmproj GGUF")}
            }
            ColumnLayout {
                visible:view.section===1 && !view.plan
                enabled:!view.busy
                Ink {
                    Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                    text:view.host.t("Select a complete Scout model and a folder on a mounted drive. The original is removed only after the copy passes verification. Leave the folder empty to move back.")
                }
                Selector {
                    Layout.fillWidth:true
                    model:view.models.map(m=>m.title+" · "+m.quant+" · "+view.host.amount(m.size))
                    currentIndex:view.models.findIndex(m=>m.key===view.key)
                    displayText:view.chosen?currentText:view.host.t("Select a managed model")
                    onActivated:index=>view.key=view.models[index].key
                }
                Ink {Layout.fillWidth:true;visible:!!view.chosen;elide:Text.ElideMiddle;text:view.chosen?.location||"";color:view.host.muted}
                Field {id:target;Layout.fillWidth:true;maximumLength:4096;placeholderText:view.host.t("Destination folder · empty for original location")}
            }
            Ink {
                visible:view.section===2
                Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                text:view.host.t("Hash matching file sizes across libraries. Already shared files are skipped. Only verified duplicates in different Scout models on the same drive can share storage. External libraries stay read-only.")
            }
            Ink {
                visible:!view.canStart && !view.busy
                Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.warn
                text:view.host.t("Finish active jobs before changing storage.")
            }
            Tap {
                visible:!view.plan && !view.busy
                enabled:view.canStart && (view.section===0?!!source.text.trim():view.section===1?!!view.chosen:true)
                solid:true
                text:[view.host.t("Review import"),view.host.t("Review move"),view.host.t("Find duplicates")][view.section]
                onClicked:view.run(view.section===0?{action:"import-plan",source:source.text.trim(),projector:projector.text.trim()}:
                    view.section===1?{action:"move-plan",key:view.key,destination:target.text.trim()}:{action:"scan"})
            }
            Rectangle {
                visible:!!view.plan
                Layout.fillWidth:true;color:view.host.highlight;radius:view.host.s(9)
                implicitHeight:details.implicitHeight+view.host.s(28)
                ColumnLayout {
                    id:details
                    anchors.verticalCenter:parent.verticalCenter;x:view.host.s(14);width:parent.width-x*2
                    Ink {
                        Layout.fillWidth:true;wrapMode:Text.Wrap;font.bold:true;size:15
                        text:view.section===2?(view.plan?.groups?.length||0)+" "+view.host.t("duplicate groups")+
                             "  ·  "+view.host.amount(view.plan?.savings)+" "+view.host.t("can be shared"):
                             (view.plan?.title||"")+"  ·  "+view.host.amount(view.plan?.bytes)
                    }
                    Ink {
                        Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                        text:view.section===1?view.host.t("Move to")+"   "+(view.plan?.target||""):
                            view.section===0?(view.plan?.count||0)+" "+view.host.t("files · keep originals"):
                            view.host.t("Optimization replaces redundant managed copies with hard links. Each model keeps its own library entry.")
                    }
                    RowLayout {
                        Tap {text:view.host.t("Back");onClicked:view.clear()}
                        Tap {
                            text:[view.host.t("Import"),view.host.t("Move and verify"),view.host.t("Optimize storage")][view.section]
                            solid:true;visible:view.section!==2 || !!view.plan?.savings;enabled:view.canStart
                            onClicked:view.apply()
                        }
                    }
                }
            }
            Repeater {
                model:view.plan?.groups||[]
                ColumnLayout {
                    id:group
                    required property var modelData
                    Ink {text:view.host.amount(group.modelData.bytes)+"  /  "+view.host.amount(group.modelData.savings)+" "+view.host.t("can be shared");font.bold:true}
                    Ink {Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;text:group.modelData.names.join("\n");size:11;color:view.host.muted}
                }
            }
        }
    }
    RowLayout {
        visible:view.busy || !!view.message
        Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;text:view.busy?worker.status:view.message;color:view.busy?view.host.accent:view.host.fg}
        Tap {visible:view.busy && view.checking;text:view.host.t("Stop");onClicked:worker.stop()}
    }
}
