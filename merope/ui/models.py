"""DictListModel: a QAbstractListModel over a list of dicts, diffed by id so QML delegates keep their state.

    model = DictListModel(roles=["id", "title", "state"])   # roles optional: derived from the first items
    model.set_items([{"id": "a", "title": "One", "state": "Done"}, ...])   # GUI thread only (use app.ui)

QML sees one role per key (`model.title` or just `title` in a delegate), plus `count` and `get(row)` / `indexOf(id)`.
"""
from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Property, Qt, Signal, Slot

_BASE = Qt.UserRole + 1


class DictListModel(QAbstractListModel):
    countChanged = Signal()

    def __init__(self, roles=None, id_key: str = "id", parent=None):
        super().__init__(parent)
        self._id = id_key
        self._items: list[dict] = []
        self._roles: list[str] = list(roles or [])
        if self._roles and id_key not in self._roles:
            self._roles.insert(0, id_key)

    # ------------------------------------------------------------------ Qt model API
    def rowCount(self, parent=QModelIndex()):  # noqa: B008
        return 0 if parent.isValid() else len(self._items)

    def roleNames(self):
        return {_BASE + i: QByteArray(name.encode()) for i, name in enumerate(self._roles)}

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        item = self._items[index.row()]
        if role == Qt.DisplayRole:
            return item.get("title", item.get(self._id))
        i = role - _BASE
        if 0 <= i < len(self._roles):
            return item.get(self._roles[i])
        return None

    def _get_count(self):
        return len(self._items)

    count = Property(int, _get_count, notify=countChanged)

    @Slot(int, result="QVariantMap")
    def get(self, row: int) -> dict:
        return dict(self._items[row]) if 0 <= row < len(self._items) else {}

    @Slot(str, result=int)
    def indexOf(self, item_id: str) -> int:
        for i, it in enumerate(self._items):
            if str(it.get(self._id)) == str(item_id):
                return i
        return -1

    # ------------------------------------------------------------------ Python API
    def items(self) -> list[dict]:
        return [dict(x) for x in self._items]

    def set_items(self, items):
        """Replace the contents, emitting minimal remove / move / insert / dataChanged signals."""
        new = [dict(x) for x in items]
        for x in new:
            if self._id not in x:
                raise ValueError(f"DictListModel item without {self._id!r}: {x}")
        before = len(self._items)
        keys = []
        for x in new:
            keys += [k for k in x if k not in keys]
        missing = [k for k in keys if k not in self._roles]
        if missing:  # new keys: roles are fixed per reset, so reset once
            self.beginResetModel()
            self._roles += missing
            if self._id not in self._roles:
                self._roles.insert(0, self._id)
            self._items = new
            self.endResetModel()
        else:
            self._diff(new)
        if len(self._items) != before:
            self.countChanged.emit()

    def _diff(self, new: list[dict]):
        new_ids = [str(x[self._id]) for x in new]
        keep = set(new_ids)
        # 1. removals (bottom up)
        for row in range(len(self._items) - 1, -1, -1):
            if str(self._items[row][self._id]) not in keep:
                self.beginRemoveRows(QModelIndex(), row, row)
                del self._items[row]
                self.endRemoveRows()
        # 2. walk the target order: move existing rows into place or insert new ones, then update data
        for i, item in enumerate(new):
            iid = new_ids[i]
            cur = next((r for r in range(i, len(self._items)) if str(self._items[r][self._id]) == iid), -1)
            if cur == -1:
                self.beginInsertRows(QModelIndex(), i, i)
                self._items.insert(i, item)
                self.endInsertRows()
                continue
            if cur != i:
                self.beginMoveRows(QModelIndex(), cur, cur, QModelIndex(), i)
                self._items.insert(i, self._items.pop(cur))
                self.endMoveRows()
            if self._items[i] != item:
                changed = [_BASE + self._roles.index(k) for k in set(item) | set(self._items[i])
                           if k in self._roles and item.get(k) != self._items[i].get(k)]
                self._items[i] = item
                idx = self.index(i, 0)
                self.dataChanged.emit(idx, idx, changed)

    def upsert(self, item: dict):
        """Insert or update one item (appended when new)."""
        items = self.items()
        for i, x in enumerate(items):
            if str(x[self._id]) == str(item[self._id]):
                items[i] = {**x, **item}
                break
        else:
            items.append(item)
        self.set_items(items)

    def remove(self, item_id):
        self.set_items([x for x in self._items if str(x[self._id]) != str(item_id)])
