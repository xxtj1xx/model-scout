pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as C
import qs.Commons as Commons

C.TextField {
    readonly property var typeface: Commons.Style.font
    readonly property var popupColors: Commons.Color.popups
    id: field
    color: popupColors.text
    font.family: typeface.family
    font.pixelSize: Commons.Style.space(12)
    implicitHeight: Commons.Style.space(34)
    leftPadding: Commons.Style.space(11)
    rightPadding: leftPadding
    placeholderTextColor: Qt.rgba(color.r,color.g,color.b,.65)
    selectByMouse:true
    maximumLength: 1024
    background: Rectangle {
        color: Qt.rgba(field.color.r,field.color.g,field.color.b,.055)
        radius: Commons.Style.space(6)
        border.width: 1
        border.color: field.activeFocus ? Commons.Color.accent : Qt.rgba(field.color.r,field.color.g,field.color.b,.16)
    }
}
