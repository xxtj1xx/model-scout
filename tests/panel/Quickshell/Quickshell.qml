pragma Singleton
import QtQuick
QtObject {
    property var last: []
    function env(name) { return "/test" }
    function execDetached(args) { last = args }
}
