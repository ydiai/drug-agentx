"""每位使用者的短期狀態（藥品清單、對話歷史）。記憶體 + TTL；多實例部署請換成 Redis。"""
from __future__ import annotations

import time
from collections import OrderedDict

TTL = 30 * 60
MAX_USERS = 5000


class Store:
    def __init__(self) -> None:
        self._d: OrderedDict[str, dict] = OrderedDict()

    def _get(self, uid: str) -> dict:
        now = time.time()
        for k in [k for k, v in self._d.items() if now - v["t"] > TTL]:
            del self._d[k]
        if uid not in self._d:
            self._d[uid] = {"t": now, "basket": [], "history": []}
            while len(self._d) > MAX_USERS:
                self._d.popitem(last=False)
        s = self._d[uid]
        s["t"] = now
        self._d.move_to_end(uid)
        return s

    def basket(self, uid: str) -> list[str]:
        return self._get(uid)["basket"]

    def add(self, uid: str, names: list[str]) -> list[str]:
        b = self._get(uid)["basket"]
        for n in names:
            if n and n not in b:
                b.append(n)
        return b

    def clear(self, uid: str) -> None:
        s = self._get(uid)
        s["basket"].clear()
        s["history"].clear()

    def history(self, uid: str) -> list[dict]:
        return self._get(uid)["history"]

    def push(self, uid: str, role: str, text: str) -> None:
        h = self._get(uid)["history"]
        h.append({"role": role, "content": text})
        del h[:-8]
        while h and h[0]["role"] != "user":
            h.pop(0)


store = Store()
