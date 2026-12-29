pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as C

Rectangle {
    id:root
    required property var shell
    required property string patch
    color:shell.surface
    radius:shell.s(7)
    border.color:shell.track
    clip:true
    ListView {
        id:lines
        anchors.fill:parent
        anchors.margins:root.shell.s(5)
        clip:true
        boundsBehavior:Flickable.StopAtBounds
        model:root.patch.split("\n")
        onModelChanged:positionViewAtBeginning()
        C.ScrollBar.vertical:C.ScrollBar {}
        delegate:Rectangle {
            id:line
            required property int index
            required property string modelData
            readonly property bool added:index>1 && modelData.startsWith("+")
            readonly property bool removed:index>1 && modelData.startsWith("-")
            readonly property bool header:index<2 || modelData.startsWith("@@")
            readonly property color ink:added?root.shell.accent:removed?root.shell.warn:header?root.shell.muted:root.shell.fg
            width:lines.width-root.shell.s(9)
            height:Math.max(root.shell.s(18),source.implicitHeight+root.shell.s(3))
            color:added||removed?Qt.rgba(ink.r,ink.g,ink.b,.13):"transparent"
            Ink {
                id:source
                text:line.modelData
                size:12
                color:line.ink
                anchors.verticalCenter:parent.verticalCenter
                x:root.shell.s(6);width:parent.width-2*x
                wrapMode:Text.Wrap
                elide:Text.ElideNone
            }
        }
    }
}
