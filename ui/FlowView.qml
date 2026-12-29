pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id:view
    required property var hub
    readonly property var shell:hub.host
    readonly property var collections:shell.board.knowledge||[]
    readonly property var personas:["Assistant","Developer","Editor","Tutor"]
    property var saved:[]
    property var steps:[]
    property string key:""
    property bool pinned:false
    property int cursor:0
    property bool walking:false
    property var outputs:[]
    property var preview:null
    property bool removing:false
    readonly property bool finished:walking && outputs.length===steps.length
    readonly property var step:steps[cursor]||{}
    readonly property string previous:outputs.length?outputs[outputs.length-1]:input.text
    spacing:shell.s(7)
    function blank() {
        return {kind:"prompt",persona:"Assistant",device:"Auto",template:"{{prev}}",maxTokens:512,contains:"",collection:""}
    }
    function choose(index) {
        cursor=index
        const s=steps[index]
        templateBox.text=s.template
        condition.text=s.contains||""
        kind.currentIndex=s.kind==="knowledge"?1:0
        persona.currentIndex=Math.max(0,personas.indexOf(s.persona))
        device.currentIndex=Math.max(0,device.model.indexOf(s.device))
        collection.currentIndex=collections.findIndex(c=>c.id===s.collection)
        budget.currentIndex=Math.max(0,budget.model.indexOf(String(s.maxTokens)))
    }
    function commitStep() {
        const copy=steps.slice()
        copy[cursor]={kind:kind.currentIndex?"knowledge":"prompt",persona:persona.currentText,
            device:device.currentText,template:templateBox.text,maxTokens:Number(budget.currentText),
            contains:condition.text,collection:collections[collection.currentIndex]?.id||""}
        steps=copy
    }
    function openFlow(item) {
        if (walking) return
        removing=false
        key=item && !item.builtin?item.id:""
        pinned=!!key && item.showInBar
        name.text=item?item.title+(item.builtin?" · "+shell.t("Copy"):""):""
        steps=item?item.steps.slice():[blank()]
        choose(0)
    }
    function move(to) {
        commitStep()
        const copy=steps.slice()
        const current=copy.splice(cursor,1)[0]
        copy.splice(to,0,current)
        steps=copy
        choose(to)
    }
    function update(data) {
        saved=data.pipelines.filter(p=>p.steps.every(s=>["prompt","knowledge"].includes(s.kind)))
        if (data.saved) key=data.saved
        if (!steps.length || removing) openFlow(null)
        removing=false
    }
    function inspectStep() {
        const action=preview?"advance":"preview"
        const spec={action,steps,index:outputs.length,input:input.text,previous,version:preview?.version}
        worker.send(spec,data=>{
            if (action==="preview") preview=data
            else {
                outputs=[...outputs,data.output]
                preview=null
            }
        })
    }
    WorkRequest {id:worker;operation:"pipelines";hub:view.hub}
    onVisibleChanged:{
        removing=false
        if (visible) Qt.callLater(()=>{if (visible) worker.send({action:"list"},update)})
    }
    RowLayout {
        Ink {
            Layout.fillWidth:true;size:16;font.bold:true
            text:view.walking?(view.finished?view.shell.t("Final result"):view.shell.t("Review each step")):view.shell.t("Pipeline editor")
        }
        Tap {
            visible:worker.running;compact:true;text:view.shell.t("Stop")
            onClicked:worker.stop()
        }
        Tap {
            visible:!worker.running && !!view.steps.length
            compact:true;active:view.walking;text:view.walking?view.shell.t("Edit steps"):view.shell.t("Try it")
            onClicked:{
                if (!view.walking) view.commitStep()
                view.walking=!view.walking;view.preview=null;view.outputs=[]
            }
        }
    }
    RowLayout {
        visible:!view.walking
        enabled:!worker.running
        Selector {
            Layout.fillWidth:true;Layout.minimumWidth:0
            model:[view.shell.t("New pipeline"),...view.saved.map(p=>p.title)]
            currentIndex:view.key?view.saved.findIndex(s=>s.id===view.key)+1:0
            onActivated:i=>view.openFlow(i?view.saved[i-1]:null)
        }
        Field {id:name;Layout.fillWidth:true;Layout.minimumWidth:0;maximumLength:60;placeholderText:view.shell.t("Pipeline name")}
        Tap {
            text:view.key?view.shell.t("Save"):view.shell.t("Save copy")
            enabled:!!name.text.trim() && !!templateBox.text.trim() && !view.removing
            solid:true;compact:true
            onClicked:{
                view.commitStep()
                worker.send({action:"save",id:view.key,title:name.text,steps:view.steps,showInBar:view.pinned},data=>{
                    view.update(data);view.hub.note=view.shell.t("Saved in Studio → Pipelines")
                    view.shell.rescan()
                })
            }
        }
    }
    RowLayout {
        enabled:!worker.running && !view.walking
        Repeater {
            model:view.steps
            Tap {
                required property int index
                required property var modelData
                Layout.fillWidth:true;Layout.preferredWidth:1;Layout.minimumWidth:0;compact:true
                text:(view.walking && index<view.outputs.length?"✓ ":String(index+1)+" ")+(modelData.kind==="knowledge"?view.shell.t("Search"):modelData.persona)
                active:view.walking?index===view.outputs.length:index===view.cursor
                onClicked:{view.commitStep();view.choose(index)}
            }
        }
        Tap {
            visible:!view.walking && view.steps.length<5
            text:view.shell.t("Add step");compact:true
            onClicked:{view.commitStep();view.steps=[...view.steps,view.blank()];view.choose(view.steps.length-1)}
        }
    }
    ColumnLayout {
        Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumHeight:0
        visible:!view.walking;enabled:!worker.running && !!view.steps.length
        RowLayout {
            Selector {id:kind;model:[view.shell.t("Prompt"),view.shell.t("Knowledge")];Layout.preferredWidth:view.shell.s(115)}
            Selector {id:persona;model:view.personas;Layout.fillWidth:true;Layout.minimumWidth:0;visible:kind.currentIndex===0}
            Selector {id:device;model:["Auto","CPU","GPU","NPU"];Layout.preferredWidth:view.shell.s(80);visible:persona.visible}
            Selector {id:budget;model:["128","256","384","512","768","1024","2048"];Layout.preferredWidth:view.shell.s(80);visible:persona.visible}
            Ink {text:view.shell.t("tokens");visible:persona.visible;size:11}
            Selector {
                id:collection;visible:kind.currentIndex===1;Layout.fillWidth:true
                model:view.collections.map(c=>c.name)
            }
        }
        WorkInput {
            id:templateBox;shell:view.shell
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
            hint:view.shell.t("Describe the step. Use {{input}} for the original text or {{prev}} for the last result.")
        }
        Ink {Layout.fillWidth:true;size:11;color:view.shell.muted;text:view.shell.t("{{input}} uses the original text. {{prev}} uses the previous result.")}
        Field {id:condition;Layout.fillWidth:true;maximumLength:160;placeholderText:view.shell.t("Optional · run only if the previous result contains this text")}
        RowLayout {
            Tap {text:view.shell.t("Earlier");compact:true;enabled:view.cursor>0;onClicked:view.move(view.cursor-1)}
            Tap {text:view.shell.t("Later");compact:true;enabled:view.cursor<view.steps.length-1;onClicked:view.move(view.cursor+1)}
            Tap {
                text:view.shell.t("Remove step");compact:true;enabled:view.steps.length>1
                onClicked:{
                    view.steps=view.steps.filter((_,i)=>i!==view.cursor)
                    view.choose(Math.min(view.cursor,view.steps.length-1))
                }
            }
            Item {Layout.fillWidth:true}
            Tap {
                visible:!!view.key;compact:true;danger:view.removing
                text:view.removing?view.shell.t("Confirm delete"):view.shell.t("Delete")
                onClicked:{
                    if (view.removing) worker.send({action:"delete",id:view.key},data=>{view.update(data);view.shell.rescan()})
                    else view.removing=true
                }
            }
            Tap {visible:view.removing;compact:true;text:view.shell.t("Cancel");onClicked:view.removing=false}
        }
    }
    ColumnLayout {
        Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
        visible:view.walking;enabled:!worker.running
        Ink {
            Layout.fillWidth:true;size:11;color:view.shell.muted
            text:view.finished?view.shell.t("Copy the result or turn it into an editable project task."):
                view.preview?.skip?view.shell.t("Condition did not match. Continue with the previous result."):
                view.preview?view.shell.t("Step input · local only"):view.outputs.length?view.shell.t("Previous result"):view.shell.t("Test input · kept in this panel")
        }
        WorkInput {
            id:input;shell:view.shell
            visible:!view.outputs.length && !view.preview
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
            hint:view.shell.t("Type or dictate material for this pipeline.")
        }
        WorkInput {
            shell:view.shell;readOnly:true
            visible:!!view.outputs.length || !!view.preview
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
            text:view.preview?.prompt||view.previous
        }
        RowLayout {
            Tap {
                visible:!!view.outputs.length || !!view.preview
                text:view.shell.t("Back")
                onClicked:{
                    if (view.preview) view.preview=null
                    else view.outputs=view.outputs.slice(0,-1)
                }
            }
            ProjectChoice {visible:view.finished;hub:view.hub;Layout.fillWidth:true;Layout.minimumWidth:0}
            Tap {
                visible:view.finished
                enabled:!!view.hub.projectId && !!view.previous && view.previous.length<=2200
                text:view.shell.t("Use as task");solid:true
                onClicked:view.hub.startTask(view.previous)
            }
            Item {visible:!view.finished;Layout.fillWidth:true}
            Tap {
                visible:!view.finished;solid:true;enabled:!!input.text.trim()
                text:!view.preview?view.shell.t("Preview step"):view.preview.skip?view.shell.t("Skip step"):view.shell.t("Run step")
                onClicked:view.inspectStep()
            }
        }
    }
    Ink {visible:worker.running;Layout.fillWidth:true;text:worker.status}
}
