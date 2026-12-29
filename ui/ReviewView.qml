pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id:view
    required property var hub
    readonly property var shell: hub.host
    readonly property string pid: hub.projectId
    property var reviews: []
    property var checks: ["Python tests"]
    property var review: null
    property var selected: []
    property var chosenPaths: []
    property var sourceFiles: []
    property bool choosing: false
    property bool report: false
    readonly property bool writing: composing && !choosing && !report
    property string file: ""
    readonly property bool planned:review?.status==="planned"
    readonly property bool composing:!review || planned
    readonly property bool direct:engine.currentIndex===1
    readonly property string device:["Auto","CPU","CPU","GPU","NPU"][engine.currentIndex]||"Auto"
    readonly property bool busy:request.running || mic.running
    readonly property bool unsaved:composing && (planned?changed:!!goal.text.trim())
    readonly property var candidates:hub.models.filter(m=>(!direct || m.format==="GGUF") &&
        m.routes.some(r=>device==="Auto" || device===r.device))
    readonly property string selectedKey:candidates[base.currentIndex-1]?.key||""
    readonly property bool changed:planned && (goal.text!==review.goal || selectedKey!==review.modelKey ||
                                     device!==(review.requestedDevice || (review.engine==="direct"?"CPU":"Auto")) ||
                                     JSON.stringify(chosenPaths)!==JSON.stringify(review.paths) ||
                                     direct!==(review.engine==="direct") || !!review.stale)
    property bool diffOnly:false
    property bool deleting:false
    property bool finishing:false
    property bool confirming: false
    readonly property bool applied: review?.status === "applied"
    readonly property bool editable: ["draft","passed","failed","blocked","skipped"].includes(review?.status)
    readonly property bool canApply: review?.status === "passed" && suite.currentText===review.test?.check &&
        JSON.stringify(selected.slice().sort()) === JSON.stringify(review.selected)
    readonly property var edit: review?.edits?.[file] || null
    spacing: shell.s(7)
    function selectSetup(record) {
        engine.currentIndex=record.engine==="direct"?1:Math.max(0,["Auto","","CPU","GPU","NPU"].indexOf(record.requestedDevice))
        base.currentIndex=candidates.findIndex(m=>m.key===record.modelKey)+1
        if (record.modelKey && !base.currentIndex) hub.note=shell.t("Saved model unavailable. Choose another model.")
    }
    function show(record) {
        choosing=false
        report=false
        confirming=false
        finishing=false
        deleting=false
        review=record
        chosenPaths=planned?record.paths.slice():[]
        if (record?.status==="planned") {
            goal.text=record.goal
            selectSetup(record)
        }
        if (record?.test || record?.preferredCheck) suite.currentIndex=Math.max(0,checks.indexOf(record.test?.check||record.preferredCheck))
        if (!record) {goal.text="";engine.currentIndex=0;base.currentIndex=0}
        file=record?.paths[0] || ""
        selected=record ? (record.selected.length ? record.selected : record.paths) : []
    }
    function again() {
        const previous=review
        show(null)
        goal.text=previous.goal || previous.title
        chosenPaths=previous.requestedPaths?.slice() || previous.paths.slice()
        selectSetup(previous)
        Qt.callLater(()=>goal.focusEditor())
    }
    function send(action, key="") {
        const project=pid
        const payload={action,project,id:action==="list" ? hub.reviewId || review?.id : key || review?.id,goal:goal.text,
                       model:selectedKey,engine:direct?"direct":"standard",generation:review?.generation,planVersion:review?.planVersion,
                       paths:chosenPaths,device:device,
                       check:suite.currentText,selected,confirmed:confirming||finishing,approval:review?.approval}
        confirming=false
        request.send(payload,data=>{
            if (project!==pid) return
            if (action==="handoff") {
                if (visible) hub.handoff=data
                return
            }
            if (action==="files") {
                sourceFiles=data.paths
                chosenPaths=chosenPaths.filter(f=>data.paths.includes(f))
                choosing=true
                return
            }
            if (action==="queue") {
                if (visible) hub.open(2)
                shell.refreshOnOpen=true
                return
            }
            hub.reviewId=""
            if (action!=="list") shell.refreshOnOpen=true
            if (data.checks) {
                checks=data.checks
                suite.currentIndex=Math.max(0,checks.indexOf(data.preferredCheck))
            }
            reviews=data.reviews
            const pending=hub.taskText
            show(data.review || null)
            if (action==="baseline") report=true
            if (action==="list" && hub.taskSetup && !review) {
                selectSetup(hub.taskSetup)
                hub.taskSetup=null
                Qt.callLater(()=>goal.focusEditor())
            }
            if (action==="list" && pending) {
                hub.taskText=""
                goal.text=pending
                Qt.callLater(()=>goal.focusEditor())
            }
        })
    }
    function refresh() {
        show(null)
        reviews=[]
        if (visible && pid) send("list")
    }
    onPidChanged: {goal.text=""; refresh()}
    onVisibleChanged: {
        finishing=false
        deleting=false
        confirming=false
        if (!visible && mic.running) mic.stop()
        if (visible) Qt.callLater(()=>{
            if (visible && pid && !request.running && (hub.reviewId || hub.taskText || (!review && !goal.text) || (review && !changed))) send("list")
        })
    }
    WorkRequest {id:mic;hub:view.hub;operation:"voice"}
    WorkRequest {id:request;hub:view.hub;operation:"review"}
    RowLayout {
        visible:!view.choosing && !view.report
        enabled: !request.running && !mic.running
        ProjectChoice {hub:view.hub;Layout.fillWidth:true;Layout.minimumWidth:0}
        Selector {
            Layout.fillWidth:true;Layout.minimumWidth:0
            model:[view.shell.t("New proposal"),...view.reviews.map(r=>r.status+" · "+r.title)]
            currentIndex:view.reviews.findIndex(r=>r.id===view.review?.id)+1
            onActivated:i=>{if (i) view.send("show",view.reviews[i-1].id); else view.show(null)}
        }
        Tap {
            visible:!!view.review && !view.deleting && !view.confirming && !view.finishing
            text:view.shell.t("Handoff");compact:true
            onClicked:view.send("handoff")
        }
    }
    RowLayout {
        visible:!view.choosing && !view.report
        Ink {
            Layout.fillWidth:true;elide:Text.ElideMiddle;textFormat:Text.PlainText;size:11
            text:view.pid?["Pi  /scout-status "+view.pid,view.review?.model,view.review?.device].filter(Boolean).join(" · "):view.shell.t("Add a project in Projects to start")
        }
        Tap {
            visible:!view.pid
            text:view.shell.t("Add project");compact:true
            onClicked:view.hub.open(3)
        }
        Tap {
            visible:!view.composing && !view.confirming && !view.deleting && !view.finishing
            text:view.shell.t("Run again");compact:true;enabled:!request.running
            onClicked:view.again()
        }
        Tap {
            visible:!!view.review && (view.editable || view.planned || view.review.status==="undone") && !view.confirming
            compact:true;danger:view.deleting;enabled:!request.running
            text:view.deleting?view.shell.t("Confirm discard"):view.shell.t("Discard")
            onClicked:{if (view.deleting) view.send("discard");else view.deleting=true}
        }
        Tap {
            visible:view.applied && !view.confirming && !view.finishing
            compact:true;enabled:!request.running
            text:view.shell.t("Compare this fix")
            onClicked:view.hub.compareFix(view.pid,view.review.id)
        }
        Tap {
            visible:view.applied && !view.confirming
            compact:true;danger:view.finishing;enabled:!request.running
            text:view.finishing?view.shell.t("Delete undo copy"):view.shell.t("Finish")
            onClicked:{if (view.finishing) view.send("finish");else view.finishing=true}
        }
        Tap {visible:view.finishing;compact:true;text:view.shell.t("Cancel");onClicked:view.finishing=false}
        Tap {visible:view.deleting;compact:true;text:view.shell.t("Cancel");onClicked:view.deleting=false}
    }
    ReviewSources {
        visible:view.choosing
        Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumHeight:0
        shell:view.shell;files:view.sourceFiles;chosen:view.chosenPaths
        onChange:paths=>view.chosenPaths=paths
        onClose:view.choosing=false
    }
    ColumnLayout {
        visible:view.report
        Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumHeight:0
        RowLayout {
            Ink {Layout.fillWidth:true;font.bold:true;text:view.shell.t("Original files")+" · "+(view.review?.original?.outcome||"")}
            Tap {compact:true;text:view.shell.t("Back to task");onClicked:view.report=false}
        }
        WorkInput {
            shell:view.shell;readOnly:true
            text:view.review?.original?.output||""
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        }
        Ink {
            Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.shell.muted;size:11
            text:view.shell.t("Only text you add to the goal goes to the model. Scout will run a new baseline before applying changes.")
        }
        Tap {
            visible:view.review?.original?.outcome==="failed"
            enabled:goal.text.length<2100
            compact:true;text:view.shell.t("Append failure to goal")
            onClicked:{
                const label="\n\n"+view.review.original.check+"\n"
                goal.text+=label+view.review.original.output.slice(-Math.min(1200,2200-goal.text.length-label.length))
                view.report=false
                goal.cursorPosition=goal.text.length
            }
        }
    }
    RowLayout {
        visible:view.writing
        Tap {
            text:view.shell.t("Files")+" · "+(view.chosenPaths.length||view.shell.t("Auto"))
            compact:true;enabled:!request.running && !mic.running && !!view.pid
            onClicked:view.send("files")
        }
        Ink {
            Layout.fillWidth:true;size:11;color:view.shell.muted
            text:mic.running?mic.status:view.shell.t("Type a goal or use your Superwhisper shortcut.")
        }
        Tap {
            text:mic.running?view.shell.t("Stop"):view.shell.t("Local dictation")
            enabled:!request.running;compact:true
            onClicked:{
                if (mic.running) {mic.stop();return}
                const pid=view.pid
                mic.send({action:"vad-listen",seconds:30,device:"Auto"},data=>{
                    if (view.visible && !mic.cancelled && view.pid===pid && view.composing && data.text) {
                        goal.text=[goal.text.trim(),data.text.trim()].filter(Boolean).join(" ")
                        goal.cursorPosition=goal.text.length
                        Qt.callLater(()=>goal.focusEditor())
                    }
                })
            }
        }
    }
    WorkInput {
        id:goal
        visible:view.writing
        enabled:!request.running && !mic.running
        shell:view.shell
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        hint:view.shell.t("Describe a fix. Scout will use indexed project files to draft changes locally.")
    }
    WorkInput {
        visible:view.writing && view.planned && !!view.review.preview && !view.changed
        readOnly:true;shell:view.shell
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        text:view.planned?view.review.preview:""
    }
    Ink {
        visible:view.writing && view.changed
        Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.shell.warn
        text:view.shell.t("Refresh the saved task to review the new inputs.")
    }
    RowLayout {
        visible:view.writing
        enabled:!request.running
        Selector {
            id:engine
            model:[view.shell.t("Local runtime"),view.shell.t("Direct CPU"),"CPU","GPU","NPU"]
            Layout.preferredWidth:view.shell.s(147)
            onActivated:base.currentIndex=0
        }
        Selector {
            id:base
            Layout.fillWidth:true;Layout.minimumWidth:0
            model:[view.direct?view.shell.t("Choose GGUF"):view.shell.t("Auto model"),...view.candidates.map(m=>m.title)]
        }
    }
    RowLayout {
        visible:view.writing && view.planned && !view.changed
        enabled:!request.running && !mic.running
        Selector {
            model:view.checks;Layout.fillWidth:true;Layout.minimumWidth:0
            currentIndex:suite.currentIndex
            onActivated:i=>suite.currentIndex=i
        }
        Tap {text:view.shell.t("Check original");compact:true;onClicked:view.send("baseline")}
        Tap {
            visible:!!view.review?.original
            text:view.shell.t("Report")+" · "+(view.review?.original?.outcome||"")
            compact:true;onClicked:view.report=true
        }
    }
    RowLayout {
        visible:view.writing
        enabled:!request.running && !mic.running && !!view.pid && !!goal.text.trim()
        Tap {
            solid:!view.planned || view.changed
            text:view.planned?view.shell.t("Refresh task"):view.shell.t("Save & preview")
            onClicked:view.send("plan")
        }
        Tap {
            visible:view.planned
            text:view.shell.t("Queue draft")
            enabled:!view.changed && (!view.direct || !!view.selectedKey)
            onClicked:view.send("queue")
        }
        Item {Layout.fillWidth:true}
        Tap {
            solid:true
            visible:view.planned
            text:view.shell.t("Draft changes")
            enabled:!view.changed && (!view.direct || !!view.selectedKey)
            onClicked:view.send("draft")
        }
    }
    RowLayout {
        visible:!view.composing
        enabled:!request.running
        Selector {
            Layout.fillWidth:true;Layout.minimumWidth:0
            model:view.review?.paths || []
            currentIndex:model.indexOf(view.file)
            onActivated:i=>view.file=model[i]
        }
        Tap {
            text:view.diffOnly?view.shell.t("Both files"):view.shell.t("Diff")
            onClicked:view.diffOnly=!view.diffOnly
        }
        Tap {
            visible:view.editable
            active:view.selected.includes(view.file)
            text:(active?view.shell.t("Included"):view.shell.t("Excluded"))+" · "+view.selected.length
            onClicked:{
                view.confirming=false
                view.selected=active?view.selected.filter(p=>p!==view.file):[...view.selected,view.file]
            }
        }
    }
    RowLayout {
        visible:!view.composing && !view.diffOnly
        Layout.fillHeight:true
        Repeater {
            model:["before","after"]
            ColumnLayout {
                required property string modelData
                Layout.fillWidth:true;Layout.preferredWidth:1;Layout.minimumWidth:0
                Ink {text:parent.modelData==="before"?view.shell.t("Original"):view.shell.t("Proposed")}
                WorkInput {
                    shell:view.shell;readOnly:true
                    Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumWidth:0
                    text:view.edit?.[parent.modelData] || ""
                }
            }
        }
    }
    ReviewDiff {
        visible:!view.composing && view.diffOnly
        Layout.fillWidth:true;Layout.fillHeight:true
        shell:view.shell;patch:view.review?.changes?.[view.file]||""
    }
    WorkInput {
        visible:!view.choosing && !view.report && (!!view.review?.test || view.confirming || view.finishing || !!view.review?.notice)
        shell:view.shell;readOnly:true
        Layout.fillWidth:true;Layout.preferredHeight:view.shell.s(90)
        text:view.finishing?view.shell.t("Keep the project changes and permanently delete this review and its undo copy."):
            view.confirming ? (view.applied?view.shell.t("Undo changes in"):view.shell.t("Write changes to"))+"\n"+view.selected.join("\n") :
            [view.review?.notice,view.review?.baseline?"Original · "+view.review.baseline.outcome+"\n"+view.review.baseline.output:"",
            view.review?.test ? view.review.test.check+" · "+view.review.status+"\n"+view.review.test.output : ""].filter(Boolean).join("\n")
    }
    RowLayout {
        visible:!view.composing
        enabled:!request.running
        Selector {id:suite;onActivated:view.confirming=false;visible:view.editable && !view.confirming;model:view.checks;Layout.fillWidth:true}
        Tap {
            visible:view.editable && !view.confirming
            enabled:view.selected.length>0
            text:view.shell.t("Run check")
            onClicked:view.send("check")
        }
        Tap {
            visible:(view.canApply || view.applied) && !view.finishing && !view.deleting
            danger:view.confirming
            text:(view.confirming?view.shell.t("Confirm")+" ":"")+(view.applied?view.shell.t("Undo"):view.shell.t("Apply"))+" · "+view.selected.length
            onClicked:{
                if (view.confirming) view.send(view.applied?"undo":"apply")
                else view.confirming=true
            }
        }
        Tap {visible:view.confirming;text:view.shell.t("Cancel");onClicked:view.confirming=false}
    }
    RowLayout {
        visible:request.running
        Ink {Layout.fillWidth:true;text:request.status}
        Tap {visible:view.composing;compact:true;text:view.shell.t("Stop");onClicked:request.stop()}
    }
}
