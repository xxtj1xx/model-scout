pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id:view
    required property var hub
    readonly property var shell:hub.host
    readonly property var project:hub.project
    readonly property string pid:hub.projectId
    property string mode:"search"
    property var hits:[]
    property string preview:""
    property string version:""
    property string answer:""
    property string context:""
    property string historyText:""
    property bool removing:false
    spacing:shell.s(8)
    function clearEvidence() {hits=[];context="";preview="";answer="";version="";historyText=""}
    function reload(data) {
        hub.setProjects(data.projects,data.id||"")
        mode=hub.projects.length?"search":"create"
        clearEvidence()
    }
    function refresh() {
        request.send({action:"list"},reload)
    }
    function fetch() {
        const title=query.text
        const uid=pid
        clearEvidence()
        request.send({action:"preview",id:uid,query:title},data=>{
            if (title!==query.text || uid!==pid) return
            hits=data.sources;version=data.version;preview=data.preview
        })
    }
    function changes() {
        const uid=pid
        request.send({action:"changes",id:uid,days:7},data=>{
            if (uid!==pid) return
            mode="history"
            historyText=[...data.commits.map(c=>hub.formatDate(c.at)+"  "+c.hash+"  "+c.title),
                         ...data.changes.map(c=>hub.formatDate(c.at)+"  "+c.event+"  "+c.path+"  "+c.digest.slice(0,10))].join("\n")||shell.t("No changes this week.")
        })
    }
    onPidChanged:{clearEvidence();query.text="";removing=false}
    onVisibleChanged:if (visible) Qt.callLater(()=>{if (visible && !request.running) refresh()})
    WorkRequest {id:request;hub:view.hub;operation:"projects"}
    RowLayout {
        Ink {text:view.shell.t("Projects");size:18;font.bold:true}
        ProjectChoice {hub:view.hub;Layout.fillWidth:true;Layout.minimumWidth:0;enabled:!request.running;visible:view.mode!=="create"}
        Item {visible:view.mode==="create";Layout.fillWidth:true}
        Tap {
            text:view.shell.t("Settings");compact:true
            visible:!!view.project && view.mode==="search"
            onClicked:{exclude.text=view.project.exclude.join(", ");view.mode="settings"}
        }
        Tap {
            text:view.mode==="search"?view.shell.t("Add project"):view.shell.t("Back")
            compact:true;solid:view.mode==="search";enabled:!request.running && (view.mode==="search"||!!view.project)
            onClicked:{
                view.removing=false
                if (view.mode==="search") {view.mode="create";exclude.text="";path.text="";name.text=""}
                else view.mode="search"
            }
        }
    }
    Ink {
        visible:view.mode!=="create" && !!view.project
        Layout.fillWidth:true;size:11;elide:Text.ElideMiddle;color:view.shell.muted
        text:view.project?[view.project.root,view.project.files+" "+view.shell.t("files"),view.project.head.slice(0,10),view.project.watching?view.shell.t("Watching"):view.hub.formatDate(view.project.synced),view.project.error].filter(Boolean).join("  ·  "):""
    }
    ColumnLayout {
        visible:["create","settings"].includes(view.mode)
        Layout.fillWidth:true;Layout.fillHeight:true
        Ink {
            Layout.fillWidth:true;wrapMode:Text.Wrap;size:12;color:view.shell.muted
            text:view.shell.t("Index a project folder inside your home directory. Source excerpts are stored privately on this computer. Hidden files, links and ignored files are skipped.")
        }
        Field {id:path;visible:view.mode==="create";Layout.fillWidth:true;maximumLength:4096;placeholderText:view.shell.t("Absolute project folder or ~/Work/project")}
        Field {id:name;visible:view.mode==="create";Layout.fillWidth:true;maximumLength:80;placeholderText:view.shell.t("Optional project name")}
        Field {id:exclude;Layout.fillWidth:true;maximumLength:4096;placeholderText:view.shell.t("Exclude patterns, e.g. fixtures, *.log, tmp/*")}
        RowLayout {
            Tap {
                compact:true;solid:true;text:view.mode==="create"?view.shell.t("Index project"):view.shell.t("Save exclusions")
                enabled:!request.running && (view.mode!=="create"||!!path.text.trim())
                onClicked:request.send({action:view.mode==="create"?"create":"configure",id:view.pid,root:path.text.trim(),name:name.text.trim(),exclude:exclude.text.split(",").map(s=>s.trim()).filter(Boolean)},view.reload)
            }
            Tap {
                compact:true;visible:view.mode==="settings";danger:true;enabled:!request.running
                text:view.removing?view.shell.t("Confirm removal"):view.shell.t("Remove index")
                onClicked:{
                    if (!view.removing) {view.removing=true;return}
                    request.send({action:"remove",id:view.pid},view.reload)
                }
            }
        }
        Ink {
            visible:view.removing;Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.shell.warn
            text:view.shell.t("Remove the local index and its history. Project files stay untouched.")
        }
        Item {Layout.fillHeight:true;Layout.minimumHeight:0}
    }
    WorkInput {visible:view.mode==="history";shell:view.shell;Layout.fillWidth:true;Layout.fillHeight:true;readOnly:true;text:view.historyText}
    ColumnLayout {
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        visible:view.mode==="search"
        RowLayout {
            enabled:!!view.project && !request.running
            Tap {text:view.shell.t("Reindex");compact:true;onClicked:request.send({action:"sync",id:view.pid},view.reload)}
            Tap {text:view.shell.t("Queue refresh");compact:true;onClicked:request.send({action:"enqueue",id:view.pid})}
            Tap {
                compact:true;active:!!view.project?.watching
                text:active?view.shell.t("Stop watching"):view.shell.t("Watch every 20 s")
                onClicked:request.send({action:"configure",id:view.pid,watch:!view.project.watching},view.reload)
            }
            Tap {text:view.shell.t("Last 7 days");compact:true;onClicked:view.changes()}
            Item {Layout.fillWidth:true}
        }
        RowLayout {
            enabled:!!view.project && !request.running
            Field {
                id:query;Layout.fillWidth:true;Layout.minimumWidth:0;maximumLength:2200
                placeholderText:view.shell.t("Search this project or ask a question")
                onTextChanged:view.clearEvidence()
                onAccepted:if (text.trim()) view.fetch()
            }
            Tap {compact:true;enabled:!!query.text.trim();text:view.shell.t("Preview");onClicked:view.fetch()}
            Tap {
                compact:true;solid:true;enabled:!!view.version;text:view.shell.t("Ask locally")
                onClicked:request.send({action:"ask",id:view.pid,query:query.text,sources:view.hits.map(h=>h.id),version:view.version},
                    data=>{view.context="";view.answer=data.text})
            }
        }
        ListView {
            id:hitsList
            visible:view.hits.length>0;Layout.fillWidth:true
            Layout.preferredHeight:Math.min(contentHeight,view.shell.s(view.hub.compact?64:130))
            clip:true;spacing:view.shell.s(4);model:view.hits
            C.ScrollBar.vertical:C.ScrollBar {}
            delegate:Tap {
                required property var modelData
                required property int index
                compact:true;width:hitsList.width-view.shell.s(10)
                text:"["+(index+1)+"]  "+modelData.label+"  ·  "+modelData.digest.slice(0,10)
                onClicked:request.send({action:"source",id:view.pid,source:modelData.id},data=>{view.context=data.label+"\n\n"+data.context})
            }
        }
        RowLayout {
            visible:!!view.preview
            Ink {Layout.fillWidth:true;font.bold:true;text:view.context?view.shell.t("Source"):view.answer?view.shell.t("Local answer"):view.shell.t("Prompt preview")}
            Tap {
                visible:!view.context && view.hits.length>0
                text:view.shell.t("Start task");compact:true
                onClicked:view.hub.startTask(query.text)
            }
            Tap {visible:!!view.context;text:view.shell.t("Close source");compact:true;onClicked:view.context=""}
            Tap {visible:!!view.answer;text:view.shell.t("Show prompt");compact:true;onClicked:{view.context=view.preview}}
        }
        WorkInput {
            shell:view.shell;Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0;readOnly:true
            text:view.context||view.answer||view.preview
            hint:view.shell.t("Preview the exact local prompt and select a citation to inspect the source.")
        }
    }
    Ink {Layout.fillWidth:true;visible:request.running;color:view.shell.accent;text:request.status;size:11}
}
