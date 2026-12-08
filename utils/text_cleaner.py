"""
文本清洗工具
企业级预处理流水线：去除脏数据、统一格式、修复断句，从源头提升检索准确率
"""
import re


def clean_text(text: str) -> str:
    """
    标准清洗流水线，按优先级依次执行
    :param text: 原始提取文本
    :return: 清洗后的干净文本
    """
    if not text:
        return ""

    # 1. 去除不可见控制字符、零宽字符
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]', '', text)
    text = re.sub(r'[\u200b\u200c\u200d\u200e\u200f\ufeff]', '', text)

    # 2. 统一换行符
    text = text.replace('\r\n', '\n').replace('\r', '\n')

    # 3. 修复 PDF 提取导致的非正常断句（行尾无标点的换行合并）
    lines = text.split('\n')
    merged_lines = []
    buffer = ""
    for line in lines:
        line = line.strip()
        if not line:
            if buffer:
                merged_lines.append(buffer)
                buffer = ""
            merged_lines.append("")
            continue

        # 行尾是标点，认为句子结束，保留换行
        if re.search(r'[。！？；：.!?;:]$', line):
            if buffer:
                buffer += line
                merged_lines.append(buffer)
                buffer = ""
            else:
                merged_lines.append(line)
        else:
            # 句子未结束，和下一行合并
            buffer += line

    if buffer:
        merged_lines.append(buffer)
    text = '\n'.join(merged_lines)

    # 4. 压缩多余空行：连续多个空行合并为一个
    text = re.sub(r'\n{3,}', '\n\n', text)

    # 5. 压缩连续空格、制表符
    text = re.sub(r'[ \t]+', ' ', text)

    # 6. 去除每行首尾空格
    lines = [line.strip() for line in text.split('\n')]
    text = '\n'.join(lines)

    return text.strip()
