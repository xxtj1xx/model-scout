pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var hub
    required property var job
    readonly property var shell:hub.host
    readonly property var segments:job?.outputs||[]
    readonly property var results:segments.filter(s=>[s.label,s.text].join(" ").toLowerCase().includes(filterBox.text.trim().toLowerCase()))
    readonly property var selected:results[choices.currentIndex]
    spacing:shell.s(7)
    WorkRequest {id:player;operation:"work-queue";hub:view.hub}
    onVisibleChanged:if (!visible && player.running) player.stop()
    RowLayout {
        Field {
            id:filterBox
            Layout.fillWidth:true;Layout.minimumWidth:0
            maximumLength:250;placeholderText:view.shell.t("Search transcript or timestamp")
            onTextChanged:choices.currentIndex=0
        }
        Ink {size:11;color:view.shell.muted;text:view.results.length+" / "+view.segments.length}
        Tap {
            visible:player.running || !!view.selected?.linked
            text:player.running?view.shell.t("Stop"):view.shell.t("Play segment")
            compact:true
            onClicked:{
                if (player.running) player.stop()
                else player.send({action:"play",id:view.job.id,index:view.selected.index})
            }
        }
    }
    ListView {
        id:choices
        Layout.preferredHeight:view.shell.s(100)
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        currentIndex:0;clip:true;model:view.results;spacing:view.shell.s(3)
        C.ScrollBar.vertical:C.ScrollBar {}
        delegate:Tap {
            required property var modelData
            required property int index
            width:choices.width-view.shell.s(10)
            text:modelData.label+"   "+(modelData.text||view.shell.t("No speech detected"))
            compact:true;active:index===choices.currentIndex
            onClicked:choices.currentIndex=index
        }
    }
    Ink {
        visible:!view.results.length;Layout.fillWidth:true;wrapMode:Text.Wrap
        text:view.job?.error||view.job?.reason||view.job?.progress||view.shell.t("No matching segments.")
    }
    WorkInput {
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        readOnly:true;visible:!!view.selected;shell:view.shell
        text:view.selected?[view.selected.label,view.selected.text].join("\n"):""
    }
    RowLayout {
        visible:!!view.selected
        ProjectChoice {hub:view.hub;Layout.fillWidth:true;Layout.minimumWidth:0}
        Tap {
            text:view.shell.t("Use as task");solid:true
            enabled:!!view.selected?.text && !!view.hub.projectId
            onClicked:view.hub.startTask(view.selected.label+" "+view.selected.text)
        }
    }
}
