"""Compare synthetic Word math, at the native document and multipart APIs."""
import argparse
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from docx import Document
from docx.oxml import parse_xml
from PIL import Image

from .p8_word import DECL, REL, ROOT, digest, mt_formula, mt_line, package, run_text, slot, wrap_cmd

UPSTREAM = "d63496f1fed2dbcb891cac176ecb3d2d5f0212b3"


def run(value):
    return run_text(value)


def props(tag, text):
    return slot(tag, text) if text is not None else ""


def expression(tag, properties=None, body="x"):
    return slot(tag, props(tag + "Pr", properties) + slot("e", run(body)))


def delimiter(properties):
    return slot("d", props("dPr", properties) + slot("e", run("a")) + slot("e", run("b")))


def nary(properties=None, low="", high=""):
    return slot("nary", props("naryPr", properties) + slot("sub", run(low)) + slot("sup", run(high))
                + slot("e", run("x")))


def radical(properties, degree):
    return slot("rad", props("radPr", properties) + slot("deg", run(degree)) + slot("e", run("x")))


OMML_GOOD = [
    ("default-bar", expression("bar")), ("empty-bar-pos", expression("bar", "<m:pos/>")),
    ("top-bar", expression("bar", '<m:pos m:val="top"/>')),
    ("default-group", expression("groupChr", None, "a+b")),
    ("bottom-group", expression("groupChr", '<m:pos m:val="bot"/><m:chr m:val="︸"/>')),
    ("top-group", expression("groupChr", '<m:pos m:val="top"/><m:chr m:val="⏞"/><m:vertJc m:val="bot"/>')),
    ("suppressed-group", expression("groupChr", '<m:chr/><m:pos m:val="top"/>')),
    ("absent-fences", delimiter(None)), ("left-suppressed", delimiter("<m:begChr/>")),
    ("right-suppressed", delimiter('<m:begChr m:val="{"/><m:endChr/>')),
    ("suppressed-separator", delimiter("<m:sepChr/>")),
    ("empty-separator", delimiter('<m:sepChr m:val=""/>')),
    ("old-unprefixed-separator", delimiter('<m:sepChr val=";"/>')),
    ("double-separator", delimiter('<m:sepChr m:val="‖"/>')),
    ("omitted-operator", nary()), ("empty-operator", nary("<m:chr/>")),
    ("empty-value-operator", nary('<m:chr m:val=""/>')),
    ("visible-integral-limits", nary('<m:chr val="∑"/><m:subHide m:val="0"/><m:supHide m:val="false"/>',"k=1","n")),
    ("empty-hidden-limits", nary('<m:chr m:val="∬"/><m:subHide/><m:supHide m:val="1"/>')),
    ("hidden-empty-degree", radical("<m:degHide/>", "")),
    ("explicit-visible-degree", radical('<m:degHide m:val="off"/>', "3")),
    ("default-visible-degree", radical(None, "n")),
]
OMML_BAD = [
    ("hidden-lower", nary('<m:chr m:val="∑"/><m:subHide/>', "k=1","n")),
    ("hidden-upper", nary('<m:chr m:val="∑"/><m:supHide m:val="on"/>', "k=1","n")),
    ("unknown-hide", nary('<m:chr m:val="∑"/><m:supHide m:val="future"/>', "", "n")),
    ("hidden-degree", radical("<m:degHide/>", "3")),
    ("missing-operator", nary("<m:chr/>", "1", "n")),
    ("unknown-operator", nary('<m:chr m:val="★"/>',"1","n")),
    ("unknown-fence", delimiter('<m:begChr m:val="★"/>')),
    ("unknown-separator", delimiter('<m:sepChr m:val="futurePr"/>')),
    ("suppressed-accent", expression("acc","<m:chr/>")),
    ("unknown-bar", expression("bar",'<m:pos m:val="future"/>')),
    ("unknown-group", expression("groupChr",'<m:chr m:val="←"/>')),
    ("conflicting-group", expression("groupChr",'<m:chr m:val="⏞"/><m:pos m:val="bot"/>')),
    ("unknown-baseline", expression("groupChr",'<m:vertJc m:val="future"/>')),
]


def char(mark, face=3):
    return bytes([2, 0, 128 + face]) + struct.pack("<H", ord(mark))


def template(selector, variation, *children):
    return mt_formula(bytes([3, 0, selector, variation, 0]) + b"".join(children) + b"\0")


X = mt_line(char("x"))
N = mt_line(char("n"))
MTEF_GOOD = [(f"vector-{var}", template(31, var, X)) for var in (1, 2, 3, 5, 6, 7)]
MTEF_GOOD += [(f"labeled-{var:x}", template(14, var, X, char(mark, 6)))
              for var, mark in ((0x14,"←"),(0x24,"→"),(0x18,"←"),(0x28,"→"))]
