pragma ComponentBehavior: Bound
import QtQuick
import qs.Commons as Commons

Rectangle {
    readonly property var popupColors: Commons.Color.popups
    id: meter
    property real fraction: 0
    property color tint: Commons.Color.accent
    implicitHeight: Commons.Style.space(5)
    radius: height/2
    readonly property color base: popupColors.text
    color: Qt.rgba(base.r,base.g,base.b,.12)
    Rectangle {
        height: parent.height
        width: parent.width*Math.max(0,Math.min(1,meter.fraction))
        radius: height/2
        color: meter.fraction>1 ? Commons.Color.warning : meter.tint
    }
}
