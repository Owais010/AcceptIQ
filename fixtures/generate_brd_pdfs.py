"""Generate real test PDF and DOCX files from fixtures for parser testing."""
from pathlib import Path
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from docx import Document as DocxDocument

root = Path(__file__).resolve().parent

def make_pdf(md_file: Path, pdf_file: Path, title: str):
    doc = SimpleDocTemplate(str(pdf_file), pagesize=letter, leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=54)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("DocTitle", parent=styles["Heading1"], fontSize=18, leading=22, spaceAfter=12)
    h2_style = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=14, leading=18, spaceBefore=10, spaceAfter=6)
    h3_style = ParagraphStyle("H3", parent=styles["Heading3"], fontSize=11, leading=15, spaceBefore=8, spaceAfter=4)
    body_style = ParagraphStyle("Body", parent=styles["Normal"], fontSize=9.5, leading=13, spaceAfter=4)

    story = []
    lines = md_file.read_text(encoding="utf-8").splitlines()
    for line in lines:
        line = line.strip()
        if not line:
            story.append(Spacer(1, 4))
        elif line.startswith("# "):
            story.append(Paragraph(line[2:], title_style))
        elif line.startswith("## "):
            story.append(Paragraph(line[3:], h2_style))
        elif line.startswith("### "):
            story.append(Paragraph(line[4:], h3_style))
        elif line.startswith("- "):
            story.append(Paragraph(f"&bull; {line[2:]}", body_style))
        else:
            story.append(Paragraph(line, body_style))
    doc.build(story)
    print(f"Generated {pdf_file.name} ({pdf_file.stat().st_size} bytes)")

def make_docx(md_file: Path, docx_file: Path):
    doc = DocxDocument()
    lines = md_file.read_text(encoding="utf-8").splitlines()
    for line in lines:
        line = line.strip()
        if not line:
            continue
        elif line.startswith("# "):
            doc.add_heading(line[2:], level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=2)
        elif line.startswith("### "):
            doc.add_heading(line[4:], level=3)
        elif line.startswith("- "):
            doc.add_paragraph(line[2:], style="List Bullet")
        else:
            doc.add_paragraph(line)
    doc.save(str(docx_file))
    print(f"Generated {docx_file.name} ({docx_file.stat().st_size} bytes)")

if __name__ == "__main__":
    shopflow_md = root / "shopflow_brd.md"
    ambiguous_md = root / "ambiguous_brd.md"
    make_pdf(shopflow_md, root / "shopflow_brd.pdf", "ShopFlow BRD")
    make_docx(shopflow_md, root / "shopflow_brd.docx")
    make_pdf(ambiguous_md, root / "ambiguous_brd.pdf", "Ambiguous BRD")
    make_docx(ambiguous_md, root / "ambiguous_brd.docx")
