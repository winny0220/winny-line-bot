"""防重複：LINE 重送（Webhook redelivery）時，同一個事件可能送來兩次。
用 webhook event ID（每個事件的追蹤號碼）當簽收簿，處理過的就跳過，避免扣點扣兩次。

簽收簿放在記憶體：伺服器只跑 1 個 gunicorn worker，重送通常在幾分鐘到幾小時內，
所以記最近 24 小時、最多 2000 筆就夠用；伺服器重開時簿子會清空（可接受的取捨）。
"""
import threading
import time
from collections import OrderedDict

TTL_SECONDS = 24 * 60 * 60
MAX_IDS = 2000

_seen = OrderedDict()   # event_id -> 第一次看到的時間
_lock = threading.Lock()


def seen_before(event_id, now=None):
    """第一次看到回傳 False（並記下來）；看過了回傳 True。沒有 ID 時一律當第一次。"""
    if not event_id:
        return False
    now = time.time() if now is None else now
    with _lock:
        # 清掉過期的（最舊的在前面）
        while _seen:
            oldest_id, ts = next(iter(_seen.items()))
            if now - ts > TTL_SECONDS or len(_seen) > MAX_IDS:
                _seen.popitem(last=False)
            else:
                break
        if event_id in _seen:
            return True
        _seen[event_id] = now
        return False


def reset():
    """測試用：清空簽收簿。"""
    with _lock:
        _seen.clear()
