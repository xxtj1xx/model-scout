pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as C

ColumnLayout {
    id: view
    required property var host
    property int section:0
    property string source:""
    property bool favoritesOnly:false
    readonly property var sources:[""].concat(Array.from(new Set(host.models.map(m=>m.source))))
    readonly property var rows:host.models.filter(m=>(!favoritesOnly || host.favorite(m.key)) && (!source || m.source===source) &&
        (m.title+" "+m.format+" "+m.repo+" "+m.quant+" "+m.source+" "+m.kind+" "+m.aliases.join(" ")).toLowerCase().includes(filter.text.trim().toLowerCase()))
    readonly property var chosen:rows.find(m=>m.key===host.libraryKey) || rows[0] || null
    readonly property var updates:host.board.updates?.rows||[]
    readonly property var storage:(host.board.removed||[]).concat(host.board.orphans||[])
    spacing:host.s(12)

    onChosenChanged:if (detail) detail.contentY=0
    onSourcesChanged:if (source && !sources.includes(source)) source=""
    function focusModel(key) {
        section=0
        source="";favoritesOnly=false
        filter.clear()
        host.libraryKey=key
        Qt.callLater(()=>{
            const n=rows.findIndex(m=>m.key===key)
            if (n>=0) list.positionViewAtIndex(n,ListView.Contain)
        })
    }

    RowLayout {
        spacing:view.host.s(6)
        Repeater {
            model:[view.host.t("Models"),view.host.t("Updates")+(view.updates.length?" · "+view.updates.length:""),view.host.t("Storage")]
            Tap {
                required property string modelData
                required property int index
                text:modelData
                active:view.section===index
                onClicked:view.section=index
            }
        }
        Item {Layout.fillWidth:true}
        Ink {visible:!view.host.narrow;color:view.host.muted;text:view.host.amount(view.host.hw.disk)+" "+view.host.t("disk free")}
        Tap {text:view.host.t("Manage");onClicked:view.host.manage()}
        Tap {
            text:view.host.t("Check updates")
            enabled:view.host.online && !view.host.busy
            onClicked:{view.section=1;view.host.act(["updates"])}
        }
    }
    RowLayout {
        visible:view.section===0
        Field {id:filter;Layout.fillWidth:true;placeholderText:view.host.t("Find a local model, format or source")}
        Selector {
            model:view.sources.map(x=>x||view.host.t("All sources"))
            currentIndex:Math.max(0,view.sources.indexOf(view.source))
            onActivated:index=>view.source=view.sources[index]
        }
        Tap {
            text:"★ "+view.host.t("Favorites")
            active:view.favoritesOnly
            onClicked:view.favoritesOnly=!view.favoritesOnly
        }
        Ink {text:view.rows.length+" / "+view.host.models.length;color:view.host.muted}
    }
    RowLayout {
        visible:view.section===0
        Layout.fillWidth:true
        Layout.fillHeight:true
        Layout.minimumHeight:0
        spacing:view.host.s(15)
        ListView {
            id:list
            Layout.fillWidth:true
            Layout.fillHeight:true
            Layout.minimumHeight:0
            clip:true
            model:view.rows
            spacing:view.host.s(4)
            boundsBehavior:Flickable.StopAtBounds
            C.ScrollBar.vertical:C.ScrollBar {}
            delegate:Rectangle {
                id:row
                required property var modelData
                readonly property bool selected:view.chosen?.key===modelData.key
                width:list.width-view.host.s(12)
                height:view.host.s(69)
                radius:view.host.s(7)
                color:selected ? view.host.highlight : hover.containsMouse?view.host.track:view.host.surface
                border.color:selected||activeFocus?view.host.accent:"transparent"
                activeFocusOnTab:true
                Keys.onReturnPressed:view.host.libraryKey=modelData.key
                ColumnLayout {
                    anchors.fill:parent
                    anchors.margins:view.host.s(12)
                    spacing:view.host.s(5)
                    RowLayout {
                        Ink {
                            Layout.fillWidth:true
                            font.bold:true;size:13
                            elide:Text.ElideMiddle
                            text:(view.host.favorite(row.modelData.key)?"★  ":"")+row.modelData.title
                        }
                        Ink {text:view.host.amount(row.modelData.size);size:11;color:view.host.muted}
                    }
                    RowLayout {
                        Ink {
                            Layout.fillWidth:true
                            text:[row.modelData.source,row.modelData.quant,view.host.kindLabel(row.modelData.kind)].filter(Boolean).join("  ·  ")
                            color:view.host.muted;size:11
                        }
                        Ink {
                            text:!row.modelData.complete?view.host.t("Needs repair"):row.modelData.running||row.modelData.outside?view.host.t("Running ✓"):
                                view.host.usable(row.modelData)?view.host.testLine(row.modelData)||view.host.routeLabel(row.modelData):row.modelData.routes[0]?.blocked||view.host.t("Inventory only")
                            color:!row.modelData.complete?view.host.warn:row.modelData.running||row.modelData.outside?view.host.accent:view.host.muted
                            size:10
                        }
                    }
                }
                MouseArea {
                    id:hover
                    anchors.fill:parent;hoverEnabled:true
                    cursorShape:Qt.PointingHandCursor
                    onClicked:view.host.libraryKey=row.modelData.key
                }
            }
            Ink {visible:!list.count;anchors.centerIn:parent;text:view.host.t("No matching local models");color:view.host.muted}
        }
        Rectangle {
            visible:!!view.chosen
            Layout.preferredWidth:Math.min(view.width*.46,view.host.s(422))
            Layout.fillHeight:true
            color:view.host.surface
            radius:view.host.s(10)
            Flickable {
                id:detail
                anchors.fill:parent
                anchors.margins:view.host.s(15)
                clip:true
                contentHeight:body.implicitHeight
                boundsBehavior:Flickable.StopAtBounds
                C.ScrollBar.vertical:C.ScrollBar {}
                ColumnLayout {
                    id:body
                    readonly property var item:view.chosen||({})
                    readonly property var preferences:view.host.goals.map((goal,i)=>{
                        const votes=view.host.personal.ratings?.[goal]?.[item.key]
                        const selected=view.host.personal.defaults?.[goal]===item.key && !!item.key
                        return selected||votes ? view.host.goalLabels[i]+"  ·  "+
                            [selected?view.host.t("Default"):"",votes?votes.wins+" / "+(votes.wins+votes.losses)+" "+view.host.t("wins"):""].filter(Boolean).join("  ·  "):""
                    }).filter(Boolean)
                    width:detail.width-view.host.s(10)
                    spacing:view.host.s(11)
                    RowLayout {
                        Ink {
                            Layout.fillWidth:true
                            text:body.item.managed?view.host.t("SCOUT LIBRARY"):view.host.t("EXTERNAL  /  READ ONLY")
                            color:view.host.accent;font.bold:true;size:10;font.letterSpacing:1.1
                        }
                        Tap {
                            active:view.host.favorite(body.item.key)
                            compact:true
                            text:active?"★":"☆"
                            enabled:!view.host.busy
                            Accessible.name:active?view.host.t("Remove from favorites"):view.host.t("Add to favorites")
                            onClicked:view.host.act(["favorite",body.item.key,active?"off":"on"])
                        }
                    }
                    Ink {
                        Layout.fillWidth:true;size:16;font.bold:true
                        text:body.item.title||"";wrapMode:Text.Wrap;maximumLineCount:3
                    }
                    Ink {
                        visible:!!body.preferences.length
                        Layout.fillWidth:true;color:view.host.accent;wrapMode:Text.Wrap;size:11
                        text:body.preferences.join("\n")
                    }
                    Ink {
                        Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                        text:[body.item.source,body.item.format,body.item.quant,view.host.amount(body.item.size)].filter(Boolean).join("  ·  ")
                    }
                    Ink {
                        Layout.fillWidth:true
                        wrapMode:Text.Wrap;size:11;color:view.host.muted
                        text:body.item.location||""
                    }
                    Ink {
                        visible:!!body.item.aliases?.length;Layout.fillWidth:true
                        wrapMode:Text.Wrap;size:11;color:view.host.muted
                        text:view.host.t("Also found in")+" "+(body.item.aliases||[]).join(", ")
                    }
                    Ink {
                        Layout.fillWidth:true
                        text:body.item.issue || (!body.item.complete?view.host.t("Files missing or incomplete"):
                            (body.item.files===1?view.host.t("1 file"):(body.item.files||0)+" "+view.host.t("files"))+"  ·  "+(body.item.verified?view.host.t("Hash checked ✓"):view.host.t("Downloaded ✓")))
                        color:body.item.complete?view.host.fg:view.host.warn
                    }
                    Ink {
                        visible:!!body.item.outside
                        Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.accent
                        text:view.host.t("Running now in another app")+(body.item.outside?.context?"  ·  "+Math.round(body.item.outside.context/1024)+"K "+view.host.t("context"):"")
                    }
                    Ink {
                        visible:!!body.item.streamed
                        Layout.fillWidth:true;wrapMode:Text.Wrap;size:11;color:view.host.muted
                        text:view.host.amount(body.item.streamed)+" "+view.host.t("read from disk as needed, not kept in RAM")
                    }
                    Ink {
                        visible:!!body.item.tested;Layout.fillWidth:true;wrapMode:Text.Wrap
                        color:body.item.tested?.ok?view.host.accent:view.host.warn
                        text:view.host.testLine(body.item)+(body.item.tested?.reason?"  ·  "+body.item.tested.reason:"")
                    }
                    Rectangle {Layout.fillWidth:true;implicitHeight:1;color:view.host.track}
                    Repeater {
                        model:body.item.routes||[]
                        RowLayout {
                            id:rt
                            required property var modelData
                            Ink {text:rt.modelData.device;font.bold:true}
                            Ink {
                                Layout.fillWidth:true
                                text:rt.modelData.blocked||view.host.amount(rt.modelData.host)+" RAM"
                                color:rt.modelData.blocked?view.host.warn:view.host.muted
                                size:11
                            }
                            Ink {text:rt.modelData.measured?rt.modelData.measured.tps.toFixed(1)+" tok/s":"";size:11;color:view.host.accent}
                        }
                    }
                    Ink {
                        visible:!body.item.routes?.length
                        Layout.fillWidth:true;wrapMode:Text.Wrap;color:view.host.muted
                        text:view.host.t("Inventory only. A compatible local runner is unavailable.")
                    }
                    Flow {
                        Layout.fillWidth:true
                        spacing:view.host.s(6)
                        Tap {
                            visible:!!body.item.routes?.length && !["music","image"].includes(body.item.kind)
                            text:view.host.t("Try model");solid:true
                            enabled:view.host.usable(view.chosen) && !view.host.testing
                            onClicked:view.host.useModel(body.item.key)
                        }
                        Tap {
                            visible:["text","npu","vision"].includes(body.item.kind) && !!body.item.routes?.length
                            text:view.host.t("Chat")
                            enabled:view.host.usable(view.chosen) && !view.host.testing
                            onClicked:view.host.openChat(body.item.key)
                        }
                        Tap {
                            visible:["text","npu","vision"].includes(body.item.kind) && !!body.item.routes?.length
                            text:view.host.t("Benchmark")
                            onClicked:view.host.benchmark(body.item.key)
                        }
                    }
                    RowLayout {
                        visible:!!body.item.uid
                        Ink {
                            Layout.fillWidth:true;size:11
                            text:(body.item.running===null?view.host.t("Status unknown"):body.item.running?view.host.t("Running"):view.host.t("Stopped"))+
                                 "  ·  127.0.0.1:"+(body.item.port||"")
                            color:body.item.running?view.host.accent:view.host.muted
                        }
                        Tap {
                            text:body.item.running===null?view.host.t("Retry"):body.item.running?view.host.t("Stop"):view.host.t("Start")
                            enabled:body.item.running===null || (body.item.running ? !view.host.stopPending :
                                    !!body.item.complete && !view.host.serverPending && !view.host.lib.busy &&
                                    !!view.host.hw.runtimes?.includes(body.item.engine))
                            onClicked:{
                                if (body.item.running===null) view.host.rescan()
                                else view.host.act([body.item.running?"stop":"start",body.item.uid])
                            }
                        }
                    }
                    Rectangle {Layout.fillWidth:true;implicitHeight:1;color:view.host.track}
                    Flow {
                        Layout.fillWidth:true
                        spacing:view.host.s(5)
                        Tap {
                            text:view.host.t("Verify");compact:true
                            enabled:!view.host.busy && !view.host.testing
                            onClicked:view.host.act(["verify",body.item.key])
                        }
                        Tap {
                            text:view.host.t("Move");compact:true;visible:!!body.item.managed
                            enabled:!!body.item.complete && !body.item.running && !view.host.testing && !view.host.benchmarking
                            onClicked:view.host.manage(body.item.key)
                        }
                        Tap {
                            text:view.host.t("Repair");compact:true;visible:!!body.item.managed && !body.item.imported
                            enabled:view.host.online && !view.host.busy && !body.item.running && !view.host.testing && !view.host.benchmarking
                            onClicked:view.host.confirm(view.host.t("Repair model?"),
                                body.item.title+"\n"+view.host.t("Verify the original files and download only missing or damaged parts."),
                                view.host.t("Repair"),["repair",body.item.key])
                        }
                        Tap {
                            text:view.host.t("Remove");compact:true;danger:true
                            visible:!!body.item.managed
                            enabled:!view.host.busy && !body.item.running && !view.host.testing && !view.host.benchmarking
                            onClicked:view.host.confirm(view.host.t("Move to Recently removed?"),
                                body.item.title+"\n"+view.host.t("You can restore this model from Storage. Space is freed only after permanent deletion.")+
                                    "\n"+view.host.t("Reclaimable")+"  ·  "+view.host.amount(body.item.reclaim),
                                view.host.t("Remove"),["remove",body.item.key,body.item.signature],true)
                        }
                    }
                }
            }
        }
    }
    ColumnLayout {
        visible:view.section!==0
        Layout.fillHeight:true;Layout.minimumHeight:0;Layout.fillWidth:true
        spacing:view.host.s(12)
        Ink {
            Layout.fillWidth:true
            size:15;font.bold:true
            text:view.section===1?view.host.t("Available model updates"):view.host.t("Storage and recovery")
        }
        Ink {
            Layout.fillWidth:true
            color:view.host.muted;wrapMode:Text.Wrap
            text:view.section===1 ? view.host.t("Updates install alongside the original.")+"  ·  "+
                (view.host.board.updates?.at?view.host.date(view.host.board.updates.at):view.host.t("Not checked"))+
                (view.host.board.updates?.errors?"  ·  "+view.host.board.updates.errors+" "+view.host.t("unavailable"):"") :
                view.host.t("Managed")+" "+view.host.amount(view.host.board.usage?.managed)+"  ·  "+
                view.host.t("Shared")+" "+view.host.amount(view.host.board.usage?.shared)+"  ·  "+
                view.host.t("Read-only")+" "+view.host.amount(view.host.board.usage?.external)
        }
        ListView {
            id:changes
            clip:true;Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumHeight:0
            model:view.section===1?view.updates:view.storage
            spacing:view.host.s(7)
            C.ScrollBar.vertical:C.ScrollBar {}
            delegate:Rectangle {
                id:change
                required property var modelData
                width:changes.width-view.host.s(12);height:view.host.s(77)
                radius:view.host.s(8);color:view.host.surface
                RowLayout {
                    anchors.fill:parent;anchors.margins:view.host.s(14)
                    ColumnLayout {
                        Layout.fillWidth:true
                        Ink {Layout.fillWidth:true;text:change.modelData.repo || change.modelData.title || view.host.t("Old partial download");font.bold:true;elide:Text.ElideMiddle}
                        Ink {
                            Layout.fillWidth:true;color:view.host.muted;size:11
                            text:(change.modelData.stale?view.host.t("Cached")+" · ":"")+
                                 (change.modelData.reason?change.modelData.reason+" · "+change.modelData.quant:
                                 change.modelData.stamp?view.host.t("Unclaimed transfer"):view.host.t("Recently removed"))+"  ·  "+view.host.amount(change.modelData.size)
                        }
                    }
                    Tap {
                        text:view.host.t("Review")
                        visible:!!change.modelData.revision;enabled:view.host.online && !view.host.busy
                        onClicked:view.host.act(["preview","upgrade",change.modelData.key,change.modelData.revision])
                    }
                    Tap {
                        text:view.host.t("Restore");visible:!!change.modelData.at
                        onClicked:view.host.act(["restore",change.modelData.key])
                    }
                    Tap {
                        text:view.host.t("Delete");danger:true;visible:!change.modelData.revision
                        onClicked:view.host.confirm(view.host.t("Permanently delete files?"),
                            (change.modelData.title||view.host.t("Old partial download"))+"\n"+view.host.amount(change.modelData.size)+"  ·  "+view.host.t("This cannot be undone."),
                            view.host.t("Delete"),change.modelData.stamp?["clear_part",change.modelData.key,change.modelData.stamp]:
                            ["purge",change.modelData.key,String(change.modelData.at)],true)
                    }
                }
            }
            Ink {
                anchors.centerIn:parent;visible:!changes.count;color:view.host.muted
                text:view.section===1?view.host.t("No pending updates"):view.host.t("Nothing to reclaim")
            }
        }
    }
}
