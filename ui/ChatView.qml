pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var host
    property var turns:[]
    property var docs:[]
    property string picture:""
    property string response:""
    property string question:""
    property string lastRun:""
    property string action:""
    property string savedId:""
    property string persona:"Assistant"
    property var excerpts:[]
    property var saved:[]
    property int section:0
    property bool dirty:false
    property var pending:null
    property string selectionAction:""
    property bool readReplies:false
    property bool vadMode:false
    property string queuedSpeech:""
    property string detail:""
    property string collectionId:""
    property bool useMemory:false
    readonly property var collections:host.board.knowledge||[]
    readonly property bool hasMemory:!!(host.board.memory?.count || host.board.tuning?.memoryEnabled)
    readonly property var personas:["Assistant","Developer","Editor","Tutor","Custom"]
    readonly property bool busy:worker.running || selection.running
    readonly property bool canRun:!busy && !host.benchmarking && !host.testing && !host.busy
    readonly property bool sending:worker.running && action==="send"
    readonly property bool hasMic:host.models.some(m=>m.kind==="transcribe" && host.usable(m))
    readonly property bool hasSpeaker:host.models.some(m=>m.kind==="speech" && host.usable(m))
    readonly property var files:picture?[picture].concat(docs):docs
    readonly property string system:persona==="Custom"?custom.text:""
    spacing:host.s(host.shortView?6:10)
    function select(key,target) {
        section=0
        if (picture && key && host.modelFor(key)?.kind!=="vision") picture=""
        picker.select(key,target)
        focusDraft()
    }
    function focusDraft() {if (!busy && section===0) Qt.callLater(()=>{if(visible && !pending) draft.forceActiveFocus()})}
    function clearTurn() {question="";response=""}
    function reset() {
        turns=[];docs=[];picture="";savedId="";dirty=false;excerpts=[];lastRun="";collectionId=""
        title.clear();draft.clear();custom.clear();persona="Assistant"
        detail="";section=0;clearTurn();focusDraft()
    }
    function request(req) {
        if(busy) return
        action=req.action
        pending=null;detail=""
        worker.begin(req)
    }
    function review(req) {
        if(busy)return
        if (req.action==="delete" || ((dirty || !!draft.text || files.length) && ["new","load"].includes(req.action))) {
            pending=req;return
        }
        proceed(req)
    }
    function proceed(req) {
        pending=null
        if (req.action==="new") reset()
        else request(req)
    }
    function attach(path) {
        if (busy)return
        const p=path.trim()
        if (/\.(png|jpe?g)$/i.test(p)) {
            picture=p
            if (picker.item?.kind!=="vision") picker.select("")
        } else if(!/\.(pdf|txt|md|log|rst|csv|json|py|ts|js|html|yaml|toml)$/i.test(p)) {
            host.notify(host.t("Use a text document, PDF, PNG or JPEG"),true);return
        } else if(!docs.includes(p)) {
            if(docs.length>=6) {host.notify(host.t("Attach up to six documents"),true);return}
            docs=docs.concat([p])
        }
        detail="";excerpts=[];pathField.clear()
        section=0;focusDraft()
    }
    function fromSelection(op) {
        if (busy) {host.notify(host.t("Wait for the current action"),true);return}
        section=0
        selectionAction=op
        selection.begin({})
    }
    function send() {
        if (!sendButton.enabled) return
        question=draft.text.trim()
        response="";excerpts=[]
        request({action:"send",key:picker.key,device:picker.device,persona:persona,system:system,
            collection:collectionId,
            useMemory:useMemory,
            limit:[512,1024,2048][replyLength.currentIndex],
            messages:turns.concat([{role:"user",content:question}]),documents:docs,image:picture})
        scrollToEnd()
    }
    function scrollToEnd() {
        Qt.callLater(()=>{messages.contentY=Math.max(0,messages.contentHeight-messages.height)})
        followTimer.restart()
    }
    Timer {id:followTimer;interval:50;onTriggered:messages.contentY=Math.max(0,messages.contentHeight-messages.height)}
    function speak(text) {if(!busy && hasSpeaker) request({action:"speak",text:text})}
    function appendDraft(text) {
        draft.text=(draft.text?draft.text+"\n\n":"")+text
        draft.cursorPosition=draft.length
        focusDraft()
    }
    function receive(data) {
        if(action==="send") {
            if(!data.text) {detail=host.t("Empty reply · try a different model");return}
            turns=turns.concat([{role:"user",content:question},{role:"assistant",content:data.text}])
            lastRun=data.title+"  ·  "+data.device+(data.omitted?"  ·  "+data.omitted+" "+host.t("earlier turns omitted"):"")
            if (!title.text) title.text=question.replace(/\s+/g," ").slice(0,70)
            excerpts=data.sources||[]
            dirty=true
            draft.clear();clearTurn()
            scrollToEnd()
            host.rescan()
            if (readReplies && hasSpeaker) queuedSpeech=data.text
        } else if(action==="search") {
            excerpts=data.sources||[]
            section=3
        } else if(action==="load") {
            reset()
            savedId=data.id
            persona=personas.includes(data.persona)?data.persona:"Assistant"
            custom.text=data.system||""
            turns=data.messages
            title.text=data.title
            dirty=false
            scrollToEnd()
        } else if(["list","delete","save"].includes(action)) {
            saved=data.entries||[]
            if(action==="save") {
                savedId=data.saved;dirty=false
                detail=host.t("Saved on this device")
            } else if(action==="delete" && !saved.some(r=>r.id===savedId)) {
                savedId=""
                dirty=!!turns.length
            }
        } else if(action==="listen") appendDraft(data.text||"")
    }
    RunProcess {
        id:worker;host:view.host;operation:"conversation"
        onDelta:piece=>{
            const follow=messages.atYEnd || messages.contentHeight<=messages.height+view.host.s(20)
            view.response+=piece
            if(follow) view.scrollToEnd()
        }
        onResultReady:data=>view.receive(data)
        onFinished:success=>{
            const audio=view.queuedSpeech
            view.queuedSpeech=""
            if(!success) {view.detail=status;view.clearTurn()}
            else if(audio) Qt.callLater(()=>view.speak(audio))
            if (view.section===0) Qt.callLater(()=>view.focusDraft())
        }
    }
    RunProcess {
        id:selection;host:view.host;operation:"selection"
        onResultReady:data=>{
            const lead={summarize:view.host.t("Summarize the following text in three bullets."),
                explain:view.host.t("Explain this text in plain language."),rewrite:view.host.t("Rewrite this text for clarity.")}
            view.appendDraft(lead[view.selectionAction]+"\n\n"+data.text)
        }
        onFinished:success=>{
            if(!success)view.detail=status
            Qt.callLater(()=>view.focusDraft())
        }
    }
    RowLayout {
        spacing:view.host.s(5)
        enabled:!view.busy && !view.pending
        Tap {text:view.host.t("Conversation");compact:view.host.narrow;active:view.section===0;onClicked:{view.section=0;view.focusDraft()}}
        Tap {text:view.host.t("Files")+(view.files.length?" · "+view.files.length:"");compact:view.host.narrow;active:view.section===1;onClicked:view.section=1}
        Tap {text:view.host.t("Sources")+" · "+view.excerpts.length;visible:!!view.excerpts.length;compact:view.host.narrow;active:view.section===3;onClicked:view.section=3}
        Tap {text:view.host.t("Saved chats");compact:view.host.narrow;active:view.section===2;onClicked:{view.section=2;view.request({action:"list"})}}
        Item {Layout.fillWidth:true}
        Ink {text:view.dirty?view.host.t("Unsaved"):view.savedId?view.host.t("Saved"):view.host.t("Private session");color:view.host.muted;size:11}
        Tap {text:view.host.t("New chat");compact:view.host.narrow;onClicked:view.review({action:"new"})}
    }
    RowLayout {
        visible:!!view.pending
        Ink {
            Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.warn
            text:view.pending?.action==="delete"?view.host.t("Permanently delete this saved chat?"):view.host.t("Discard unsaved changes, drafts and attachments?")
        }
        Tap {text:view.host.t("Cancel");onClicked:view.pending=null}
        Tap {text:view.host.t("Confirm");danger:true;onClicked:view.proceed(view.pending)}
    }
    StackLayout {
        currentIndex:view.section
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        enabled:!view.pending
        ColumnLayout {
            Layout.minimumHeight:0
            spacing:view.host.s(view.host.shortView?5:8)
            RowLayout {
                enabled:!view.busy
                RunPicker {
                    id:picker;host:view.host;textOnly:true
                    goal:view.picture?"vision":view.persona==="Developer"?"coding":"balanced"
                    Layout.fillWidth:true;Layout.minimumWidth:0
                }
                Selector {
                    Layout.preferredWidth:view.host.s(view.host.narrow?131:164);Layout.alignment:Qt.AlignTop
                    model:view.personas.map(p=>view.host.t(p))
                    Accessible.name:view.host.t("Persona")
                    currentIndex:view.personas.indexOf(view.persona)
                    onActivated:index=>{view.persona=view.personas[index];if(view.turns.length)view.dirty=true}
                }
                Selector {
                    visible:view.collections.length>0
                    Layout.preferredWidth:view.host.s(view.host.narrow?120:155);Layout.alignment:Qt.AlignTop
                    model:[view.host.t("No collection")].concat(view.collections.map(c=>c.name))
                    Accessible.name:view.host.t("Knowledge")
                    currentIndex:view.collectionId?Math.max(0,view.collections.findIndex(c=>c.id===view.collectionId)+1):0
                    onActivated:index=>{view.collectionId=index>0?view.collections[index-1].id:""}
                }
            }
            Field {
                id:custom
                Layout.fillWidth:true;visible:view.persona==="Custom"
                maximumLength:1600;enabled:!view.busy
                placeholderText:view.host.t("Custom system prompt for this chat")
                onTextEdited:if(view.turns.length)view.dirty=true
            }
            Flickable {
                id:messages
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                clip:true
                boundsBehavior:Flickable.StopAtBounds
                contentHeight:bubbles.implicitHeight
                C.ScrollBar.vertical:C.ScrollBar {}
                ColumnLayout {
                    id:bubbles
                    width:messages.width-view.host.s(12)
                    spacing:view.host.s(7)
                    Rectangle {
                        visible:!view.turns.length && !view.sending
                        Layout.fillWidth:true
                        color:view.host.highlight;radius:view.host.s(10)
                        implicitHeight:intro.implicitHeight+view.host.s(32)
                        ColumnLayout {
                            id:intro
                            x:view.host.s(16);anchors.verticalCenter:parent.verticalCenter;width:parent.width-x*2
                            Ink {id:heading;text:view.host.t("Ask a local model");size:18;font.bold:true}
                            Ink {
                                Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                                text:view.host.t("Drop a PDF, text file or image here. Choose a persona or record a voice draft. Chats stay in memory until you save them.")
                            }
                            Ink {visible:!picker.valid;Layout.fillWidth:true;text:view.host.t("Choose a compatible model or use Discover to install one.");color:view.host.warn}
                        }
                    }
                    Repeater {
                        model:view.turns
                        Rectangle {
                            id:bubble
                            required property var modelData
                            readonly property bool mine:modelData.role==="user"
                            Layout.fillWidth:true;Layout.rightMargin:mine?0:view.host.s(25);Layout.leftMargin:mine?view.host.s(25):0
                            implicitHeight:words.implicitHeight+view.host.s(18)
                            color:mine?view.host.surface:view.host.highlight;radius:view.host.s(8)
                            ColumnLayout {
                                id:words
                                anchors.verticalCenter:parent.verticalCenter
                                x:view.host.s(14);width:parent.width-x*2;spacing:view.host.s(2)
                                RowLayout {
                                    Ink {text:bubble.mine?view.host.t("You"):view.host.t("Assistant");color:bubble.mine?view.host.muted:view.host.accent;size:11;font.bold:true}
                                    Item {Layout.fillWidth:true}
                                    Tap {
                                        visible:!bubble.mine && view.hasSpeaker
                                        compact:true;subtle:true;text:view.host.t("Read aloud");enabled:view.canRun
                                        onClicked:view.speak(bubble.modelData.content)
                                    }
                                    Tap {
                                        compact:true;subtle:true;text:view.host.t("Copy")
                                        onClicked:{passage.selectAll();passage.copy();passage.deselect();view.host.notify(view.host.t("Copied"))}
                                    }
                                }
                                TextEdit {
                                    id:passage
                                    Layout.fillWidth:true;Layout.minimumWidth:0
                                    readOnly:true;selectByMouse:true;wrapMode:TextEdit.Wrap;textFormat:TextEdit.PlainText
                                    font.family:heading.font.family;font.pixelSize:view.host.s(13);color:view.host.fg
                                    text:bubble.modelData.content
                                }
                            }
                        }
                    }
                    Ink {visible:view.sending;Layout.fillWidth:true;wrapMode:Text.Wrap;text:view.response||view.host.t("Waiting for the first token…");size:13}
                }
            }
            RowLayout {
                visible:!!view.files.length || !!view.lastRun
                Ink {
                    Layout.fillWidth:true;size:10;color:view.host.muted
                    text:[view.lastRun,view.files.map(p=>p.split("/").pop()).join(" · ")].filter(Boolean).join("   /   ")
                    elide:Text.ElideMiddle
                }
                Tap {visible:!!view.docs.length;enabled:!view.busy && !!draft.text.trim() && draft.length<=3000;compact:true;subtle:true;text:view.host.t("Search files");onClicked:view.request({action:"search",query:draft.text,documents:view.docs})}
            }
            Rectangle {
                Layout.fillWidth:true
                implicitHeight:view.host.s(view.host.shortView?62:86)
                radius:view.host.s(8);color:view.host.surface
                border.color:draft.activeFocus?view.host.accent:view.host.track
                C.ScrollView {
                    anchors.fill:parent;anchors.margins:view.host.s(9);clip:true
                    C.TextArea {
                        id:draft
                        readOnly:view.busy;selectByMouse:true;wrapMode:TextEdit.Wrap;textFormat:TextEdit.PlainText
                        color:view.host.fg;font.family:heading.font.family;font.pixelSize:view.host.s(13)
                        placeholderTextColor:view.host.muted;background:null
                        placeholderText:view.host.t("Message your model…  Ctrl+Enter to send")
                        Keys.onPressed:event=>{
                            if ((event.key===Qt.Key_Return || event.key===Qt.Key_Enter) && (event.modifiers&Qt.ControlModifier)) {
                                event.accepted=true
                                view.send()
                            }
                        }
                    }
                }
            }
            RowLayout {
                visible:!view.busy
                Tap {text:"+ "+view.host.t("Attach");compact:view.host.narrow;onClicked:view.section=1}
                Selector {
                    id:duration
                    visible:view.hasMic
                    model:["5 s","8 s","15 s","30 s","2 min"];currentIndex:1
                    Layout.preferredWidth:view.host.s(82)
                    Accessible.name:view.host.t("Recording duration")
                }
                Tap {
                    text:view.host.t("Record");enabled:view.canRun;visible:view.hasMic;compact:view.host.narrow
                    onClicked:view.request({action:"listen",seconds:[5,8,15,30,120][duration.currentIndex],device:"Auto",vad:view.vadMode})
                }
                Tap {
                    visible:view.hasMic;compact:true
                    active:view.vadMode;text:view.host.t("Auto-stop")+(active?" ✓":"")
                    onClicked:view.vadMode=!view.vadMode
                }
                Tap {
                    visible:view.hasSpeaker;compact:view.host.narrow
                    active:view.readReplies;text:view.host.t("Voice replies")+(active?" ✓":"")
                    onClicked:view.readReplies=!view.readReplies
                }
                Tap {
                    visible:view.hasMemory;compact:true
                    active:view.useMemory
                    text:view.host.t("Memory")+(active?" ✓":"")
                    onClicked:view.useMemory=!view.useMemory
                }
                Selector {
                    id:replyLength
                    model:["512 tok","1024 tok","2048 tok"];currentIndex:0
                    Layout.preferredWidth:view.host.s(view.host.narrow?86:96)
                    Accessible.name:view.host.t("Response length")
                }
                Item {Layout.fillWidth:true}
                Ink {visible:!view.host.narrow || draft.length>2600;text:draft.length+" / 3000";color:draft.length>3000?view.host.warn:view.host.muted;size:10}
                Tap {
                    id:sendButton;text:view.host.t("Send")+"  ↑";solid:true
                    enabled:view.canRun && picker.valid && !!draft.text.trim() && draft.length<=3000 &&
                        (view.persona!=="Custom" || !!custom.text.trim()) && (!view.picture || picker.chosen?.kind==="vision")
                    onClicked:view.send()
                }
            }
        }
        ColumnLayout {
            Layout.minimumHeight:0
            Ink {text:view.host.t("Local attachments");size:17;font.bold:true}
            Ink {
                Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                text:view.host.t("Drop up to six text files or searchable PDFs and one PNG or JPEG. Search uses the first 150 pages and up to 2 MB of text per file. The same attachments are used for each turn until removed.")
            }
            RowLayout {
                Field {id:pathField;Layout.fillWidth:true;placeholderText:view.host.t("Local file path");maximumLength:4096;onAccepted:view.attach(text)}
                Tap {text:view.host.t("Attach");enabled:!!pathField.text;onClicked:view.attach(pathField.text)}
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.files
                delegate:RowLayout {
                    id:file
                    required property string modelData
                    width:ListView.view.width
                    Ink {text:file.modelData;Layout.fillWidth:true;elide:Text.ElideMiddle}
                    Tap {
                        text:view.host.t("Detach");compact:true
                        onClicked:{
                            if(file.modelData===view.picture)view.picture=""
                            else view.docs=view.docs.filter(p=>p!==file.modelData)
                            view.excerpts=[]
                        }
                    }
                }
            }
            Ink {Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted;text:view.host.t("Voice input needs Whisper and a microphone. Voice replies need Kokoro and an audio output. Record creates an editable transcript.")}
        }
        ColumnLayout {
            Layout.minimumHeight:0
            enabled:!view.busy
            Ink {text:view.host.t("Saved chats");font.bold:true;size:17}
            Ink {
                text:view.host.t("Save messages and persona settings as local plain text. Attachments and drafts are excluded. Replies can contain excerpts.")
                Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
            }
            RowLayout {
                Field {id:title;Layout.fillWidth:true;maximumLength:80;placeholderText:view.host.t("Chat title");onTextEdited:if(view.turns.length)view.dirty=true}
                Tap {
                    text:view.savedId?view.host.t("Update chat"):view.host.t("Save chat");solid:true
                    enabled:!!title.text.trim() && !!view.turns.length
                    onClicked:view.request({action:"save",id:view.savedId,title:title.text,persona:view.persona,system:view.system,messages:view.turns})
                }
            }
            ListView {
                Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;clip:true
                model:view.saved;spacing:view.host.s(7)
                C.ScrollBar.vertical:C.ScrollBar {}
                delegate:RowLayout {
                    id:record
                    required property var modelData
                    width:ListView.view.width-view.host.s(12)
                    Ink {Layout.fillWidth:true;text:record.modelData.title;font.bold:record.modelData.id===view.savedId}
                    Ink {text:view.host.date(record.modelData.at);size:11;color:view.host.muted}
                    Tap {text:view.host.t("Open");onClicked:view.review({action:"load",id:record.modelData.id})}
                    Tap {text:view.host.t("Delete");danger:true;onClicked:view.review({action:"delete",id:record.modelData.id})}
                }
            }
        }
        ListView {
            Layout.minimumHeight:0;clip:true;spacing:view.host.s(12)
            model:view.excerpts
            C.ScrollBar.vertical:C.ScrollBar {}
            delegate:ColumnLayout {
                id:source
                required property var modelData
                required property int index
                width:ListView.view.width-view.host.s(12)
                Ink {
                    Layout.fillWidth:true;font.bold:true;color:view.host.accent
                    text:"["+(source.index+1)+"] "+source.modelData.name+"   ·   "+view.host.t("Page")+" "+source.modelData.page+
                        "   ·   "+source.modelData.offset+(source.modelData.matched?"":"   ·   "+view.host.t("No keyword match"))
                }
                Ink {text:source.modelData.text;Layout.fillWidth:true;wrapMode:Text.Wrap}
            }
        }
    }
    RowLayout {
        visible:view.busy || !!view.detail
        Ink {
            Layout.fillWidth:true;color:view.busy?view.host.accent:view.host.muted
            text:view.busy?(selection.running?view.host.t("Reading selected text…"):worker.status):view.detail
            wrapMode:Text.Wrap;maximumLineCount:2
        }
        Tap {visible:worker.running && view.action==="listen";text:view.host.t("Transcribe now");compact:true;onClicked:view.host.act(["voice-finish"])}
        Tap {visible:worker.running && view.action==="speak";text:view.host.t("Stop audio");compact:true;onClicked:view.host.act(["voice-barge"])}
        Tap {visible:view.busy;text:view.host.t("Stop");danger:true;onClicked:if(selection.running)selection.stop();else worker.stop()}
    }
}
