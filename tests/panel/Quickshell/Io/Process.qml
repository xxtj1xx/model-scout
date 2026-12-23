import QtQuick
QtObject {
    property var command
    property bool running
    property QtObject stdout
    property bool stdinEnabled
    property string sent:""
    signal exited(int code)
    signal started()
    onRunningChanged:if (running) Qt.callLater(()=>started())
    function finish() { running=false;exited(0) }
    function write(s) {sent=s}
}
