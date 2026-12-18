import QtQuick
import Quickshell
import qs.Ui

BarWidget {
    id: root
    moduleName: "io.github.xxtj1xx.model-scout"
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight

    BarIconButton {
        id: button
        anchors.fill: parent
        bar: root.bar
        text: "󰭎"
        tooltipText: "Model Scout"
        onPressed: Quickshell.execDetached(["omarchy-shell", "shell", "toggle", root.moduleName])
    }
}
