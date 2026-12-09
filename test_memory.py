"""memory.py 的單元測試：用假的試算表，不需要網路與金鑰。執行：python test_memory.py"""
import os
from datetime import datetime, timedelta

import memory

os.environ.update(GOOGLE_SERVICE_ACCOUNT_JSON="{}", MEMORY_SHEET_ID="fake",
                  POINTS_NAMES="孩子甲,孩子乙", POINTS_ADMINS="Uadmin=媽咪")


class Exec:
    def __init__(self, fn): self.fn = fn
    def execute(self): return self.fn()


class FakeSheets:
    """只實作 memory.py 用到的 values().get/append/update 與 get/batchUpdate。"""
    def __init__(self):
        self.tabs = {memory.LOG_TAB: [memory.LOG_HEADER[:]], memory.MEM_TAB: [memory.MEM_HEADER[:]]}
    def get(self, spreadsheetId, fields=None):
        return Exec(lambda: {"sheets": [{"properties": {"title": t, "sheetId": i}} for i, t in enumerate(self.tabs)]})
    def batchUpdate(self, spreadsheetId, body):
        def run():
            for r in body["requests"]:
                d = r["deleteDimension"]["range"]
                tab = list(self.tabs)[d["sheetId"]]
                del self.tabs[tab][d["startIndex"]:d["endIndex"]]
        return Exec(run)
    def values(self): return self
    def _tab_and_range(self, rng):
        tab, cells = rng.split("'!")
        return tab.strip("'"), cells
    def append(self, spreadsheetId, range, valueInputOption, insertDataOption, body):
        def run():
            self.tabs[self._tab_and_range(range)[0]].extend(body["values"])
        return Exec(run)
    def update(self, **kw): return Exec(lambda: None)


def _get(self, spreadsheetId, range):
    import re
    tab, cells = self._tab_and_range(range)
    rows = self.tabs[tab]
    m = re.match(r"A(\d*):?([A-E]?)(\d*)$", cells)
    if cells == "A:A":
        out = [[r[0]] for r in rows]
    else:
        first = int(m.group(1) or 1); last = int(m.group(3) or len(rows))
        col = m.group(2)
        out = [r[:1] if col == "A" else r for r in rows[first - 1:last]]
        if first == 2 and not m.group(3):
            out = [r[:1] if col == "A" else r for r in rows[1:]]
    return Exec(lambda: {"values": out})


class ValuesProxy:
    def __init__(self, fake): self.f = fake
    def get(self, spreadsheetId, range): return _get(self.f, spreadsheetId, range)
    def append(self, **kw): return self.f.append(**kw)
    def update(self, **kw): return self.f.update(**kw)


def install():
    fake = FakeSheets()
    fake.values = lambda: ValuesProxy(fake)
    memory._ss = lambda: fake
    memory._ready = False
    memory._ensure_tabs()
    return fake


def ts(dt): return memory.fmt_ts(dt)


def test_aliases():
    m = memory.build_aliases(["小王", "小王", "媽", "阿美姨", "小屋"])
    assert m == {"小王": "家人A", "阿美姨": "家人B"}, m          # 單字名、小屋不處理
    assert memory.mask("小王和阿美姨在聊天", m) == "家人A和家人B在聊天"
    assert memory.unmask("家人B說家人A很棒", m) == "阿美姨說小王很棒"


def test_expired_count():
    now = datetime(2026, 12, 9, 12, 0, 0)
    cutoff = now - timedelta(days=30)
    old, new = ts(now - timedelta(days=31)), ts(now - timedelta(days=1))
    assert memory.count_expired([old, old, new, old], cutoff) == 2   # 遇到未過期就停
    assert memory.count_expired(["壞掉", old], cutoff) == 0          # 讀不懂的不刪


