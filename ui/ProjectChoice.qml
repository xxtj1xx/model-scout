pragma ComponentBehavior: Bound
import QtQuick

Selector {
    id:choice
    required property var hub
    model:hub.projects.length?hub.projects.map(p=>p.name):[hub.host.t("Choose project")]
    currentIndex:Math.max(0,hub.projects.findIndex(p=>p.id===hub.projectId))
    onActivated:index=>{
        if (hub.projects.length) hub.projectId=hub.projects[index].id
        else hub.open(3)
    }
    onVisibleChanged:if (visible && !hub.projects.length) Qt.callLater(()=>{if (visible && !hub.projects.length) hub.getProjects()})
}
