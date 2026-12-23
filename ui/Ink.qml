pragma ComponentBehavior: Bound
import QtQuick
import qs.Commons as Commons

Text {
    readonly property var typeface: Commons.Style.font
    readonly property var popupColors: Commons.Color.popups
    property int size: 12
    textFormat: Text.PlainText
    color: popupColors.text
    font.family: typeface.family
    font.pixelSize: Commons.Style.space(size)
    verticalAlignment: Text.AlignVCenter
    elide: Text.ElideRight
}
