pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

RowLayout {
    id:modes
    required property var host
    spacing:host.s(4)
    Repeater {
        model:["Eco","Balanced","Performance"]
        Tap {
            required property string modelData
            text:modes.host.t(modelData)
            compact:modes.host.narrow
            active:modes.host.mode===modelData
            enabled:!modes.host.busy && modes.host.started
            onClicked:if (!active) modes.host.act(["tuning","mode",modelData])
        }
    }
}
