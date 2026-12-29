pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:picker
    required property var shell
    required property var files
    required property var chosen
    signal change(var paths)
    signal close()
    spacing:shell.s(7)
    RowLayout {
        Ink {
            Layout.fillWidth:true
            text:picker.shell.t("Source files")+" · "+picker.chosen.length+" / 8"
            font.bold:true
        }
        Tap {
            compact:true
            text:picker.shell.t("Auto search")
            active:!picker.chosen.length
            onClicked:picker.change([])
        }
        Tap {
            compact:true;solid:true
            text:picker.shell.t("Done")
            onClicked:picker.close()
        }
    }
    Ink {
        Layout.fillWidth:true;wrapMode:Text.Wrap;color:picker.shell.muted;size:11
        text:picker.chosen.length ? picker.shell.t("Scout will show the beginning of each selected file before drafting.")
                                 : picker.shell.t("Auto search selects relevant excerpts using your goal. Pick files to restrict the search.")
    }
    Field {
        id:filter
        Layout.fillWidth:true
        maximumLength:240
        placeholderText:picker.shell.t("Filter by folder or filename")
    }
    ListView {
        id:list
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        clip:true;spacing:picker.shell.s(4)
        C.ScrollBar.vertical:C.ScrollBar {}
        model:picker.files.filter(f=>f.toLowerCase().includes(filter.text.trim().toLowerCase()))
        delegate:Tap {
            required property string modelData
            width:list.width-picker.shell.s(10)
            compact:true
            active:picker.chosen.includes(modelData)
            enabled:active || picker.chosen.length<8
            text:(active?"✓  ":"+  ")+modelData
            onClicked:picker.change(active?picker.chosen.filter(f=>f!==modelData):[...picker.chosen,modelData])
        }
        Ink {
            visible:!list.count
            anchors.centerIn:parent
            color:picker.shell.muted
            text:picker.shell.t("No eligible files match.")
        }
    }
}
