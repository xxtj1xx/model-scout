pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as C
import QtQuick.Layouts

Rectangle {
    id:view
    required property var host
    property var result:null
    property string status:""
    property string partial:""
    property string caption:""
    property bool concealed:false
    property bool waiting:false
    color:host.surface
    radius:host.s(8)
    border.color:host.track
    ColumnLayout {
        anchors.fill:parent
        anchors.margins:view.host.s(14)
        spacing:view.host.s(9)
        RowLayout {
            Ink {
                Layout.fillWidth:true;elide:Text.ElideMiddle;font.bold:true
                text:view.result && !view.concealed ? (view.caption.length===1?view.caption+"  ·  ":"")+view.result.title+"  ·  "+view.result.device:view.caption
                color:view.host.accent
            }
            Tap {
                text:view.host.t("Copy");visible:!!answer.text;compact:true
                onClicked:{answer.selectAll();answer.copy();answer.deselect();view.host.notify(view.host.t("Copied"))}
            }
        }
        C.ScrollView {
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
            clip:true
            C.TextArea {
                id:answer
                text:view.waiting?"":(view.result?.text||view.partial)
                readOnly:true;selectByMouse:true;wrapMode:TextEdit.Wrap
                textFormat:TextEdit.PlainText
                color:view.host.fg
                font.family:sample.font.family
                font.pixelSize:view.host.s(13)
                background:null
                topPadding:0;bottomPadding:0;leftPadding:0
                placeholderText:view.waiting?view.host.t("Preparing both answers…"):view.status||view.host.t("Output appears here.")
                placeholderTextColor:view.host.muted
            }
        }
        Ink {
            id:sample;visible:!!view.result?.tps && !view.concealed
            Layout.fillWidth:true;color:view.host.muted;size:11
            text:view.result?.tps ? view.result.tps.toFixed(1)+" tok/s  ·  "+Math.round(view.result.ttft)+" ms first token  ·  "+view.result.seconds+" s":""
        }
    }
}
