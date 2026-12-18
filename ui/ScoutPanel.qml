pragma ComponentBehavior: Bound
import qs.Commons as Commons
import qs.Ui as Ui
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

Item {
    id: root
    property var shell: null
    property var manifest: null
    property bool opened: false
    readonly property string dir: Quickshell.env("HOME") + "/.config/omarchy/plugins/io.github.xxtj1xx.model-scout/"
    readonly property var helper: ["python", "-B", dir + "scout.py"]
    readonly property real gib: 1073741824
    property var hw: ({})
    property var lib: ({items:{}})
    property var db: ({rows:[]})
    readonly property var popupPalette: Commons.Color.popups
    readonly property var typeface: Commons.Style.font
    readonly property var theme: ({bg:popupPalette.background, fg:popupPalette.text,
                                   accent:Commons.Color.accent, warning:Commons.Color.warning,
                                   font:typeface.family})
    property color fg: theme.fg
    property color bg: theme.bg
    property color accent: theme.accent
    property color warn: Qt.tint(theme.warning, Qt.rgba(fg.r,fg.g,fg.b,0.38))
    property color muted: Qt.tint(bg, Qt.rgba(fg.r,fg.g,fg.b,0.72))
    property color track: Qt.tint(bg, Qt.rgba(fg.r,fg.g,fg.b,0.12))
    property int group: -1
    property bool fits: false
    property string scope: ""
    property var pending: null
    property string progress: ""
    property var choices: ({})
    property var expanded: null
    property bool libraryMode: false
    property var groups: ["Text / Coding", "Vision / Multimodal", "Image", "Music / Audio", "Speech"]
    property var verdicts: ["FITS NOW", "FITS IF YOU FREE RAM", "WON'T FIT"]
    function s(n) { return Commons.Style.space(n) }
    function gb(n) { return (n/gib).toLocaleString(Qt.locale(), 'f', 2) }
    function amount(n) {
        return n < gib/100 ? (n/1048576).toFixed(2)+" MiB" : gb(n)+" GiB"
    }
    function count(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",") }
    function costs(row,q) {
        if (q.device>0 && !hw.unified)
            return amount(q.host)+" RAM + "+amount(q.device)+" VRAM"
        if (row.recipe) return amount(q.host)+" peak · "+amount(q.device)+" GPU"
        return row.kv ? gb(q.size)+" + "+gb(row.kv)+" KV = "+amount(q.host) : amount(q.size)
    }
    readonly property var engines: ["chat","vision","sdcpp","acestep","speech"]
    function available(n) { return !!hw.runtimes?.includes(engines[n]) }
    function reason(row,q) { return q.blocked }
    function install(row,index) {
        act(["install",db.key,row.repo,row.sha,String(index),row.recipe])
    }
    function selected(row) {
        let idx = choices[row.repo]
        if (idx !== undefined && row.quants[idx] && (!fits || !reason(row,row.quants[idx]))) return idx
        let best = row.quants.findIndex(q => /Q4_K_M/i.test(q.label) && q.rank===0)
        if (fits && (best<0 || reason(row,row.quants[best]))) return Math.max(0,row.quants.findIndex(q=>!reason(row,q)))
        return best >= 0 ? best : 0
    }
    function open(payload) {
        search.text = ""
        opened = true
        library.running = true
        load("", false)
        Qt.callLater(() => search.forceActiveFocus())
    }
    function close() {
        opened = false
    }
    function dismiss() {
        if (shell) shell.hide("io.github.xxtj1xx.model-scout")
        else close()
    }
    function load(q, refresh, background=false) {
        if (catalog.running) {
            if (!background || !pending) pending = {query:q,refresh:refresh,background:background}
            return
        }
        expanded = null
        if (q !== scope) {
            db = {rows:[]}
            group = -1
            choices = {}
            scope = q
        }
        if (!background) libraryMode = false
        progress = "Connecting to Hugging Face…"
        catalog.command = helper.concat(["browse",q]).concat(refresh ? ["refresh"] : [])
        catalog.running = true
    }
    function act(args) {
        lib = {items:lib.items, busy:true, stopping:args[0]==="stop", message:"Working…"}
        Quickshell.execDetached(helper.concat(args))
    }
    readonly property var filteredRows: {
        let needle = search.text.trim().toLowerCase()
        if (libraryMode) return Object.keys(lib.items)
        return db.rows.filter(r => (group < 0 || r.group === group)
          && (!fits || (r.quants.some(q => !reason(r,q))))
          && (needle === scope.toLowerCase() || (r.repo+" "+(r.title||"")+" "+r.task+" "+r.license).toLowerCase().includes(needle)))
    }
    readonly property var results: {
        if (libraryMode || !db.picks || search.text.trim().toLowerCase()!==scope.toLowerCase()) return filteredRows
        let result = []
        for (let i=0;i<groups.length;i++) {
            if (group>=0 && i!==group) continue
            const members=filteredRows.filter(row=>row.group===i)
            if (scope && !members.length && group<0) continue
            result.push({group:i,card:true,pick:db.picks[i]})
            result.push(...members)
        }
        return result
    }
    Process {
        id: catalog
        stdout: SplitParser {
            onRead: line => {
                let data = JSON.parse(line)
                if (data.hardware) {
                    root.hw = data.hardware
                    root.progress = "Reading catalog…"
                } else if (data.rows) {
                    root.db = data
                    root.progress = data.stale && !data.retained ? "Refreshing…" : data.partial ? "Some metadata unavailable · refresh to retry" : ""
                } else root.progress = data.progress
            }
        }
        onExited: code => {
            if (code) root.progress = "Catalog unavailable"
            if (root.pending) {
                let next = root.pending
                root.pending = null
                Qt.callLater(() => { if (root.opened) root.load(next.query,next.refresh,next.background) })
            }
        }
    }
    Process {
        id: library
        command: root.helper.concat(["library"])
        stdout: SplitParser {
            onRead: line => {
                let wasBusy = root.lib.busy
                root.lib = JSON.parse(line)
                if (wasBusy && !root.lib.busy) root.load(root.scope,false,true)
            }
        }
    }
    Timer {
        id: poll
        interval: 1400
        repeat: true
        running: root.opened && !!root.lib.busy
        onTriggered: {
            library.running = true
        }
    }
    component Cell: Loader {
        required property var modelData
        required property int index
        property var row: modelData
        property bool heading: index===0 || root.results[index-1]?.group !== row.group
    }
    component Label: Text {
        textFormat: Text.PlainText
        color: root.fg
        font.family: root.theme.font
        font.pixelSize: root.s(12)
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
    }
    component Action: Rectangle {
        id: control
        property alias text: caption.text
        property bool active: false
        signal clicked()
        implicitHeight: root.s(27)
        implicitWidth: caption.implicitWidth + root.s(18)
        radius: root.s(4)
        color: touch.containsMouse && enabled ? root.track : active ? Qt.tint(root.bg, Qt.rgba(root.accent.r,root.accent.g,root.accent.b,0.32)) : "transparent"
        border.width: active || activeFocus ? 1 : 0
        border.color: root.accent
        opacity: enabled ? 1 : 0.45
        activeFocusOnTab: true
        Keys.onReturnPressed: clicked()
        Keys.onSpacePressed: clicked()
        Label { id: caption; anchors.centerIn: parent; font.bold: control.active }
        MouseArea {
            id: touch
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: control.clicked()
        }
    }
    component Meter: Rectangle {
        property real fraction
        implicitHeight: root.s(4)
        color: root.track
        radius: height/2
        Rectangle {
            height: parent.height
            width: parent.width * Math.max(0,Math.min(1,parent.fraction))
            radius: parent.radius
            color: parent.fraction > 1 ? root.warn : root.accent
        }
    }
    Ui.OverlayWindow {
        id: win
        shown: root.opened
        exclusionMode: ExclusionMode.Normal
        WlrLayershell.namespace: "io.github.xxtj1xx.model-scout"
        MouseArea { anchors.fill: parent; onClicked: root.dismiss() }
        Rectangle {
            id: card
            width: Math.min(parent.width-20,root.s(672))
            height: Math.min(parent.height-root.s(64),root.s(790))
            anchors.centerIn: parent
            color: root.bg
            border.color: root.accent
            border.width: 2
            focus: true
            Keys.onEscapePressed: { if (root.expanded) root.expanded=null; else root.dismiss() }
            MouseArea { anchors.fill: parent }
            ColumnLayout {
                anchors.fill: parent
                anchors.margins: root.s(20)
                spacing: root.s(9)
                RowLayout {
                    Label { text: "󱚣  Model Scout"; font.pixelSize: root.s(19); font.bold: true }
                    Label {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignRight
                        text: root.db.time ? (root.db.stale ? "STALE" : root.db.partial ? "Partial cache" : "Cached") + " · " + Qt.formatDateTime(new Date(root.db.time*1000),"MMM d, hh:mm") : "Hugging Face"
                        color: root.db.stale ? root.warn : root.muted
                    }
                    Action { text:"↻ Refresh"; enabled: !catalog.running; onClicked: root.load(root.scope,true) }
                    Action { text:"✕"; onClicked: root.dismiss() }
                }
                RowLayout {
                    Label {
                        Layout.fillWidth:true
                        text: root.hw.total ? root.gb(root.hw.free)+" GiB free / "+root.gb(root.hw.total)+" GiB RAM" : "Scanning memory…"
                        font.bold:true
                    }
                    Label { text: root.hw.total ? "Desktop reserve 4 GiB · budget "+root.gb(root.hw.total-4*root.gib)+" GiB" : ""; color:root.muted }
                }
                Meter { Layout.fillWidth:true; fraction: root.hw.total ? root.hw.free/root.hw.total : 0 }
                RowLayout {
                    Label { Layout.fillWidth:true; text:root.hw.gpu ? root.hw.gpu+(root.hw.gpuRam?" · "+(root.hw.gpuFree===null?"?":root.gb(root.hw.gpuFree))+"/"+root.gb(root.hw.gpuRam)+" GiB "+(root.hw.unified?"shared":"VRAM"):"") : "" }
                    Label { text:root.hw.backend || "Probing runtimes…"; font.bold:true }
                }
                RowLayout {
                    spacing: root.s(6)
                    Rectangle {
                        Layout.fillWidth:true
                        implicitHeight:root.s(32)
                        color:root.track
                        radius:root.s(4)
                        TextInput {
                            id: search
                            anchors.fill:parent
                            anchors.leftMargin:root.s(10)
                            anchors.rightMargin:root.s(10)
                            verticalAlignment:Text.AlignVCenter
                            color:root.fg
                            clip:true
                            font.family:root.theme.font
                            font.pixelSize:root.s(12)
                            maximumLength:100
                            selectByMouse:true
                            onAccepted: root.load(text.trim(),false)
                            onTextEdited: {
                                root.libraryMode=false
                                if (!text.trim() && (root.scope || root.pending)) root.load("",false)
                            }
                            Label { anchors.fill:parent; visible:!search.text; text:"Filter · Enter searches Hugging Face"; color:root.muted }
                        }
                    }
                    Action { text: "Search HF"; enabled: !catalog.running; onClicked:root.load(search.text.trim(),false) }
                    Action { text:(root.fits?"☑":"☐")+" Fits my machine"; active:root.fits; onClicked:{root.fits=!root.fits;root.libraryMode=false} }
                    Action { text:"Library"; active:root.libraryMode; onClicked:{library.running=true; root.libraryMode=!root.libraryMode} }
                }
                RowLayout {
                    visible: !root.libraryMode
                    spacing:root.s(2)
                    Repeater {
                        model:["All","Text / Code","Vision","Image","Music / Audio","Speech"]
                        Action {
                            required property int index
                            required property string modelData
                            Layout.fillWidth:true
                            text:modelData
                            active:root.group===index-1
                            onClicked:root.group=index-1
                        }
                    }
                }
                Label {
                    Layout.fillWidth:true
                    visible:!!text
                    color:root.muted
                    text:(root.lib.busy && root.lib.message) || root.progress || root.lib.message || (root.scope ? "HF · "+root.scope+"   /   Clear and press Enter for popular models" : "")
                    wrapMode:Text.WrapAnywhere
                    maximumLineCount:2
                }
                ListView {
                    id: list
                    Layout.fillWidth:true
                    Layout.fillHeight:true
                    clip:true
                    boundsBehavior:Flickable.StopAtBounds
                    model:root.results
                    Controls.ScrollBar.vertical: Controls.ScrollBar {}
                    onModelChanged: positionViewAtBeginning()
                    delegate: Cell {
                        id: cell
                        width:list.width-root.s(10)
                        sourceComponent: typeof modelData === "string" ? installed : modelData.card ? recommendation : entry
                    }
                    Label {
                        anchors.centerIn:parent
                        visible:!list.count
                        text:root.libraryMode?"No installed models":catalog.running?"Loading catalog…":root.group>=0 && !root.available(root.group)?"No runtime for this GPU yet · clear Fits to browse":root.progress.includes("unreachable")?"Offline · no matching cached results":"No matches · try Search HF or clear filters"
                        color:root.muted
                    }
                }
                Label {
                    Layout.fillWidth:true
                    text:root.libraryMode ? "Local endpoints · Start before selecting a model in pi" :
                          !root.hw.runtimes?.length ? "Browse only · memory estimates only · no usable GPU runtime" : root.filteredRows.length+" results  ·  32K KV for chat & vision  ·  Media estimates use recipe peaks"
                    color:root.muted
                    font.pixelSize:root.s(11)
                }
            }
            Rectangle {
                visible:!!root.expanded
                MouseArea { anchors.fill:parent }
                anchors.fill:parent
                anchors.margins:2
                color:root.bg
                ColumnLayout {
                    anchors.fill:parent
                    anchors.margins:root.s(20)
                    RowLayout {
                        Label { Layout.fillWidth:true; font.bold:true; text:root.expanded?.repo || "" }
                        Action { text:"Back  Esc"; onClicked:root.expanded=null }
                    }
                    Label { text:root.expanded?.recipe ? root.expanded.title+" · complete pipeline" : "Select a quant · download size includes any paired projector"; color:root.muted }
                    ListView {
                        Layout.fillWidth:true
                        Layout.fillHeight:true
                        clip:true
                        model:root.expanded?.quants || []
                        Controls.ScrollBar.vertical: Controls.ScrollBar {}
                        delegate: Rectangle {
                            id: option
                            required property var modelData
                            required property int index
                            width:ListView.view.width-root.s(12)
                            height:root.s(53+15*(option.modelData.files.length-1))
                            color:pick.containsMouse ? root.track : "transparent"
                            Column {
                                anchors.verticalCenter:parent.verticalCenter
                                width:parent.width
                                Repeater {
                                    model:option.modelData.files
                                    Label { required property var modelData; width:option.width; text:modelData[0]+" · "+root.amount(modelData[1]); elide:Text.ElideMiddle }
                                }
                                Label {
                                    color:option.modelData.rank===2 ? root.warn : root.muted
                                    text:root.amount(option.modelData.size)+"  ·  "+option.modelData.files.length+" file(s)  ·  "+root.costs(root.expanded,option.modelData)+"  ·  "+root.verdicts[option.modelData.rank]
                                }
                            }
                            MouseArea {
                                id:pick
                                anchors.fill:parent
                                hoverEnabled:true
                                cursorShape:Qt.PointingHandCursor
                                onClicked:{
                                    let next=Object.assign({},root.choices)
                                    next[root.expanded.repo]=option.index
                                    if (root.reason(root.expanded, option.modelData)) root.fits=false
                                    root.choices=next
                                    root.expanded=null
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    Component {
        id: installed
        RowLayout {
            id: localEntry
            property string uid:(parent as Cell).row
            property var item:root.lib.items[uid]
            implicitHeight:root.s(55)
            Label { Layout.fillWidth:true; text:localEntry.item ? localEntry.item.repo+" · "+localEntry.item.label+" · "+localEntry.item.engine+"\n127.0.0.1:"+localEntry.item.port+"  ·  "+(localEntry.item.running?"running":"stopped") : "" }
            Action {
                text:localEntry.item?.running?"Stop":"Start"
                active:true
                enabled: localEntry.item?.running ? !root.lib.stopping : !root.lib.busy && !!root.hw.runtimes?.includes(localEntry.item?.engine)
                onClicked:root.act([localEntry.item.running?"stop":"start",localEntry.uid])
            }
        }
    }
    Component {
        id: recommendation
        Column {
            id: hero
            readonly property var dataRow: (parent as Cell).row
            readonly property var pick: dataRow.pick
            readonly property bool eligible: pick.rank===0 || pick.rank===1
            spacing:root.s(6)
            Label {
                width:parent.width
                height:root.s(25)
                text:root.groups[hero.dataRow.group].toUpperCase()
                font.bold:true
                font.letterSpacing:1.3
                color:root.muted
            }
            Rectangle {
                width:parent.width
                height:body.implicitHeight+root.s(22)
                color:Qt.tint(root.bg, Qt.rgba(root.accent.r,root.accent.g,root.accent.b,0.12))
                border.color:hero.eligible ? root.accent : root.track
                radius:root.s(5)
                Column {
                    id:body
                    anchors.centerIn:parent
                    width:parent.width-root.s(24)
                    spacing:root.s(5)
                    RowLayout {
                        width:parent.width
                        Label {
                            Layout.fillWidth:true
                            font.bold:true
                            text:"#1 Recommended for your machine"
                        }
                        Label {
                            visible:hero.eligible
                            color:hero.pick.rank===1?root.warn:root.fg
                            font.bold:true
                            text:hero.eligible ? root.verdicts[hero.pick.rank] : ""
                        }
                    }
                    RowLayout {
                        width:parent.width
                        visible:hero.eligible
                        Label {
                            Layout.fillWidth:true
                            font.bold:true
                            font.pixelSize:root.s(14)
                            elide:Text.ElideMiddle
                            text:hero.pick.name || ""
                        }
                        Label { text:hero.eligible ? hero.pick.label+" · "+root.amount(hero.pick.size) : "" }
                        Action {
                            active:true
                            text:"Install ↓"
                            visible:hero.eligible
                            enabled:hero.eligible && !root.lib.busy
                            onClicked:root.install(hero.pick,hero.pick.index)
                        }
                    }
                    Label {
                        width:parent.width
                        text:hero.pick.why || hero.pick.empty || "No fitting model"
                        color:root.muted
                        font.pixelSize:root.s(11)
                    }
                }
            }
            Item { width:1; height:root.s(6) }
        }
    }
    Component {
        id: entry
        Column {
            id: line
            property var info: (parent as Cell).row
            property int choice:root.selected(info)
            property var q:info.quants[choice]
            property real bytes:q.host
            property int rank:q.rank
            property string reason:root.reason(info,q)
            spacing:root.s(5)
            Label {
                width:parent.width
                height:root.s(31)
                visible:(line.parent as Cell).heading
                text:root.groups[line.info.group].toUpperCase() + (!root.hw.total?"":!root.available(line.info.group)?"  ·  NO RUNTIME FOR THIS GPU YET":line.info.group===1?"  ·  LLAMA.CPP + MMPROJ":line.info.group>1?"  ·  "+root.engines[line.info.group].toUpperCase()+" BUNDLES":"")
                font.bold:true
                font.letterSpacing:1.3
                color:root.muted
            }
            RowLayout {
                width:parent.width
                Label { Layout.fillWidth:true; text:line.info.title || line.info.repo; font.bold:true; font.pixelSize:root.s(14); elide:Text.ElideMiddle }
                Label { text:!root.available(line.info.group) ? "BROWSE ONLY" : root.verdicts[line.rank]; color:line.rank===0?root.fg:root.warn; font.bold:true }
            }
            Meter { width:parent.width; fraction:root.hw.free?Math.max(line.bytes/root.hw.free,line.q.device/Math.max(1,root.hw.gpuFree||0)):0 }
            RowLayout {
                width:parent.width
                Action {
                    text:line.q.label.slice(0,17)+(line.q.projector?" + proj":"")+" ▾"
                    active:true
                    onClicked:root.expanded=line.info
                }
                Label {
                    Layout.fillWidth:true
                    text:root.costs(line.info,line.q)
                }
                Label { visible:!!line.reason; text:line.reason; color:root.muted }
                Action {
                    visible:!line.reason
                    text:"Install ↓"
                    active:!line.reason
                    enabled:!line.reason && !root.lib.busy
                    onClicked:root.install(line.info,line.choice)
                }
            }
            Label {
                width:parent.width
                color:root.muted
                font.pixelSize:root.s(11)
                text:(line.info.public?"Open":"Restricted")+" · "+line.info.license+"   ↓ "+root.count(line.info.downloads)+"   ♥ "+root.count(line.info.likes)+"   "+line.info.date+"   "+line.info.basis
            }
            Item { width:1; height:root.s(3) }
            Rectangle { width:parent.width; height:1; color:root.track }
            Item { width:1; height:root.s(3) }
        }
    }
}

