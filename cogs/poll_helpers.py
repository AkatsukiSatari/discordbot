from datetime import timedelta
import unicodedata

import discord


def open_poll(poll: discord.Poll) -> bool:
    return not poll.is_finalised() and (
        poll.expires_at is None or poll.expires_at > discord.utils.utcnow()
    )


def build_poll(question: str, choices: str, hours: int, multiple: bool) -> discord.Poll:
    question = question.strip()
    items = [item.strip() for item in choices.split("|")]
    if not 1 <= len(question) <= 300:
        raise ValueError("Câu hỏi cần từ 1 đến 300 ký tự.")
    if not 2 <= len(items) <= 10:
        raise ValueError("Nhập 2–10 lựa chọn, ngăn cách bằng dấu |. Ví dụ: Thứ bảy | Chủ nhật")
    if any(not item or len(item) > 55 for item in items):
        raise ValueError("Mỗi lựa chọn cần từ 1 đến 55 ký tự. Kiểm tra cả dấu | cuối dòng.")
    keys = {unicodedata.normalize("NFC", " ".join(item.casefold().split())) for item in items}
    if len(keys) != len(items):
        raise ValueError("Các lựa chọn bị trùng. Hãy nhập các đáp án khác nhau.")
    if not 1 <= hours <= 768:
        raise ValueError("Thời hạn cần từ 1 đến 768 giờ.")
    poll = discord.Poll(question, timedelta(hours=hours), multiple=multiple)
    for item in items:
        poll.add_answer(text=item)
    return poll
