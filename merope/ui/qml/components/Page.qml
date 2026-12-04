import QtQuick

// Base for sidebar pages and settings sub-pages. Main.qml sets `backend` (the QObject registered with the page,
// or null) and `args` (from app.open_page(id, **args) / Merope.openPage), then calls opened(args).
// compact: true when the page is shown in the island (500 wide, Island.qml); pages may opt into a tighter layout.
Item {
    id: page
    property QtObject backend: null
    property var args: ({})
    property string pageId: ""
    property string title: ""
    property bool compact: false
    signal openedWith(var args)
    function opened(a) { page.args = a || {}; page.openedWith(page.args) }
}
