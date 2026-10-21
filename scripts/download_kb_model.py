"""构建镜像时预置指定 revision 的模型，运行时完全离线。"""

import hashlib
import json
import shutil
import urllib.request

from blade_hub.kb.embedding import MODEL_DIR, MODEL_REVISION

FILES = (
    ("onnx/model_int8.onnx", "model_int8.onnx", "4d24e2bc01a447951524466ef533e52944bf48509e6552810bcee1a2711cb02c"),
    ("tokenizer.json", "tokenizer.json", "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
)


def main():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for remote, local, expected in FILES:
        target = MODEL_DIR / local
        temporary = target.with_suffix(".download")
        sources = (
            f"https://huggingface.co/Xenova/multilingual-e5-small/resolve/{MODEL_REVISION}/{remote}",
            f"https://modelscope.cn/models/Xenova/multilingual-e5-small/resolve/master/{remote}",
        )
        for url in sources:
            try:
                with urllib.request.urlopen(url, timeout=30) as source, temporary.open("wb") as output:
                    shutil.copyfileobj(source, output)
                with temporary.open("rb") as downloaded:
                    actual = hashlib.file_digest(downloaded, "sha256").hexdigest()
                if actual != expected:
                    raise ValueError(f"{local} checksum mismatch")
                temporary.replace(target)
                manifest[local] = actual
                break
            except Exception:
                temporary.unlink(missing_ok=True)
                if url == sources[-1]:
                    raise
    (MODEL_DIR / "manifest.json").write_text(json.dumps({"revision": MODEL_REVISION, "sha256": manifest}, indent=2))


if __name__ == "__main__":
    main()
