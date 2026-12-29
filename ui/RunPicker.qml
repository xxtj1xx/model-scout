pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id:picker
    required property var host
    property string caption:""
    property string key:""
    property string device:"Auto"
    property string goal:"balanced"
    property bool benchmark:false
    property bool allDevices:false
    property bool autoAllowed:true
    property bool textOnly:false
    readonly property var kinds:benchmark ? ["text","vision","npu"] :
        ["speech","transcribe","vision","npu"].includes(goal)?[goal]:
        (textOnly || goal!=="balanced")?["text","vision","npu"]:["text","vision","npu","speech","transcribe"]
    readonly property var candidates:host.models.filter(m=>m.complete && m.routes.length && kinds.includes(m.kind))
    readonly property var names:candidates.map(m=>m.title+(m.quant?" · "+m.quant:"")+"  /  "+m.source)
    readonly property var item:candidates.find(m=>m.key===key)||null
    readonly property var suggestion:host.board.picks?.[device]?.[goal]||null
    readonly property var chosen:item||(!key?host.modelFor(suggestion?.key):null)
    readonly property var choices:["Auto"].concat(item?item.routes.map(r=>r.device):host.devices.slice(1))
    readonly property var routes:chosen?.routes.filter(r=>device==="Auto"||r.device===device)||[]
    readonly property bool valid:!!chosen && routes.some(r=>!r.blocked && (goal!=="fastest" || r.measured?.tps))
    readonly property string effectiveDevice:device!=="Auto"?device:!item?suggestion?.device||"":
        routes.filter(r=>!r.blocked).length===1?routes.find(r=>!r.blocked).device:"Auto"
    readonly property string note:!chosen?host.t("No compatible local model"):!valid?routes[0]?.blocked || host.t("Unavailable"):
        item?host.kindLabel(item.kind)+"  ·  "+host.amount(item.size)+"  ·  "+host.routeLabel(item):
        chosen.title+"  ·  "+suggestion.device
    function select(k,d="Auto") {
        key=k||""
        device=choices.includes(d)?d:"Auto"
    }
    spacing:host.s(7)
    RowLayout {
        spacing:picker.host.s(6)
        Ink {visible:!!picker.caption;text:picker.caption;color:picker.host.accent;font.bold:true}
        Selector {
            Layout.fillWidth:true
            Layout.minimumWidth:0
            model:picker.autoAllowed?[picker.host.t("Choose automatically")].concat(picker.names):picker.names
            currentIndex:picker.candidates.findIndex(m=>m.key===picker.key)+(picker.autoAllowed?1:0)
            onActivated:index=>{
                const entry=picker.candidates[index-(picker.autoAllowed?1:0)]
                picker.select(entry?.key||"")
            }
        }
        Selector {
            Layout.preferredWidth:picker.host.s(88)
            model:picker.choices
            enabled:!picker.allDevices
            displayText:picker.allDevices?picker.host.t("All"):currentText
            currentIndex:Math.max(0,picker.choices.indexOf(picker.device))
            onActivated:index=>picker.device=picker.choices[index]
        }
    }
    Ink {
        Layout.fillWidth:true;size:11;elide:Text.ElideMiddle
        color:picker.valid?picker.host.muted:picker.host.warn
        text:picker.note
    }
}
