# coding=utf-8
"""音素模糊纠错（按读音抓错字，替换为热词的正确写法）

代码移植自 CapsWriter-Offline（MIT License, Copyright (c) 2026 Haujet Zhao），
许可证副本见 app/qwen_asr/LICENSE-CapsWriter-Offline.txt。五个文件原样未改，
只有本 __init__.py 是我们自己的。

原理：热词表只维护"正确的词"，转写文本拆成音素序列（声母/韵母/声调），
与热词做模糊匹配（前后鼻音/平翘舌等易混音对算半价差异），相似度过阈值
即替换——一个热词通杀它的所有同音/近音错法，引擎无关。

依赖：pypinyin + rapidfuzz（numba 可选，缺了自动走纯 Python 兜底）。
"""
import logging

logger = logging.getLogger("phoneme_fix")
