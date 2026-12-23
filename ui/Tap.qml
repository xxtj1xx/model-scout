pragma ComponentBehavior: Bound
import QtQuick
import qs.Commons as Commons

Rectangle {
    readonly property var popupColors: Commons.Color.popups
    id: button
    property alias text: caption.text
    property bool active: false
    property bool solid: false
    property bool danger: false
    property bool subtle: false
    property bool compact: false
    property color primary: danger ? Commons.Color.warning : Commons.Color.accent
    readonly property color fg: popupColors.text
    readonly property color bg: popupColors.background
    signal clicked()
    implicitWidth: caption.implicitWidth+Commons.Style.space(compact?16:23)
    implicitHeight: Commons.Style.space(compact?27:32)
    radius: Commons.Style.space(6)
    color: solid ? primary : active ? Qt.tint(bg,Qt.rgba(primary.r,primary.g,primary.b,0.18))
         : hit.containsMouse && enabled ? Qt.tint(bg,Qt.rgba(fg.r,fg.g,fg.b,0.11))
         : subtle ? "transparent" : Qt.tint(bg,Qt.rgba(fg.r,fg.g,fg.b,0.055))
    border.width: activeFocus || active || (!solid && !subtle) ? 1 : 0
    border.color: active || activeFocus ? primary : Qt.rgba(fg.r,fg.g,fg.b,.13)
    opacity: enabled ? 1 : .43
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: text
    Accessible.onPressAction: if (enabled) clicked()
    Keys.onReturnPressed: if (enabled) clicked()
    Keys.onSpacePressed: if (enabled) clicked()
    Ink {
        id: caption
        anchors.centerIn: parent
        width: Math.min(implicitWidth, Math.max(0,parent.width-Commons.Style.space(8)))
        font.bold: button.active || button.solid
        color: button.solid ? (button.primary.hslLightness>.53 ? "#121521" : "#ffffff") :
               button.danger || button.active ? button.primary : button.fg
        size: button.compact ? 11 : 12
    }
    MouseArea {
        id: hit
        anchors.fill:parent
        hoverEnabled:true
        cursorShape:Qt.PointingHandCursor
        onClicked:button.clicked()
    }
}
