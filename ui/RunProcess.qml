pragma ComponentBehavior: Bound
import QtQuick
import Quickshell.Io

Process {
    id:worker
    required property var host
    property string operation:"run"
    property string payload:""
    property bool cancelled:false
    property bool received:false
    property string status:""
    signal delta(string piece)
    signal resultReady(var data)
    signal finished(bool success)
    command:host.helper.concat([operation])
    function begin(request) {
        if (running) return
        status=host.t("Checking local devices…")
        cancelled=false
        received=false
        stdinEnabled=true
        payload=JSON.stringify(request)
        running=true
    }
    function stop() {
        if (running) {
            cancelled=true
            status=host.t("Stopping…")
            worker.signal(15)
        }
    }
    onStarted:{write(payload);payload="";stdinEnabled=false}
    stdout:SplitParser {
        onRead:line=>{
            const data=JSON.parse(line)
            if (data.delta) worker.delta(data.delta)
            else if (data.result) {
                worker.received=true
                worker.resultReady(data.result)
                worker.status=""
            } else worker.status=data.error || data.progress || ""
        }
    }
    onExited:code=>{
        payload=""
        if (cancelled) status=host.t("Stopped")
        else if (code || (!received && !status)) status=host.t("Local worker exited unexpectedly")
        finished(received && !cancelled && !code)
    }
}
