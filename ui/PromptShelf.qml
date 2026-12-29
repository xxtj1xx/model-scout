pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

Rectangle {
    id:shelf
    required property var host
    property var entries:[]
    property string draft:""
    property string deleting:""
    property int index:0
    readonly property var starters:[
        {name:host.t("Explain a concept"),text:host.t("Explain how an NPU differs from a GPU. Give one practical example for each and name a limitation.")},
        {name:host.t("Code exercise"),text:host.t("Write a Python function that merges overlapping intervals. Include three tests and explain the time complexity.")},
        {name:host.t("Check reasoning"),text:host.t("Three people split a $45 bill. One paid $25, another paid $20, and the third paid nothing. Who should pay whom to split it evenly? Show your check.")},
        {name:host.t("Describe an image"),text:host.t("Describe the most important objects in this image, then list any readable text. Flag details you are unsure about.")}
    ]
    readonly property var rows:entries.concat(starters)
    readonly property var selected:rows[index]||null
    signal chosen(string text)
    visible:false
    color:host.bg
    radius:host.s(10)
    function open(text) {
        draft=text.trim()
        entries=[];index=0;deleting=""
        name.clear()
        visible=true
        forceActiveFocus()
        worker.begin({action:"list"})
    }
    function dismiss() {
        visible=false;entries=[];draft="";deleting="";name.clear()
        host.focusPanel()
    }
    MouseArea {anchors.fill:parent}
    RunProcess {
        id:worker
        host:shelf.host
        operation:"prompts"
        onResultReady:data=>{
            if (!shelf.visible) return
            shelf.entries=data.entries||[]
            shelf.index=name.text.trim()?Math.max(0,shelf.entries.length-1):0
            shelf.deleting=""
            name.clear()
        }
    }
    ColumnLayout {
        anchors.fill:parent
        anchors.margins:shelf.host.s(22)
        spacing:shelf.host.s(13)
        RowLayout {
            Ink {text:shelf.host.t("Prompt library");size:18;font.bold:true}
            Item {Layout.fillWidth:true}
            Ink {text:shelf.entries.length+" / 40";color:shelf.host.muted}
            Tap {text:shelf.host.t("Back")+"  Esc";onClicked:shelf.dismiss()}
        }
        Ink {
            text:shelf.host.t("Only prompts you save are written to disk. Saved text stays on this computer in a private, unencrypted file.")
            color:shelf.host.muted;wrapMode:Text.WordWrap;Layout.fillWidth:true
        }
        RowLayout {
            Field {
                id:name
                maximumLength:60
                Layout.fillWidth:true
                enabled:!!shelf.draft && !worker.running
                placeholderText:shelf.draft?shelf.host.t("Name the current prompt…"):shelf.host.t("Type a prompt in Playground to save it")
                onAccepted:if (save.enabled) save.clicked()
            }
            Tap {
                id:save
                text:shelf.host.t("Save current prompt")
                active:true
                enabled:!!name.text.trim() && !!shelf.draft && shelf.draft.length<=3000 && !worker.running
                onClicked:worker.begin({action:"save",name:name.text.trim(),text:shelf.draft})
            }
        }
        RowLayout {
            Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumHeight:0
            spacing:shelf.host.s(14)
            ListView {
                id:list
                clip:true
                Layout.fillHeight:true;Layout.preferredWidth:shelf.width*.35
                Layout.minimumHeight:0
                spacing:shelf.host.s(6)
                model:shelf.rows
                currentIndex:shelf.index
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:Rectangle {
                    id:card
                    required property int index
                    required property var modelData
                    width:list.width-shelf.host.s(10);height:shelf.host.s(58)
                    radius:shelf.host.s(6)
                    color:shelf.index===index?shelf.host.highlight:shelf.host.surface
                    border.color:shelf.index===index?shelf.host.accent:"transparent"
                    activeFocusOnTab:true
                    Keys.onReturnPressed:{shelf.index=index;shelf.deleting=""}
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:shelf.host.s(10);spacing:shelf.host.s(3)
                        Ink {Layout.fillWidth:true;text:card.modelData.name;elide:Text.ElideMiddle;font.bold:true}
                        Ink {text:card.modelData.id?shelf.host.t("Saved locally"):shelf.host.t("Starter");size:10;color:shelf.host.muted}
                    }
                    MouseArea {anchors.fill:parent;cursorShape:Qt.PointingHandCursor;onClicked:{shelf.index=card.index;shelf.deleting=""}}
                }
            }
            Rectangle {
                Layout.fillWidth:true;Layout.fillHeight:true
                radius:shelf.host.s(8);color:shelf.host.surface
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:shelf.host.s(16)
                    Ink {Layout.fillWidth:true;text:shelf.selected?.name||"";font.bold:true;size:15}
                    C.ScrollView {
                        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                        clip:true
                        C.TextArea {
                            readOnly:true;selectByMouse:true;wrapMode:TextEdit.Wrap
                            textFormat:TextEdit.PlainText
                            text:shelf.selected?.text||""
                            color:shelf.host.fg;font.family:info.font.family;font.pixelSize:shelf.host.s(13)
                            background:null
                        }
                    }
                    RowLayout {
                        Tap {
                            visible:!!shelf.selected?.id
                            enabled:!worker.running;danger:true;compact:true
                            text:shelf.deleting?shelf.host.t("Confirm delete"):shelf.host.t("Delete")
                            onClicked:{
                                if (shelf.deleting===shelf.selected.id) {
                                    name.clear()
                                    worker.begin({action:"delete",id:shelf.deleting})
                                } else shelf.deleting=shelf.selected.id
                            }
                        }
                        Item {Layout.fillWidth:true}
                        Tap {
                            text:shelf.host.t("Use prompt");solid:true
                            enabled:!!shelf.selected && !worker.running
                            onClicked:{shelf.chosen(shelf.selected.text);shelf.dismiss()}
                        }
                    }
                }
            }
        }
        Ink {
            id:info;Layout.fillWidth:true;size:11
            text:worker.running?shelf.host.t("Reading local prompts…"):worker.status||shelf.host.t("Use prompt replaces the current text. Nothing runs until you submit.")
            color:worker.status&&!worker.running?shelf.host.warn:shelf.host.muted
        }
    }
}
