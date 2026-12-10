"""dedup.py 的單元測試：不需要網路與金鑰。執行：python test_dedup.py"""
import dedup


def test_first_then_duplicate():
    dedup.reset()
    assert dedup.seen_before("evt-1", now=1000) is False   # 第一次：處理
    assert dedup.seen_before("evt-1", now=1001) is True    # 重送：跳過
    assert dedup.seen_before("evt-2", now=1002) is False   # 別的事件：處理


def test_missing_id_never_blocked():
    dedup.reset()
    assert dedup.seen_before(None) is False
    assert dedup.seen_before("") is False
    assert dedup.seen_before(None) is False                # 沒 ID 不能誤擋


def test_expired_id_is_forgotten():
    dedup.reset()
    dedup.seen_before("evt-old", now=0)
    later = dedup.TTL_SECONDS + 1
    assert dedup.seen_before("evt-old", now=later) is False  # 超過 24 小時就忘記


def test_size_cap():
    dedup.reset()
    for i in range(dedup.MAX_IDS + 50):
        dedup.seen_before(f"e{i}", now=100)
    assert len(dedup._seen) <= dedup.MAX_IDS + 1


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("✅", t.__name__)
    print(f"全部通過：{len(tests)} 項")