MTEF_GOOD += [
    ("angle-fence", template(0,3,X)), ("floor-fence", template(6,3,X)),
    ("right-only", template(1,2,X,char("]",6))),
    ("underbrace", template(24,0,X,N,char("⏟",6))),
    ("overbrace", template(24,1,X,N,char("⏞",6))),
]
MTEF_BAD = [
    ("open-brackets", template(8,3,X)),
    ("harpoon-vector", template(31,9,X)), ("unknown-vector", template(31,4,X)),
    ("conflicting-arrow", template(14,0x14,X,char("→",6))),
    ("missing-arrow", template(14,0x14,X)), ("double-arrow", template(14,0x25,X,char("→",6))),
    ("conflicting-label", template(14,0x1c,X,char("←",6))),
    ("horizontal-square", template(25,1,X)),
    ("conflicting-brace", template(24,0,X,N,char("⏞",6))),
    ("missing-root-index", template(10,1,X)),
]
NATIVE_PREVIEW_UNSUPPORTED = {"open-brackets"}


def archive_reference(root):
    ref = root / "reference"
    ref.mkdir()
    archive = subprocess.check_output(["git","archive","--format=zip",UPSTREAM,"--","mathbank"], cwd=ROOT)
    with ZipFile(BytesIO(archive)) as z:
        z.extractall(ref)
    return ref


def oracle(ref, xml, mtef):
    code = """import base64,json,pathlib,socket,sys,xml.etree.ElementTree as ET
socket.create_connection=lambda *a, **k: (_ for _ in ()).throw(RuntimeError('offline fixture'))
from mathbank import omml_helper,mtef_helper
assert pathlib.Path(omml_helper.__file__).resolve().is_relative_to(pathlib.Path.cwd())
assert pathlib.Path(mtef_helper.__file__).resolve().is_relative_to(pathlib.Path.cwd())
data=json.load(sys.stdin)
out={}
for label,source in data['omml']:
    d={}
    a=omml_helper.omml_element_to_latex(ET.fromstring(source),d)
    value=omml_helper.normalize_word_formula_latex(a,d)
    out[label]={'review':bool(d.get('unsupported_omml_tags')),'latex':value}
for label,source in data['mtef']:
    result=mtef_helper.decode_mtef_formula(base64.b64decode(source))
    out[label]={'review':not result.success or result.confidence!='structural','latex':result.latex}
print(json.dumps(out))
"""
    request = {"omml":[(name,f"<m:oMath {DECL}>{item}</m:oMath>") for name,item in xml],
               "mtef":[(name,base64.b64encode(item).decode()) for name,item in mtef]}
    env = {k:v for k,v in os.environ.items()
           if not k.upper().startswith(("MATHBANK_","PYTHON","OPENAI_","ANTHROPIC_"))
           and not k.upper().endswith(("_API_KEY","_TOKEN","_BASE_URL"))}
    return json.loads(subprocess.check_output([sys.executable,"-B","-X","utf8","-c",code],
                    encoding="utf8",input=json.dumps(request),cwd=ref,env=env))


def document(probe, xml, mtef, review):
    doc = Document()
    png = BytesIO()
    Image.new("RGB",(23,14),"navy").save(png,format="PNG")
    extra, rels, objects = {}, [], {}
    for label,item in xml:
        doc.add_paragraph(label).add_run()
        doc.paragraphs[-1]._p.append(parse_xml(f"<m:oMath {DECL}>{item}</m:oMath>"))
    if review:
        extra["word/media/preview.png"] = png.getvalue()
        rels.append(f'<Relationship Id="Preview" Type="{REL}/image" Target="media/preview.png"/>')
    for i,(label,item) in enumerate(mtef):
        target = f"embeddings/case{i}.bin"
        rels.append(f'<Relationship Id="Case{i}" Type="{REL}/oleObject" Target="{target}"/>')
        content = wrap_cmd(probe,"wrap-synthetic-mtef",input_data=item) if i == 0 else item
        extra["word/" + target] = content
        objects[label] = ("word/" + target, digest(content))
        preview = '<v:shape><v:imagedata r:id="Preview"/></v:shape>' if review else ""
        doc.add_paragraph(label)._p.append(parse_xml(f'<w:r {DECL}><w:object>{preview}'
                    + f'<o:OLEObject ProgID="Equation.DSMT4" r:id="Case{i}"/></w:object></w:r>'))
    blob = BytesIO()
    doc.save(blob)
    return package(blob.getvalue(),extra,"".join(rels)), objects, png.getvalue()


