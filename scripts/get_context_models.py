"""Restore pinned public context-model files omitted by a source-only checkout."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]/"assets"
FILES={
 "e5.onnx":("https://huggingface.co/Xenova/multilingual-e5-small/resolve/main/onnx/model_quantized.onnx?download=true",
            "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"),
 "tokenizer.json":("https://huggingface.co/Xenova/multilingual-e5-small/resolve/main/tokenizer.json?download=true",
                   "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
 "mobilenetv2-12.onnx":("https://huggingface.co/onnxmodelzoo/mobilenetv2-12/resolve/main/mobilenetv2-12.onnx?download=true",
                      "c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5"),
 "imagenet_classes.txt":("https://raw.githubusercontent.com/pytorch/hub/master/imagenet_classes.txt?musicmai=1",
                         "1f386e0d1cb6e28b9c2dac651c3dea6801e98ad1b41a14ce6bb1a093d72069f5"),
}


def digest(path):
    with path.open("rb") as handle:
        h=hashlib.sha256()
        for block in iter(lambda:handle.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()


def main():
    ROOT.mkdir(exist_ok=True)
    for name,(url,hash_value) in FILES.items():
        dest=ROOT/name
        if not dest.is_file() or digest(dest)!=hash_value:
            temporary=dest.with_suffix(dest.suffix+".tmp")
            try:
                with urlopen(url,timeout=60) as response, temporary.open("wb") as file:
                    for block in iter(lambda:response.read(1024*1024),b""):
                        file.write(block)
                if digest(temporary)!=hash_value:
                    raise ValueError(f"Checksum mismatch: {name}")
                temporary.replace(dest)
            finally:
                temporary.unlink(missing_ok=True)
        print(name,"OK")


if __name__=="__main__":
    main()
