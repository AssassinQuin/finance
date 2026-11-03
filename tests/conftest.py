"""Pytest 全局配置：在任何 fcli import 前把数据目录指到 tmp，避免污染 ~/.fcli。"""

import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="fcli-test-")
os.environ.setdefault("FCLI_DATA_DIR", _TMP)
