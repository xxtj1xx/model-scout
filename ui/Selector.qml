pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as C
import qs.Commons as Commons

C.ComboBox {
    readonly property var popupColors: Commons.Color.popups
    id: box
    readonly property color fg: popupColors.text
    readonly property color bg: popupColors.background
    implicitHeight: Commons.Style.space(32)
    implicitWidth: Commons.Style.space(165)
    leftPadding: Commons.Style.space(11)
    rightPadding: Commons.Style.space(27)
    opacity: enabled ? 1 : .55
    contentItem: Ink { text:box.displayText; elide:Text.ElideMiddle }
    indicator: Ink {
        x:box.width-width-Commons.Style.space(10)
        anchors.verticalCenter:parent.verticalCenter
        text:"▾"
        color:Commons.Color.accent
    }
    background: Rectangle {
        radius: Commons.Style.space(6)
        color: Qt.rgba(box.fg.r,box.fg.g,box.fg.b,.06)
        border.color: box.activeFocus || box.popup.visible ? Commons.Color.accent : Qt.rgba(box.fg.r,box.fg.g,box.fg.b,.16)
    }
    delegate: C.ItemDelegate {
        required property int index
        required property var modelData
        id: option
        width:ListView.view.width
        height:Commons.Style.space(34)
        highlighted: box.highlightedIndex===index
        contentItem: Ink {
            text:String(option.modelData)
            elide:Text.ElideMiddle
            font.bold: box.currentIndex===option.index
        }
        background:Rectangle {
            radius:Commons.Style.space(4)
            color:option.highlighted || option.hovered ? Qt.rgba(box.fg.r,box.fg.g,box.fg.b,.14) : "transparent"
        }
    }
    popup: C.Popup {
        // Popups live outside the panel, so match its scale in a small tile.
        onAboutToShow: scale=box.mapToItem(null,1,0).x-box.mapToItem(null,0,0).x
        transformOrigin: C.Popup.TopLeft
        y: box.height+3
        width:box.width
        implicitHeight: Math.min(Commons.Style.space(305),list.contentHeight+padding*2)
        padding:Commons.Style.space(4)
        margins:Commons.Style.space(10)
        contentItem:ListView {
            id:list
            clip:true
            model:box.popup.visible ? box.delegateModel : null
            currentIndex:box.highlightedIndex
            boundsBehavior:Flickable.StopAtBounds
            C.ScrollBar.vertical:C.ScrollBar {}
        }
        background:Rectangle {
            radius:Commons.Style.space(7)
            color:box.bg
            border.color:Commons.Color.accent
        }
    }
}
