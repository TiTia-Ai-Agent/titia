"""Where messages go out. Each channel (telegram, whatsapp) registers a sender; the scheduler and the
send_message tool use send() and never need to know how a channel works."""
import threading

_senders = {}
_lock = threading.Lock()


def register(platform, fn):
    """fn(chat_id, text) delivers one message."""
    with _lock:
        _senders[platform] = fn


def unregister(platform):
    with _lock:
        _senders.pop(platform, None)


def platforms():
    with _lock:
        return sorted(_senders)


def send(target, text):
    """target: 'telegram:123456', 'whatsapp:8801700000000'. Returns a short result string."""
    if ":" not in (target or ""):
        raise ValueError("target looks like telegram:CHAT_ID or whatsapp:PHONE_NUMBER")
    platform, chat = target.split(":", 1)
    with _lock:
        fn = _senders.get(platform)
    if not fn:
        raise ValueError(f"{platform} is not connected (turn it on under Channels)")
    fn(chat.strip(), text)
    return f"sent to {platform}"
