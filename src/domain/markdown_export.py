from __future__ import annotations


def _text_from_paragraph(paragraph: dict) -> str:
    chunks: list[str] = []
    for element in paragraph.get("elements", []):
        text_run = element.get("textRun")
        if text_run:
            chunks.append(text_run.get("content", ""))
    return "".join(chunks).rstrip("\n")


def _paragraph_to_markdown(paragraph: dict) -> str:
    text = _text_from_paragraph(paragraph).strip()
    if not text:
        return ""

    named_style = (
        paragraph.get("paragraphStyle", {}).get("namedStyleType", "") or ""
    ).upper()

    if named_style.startswith("HEADING_"):
        try:
            level = int(named_style.replace("HEADING_", ""))
        except ValueError:
            level = 2
        level = max(1, min(level, 6))
        return f"{'#' * level} {text}"

    bullet = paragraph.get("bullet")
    if bullet:
        return f"- {text}"

    return text


def _table_to_markdown(table: dict) -> str:
    rows: list[list[str]] = []
    for row in table.get("tableRows", []):
        values: list[str] = []
        for cell in row.get("tableCells", []):
            cell_lines: list[str] = []
            for content in cell.get("content", []):
                if "paragraph" in content:
                    line = _paragraph_to_markdown(content["paragraph"])
                    if line:
                        cell_lines.append(line)
            values.append(" ".join(cell_lines).strip())
        rows.append(values)

    if not rows:
        return ""
    width = max(len(r) for r in rows)
    normalized = [r + [""] * (width - len(r)) for r in rows]

    header = normalized[0]
    output = [
        f"| {' | '.join(header)} |",
        f"| {' | '.join(['---'] * width)} |",
    ]
    for row in normalized[1:]:
        output.append(f"| {' | '.join(row)} |")
    return "\n".join(output)


def _structural_elements_to_markdown(elements: list[dict]) -> str:
    lines: list[str] = []
    for item in elements:
        if "paragraph" in item:
            line = _paragraph_to_markdown(item["paragraph"])
            if line:
                lines.append(line)
        elif "table" in item:
            table_md = _table_to_markdown(item["table"])
            if table_md:
                lines.append(table_md)
        elif "tableOfContents" in item:
            toc_content = item["tableOfContents"].get("content", [])
            toc_md = _structural_elements_to_markdown(toc_content)
            if toc_md:
                lines.append(toc_md)
    return "\n\n".join(lines).strip()


def docs_json_to_markdown(document: dict) -> str:
    tabs = document.get("tabs", [])
    if tabs:
        tab_parts: list[str] = []
        for tab in tabs:
            tab_doc = tab.get("documentTab", {})
            body = tab_doc.get("body", {})
            content = body.get("content", [])
            md = _structural_elements_to_markdown(content)
            if md:
                title = tab.get("displayName", "").strip()
                if title:
                    tab_parts.append(f"## {title}\n\n{md}")
                else:
                    tab_parts.append(md)
        return "\n\n".join(tab_parts).strip()

    body = document.get("body", {})
    content = body.get("content", [])
    return _structural_elements_to_markdown(content)

