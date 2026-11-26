import sys
from pathlib import Path
from docling.document_converter import DocumentConverter

path = Path(sys.argv[1])
result = DocumentConverter().convert(str(path))
print(result.document.export_to_markdown())
