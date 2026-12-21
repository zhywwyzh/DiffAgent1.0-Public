from __future__ import annotations

import re
from bisect import bisect_right
from typing import Dict, List, Tuple


# =========================
# Markdown 标题识别
# =========================

ATX_HEADER = re.compile(r"^(#{1,6})\s+(.+)")
SETEXT_UNDERLINE = re.compile(r"^([=-]{3,})\s*$")


# =========================
# Heading Heuristic (txt/docx)
# =========================

LOWER_WORD = re.compile(r"\b[a-z]{3,}\b")


def _looks_like_heading(
    line: str,
    max_len: int = 80,
    max_lower_words: int = 2,
) -> bool:
    stripped = line.strip()
    if not stripped:
        return False

    if len(stripped) > max_len:
        return False

    # 末尾标点更像正文句子
    if stripped.endswith((".", "?", "!", ":", ";")):
        return False

    # 小写英文单词太多更像正文
    if len(LOWER_WORD.findall(stripped)) > max_lower_words:
        return False

    return True


def _is_docx_heading(line: str) -> bool:
    return _looks_like_heading(line, max_len=80, max_lower_words=2)


def _is_txt_heading(line: str) -> bool:
    return _looks_like_heading(line, max_len=80, max_lower_words=3)


# =========================
# 结构切分：按标题/段落切 sections（行区间）
# =========================

def _split_markdown_sections_from_lines(lines: List[str]) -> List[Tuple[int, int]]:
    """
    返回 [(start_line, end_line)] 区间（基于 0-based 行号，end 为开区间）
    """
    header_lines: List[int] = []

    for i, line in enumerate(lines):
        if ATX_HEADER.match(line):
            header_lines.append(i)
        elif i + 1 < len(lines) and SETEXT_UNDERLINE.match(lines[i + 1]):
            header_lines.append(i)

    if not header_lines:
        return [(0, len(lines))]

    sections: List[Tuple[int, int]] = []

    # 前言
    if header_lines[0] != 0:
        sections.append((0, header_lines[0]))

    for i, start in enumerate(header_lines):
        end = header_lines[i + 1] if i + 1 < len(header_lines) else len(lines)
        sections.append((start, end))

    return sections


def _split_paragraph_sections_from_lines(lines: List[str], mode: str) -> List[Tuple[int, int]]:
    """
    对 txt/docx：用 heading heuristic 将文本分成若干“段落块”
    """
    sections: List[Tuple[int, int]] = []
    current_start = 0

    for i, line in enumerate(lines):
        if mode == "docx":
            is_heading = _is_docx_heading(line)
        else:
            is_heading = _is_txt_heading(line)

        if is_heading and i != current_start:
            sections.append((current_start, i))
            current_start = i

    sections.append((current_start, len(lines)))
    return sections


# =========================
# 高性能滑窗：纯行级操作（避免 O(n^2) 的 count/join）
# =========================

def _build_offsets_for_lines(lines: List[str], start: int, end: int) -> List[int]:
    """
    构建 section 内的行边界 offsets（字符偏移）。
    offsets[k] 表示：section 中前 k 行（0..k-1）+ 各自 \n 之后的累计字符数。
    - offsets 长度为 n_lines+1，offsets[0]=0，offsets[-1]=total_len
    """
    offsets = [0]
    total = 0
    # 统一按 “行 + '\n'” 估算长度；对最后一行也加 1（只影响边界近似，不影响行号正确性）
    for i in range(start, end):
        total += len(lines[i]) + 1
        offsets.append(total)
    return offsets


