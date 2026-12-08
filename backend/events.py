import json
import queue
import threading

class EventHub:
    def __init__(self):
        self._lock = threading.Lock()
        self._clients = {}  # user_id -> set(Queue)

    def subscribe(self, user_id: int):
        q = queue.Queue(maxsize=120)
        with self._lock:
            self._clients.setdefault(user_id, set()).add(q)
        return q

    def unsubscribe(self, user_id: int, q):
        with self._lock:
            if user_id in self._clients:
                self._clients[user_id].discard(q)
                if not self._clients[user_id]:
                    del self._clients[user_id]

    def is_online(self, user_id: int) -> bool:
        with self._lock:
            return user_id in self._clients and len(self._clients[user_id]) > 0

    def push(self, user_ids, event_type: str, payload: dict):
        msg = f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
        with self._lock:
            for uid in set(user_ids):
                for q in list(self._clients.get(uid, ())):
                    try:
                        q.put_nowait(msg)
                    except queue.Full:
                        pass

hub = EventHub()