def verify(data, probe, route, xml, mtef, objects, image, want_review, expected):
    parsed=json.loads(wrap_cmd(probe,input_data=data))
    assert json.loads(wrap_cmd(route,input_data=data)) == {"status":"success","extraction":parsed}
    with ZipFile(BytesIO(data)) as z:
        source=z.read("word/document.xml")
    assert parsed["source_sha256"]==digest(data) and parsed["document_xml"].encode()==source
    assert parsed["status"]==("review_required" if want_review else "ok"),parsed["reviews"]
    assets={item["part"]:item for item in parsed["assets"]}
    rows={block["spans"][0]["text"]:block["spans"] for block in parsed["blocks"]
          if block["kind"]=="paragraph" and block["spans"] and block["spans"][0]["kind"]=="text"}
    for label,_ in xml+mtef:
        row=rows[label]
        actual=[s for s in row if s["kind"]=="equation"]
        reviews=[s for s in row if s["kind"]=="review"]
        correct=expected[label]
        assert (correct["review"] or label in NATIVE_PREVIEW_UNSUPPORTED)==want_review,(label,correct,want_review)
        if want_review:
            assert not actual and len(reviews)==1,(label,actual,reviews)
        else:
            assert not reviews and len(actual)==1,(label,reviews,actual)
            assert actual[0]["latex"].strip()==correct["latex"].strip(),(label,actual,correct)
        a,b=(reviews if want_review else actual)[0]["xml_range"]
        assert (b"<w:object" if label in objects else b"<m:oMath") in source[a:b],(label,source[a:b])
        if label in objects:
            part,expected_sha=objects[label]
            assert digest(base64.b64decode(assets[part]["data_base64"]))==expected_sha
            if want_review:
                images=[s for s in row if s["kind"]=="image"]
                assert len(images)==1 and images[0]["sha256"]==digest(image),(label,images)
            else:
                assert actual[0]["original_part"]==part
    assert len(parsed["reviews"])==(len(xml)+len(mtef) if want_review else 0)


def verify_render(expected):
    js = r"""
const fs = require('fs');
const katex = require('./static/lib/katex/katex.min.js');
const input=JSON.parse(fs.readFileSync(0, 'utf8'));
for (const [label, row] of Object.entries(input.expected)) {
    if (row.review) continue;
    const unsupported=input.unsupported.includes(label);
    try {
        const rendered = katex.renderToString(row.latex, {throwOnError: true, output: 'mathml'});
        if (!rendered.includes('<math')) throw new Error('missing MathML');
    } catch (error) {
        if (unsupported && error.name === 'ParseError') continue;
        throw new Error(label + ': ' + error.message);
    }
    if (unsupported) throw new Error(label + ': preview now renders; revisit the native review limitation');
}
"""
    data={"expected":expected,"unsupported":sorted(NATIVE_PREVIEW_UNSUPPORTED)}
    subprocess.run(["node","-e",js],encoding="utf8",input=json.dumps(data),cwd=ROOT,check=True)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    suffix=".exe" if os.name=="nt" else ""
    cli.add_argument("--probe",type=Path,default=ROOT/"native"/"target"/"debug"/"examples"/("p8_word_probe"+suffix))
    cli.add_argument("--route",type=Path,default=ROOT/"native"/"target"/"debug"/"examples"/("p8_word_route"+suffix))
    cli.add_argument("--render",action="store_true",help="also verify accepted formulas with the bundled KaTeX")
    args=cli.parse_args()
    with tempfile.TemporaryDirectory(prefix="word-upstream-alignment-") as root:
        ref=archive_reference(Path(root))
        expected=oracle(ref,OMML_GOOD+OMML_BAD,MTEF_GOOD+MTEF_BAD)
        for xml,mtef,review in [(OMML_GOOD,MTEF_GOOD,False),(OMML_BAD,MTEF_BAD,True)]:
            doc,objects,png=document(args.probe.resolve(),xml,mtef,review)
            verify(doc,args.probe.resolve(),args.route.resolve(),xml,mtef,objects,png,review,expected)
        if args.render:
            verify_render(expected)
    print(f"Word/OOXML and multipart import vs {UPSTREAM}: {len(OMML_GOOD)+len(MTEF_GOOD)} exact formulas, "
          f"{len(OMML_BAD)+len(MTEF_BAD)} retained-for-review formulas, original XML, embedded objects and previews verified.")
    if args.render:
        print("All accepted formulas rendered with bundled KaTeX.")


if __name__=="__main__":
    main()
