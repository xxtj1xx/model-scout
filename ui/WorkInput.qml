pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as C

C.ScrollView {
    id:box
    required property var shell
    property alias text:editor.text
    property alias hint:editor.placeholderText
    property alias readOnly:editor.readOnly
    property alias cursorPosition:editor.cursorPosition
    property bool wrap:true
    function focusEditor() {editor.forceActiveFocus()}
    function copyAll() {editor.selectAll();editor.copy();editor.deselect()}
    clip:true
    implicitHeight:shell.s(100)
    contentWidth:wrap?availableWidth:Math.max(availableWidth,editor.contentWidth+shell.s(20))
    background:Rectangle {
        color:box.shell.surface;radius:box.shell.s(6)
        border.color:editor.activeFocus?box.shell.accent:box.shell.track
    }
    C.TextArea {
        id:editor
        textFormat:TextEdit.PlainText
        wrapMode:box.wrap?TextEdit.Wrap:TextEdit.NoWrap
        color:box.shell.fg;placeholderTextColor:box.shell.muted
        font.family:style.font.family;font.pixelSize:box.shell.s(12)
        selectByMouse:true
        background:null
        padding:box.shell.s(9)
        Ink {id:style;visible:false}
    }
}
