pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

Item {
    id:plot
    required property var host
    required property var rows
    required property string metric
    property string unit:""
    property string label:""
    property real floorValue:0
    property real ceiling:0
    property bool chronological:true
    property color line:host.accent
    readonly property var points:rows.map(r=>r[metric]!=null && isFinite(r[metric])?Number(r[metric]):null)
    readonly property var values:points.filter(x=>x!==null)
    readonly property real lowerBound:Math.min(floorValue,...values)
    readonly property real upperBound:Math.max(lowerBound+1,ceiling,...values)
    readonly property int selected:!rows.length?-1:tracking.containsMouse?
        Math.max(0,Math.min(rows.length-1,Math.round((tracking.mouseX-host.s(5))*(rows.length-1)/
                 Math.max(1,tracking.width-host.s(10))))):rows.length-1
    readonly property var row:selected>=0?rows[selected]:null
    readonly property string value:selected<0||points[selected]==null?"—":points[selected].toFixed(1)+unit
    implicitHeight:host.s(135)
    function invalidate() {if (canvas && canvas.available && visible) canvas.requestPaint()}
    onPointsChanged:invalidate()
    onSelectedChanged:invalidate()
    onUpperBoundChanged:invalidate()
    onLowerBoundChanged:invalidate()
    onLineChanged:invalidate()
    onVisibleChanged:invalidate()
    ColumnLayout {
        anchors.fill:parent
        spacing:plot.host.s(4)
        RowLayout {
            Ink {text:plot.label;size:11;color:plot.host.muted}
            Ink {text:plot.value;font.bold:true;size:15;color:plot.line}
            Item {Layout.fillWidth:true}
            Ink {visible:!!plot.row;size:10;color:plot.host.muted;text:plot.host.date(plot.row?.at)}
        }
        Canvas {
            id:canvas
            Layout.fillWidth:true;Layout.fillHeight:true
            Layout.minimumHeight:0
            onAvailableChanged:if (available) requestPaint()
            onWidthChanged:plot.invalidate()
            onHeightChanged:plot.invalidate()
            onPaint:{
                const ctx=getContext("2d")
                ctx.clearRect(0,0,width,height)
                const margin=plot.host.s(5)
                const h=height-2*margin
                const w=width-2*margin
                if (h<=0 || w<=0) return
                const x=i=>margin+(plot.points.length<=1?w/2:i*w/(plot.points.length-1))
                const y=v=>margin+h*(1-(v-plot.lowerBound)/(plot.upperBound-plot.lowerBound))
                ctx.strokeStyle=plot.host.track
                ctx.lineWidth=1
                ctx.beginPath()
                for (let i=0;i<=3;i++) {
                    let a=margin+i*h/3
                    ctx.moveTo(0,a);ctx.lineTo(width,a)
                }
                ctx.stroke()
                if (!plot.values.length) return
                ctx.lineWidth=plot.host.s(2)
                ctx.strokeStyle=plot.line
                ctx.lineCap="round";ctx.lineJoin="round"
                ctx.beginPath()
                let last=false
                for(let i=0;i<plot.points.length;i++) {
                    const v=plot.points[i]
                    if(v===null){last=false;continue}
                    if(plot.chronological && i && plot.rows[i].at-plot.rows[i-1].at>75) last=false
                    if(last) ctx.lineTo(x(i),y(v))
                    else {ctx.moveTo(x(i),y(v));ctx.lineTo(x(i)+.1,y(v))}
                    last=true
                }
                ctx.stroke()
                const idx=plot.selected
                if(idx>=0 && plot.points[idx]!=null) {
                    const pos=x(idx)
                    ctx.beginPath();ctx.moveTo(pos,margin);ctx.lineTo(pos,height-margin)
                    ctx.strokeStyle=plot.host.muted;ctx.lineWidth=1;ctx.stroke()
                    ctx.beginPath();ctx.arc(pos,y(plot.points[idx]),plot.host.s(3.6),0,Math.PI*2)
                    ctx.fillStyle=plot.line;ctx.fill()
                }
            }
            MouseArea {
                id:tracking
                anchors.fill:parent
                hoverEnabled:true
                acceptedButtons:Qt.NoButton
                cursorShape:Qt.CrossCursor
            }
            Ink {
                anchors.centerIn:parent
                visible:!plot.values.length
                text:plot.host.t("No readings available");size:11;color:plot.host.muted
            }
        }
    }
}
