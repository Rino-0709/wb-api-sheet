"""Split escaped Telegram HTML without breaking tags or character entities."""

import re


def split_html(text: str, limit: int = 3500) -> list[str]:
    chunks, stack = [], []
    current = ""
    for token in re.findall(r"<[^>]+>|&(?:#\d+|#x[0-9a-fA-F]+|\w+);|.", text, re.S):
        closing = "".join(f"</{name}>" for name, _ in reversed(stack))
        if len(current) + len(token) + len(closing) + 20 > limit:
            chunks.append(current + closing)
            current = "".join(tag for _, tag in stack)
        current += token
        if token.startswith("</"):
            stack.pop()
        elif token.startswith("<"):
            stack.append((token[1:-1].split()[0], token))
    if current:
        chunks.append(current)
    return chunks


async def answer_html(message, text: str, **kwargs) -> None:
    chunks = split_html(text)
    for index, chunk in enumerate(chunks):
        options = dict(kwargs)
        if index < len(chunks) - 1:
            options.pop("reply_markup", None)
        await message.answer(chunk, parse_mode="HTML", **options)
