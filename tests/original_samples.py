"""用于文件完整性测试的三类真实样例和各自的入库指纹。"""

from functools import lru_cache
from pathlib import Path

from dspm.bpcheck import inspect_blueprint_text, inspect_dyson_text, inspect_mecha_bytes


@lru_cache(maxsize=3)
def original_sample(kind="factory"):
    root = Path(__file__).parent / "fixtures"
    if kind == "mecha":
        data = (root / "blueprint_mecha.mecha").read_bytes()
        return inspect_mecha_bytes(data)["fingerprint"], data
    filename, inspect = {"factory": ("blueprint1.txt", inspect_blueprint_text),
                         "dyson_sphere": ("blueprint_dyson.txt", inspect_dyson_text)}[kind]
    meta = inspect((root / filename).read_text(encoding="utf-8-sig"))
    return meta["fingerprint"], meta["text"].encode("utf-8")
