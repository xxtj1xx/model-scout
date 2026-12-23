pragma Singleton
import QtQuick
QtObject {
    readonly property var font: ({family:"monospace"})
    function space(n) { return Math.round(n) }
}