def test_recent_and_privacy():
    fake = install()
    now = memory.now_tw()
    memory.record([(ts(now - timedelta(hours=memory.HISTORY_HOURS + 1)), "G1", "group", "小王", "太久以前")])
    memory.record([(ts(now - timedelta(minutes=5)), "G1", "group", "小王", "週三要帶體育服")])
    memory.record([(ts(now - timedelta(minutes=4)), "DM1", "user", "孩子甲", "這是私訊的祕密")])   # 私訊不會被記
    assert len(fake.tabs[memory.LOG_TAB]) == 3
    memory.record([(ts(now - timedelta(minutes=3)), "G1", "group", "小屋", "收到")])
    got = memory.recent("G1")
    assert [g[2] for g in got] == ["週三要帶體育服", "收到"], got     # 超過時間範圍、私訊都不會出現
    memory.record([(ts(now), "G1", "group", "小王", "=HYPERLINK(\"x\")")])  # RAW 存成文字
    assert fake.tabs[memory.LOG_TAB][-1][4].startswith("=")


def test_purge():
    fake = install()
    now = memory.now_tw()
    memory.record([(ts(now - timedelta(days=40)), "G1", "group", "小王", "很舊")])
    memory.record([(ts(now - timedelta(days=31)), "G1", "group", "小王", "也很舊")])
    memory.record([(ts(now - timedelta(days=2)), "G1", "group", "小王", "新的")])
    memory._last_purge_day = None
    assert memory.purge() == 2
    assert [r[4] for r in fake.tabs[memory.LOG_TAB][1:]] == ["新的"]


def test_commands():
    fake = install()
    assert "記住了" in memory.handle_command("記住 育安週三有社團", "G1", "group", "媽咪", True)
    assert "只在家庭群組" in memory.handle_command("記住 這是私訊的事", "DM1", "user", "孩子甲", False)
    assert "育安週三有社團" in memory.handle_command("記憶", "G1", "group", "x", False)
    assert "私訊的事" not in memory.handle_command("記憶", "G1", "group", "x", False)
    assert "只有管理員" in memory.handle_command("忘記 1", "G1", "group", "孩子", False)
    assert "忘記了" in memory.handle_command("忘記 1", "G1", "group", "媽咪", True)
    assert memory.is_memory_command("記住清單") and not memory.is_memory_command("你記得我昨天說什麼嗎")
    assert len(memory.visible_facts("G1")) == 0


def test_prompt():
    install()
    now = memory.now_tw()
    memory.record([(ts(now - timedelta(minutes=2)), "G1", "group", "孩子甲", "孩子乙今天考試")])
    memory.handle_command("記住 孩子乙週五補習", "G1", "group", "媽咪", True)
    ctx, mapping, text = memory.build_prompt("G1", "媽咪", "小屋 孩子乙週五要幹嘛")
    for real in ("孩子甲", "孩子乙", "媽咪"):
        assert real not in ctx and real not in text, real              # 真名不會送出去
    assert "背景資料開始" in ctx and "家人" in text
    assert "孩子乙" in memory.unmask(text, mapping)


def test_search():
    rows = [
        ("2026-11-20 10:00:00", "小王", "下週三要帶體育服"),
        ("2026-11-21 10:00:00", "小屋", "週三要帶體育服喔"),      # 小屋自己的話不搜尋
        ("2026-11-22 10:00:00", "阿美", "今天晚餐吃咖哩"),
        ("2026-11-25 10:00:00", "小王", "家長會改到 12/20 下午"),
    ]
    got = memory.search(rows, "小屋 周三要帶什麼", k=6)
    assert [g[2] for g in got] == ["下週三要帶體育服"], got     # 周／週視為同一字
    assert [g[2] for g in memory.search(rows, "吳 家長會是哪天", k=6)] == ["家長會改到 12/20 下午"]
    assert memory.search(rows, "小屋 你好", k=6) == []                 # 沒有相關的就不帶
    assert memory.search(rows, "週三要帶什麼", exclude=[rows[0]], k=6) == []  # 已在最近對話裡的不重複
    assert memory.search(rows, "週三要帶什麼", k=0) == []              # k=0 關閉搜尋


def test_prompt_with_search():
    install()
    now = memory.now_tw()
    memory.record([(ts(now - timedelta(days=5)), "G1", "group", "孩子甲", "週三要帶體育服")])
    ctx, mapping, _ = memory.build_prompt("G1", "媽咪", "小屋 週三要帶什麼")
    assert "搜尋到的相關舊對話" in ctx and "體育服" in ctx and "孩子甲" not in ctx, ctx


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("OK ", name)
