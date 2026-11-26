import sys
from paddleocr import PaddleOCR

ocr = PaddleOCR(
    lang="en",
    device="cpu",
    enable_mkldnn=False,
    cpu_threads=4,
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False
)

for result in ocr.predict(sys.argv[1]):
    print("\n".join(result.json["res"]["rec_texts"]))
