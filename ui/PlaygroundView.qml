pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    property bool compare:false
    property string task:"balanced"
    property int current:0
    property bool chaining:false
    readonly property bool busy:worker.running || chaining
    readonly property var tasks:["balanced","coding","reasoning","summarize","battery","private","fastest","vision","speech","transcribe"]
    readonly property bool speech:["speech","transcribe"].includes(pickerA.chosen?.kind)
    readonly property bool canCompare:!speech && (!image.visible || !image.text || pickerB.chosen?.kind==="vision")
    readonly property bool different:pickerA.chosen?.key!==pickerB.chosen?.key || pickerA.effectiveDevice!==pickerB.effectiveDevice
    spacing:host.s(12)
    function reset() {
        first.result=null;second.result=null
        first.status="";second.status=""
        first.partial="";second.partial=""
    }
    function selectModel(key,d,goal) {
        compare=false
        task=tasks.includes(goal)?goal:"balanced"
        pickerA.select(key,d)
        reset()
        prompt.clear();image.clear()
    }
    function submit(slot) {
        current=slot
        const picker=slot?pickerB:pickerA
        const file=image.visible?image.text.trim():""
        worker.begin({key:picker.key,device:picker.device,goal:file?"vision":task,text:prompt.text.trim(),image:file})
    }
    RunProcess {
        id:worker
        host:view.host
        onDelta:piece=>{
            const target=view.current===0?first:second
            target.partial+=piece
        }
        onResultReady:data=>{
            if (view.current===0) first.result=data
            else second.result=data
        }
        onStatusChanged:{
            if (view.current===0) first.status=status
            else second.status=status
        }
        onFinished:success=>{
            if (view.compare && view.current===0 && !cancelled) {
                view.chaining=true
                Qt.callLater(()=>{view.submit(1);view.chaining=false})
            } else if (success) view.host.rescan()
        }
    }
    RowLayout {
        Ink {id:heading;text:view.host.t("Local playground");size:17;font.bold:true}
        Item {Layout.fillWidth:true}
        Selector {
            model:view.tasks.map(k=>view.host.goalLabels[view.host.goals.indexOf(k)])
            currentIndex:view.tasks.indexOf(view.task)
            enabled:!view.busy
            onActivated:index=>{
                view.task=view.tasks[index]
                view.compare=false;pickerA.select("");image.clear();view.reset()
            }
        }
        Tap {
            text:(view.compare?"☑ ":"☐ ")+view.host.t("Compare")
            enabled:!view.busy && !view.speech
            active:view.compare
            onClicked:{
                view.compare=!view.compare
                if (view.compare) {
                    const other=pickerB.candidates.find(m=>m.key!==pickerA.chosen?.key && view.host.usable(m))
                    pickerB.select(other?.key||pickerA.chosen?.key||"")
                }
                view.reset()
            }
        }
        Tap {text:view.host.t("Clear");enabled:!view.busy;onClicked:{prompt.clear();image.clear();view.reset()}}
    }
    RowLayout {
        enabled:!view.busy
        spacing:view.host.s(14)
        RunPicker {
            id:pickerA
            host:view.host;goal:view.task;caption:view.compare?"A":""
            textOnly:view.compare
            Layout.fillWidth:true;Layout.minimumWidth:0;Layout.preferredWidth:1
            onKeyChanged:if (!view.busy) {
                if (view.speech) view.compare=false
                image.clear()
            }
        }
        RunPicker {
            id:pickerB
            visible:view.compare;autoAllowed:false;textOnly:true
            host:view.host;goal:view.task;caption:"B"
            Layout.fillWidth:true;Layout.minimumWidth:0;Layout.preferredWidth:1
        }
    }
    Field {
        id:image
        Layout.fillWidth:true
        visible:pickerA.chosen?.kind==="vision" && !view.speech
        enabled:!view.busy
        placeholderText:view.host.t("Optional local image path · PNG or JPEG up to 8 MiB")
    }
    Rectangle {
        Layout.fillWidth:true
        implicitHeight:view.host.s(view.host.shortView?78:114)
        radius:view.host.s(8)
        border.color:prompt.activeFocus?view.host.accent:view.host.track
        color:view.host.surface
        C.ScrollView {
            anchors.fill:parent;anchors.margins:view.host.s(10)
            clip:true
            C.TextArea {
                id:prompt
                readOnly:view.busy
                selectByMouse:true
                wrapMode:TextEdit.Wrap
                textFormat:TextEdit.PlainText
                font.family:heading.font.family
                font.pixelSize:view.host.s(13)
                color:view.host.fg
                placeholderTextColor:view.host.muted
                placeholderText:pickerA.chosen?.kind==="transcribe"?(pickerA.chosen?.npu?view.host.t("Local WAV, MP3, FLAC or OGG · up to 5 minutes on NPU"):
                        view.host.t("Local audio path · WAV, MP3, FLAC or OGG")):
                    pickerA.chosen?.kind==="speech"?view.host.t("Text to save as a WAV in Music…"):
                    view.task==="summarize"?view.host.t("Paste text for a three-bullet summary…"):view.host.t("Write a prompt. Ctrl+Enter to run locally.")
                background:null
                Keys.onPressed:event=>{
                    if (event.key===Qt.Key_Return && (event.modifiers&Qt.ControlModifier)) {
                        event.accepted=true
                        if (submitButton.enabled && !view.busy) submitButton.clicked()
                    }
                }
            }
        }
    }
    RowLayout {
        Ink {
            Layout.fillWidth:true;size:11
            color:view.host.muted
            text:view.compare && !view.different?view.host.t("Choose different models or devices."):
                view.compare && !view.canCompare?view.host.t("Both models must support images."):
                view.compare?view.host.t("Runs A then B to avoid memory contention."):
                view.busy?worker.status:view.host.t("Single prompt · local only · no saved chat history")
        }
        Ink {
            visible:!!prompt.text
            text:prompt.text.length+"/3000"
            size:11;color:prompt.text.length>3000?view.host.warn:view.host.muted
        }
        Tap {
            id:submitButton
            solid:true
            text:view.busy?view.host.t("Stop"):view.compare?view.host.t("Run both"):
                pickerA.chosen?.kind==="speech"?view.host.t("Save WAV"):
                pickerA.chosen?.kind==="transcribe"?view.host.t("Transcribe"):
                pickerA.chosen?.kind==="npu"?view.host.t("Ask NPU"):view.host.t("Run prompt")
            enabled:view.busy || (!!prompt.text.trim() && prompt.text.length<=3000 && pickerA.valid &&
                    (!view.compare || (pickerB.valid && view.different && view.canCompare)) && !view.host.benchmarking)
            onClicked:{
                if (view.busy) worker.stop()
                else {view.reset();view.submit(0)}
            }
        }
    }
    RowLayout {
        spacing:view.host.s(14)
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        Response {
            id:first;host:view.host
            caption:view.compare?"A":view.host.t("Response")
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.preferredWidth:1
        }
        Response {
            id:second;host:view.host
            visible:view.compare;caption:"B"
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.preferredWidth:1
        }
    }
}
