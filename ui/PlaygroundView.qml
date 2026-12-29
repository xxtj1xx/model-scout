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
    property bool blind:false
    property bool swapped:false
    property string picked:""
    property bool concealed:false
    property bool rated:false
    property var pair:[]
    property string voteGoal:""
    readonly property bool eligible:compare && !!pickerA.chosen && !!pickerB.chosen &&
        pickerA.chosen.key!==pickerB.chosen.key && !!host.board.voteGoals?.includes(task)
    readonly property bool canVote:!busy && !rated && comparable
    readonly property bool comparable:compare && !!first.result?.signature &&
        !!second.result?.signature && first.result.key!==second.result.key &&
        !!host.board.voteGoals?.includes(voteGoal)
    readonly property bool busy:worker.running || chaining || pair.length>0
    readonly property var tasks:["balanced","coding","reasoning","summarize","battery","private","fastest","vision","speech","transcribe"]
    readonly property bool speech:["speech","transcribe"].includes(pickerA.chosen?.kind)
    readonly property bool canCompare:!speech && (!image.visible || !image.text || pickerB.chosen?.kind==="vision")
    readonly property bool different:pickerA.chosen?.key!==pickerB.chosen?.key ||
        (pickerA.effectiveDevice!=="Auto" && pickerB.effectiveDevice!=="Auto" && pickerA.effectiveDevice!==pickerB.effectiveDevice)
    spacing:host.s(host.shortView?8:12)
    function reset() {
        concealed=false;rated=false;pair=[];voteGoal="";swapped=false;picked=""
        first.result=null;second.result=null
        first.status="";second.status=""
        first.partial="";second.partial=""
    }
    function applyTemplate(text) {
        if (busy) return
        reset()
        prompt.text=text
        Qt.callLater(()=>prompt.forceActiveFocus())
    }
    function vote(index) {
        if (!canVote || host.busy) return
        const a=first.result,b=second.result
        const winner=index===0?a:b,other=index===0?b:a
        picked=index===0?"A":"B"
        rated=true;concealed=false
        host.act(["vote",voteGoal,winner.key,winner.signature,other.key,other.signature])
    }
    function selectModel(key,d,goal) {
        compare=false;blind=false
        task=tasks.includes(goal)?goal:"balanced"
        pickerA.select(key,d)
        reset()
        prompt.clear();image.clear()
    }
    function submit(slot) {
        current=slot
        if (slot===0) {
            const file=image.visible?image.text.trim():""
            voteGoal=file?"vision":task
            const request=picker=>({key:compare?picker.chosen?.key:picker.key,device:picker.device,goal:voteGoal,text:prompt.text.trim(),image:file})
            const entries=[request(pickerA)]
            if (compare) entries.push(request(pickerB))
            concealed=blind && eligible
            swapped=concealed && Math.random()<.5
            if (swapped) entries.reverse()
            pair=entries
        }
        worker.begin(pair[slot])
    }
    RunProcess {
        id:worker
        host:view.host
        onDelta:piece=>{
            const target=view.current===0?first:second
            if (!view.concealed) target.partial+=piece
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
            if (view.compare && view.current===0 && !cancelled && success) {
                view.chaining=true
                Qt.callLater(()=>{
                    if (view.chaining) view.submit(1)
                    view.chaining=false
                })
            } else {
                view.pair=[]
                if (!success || !view.comparable) view.concealed=false
                if (success) view.host.rescan()
            }
        }
    }
    RowLayout {
        Ink {id:heading;visible:!view.host.narrow;text:view.host.t("Local playground");size:17;font.bold:true}
        Tap {
            text:view.host.t("Prompts");enabled:!view.busy && !view.concealed
            onClicked:view.host.openTemplates(prompt.text)
        }
        Item {Layout.fillWidth:true}
        Selector {
            model:view.tasks.map(k=>view.host.goalLabels[view.host.goals.indexOf(k)])
            currentIndex:view.tasks.indexOf(view.task)
            enabled:!view.busy && !view.concealed
            onActivated:index=>{
                view.task=view.tasks[index]
                view.compare=false;view.blind=false;pickerA.select("");image.clear();view.reset()
            }
        }
        Tap {
            text:(view.compare?"☑ ":"☐ ")+view.host.t("Compare")
            enabled:!view.busy && !view.speech && !view.concealed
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
        Tap {
            visible:view.compare
            text:(view.blind && view.eligible?"☑ ":"☐ ")+view.host.t("Blind")
            enabled:!view.busy && view.eligible && !view.concealed
            active:view.blind && view.eligible
            onClicked:{view.blind=!view.blind;view.reset()}
        }
        Tap {text:view.host.t("Clear");enabled:!view.busy;onClicked:{prompt.clear();image.clear();view.reset()}}
    }
    Ink {
        Layout.fillWidth:true;visible:view.concealed
        text:view.busy?view.host.t("Blind comparison · both answers will appear together"):
            view.host.t("Blind comparison · pick a winner or reveal without voting.")
        color:view.host.accent
    }
    RowLayout {
        visible:!view.concealed
        layoutDirection:view.swapped?Qt.RightToLeft:Qt.LeftToRight
        enabled:!view.busy
        spacing:view.host.s(14)
        RunPicker {
            id:pickerA
            host:view.host;goal:view.task;caption:view.compare?(view.swapped?"B":"A"):""
            textOnly:view.compare
            Layout.fillWidth:true;Layout.minimumWidth:0;Layout.preferredWidth:1
            onKeyChanged:if (!view.busy) {
                if (view.speech) view.compare=false
                image.clear()
                if (first && second) view.reset()
            }
        }
        RunPicker {
            id:pickerB
            visible:view.compare;autoAllowed:false;textOnly:true
            host:view.host;goal:view.task;caption:view.swapped?"A":"B"
            onKeyChanged:if (!view.busy && first && second) view.reset()
            Layout.fillWidth:true;Layout.minimumWidth:0;Layout.preferredWidth:1
        }
    }
    Field {
        id:image
        Layout.fillWidth:true
        visible:pickerA.chosen?.kind==="vision" && !view.speech && !view.concealed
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
                readOnly:view.busy || view.concealed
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
            text:view.concealed?view.host.t("Model names and timing are hidden."):
                view.compare && !view.different?view.host.t("Choose different models or select two devices explicitly."):
                view.compare && !view.canCompare?view.host.t("Both models must support images."):
                view.compare && view.blind && view.eligible?view.host.t("Random order · both answers appear together."):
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
            enabled:view.busy || (!view.concealed && !!prompt.text.trim() && prompt.text.length<=3000 && pickerA.valid &&
                    (!view.compare || (pickerB.valid && view.different && view.canCompare)) && !view.host.benchmarking && !view.host.testing && !view.host.busy)
            onClicked:{
                if (view.chaining && !worker.running) {
                    view.chaining=false;view.concealed=false;view.pair=[]
                } else if (view.busy) worker.stop()
                else {view.reset();view.submit(0)}
            }
        }
    }
    RowLayout {
        spacing:view.host.s(14)
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        Response {
            id:first;host:view.host
            concealed:view.concealed;waiting:view.concealed && view.busy
            caption:view.compare?"A":view.host.t("Response")
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.preferredWidth:1
        }
        Response {
            id:second;host:view.host
            concealed:view.concealed;waiting:view.concealed && view.busy
            visible:view.compare;caption:"B"
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.preferredWidth:1
        }
    }
    RowLayout {
        visible:view.canVote || view.rated
        Ink {
            Layout.fillWidth:true;size:11;color:view.host.muted;wrapMode:Text.WordWrap
            text:view.rated ? view.host.t("Your pick")+"  ·  "+view.picked+"   /   "+view.host.t("Reset votes in Hardware."):
                view.host.t("Your vote guides future picks for this task. Only model IDs and the task are saved.")
        }
        Tap {visible:view.concealed;compact:true;text:view.host.t("Reveal");onClicked:view.concealed=false}
        Tap {visible:view.canVote;enabled:!view.host.busy;text:view.host.t("Prefer A");active:true;onClicked:view.vote(0)}
        Tap {visible:view.canVote;enabled:!view.host.busy;text:view.host.t("Prefer B");active:true;onClicked:view.vote(1)}
    }
}
