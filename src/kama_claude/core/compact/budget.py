from __future__ import annotations

from typing import Any

TOOL_RESULT_LIMIT = 8_000
TOOL_RESULT_KEEP = 4_000


# 对消息列表中超长的 tool_result 内容做内存截断，返回处理后的新列表
def truncate_tool_results(
    messages: list[dict[str, Any]],
    limit: int = TOOL_RESULT_LIMIT,
    keep: int = TOOL_RESULT_KEEP,
) -> list[dict[str, Any]]:
    result = []
    for msg in messages:
        # 只会检查user消息，因为tool_result是user类型的
        if msg.get("role") != "user":
            result.append(msg)
            continue
        content = msg.get("content")
        # 只有content中的元素是列表才会继续，正常用户的消息都是字符串
        if not isinstance(content, list):
            result.append(msg)
            continue
        new_blocks = []
        for block in content:
            # 如果block中的type是tool_result,且content中是字符串
            if block.get("type") == "tool_result" and isinstance(block.get("content"), str):
                text = block["content"]
                if len(text) > limit:
                    #省略长度等于总长度-4000
                    omitted = len(text) - keep
                    block = dict(block)
                    #重新截断，很简单的思路吧
                    block["content"] = (
                        text[:keep]
                        + f"\n[... {omitted} chars omitted. Full output in run events.]"
                    )
            new_blocks.append(block)
        result.append({**msg, "content": new_blocks})
    return result
