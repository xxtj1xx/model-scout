pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.Ui
import qs.Commons as Commons

BarWidget {
    id: root
    moduleName: "io.github.xxtj1xx.model-scout"
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight
    readonly property var popupColors:Commons.Color.popups
    readonly property var typeface:Commons.Style.font
    property bool popupOpen:false
    property int temperature:0
    property string activity:""
    property bool monitoring:true
    property var pins:[]
    readonly property string directory:{
        const location=String(Qt.resolvedUrl("./"))
        return location.startsWith("file://")?decodeURIComponent(location.slice(7)):Quickshell.env("HOME")+"/.config/omarchy/plugins/"+moduleName+"/"
    }
    function close() {popupOpen=false}
    function summon(action) {
        close()
        Quickshell.execDetached(["omarchy-shell","shell","summon",moduleName,JSON.stringify({action:action})])
    }
    Process {
        id:meter
        command:["python3","-B","-S",root.directory+"bar_status.py"]
        stdout:SplitParser {onRead:line=>{
            const data=JSON.parse(line)
            root.temperature=data.temp
            root.activity=data.devices.join(" ")
            root.monitoring=data.enabled
            root.pins=Array.isArray(data.pins)?data.pins:[]
        }}
    }
    Timer {
        interval:root.monitoring?(root.activity?4500:12000):60000
        repeat:true;triggeredOnStart:true;running:root.visible
        onTriggered:if(!meter.running)meter.running=true
    }
    BarIconButton {
        id:button;anchors.fill:parent;bar:root.bar
        text:"󰭎"
        labelText:[root.activity,root.temperature?root.temperature+"°":""].filter(Boolean).join(" ")
        active:root.temperature>=85
        tooltipText:"Model Scout  ·  "+(root.activity||"Idle")+"  ·  Right-click for selected text"
        onPressed:mouseButton=>{
            if (mouseButton===Qt.RightButton)root.popupOpen=!root.popupOpen
            else if (mouseButton===Qt.MiddleButton)root.summon("chat")
            else {root.close();Quickshell.execDetached(["omarchy-shell","shell","summon",root.moduleName])}
        }
    }
    PopupCard {
        id:popup
        anchorItem:button;bar:root.bar;owner:root;open:root.popupOpen
        contentWidth:popup.fittedContentWidth(Commons.Style.space(245))
        contentHeight:popup.fittedContentHeight(body.implicitHeight)
        Column {
            id:body;width:parent.width;spacing:Commons.Style.space(5)
            Text {
                text:"Model Scout  /  Selection";textFormat:Text.PlainText
                color:root.popupColors.text;font.family:root.typeface.family
                font.pixelSize:Commons.Style.space(12);font.bold:true
            }
            Repeater {
                model:["Summarize","Explain","Rewrite","Region OCR","Window Q&A","Chat","Hardware"]
                Rectangle {
                    required property string modelData
                    width:body.width;height:Commons.Style.space(34)
                    radius:Commons.Style.space(5)
                    color:area.containsMouse?Qt.alpha(Commons.Color.accent,.16):"transparent"
                    Text {
                        anchors.verticalCenter:parent.verticalCenter;x:Commons.Style.space(9)
                        text:parent.modelData;textFormat:Text.PlainText
                        color:root.popupColors.text;font.family:root.typeface.family
                        font.pixelSize:Commons.Style.space(13)
                    }
                    MouseArea {
                        id:area;anchors.fill:parent;hoverEnabled:true;cursorShape:Qt.PointingHandCursor
                        onClicked:root.summon(parent.modelData==="Window Q&A"?"window-qa":parent.modelData.toLowerCase().replace(" ","-"))
                    }
                }
            }
            Rectangle {
                visible:root.pins.length>0
                width:body.width;height:1
                color:Qt.alpha(root.popupColors.text,.15)
            }
            Repeater {
                model:root.pins
                Rectangle {
                    required property var modelData
                    width:body.width;height:Commons.Style.space(32)
                    radius:Commons.Style.space(5)
                    color:pinArea.containsMouse?Qt.alpha(Commons.Color.accent,.16):"transparent"
                    Text {
                        anchors.verticalCenter:parent.verticalCenter;x:Commons.Style.space(9)
                        width:parent.width-Commons.Style.space(18);elide:Text.ElideRight
                        text:"▶  "+parent.modelData.title;textFormat:Text.PlainText
                        color:Commons.Color.accent;font.family:root.typeface.family
                        font.pixelSize:Commons.Style.space(12)
                    }
                    MouseArea {
                        id:pinArea;anchors.fill:parent;hoverEnabled:true;cursorShape:Qt.PointingHandCursor
                        onClicked:root.summon("pipeline:"+parent.modelData.id)
                    }
                }
            }
        }
    }
}
