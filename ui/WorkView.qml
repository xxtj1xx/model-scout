pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

RowLayout {
    id:view
    required property var host
    property int section:0
    property string note:""
    property string projectId:""
    property var projects:[]
    property string reviewId:""
    property var handoff:null
    onVisibleChanged:if (!visible) handoff=null
    property var replayRequest:null
    function compareFix(project,id) {
        if (trials.busy) {
            note=host.t("Finish the active comparison first.")
            return
        }
        replayRequest={project,id}
        open(5)
    }
    property string taskText:""
    property var taskSetup:null
    function useTrial(row) {
        if (reviewView.busy || reviewView.unsaved) {
            note=host.t("Save your current task in Review before starting another.")
            return
        }
        taskSetup={modelKey:row.key,engine:row.engine,requestedDevice:row.device}
        startTask("")
    }
    function startTask(text) {
        taskText=text.slice(0,2200)
        reviewId=""
        reviewView.show(null)
        open(4)
    }
    readonly property var project:projects.find(p=>p.id===projectId)||null
    function setProjects(items,chosen="") {
        const previous=chosen||projectId
        projects=items
        projectId=items.some(p=>p.id===previous)?previous:(items[0]?.id||"")
    }
    function getProjects() {
        projectLoader.send({action:"list"},data=>setProjects(data.projects),true)
    }
    WorkRequest {id:projectLoader;hub:view;operation:"projects"}
    readonly property bool compact:host.narrow || host.shortView
    readonly property var models:host.models.filter(m=>m.complete && ["text","vision","npu"].includes(m.kind))
    readonly property var names:[
        host.t("Runtime"),
        host.t("Calibration"),
        host.t("Queue"),
        host.t("Projects"),
        host.t("Review"),
        host.t("Compare"),
        host.t("Flows")
    ]
    function open(index) {
        note=""
        handoff=null
        section=index
    }
    function formatDate(seconds) {
        return seconds?Qt.formatDateTime(new Date(seconds*1000),"MMM d  hh:mm"):""
    }
    spacing:host.s(compact?10:18)
    Rectangle {
        Layout.preferredWidth:view.host.s(view.compact?112:149)
        Layout.fillHeight:true
        radius:view.host.s(9)
        color:view.host.surface
        ColumnLayout {
            anchors.fill:parent
            anchors.margins:view.host.s(6)
            spacing:view.host.s(3)
            Ink {
                Layout.fillWidth:true
                Layout.leftMargin:view.host.s(7)
                Layout.topMargin:view.host.s(6)
                Layout.bottomMargin:view.host.s(6)
                font.bold:true;size:12;color:view.host.muted;text:view.host.t("Workbench")
            }
            ListView {
                id:rail
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                clip:true;spacing:view.host.s(4)
                model:view.names;currentIndex:view.section
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:Tap {
                    required property int index
                    required property string modelData
                    text:modelData;width:rail.width
                    compact:view.compact;active:index===view.section;subtle:!active
                    onClicked:view.open(index)
                }
            }
        }
    }
    ColumnLayout {
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumWidth:0
        spacing:view.host.s(8)
        StackLayout {
            id:stack
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;Layout.minimumWidth:0
            currentIndex:view.handoff?7:view.section
            clip:true
            RuntimeView {id:runtime;hub:view;Layout.minimumHeight:0}
            TuneView {id:tune;hub:view;Layout.minimumHeight:0}
            QueueView {id:jobsView;hub:view;Layout.minimumHeight:0}
            ProjectsView {id:projectsView;hub:view;Layout.minimumHeight:0}
            ReviewView {id:reviewView;hub:view;Layout.minimumHeight:0}
            TrialsView {id:trials;hub:view;Layout.minimumHeight:0}
            FlowView {id:flows;hub:view;Layout.minimumHeight:0}
            ColumnLayout {
                id:summary
                Layout.minimumHeight:0
                property bool includeTitle:false
                property bool copied:false
                onVisibleChanged:{includeTitle=false;copied=false}
                RowLayout {
                    Ink {Layout.fillWidth:true;font.bold:true;size:17;text:view.host.t("Task handoff")}
                    Tap {
                        compact:true;active:summary.includeTitle
                        text:view.host.t("Include title")
                        onClicked:{summary.includeTitle=!summary.includeTitle;summary.copied=false}
                    }
                    Tap {compact:true;text:view.host.t("Back to review");onClicked:view.handoff=null}
                }
                Ink {
                    Layout.fillWidth:true;size:11;color:view.host.muted;wrapMode:Text.Wrap
                    text:view.host.t("Based on the saved review. Check filenames and details before copying.")
                }
                WorkInput {
                    id:handoffText
                    shell:view.host;readOnly:true
                    Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                    text:view.handoff?((summary.includeTitle?view.handoff.title+"\n\n":"")+view.handoff.summary):""
                }
                Tap {
                    Layout.alignment:Qt.AlignRight;solid:true
                    text:summary.copied?view.host.t("Copied"):view.host.t("Copy handoff")
                    onClicked:{handoffText.copyAll();summary.copied=true}
                }
            }
        }
        Ink {
            Layout.fillWidth:true
            visible:!!view.note;size:12;color:view.host.accent
            text:view.note;wrapMode:Text.Wrap;maximumLineCount:3
        }
    }
}