def _smart_sliding_lines(
    lines: List[str],
    start: int,
    end: int,
    chunk_size: int,
    chunk_overlap: int,
) -> List[Tuple[int, int]]:
    """
    在行边界做滑动窗口：
    - 优先在“段落空行”边界切（空行之后）
    - 否则在行边界切
    - overlap 用字符数近似映射回行边界
    """
    n_lines = end - start
    if n_lines <= 0:
        return []

    offsets = _build_offsets_for_lines(lines, start, end)
    total_len = offsets[-1]

    if total_len <= chunk_size:
        return [(start, end)]

    # 段落边界：空行的“后一个行边界”（也就是 offsets[idx+1]）
    para_boundaries: List[int] = []
    for i in range(start, end):
        if not lines[i].strip():
            # boundary after this empty line => include empty line in previous chunk
            local_idx = (i - start) + 1
            para_boundaries.append(offsets[local_idx])

    chunks: List[Tuple[int, int]] = []
    pos = 0

    # 防止极端参数导致死循环（比如 overlap >= chunk_size）
    step = max(1, chunk_size - max(0, chunk_overlap))
    max_iters = max(10_000, (total_len // step) + 10)

    it = 0
    while pos < total_len and it < max_iters:
        it += 1
        ideal_end = min(pos + chunk_size, total_len)

        # 默认切在 <= ideal_end 的最大行边界
        cut = offsets[bisect_right(offsets, ideal_end) - 1]

        # 试图在段落边界切（必须在 (pos, ideal_end] 之间）
        if para_boundaries:
            j = bisect_right(para_boundaries, ideal_end) - 1
            if j >= 0:
                candidate = para_boundaries[j]
                if candidate > pos:
                    cut = candidate

        # 如果 cut 没有推进（可能是 pos 恰好落在 boundary），强制至少前进一行
        if cut <= pos:
            k = bisect_right(offsets, pos)  # 下一条边界
            if k < len(offsets):
                cut = offsets[k]
            else:
                cut = total_len

        # 将 pos/cut 映射为行号区间
        start_idx = bisect_right(offsets, pos) - 1
        end_idx = bisect_right(offsets, cut) - 1

        # 保底：至少包含 1 行
        if end_idx <= start_idx:
            end_idx = min(start_idx + 1, n_lines)
            cut = offsets[end_idx]

        chunk_line_start = start + start_idx
        chunk_line_end = start + end_idx
        chunks.append((chunk_line_start, chunk_line_end))

        if cut >= total_len:
            break

        # overlap：回退 chunk_overlap 个字符，并对齐到行边界
        next_pos = max(0, cut - max(0, chunk_overlap))
        next_pos = offsets[bisect_right(offsets, next_pos) - 1]

        # 防止 next_pos == pos 造成卡住（在 overlap 很大时可能发生）
        if next_pos >= cut:
            next_pos = offsets[max(0, end_idx - 1)]
        if next_pos == pos:
            next_pos = offsets[min(end_idx, n_lines)]

        pos = next_pos

    return chunks


# =========================
# 主函数
# =========================

def chunk_text(
    text: str,
    chunk_size: int,
    chunk_overlap: int,
    file_suffix: str,
    min_chunk_chars: int = 200,
) -> List[Dict[str, object]]:
    """
    输出：
    [{
        "text": "...",
        "line_start": 1-based,
        "line_end": end (保持与原实现一致：这里 end 是 0-based 开区间值)
    }]
    """
    if not text or not text.strip():
        return []

    # 只 split 一次
    lines = text.splitlines()

    # 预计算每行长度前缀，用于 O(1) 估算任意区间字符长度（避免循环 join）
    # 与 offsets 一致，按 “行 + '\n'” 估算
    line_lens = [len(l) + 1 for l in lines]
    prefix = [0]
    s = 0
    for ln in line_lens:
        s += ln
        prefix.append(s)

    def range_len(a: int, b: int) -> int:
        return prefix[b] - prefix[a]

    # -------- 1️⃣ 结构分块（sections）--------
    if file_suffix == ".md":
        sections = _split_markdown_sections_from_lines(lines)
    elif file_suffix == ".docx":
        sections = _split_paragraph_sections_from_lines(lines, "docx")
    else:
        sections = _split_paragraph_sections_from_lines(lines, "txt")

    raw_chunks: List[Tuple[int, int]] = []

    # -------- 2️⃣ 过长 section 再滑窗 --------
    for start, end in sections:
        if start >= end:
            continue

        if range_len(start, end) <= chunk_size:
            raw_chunks.append((start, end))
        else:
            raw_chunks.extend(
                _smart_sliding_lines(
                    lines,
                    start,
                    end,
                    chunk_size,
                    chunk_overlap,
                )
            )

    # -------- 3️⃣ 合并过短 chunk（尽量减少碎片）--------
    merged_chunks: List[Tuple[int, int]] = []
    buffer: List[int] | None = None

    for start, end in raw_chunks:
        # 跳过空白块：避免 join，快速判断区间是否有非空行
        has_nonempty = False
        for i in range(start, end):
            if lines[i].strip():
                has_nonempty = True
                break
        if not has_nonempty:
            continue

        if buffer is None:
            buffer = [start, end]
            continue

        # 如果 buffer 太短，就继续合并
        if range_len(buffer[0], buffer[1]) < min_chunk_chars:
            buffer[1] = end
        else:
            merged_chunks.append((buffer[0], buffer[1]))
            buffer = [start, end]

    if buffer:
        merged_chunks.append((buffer[0], buffer[1]))

    # -------- 4️⃣ 构建最终输出（此处才 join）--------
    final_chunks: List[Dict[str, object]] = []
    for start, end in merged_chunks:
        chunk_text_val = "\n".join(lines[start:end]).strip()
        if not chunk_text_val:
            continue
        final_chunks.append(
            {
                "text": chunk_text_val,
                "line_start": start + 1,  # 1-based
                "line_end": end,          # 与原逻辑一致：end 是 0-based 开区间值
            }
        )

    return final_chunks