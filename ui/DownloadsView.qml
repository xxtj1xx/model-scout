pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    spacing:host.s(12)
    readonly property var waiting:host.jobs.filter(j=>j.state==="queued").map(j=>j.id)
    function eta(n) {
        if (!n) return ""
        if (n<60) return n+" s"
        if (n<3600) return Math.ceil(n/60)+" min"
        return Math.floor(n/3600)+" h "+Math.round(n%3600/60)+" min"
    }
    RowLayout {
        Ink {text:view.host.t("Downloads");font.bold:true;size:17}
        Ink {text:view.host.activeJobs.length+" "+view.host.t("active or queued");color:view.host.muted}
        Item {Layout.fillWidth:true}
        Ink {text:view.host.amount(view.host.hw.disk)+" "+view.host.t("available");color:view.host.muted}
        Tap {text:view.host.t("Storage");onClicked:view.host.storage()}
    }
    Ink {
        Layout.fillWidth:true;color:view.host.muted;size:11
        wrapMode:Text.Wrap
        text:view.host.t("Files download one at a time. Pause keeps partial data. Closing the panel leaves active transfers running.")
    }
    ListView {
        id:list
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        clip:true;spacing:view.host.s(8)
        model:view.host.jobs
        C.ScrollBar.vertical:C.ScrollBar {}
        delegate:Rectangle {
            id:job
            required property var modelData
            readonly property string phase:modelData.state
            readonly property bool active:["queued","checking","downloading"].includes(phase)
            readonly property bool paused:["interrupted","paused","error"].includes(phase)
            readonly property bool done:["cancelled","complete"].includes(phase)
            width:list.width-view.host.s(12);height:body.implicitHeight+view.host.s(30)
            color:view.host.surface;radius:view.host.s(8)
            ColumnLayout {
                id:body
                width:parent.width-view.host.s(32);anchors.centerIn:parent;spacing:view.host.s(9)
                RowLayout {
                    Ink {
                        Layout.fillWidth:true;font.bold:true
                        text:job.modelData.title;elide:Text.ElideMiddle;size:13
                    }
                    Ink {
                        text:view.host.t(job.phase).toUpperCase();size:10
                        color:job.phase==="error"?view.host.warn:view.host.accent
                    }
                    Ink {text:Math.floor(job.modelData.done/Math.max(1,job.modelData.total)*100)+"%";color:view.host.muted}
                }
                Meter { Layout.fillWidth:true;fraction:job.modelData.done/Math.max(1,job.modelData.total) }
                RowLayout {
                    Ink {
                        Layout.fillWidth:true;color:view.host.muted;size:11
                        text:view.host.amount(job.modelData.done)+" / "+view.host.amount(job.modelData.total)+
                             (job.modelData.speed?"   "+view.host.amount(job.modelData.speed)+"/s":"")+
                             (job.modelData.eta?"   ~"+view.eta(job.modelData.eta):"")
                    }
                    Tap {
                        visible:job.phase==="queued" && view.waiting.length>1
                        enabled:!view.host.busy && view.waiting.indexOf(job.modelData.id)>0
                        text:"↑";compact:true
                        Accessible.name:view.host.t("Move earlier")
                        onClicked:view.host.act(["control",job.modelData.id,"earlier"])
                    }
                    Tap {
                        visible:job.phase==="queued" && view.waiting.length>1
                        enabled:!view.host.busy && view.waiting.indexOf(job.modelData.id)<view.waiting.length-1
                        text:"↓";compact:true
                        Accessible.name:view.host.t("Move later")
                        onClicked:view.host.act(["control",job.modelData.id,"later"])
                    }
                    Tap {
                        visible:job.phase==="complete"
                        text:view.host.t("Library");compact:true
                        onClicked:view.host.showLibrary(job.modelData.modelKey||'')
                    }
                    Tap {
                        visible:job.active || job.paused
                        text:job.active?view.host.t("Pause"):view.host.t("Resume")
                        active:job.paused;compact:true
                        enabled:!view.host.busy && (job.active || view.host.online)
                        onClicked:view.host.act(["control",job.modelData.id,job.active?"pause":"resume"])
                    }
                    Tap {
                        visible:job.active || job.paused || job.done
                        text:job.done?view.host.t("Clear"):view.host.t("Cancel")
                        compact:true;enabled:!view.host.busy
                        onClicked:{
                            if (job.done) view.host.act(["control",job.modelData.id,"clear"])
                            else view.host.confirm(view.host.t("Cancel transfer?"),job.modelData.title+"\n"+
                                view.host.t("Discard unfinished data for this job. Installed models stay in place."),
                                view.host.t("Cancel transfer"),["control",job.modelData.id,"cancel"],true)
                        }
                    }
                }
                Ink {
                    visible:job.phase!=="downloading"
                    Layout.fillWidth:true;wrapMode:Text.Wrap
                    text:job.modelData.message;color:job.phase==="error"?view.host.warn:view.host.muted;size:11
                }
            }
        }
        ColumnLayout {
            visible:!list.count;anchors.centerIn:parent;spacing:view.host.s(12)
            Ink {text:view.host.t("No transfers yet");font.bold:true;size:16;Layout.alignment:Qt.AlignHCenter}
            Tap {text:view.host.t("Discover models");active:true;Layout.alignment:Qt.AlignHCenter;onClicked:view.host.page=0}
        }
    }
}
