pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

Rectangle {
    id:view
    required property var host
    readonly property var dataRow:host.review?.data||({})
    visible:!!host.review
    color:host.bg;radius:host.s(10)
    onVisibleChanged:if (visible) {list.positionViewAtBeginning();forceActiveFocus()}
    MouseArea {anchors.fill:parent}
    ColumnLayout {
        anchors.fill:parent;anchors.margins:view.host.s(view.host.shortView?16:24);spacing:view.host.s(view.host.shortView?9:14)
        RowLayout {
            Ink {text:view.host.review?.args[0]==="upgrade"?view.host.t("Install alongside current model?"):view.host.t("Review download");font.bold:true;size:17}
            Item {Layout.fillWidth:true}
            Tap {text:view.host.t("Back")+"  Esc";onClicked:view.host.review=null}
        }
        Ink {
            text:view.dataRow.title||"";font.bold:true;Layout.fillWidth:true;size:15
            elide:Text.ElideMiddle
        }
        Ink {
            Layout.fillWidth:true;elide:Text.ElideMiddle;size:11;color:view.host.muted
            text:[view.dataRow.source,view.dataRow.revision?.slice(0,10),view.dataRow.license].filter(Boolean).join("  ·  ")
        }
        RowLayout {
            spacing:view.host.s(10)
            Repeater {
                model:[
                    [view.host.t("Download"),view.dataRow.remaining],
                    [view.host.t("Reuse"),view.dataRow.reusable],
                    [view.host.t("Staged"),view.dataRow.partial],
                    [view.host.t("Local copies"),view.dataRow.copies]]
                Rectangle {
                    id:amount
                    required property int index
                    required property var modelData
                    Layout.fillWidth:true;Layout.minimumWidth:0;Layout.preferredWidth:1
                    implicitHeight:view.host.s(68)
                    radius:view.host.s(7)
                    color:index===0?view.host.highlight:view.host.surface
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:view.host.s(11)
                        Ink {text:amount.modelData[0];size:11;Layout.fillWidth:true;color:view.host.muted}
                        Ink {text:view.host.amount(amount.modelData[1]);color:amount.index===0?view.host.accent:view.host.fg;font.bold:true;size:15}
                    }
                }
            }
        }
        RowLayout {
            Ink {color:view.host.muted;text:(view.dataRow.files?.length||0)+"  ·  "+view.host.t("Files")}
            Item {Layout.fillWidth:true}
            Ink {text:view.host.t("Total size")+"  "+view.host.amount(view.dataRow.total);color:view.host.muted}
        }
        ListView {
            id:list
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
            model:view.dataRow.files||[]
            clip:true;spacing:view.host.s(4);boundsBehavior:Flickable.StopAtBounds
            C.ScrollBar.vertical:C.ScrollBar {}
            delegate:Rectangle {
                id:file
                required property var modelData
                width:list.width-view.host.s(10);height:view.host.s(38)
                color:view.host.surface;radius:view.host.s(5)
                RowLayout {
                    anchors.fill:parent;anchors.leftMargin:view.host.s(10);anchors.rightMargin:anchors.leftMargin
                    spacing:view.host.s(10)
                    Ink {Layout.fillWidth:true;text:file.modelData.name;elide:Text.ElideMiddle}
                    Ink {text:view.host.t(file.modelData.status);size:11;color:file.modelData.remaining?view.host.muted:view.host.accent}
                    Ink {text:view.host.amount(file.modelData.size);size:11}
                }
            }
        }
        Ink {
            Layout.fillWidth:true;wrapMode:Text.WordWrap
            text:view.host.t("Estimates use local sizes and known checksums. Scout verifies the actual files before reuse and reserves 1 GiB for new data.")
            size:11;color:view.host.muted
        }
        RowLayout {
            Ink {
                Layout.fillWidth:true;wrapMode:Text.WordWrap
                text:view.dataRow.match?view.host.t("Already in Library · no download needed"):view.dataRow.existing?view.host.t("Already in Downloads")+"  ·  "+view.dataRow.existing:
                    (view.dataRow.fits?"":view.host.t("Free more space")+"  ·  ")+view.host.amount(view.dataRow.required)+" "+view.host.t("needed")+"  /  "+view.host.amount(view.dataRow.free)+" "+view.host.t("free")
                color:view.dataRow.fits?view.host.fg:view.host.warn
            }
            Tap {
                solid:true
                enabled:!view.host.busy
                text:view.dataRow.match?view.host.t("Open Library"):view.dataRow.existing?view.host.t("Open Downloads"):!view.dataRow.fits?view.host.t("Storage"):!view.host.online?view.host.t("Offline settings"):view.host.t("Queue download")
                onClicked:{
                    const args=view.host.review.args
                    const data=view.dataRow
                    view.host.review=null
                    if (data.match) view.host.showLibrary(data.match)
                    else if (data.existing) view.host.page=5
                    else if (!data.fits) view.host.storage()
                    else if (!view.host.online) view.host.page=4
                    else view.host.act(args)
                }
            }
        }
    }
}
