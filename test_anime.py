"""persona.py 動畫抽籤的單元測試：不需要網路與金鑰。執行：python test_anime.py"""
import random
from collections import Counter

import persona


def test_rate_about_one_third():
    persona._last_work = None
    rng = random.Random(42)
    used = sum(persona.pick_anime(rng) is not None for _ in range(3000))
    assert 850 < used < 1150, used          # 約 1000 次（三分之一）


def test_never_same_twice_in_a_row():
    persona._last_work = None
    rng = random.Random(7)
    picks = [w for w in (persona.pick_anime(rng) for _ in range(3000)) if w]
    assert all(a != b for a, b in zip(picks, picks[1:]))


def test_all_works_get_a_turn():
    persona._last_work = None
    rng = random.Random(1)
    count = Counter(w for w in (persona.pick_anime(rng) for _ in range(3000)) if w)
    assert set(count) == set(persona.ANIME_WORKS)
    assert max(count.values()) < 2 * min(count.values())   # 沒有哪部特別多


def test_note_format():
    class Never:          # 永遠抽到「不用」
        def random(self): return 0.99
    assert persona.anime_note(Never()) == "（本次動畫：不用）\n"


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("✅", t.__name__)
    print(f"全部通過：{len(tests)} 項")
