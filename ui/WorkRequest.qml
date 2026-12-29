pragma ComponentBehavior: Bound
import QtQuick

RunProcess {
    id: request
    required property var hub
    property var done: null
    property bool quiet: false
    host: hub.host
    function send(payload, callback=null, silent=false) {
        if (running) return false
        quiet=silent
        done=callback
        if (!silent) hub.note=""
        begin(payload)
        return true
    }
    onResultReady: data=>{
        if (!quiet && data.message) hub.note=data.message
        if (done) done(data)
    }
    onFinished: success=>{
        if (!success && !quiet) hub.note=status
        done=null
    }
}
