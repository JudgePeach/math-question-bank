"""Use the real editor and isolated uploads. No system clipboard is changed."""

from test_preview_browser import browser, pytestmark  # noqa: F401


def test_svg_file_drag_and_paste_in_both_editors(browser, tmp_path):
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 60"><circle cx="40" cy="30" r="22"/></svg>'
    path = tmp_path / "几何图.svg"
    path.write_text(svg, encoding="utf-8")
    browser.command("click", "#appNavBank")
    browser.command("click", ".bank-create-btn")
    browser.command("click", "#contentTabBtn-manual")
    assert browser.evaluate(r"""
    (() => {
        const svg = '<svg viewBox="0 0 80 60"><path d="M5 55L40 5L75 55Z"/></svg>';
        window.sendFigure = (id, kind) => {
            const target = document.getElementById(id);
            const dt = new DataTransfer();
            const options = {bubbles: true, cancelable: true};
            if (kind === 'drop') {
                dt.items.add(new File([svg], 'drag.SVG', {type:'application/octet-stream'}));
                const drag = type => target.dispatchEvent(new DragEvent(type, {...options, dataTransfer: dt}));
                return !drag('dragover') && !drag('drop');
            }
            if (kind === 'file') dt.items.add(new File([svg], 'diagram.svg', {type:'image/svg+xml'}));
            if (kind === 'plain') dt.setData('text/plain', '普通文字 <svg>示例</svg>');
            if (kind === 'unsafe') dt.setData('text/plain', svg.replace('<svg ', '<svg onload="window.badSvg=true" '));
            if (kind === 'html') dt.setData('text/html', '<html><!--StartFragment-->' + svg + '<!--EndFragment--></html>');
            if (kind === 'source' || kind === 'mime') {
                dt.setData(kind === 'source' ? 'text/plain' : 'image/svg+xml', svg);
                dt.items.add(new File(['unused'], 'preview.png', {type:'image/png'}));
            }
            return !target.dispatchEvent(new ClipboardEvent('paste', {...options, clipboardData: dt}));
        };
        return true;
    })()
    """)
    for field, preview, zone, picker, label, kind in [
        ("editContent", "contentPreview", "illustrationDropZone", "illustrationFileInput", "插图", "source"),
        ("editAnswerMarkdown", "answerPreview", "imageAnswerDropZone", "imageAnswerFileInput", "图片解答", "mime"),
    ]:
        if field == "editAnswerMarkdown":
            browser.command("click", '[data-editor-panel-target="answer"]')
        browser.command("fill", "#" + field, "前后")
        assert browser.evaluate(f"{field}.setSelectionRange(1,1); !sendFigure('{field}', 'plain')")
        assert browser.evaluate(f"sendFigure('{field}', 'unsafe')")
        browser.command("wait", "--fn", "toastMessage.textContent.includes('无法保留此 SVG')")
        assert browser.evaluate(f"{field}.value === '前后' && !window.badSvg")
        assert browser.evaluate(f"sendFigure('{field}', '{kind}')")
        browser.command("wait", "--fn", f"{field}.value.includes('![{label}](')")
        text = browser.evaluate(field + ".value")
        assert text.startswith(f"前\n\n![{label}](") and text.endswith("\n\n后")
        if field == "editAnswerMarkdown":
            browser.command("click", "#tabBtn-image")
        browser.command("upload", "#" + picker, str(path))
        for count, (target, action) in enumerate([(field, "drop"), (zone, "drop"), (zone, "file"), (field, "html")], 2):
            browser.command("wait", "--fn", f"{field}.value.split('![{label}](').length === {count+1}")
            assert browser.evaluate(f"sendFigure('{target}', '{action}')")
        browser.command("wait", "--fn", f"""(() => {{
            const pics = Array.from(document.querySelectorAll('#{preview} img'));
            return pics.length === 6 && pics.every(img => img.naturalWidth > 0);
        }})()""")
    saved = browser.evaluate("""(async () => {
        if (!await saveQuestion(true)) throw Error('save failed');
        return (await fetch('/api/questions/' + EditorState.questionId)).json();
    })()""")
    assert saved["content"].count("![插图](") == saved["answer_markdown"].count("![图片解答](") == 6
    assert len(set(saved["image_paths"])) == 12
    for url in saved["image_paths"]:
        assert (browser.root / url.lstrip("/")).read_bytes()[37:41] == b"mbVG"
