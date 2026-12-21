"""Use only isolated desktop source and a synthetic library."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import secrets
import tempfile

from PIL import Image
import pytest

from mathbank.mobile_link import Link, Owner, draft_router
from mathbank.mobile_library import Desktop, Refused

PAIR = "1" * 32


def _image():
    stream = io.BytesIO()
    Image.new("RGB", (145, 77), "navy").save(stream, "PNG")
    return base64.b64encode(stream.getvalue()).decode()


def make_link(tmp_path):
    import main
    return Link(Desktop(main.app, local_token=main.LOCAL_TOKEN, settings=main.CURRICULUM_SETTINGS,
                        uploads_dir=main.UPLOAD_DIR, upload_prefix=main.UPLOAD_DIR_REL), tmp_path)


def _request(action, data=None, request_id=None, scope="edit", pairing=PAIR):
    return {"pairing": pairing, "scope": scope, "body": {
        "action": action, "request": request_id or secrets.token_hex(16), "data": data or {},
    }}


async def _ask(link, action, data=None, request_id=None, **opts):
    request = _request(action, data, request_id, **opts)
    reply = await link.dispatch(request)
    if reply.get("pending"):
        await asyncio.gather(*list(link.running.values()))
        reply = await link.dispatch(_request("receipt", request_id=request["body"]["request"], **opts))
    return reply


def test_mobile_pair_boundaries(client, tmp_path):
    async def run():
        link = make_link(tmp_path)
        for scope, action in (("sample", "config"), ("read", "write"), ("paper", "upload"),
                              ("edit", "ocr"), ("ocr", "shutdown"), ("ocr", "/api/settings")):
            with pytest.raises(Refused, match="forbidden"):
                await _ask(link, action, scope=scope)
        with pytest.raises(Refused, match="invalid"):
            await _ask(link, "detail", {"id": "../../api/settings"})
        req = secrets.token_hex(16)
        uploaded = await _ask(link, "upload", {"image": _image()}, req)
        assert uploaded["ref"].startswith("mb-image-")
        with pytest.raises(Refused, match="noReceipt"):
            await _ask(link, "receipt", request_id=req, pairing="2"*32)
        with pytest.raises(Refused, match="forbidden"):
            await _ask(link, "receipt", request_id=req, scope="read")
        with pytest.raises(Refused, match="asset"):
            await _ask(link, "image", uploaded, pairing="2"*32)
        with pytest.raises(Refused, match="conflict"):
            await _ask(link,"upload",{"image":"different"},req)
        assert (await _ask(link,"image", uploaded))["image"]
        assert await _ask(make_link(tmp_path),"receipt",request_id=req)==uploaded
    asyncio.run(run())


def test_mobile_end_to_end(client, db_session, tmp_path, monkeypatch):
    import main
    from mathbank.curriculums import build_default_metadata
    monkeypatch.setattr(main, "METADATA_CACHE", build_default_metadata("A"))
    from mathbank.database import Question
    async def run():
        link = make_link(tmp_path)
        conf = await _ask(link, "config")
        assert conf["version"] and conf["types"] and conf["difficulty"]
        photo = (await _ask(link, "upload", {"image": _image()}))["ref"]
        data = dict(content="边长为 $4$ 的正方形面积是多少？", answer_markdown="$16$",
                    question_type="fill_in_blank",difficulty="normal",source="手工练习",
                    images=[photo], version_code=conf["version"])
        create_id = secrets.token_hex(16)
        created = await _ask(link, "write", data, create_id)
        assert "id" in created, created
        assert await _ask(link, "write", data, create_id) == created
        assert db_session.query(Question).count()==1
        qid=created["id"]
        assert (await _ask(link, "search", {"q":"正方形"}))["items"][0]["id"]==qid
        item=await _ask(link, "detail", {"sequence":created["sequence"]})
        assert item["images"] == ["mb-image-0"] and item["answer_markdown"]=="$16$"
        assert "/static/" not in json.dumps(item)
        image=await _ask(link,"image",{"ref":"mb-image-0","id":qid,"revision":item["edit_revision"]})
        assert Image.open(io.BytesIO(base64.b64decode(image["image"]))).size==(145,77)
        # Real desktop PUT stale after phone update. Preserve the newer answer.
        changed = dict(data, id=qid,images=item["images"],answer_markdown="$4^2=16$",revision=item["edit_revision"])
        saved=await _ask(link,"write",changed)
        assert saved.get("id")==qid, saved
        response=client.put(f"/api/questions/{qid}",headers={"X-Local-Token":main.LOCAL_TOKEN},
                            data={"content":"旧窗口","question_type":"fill_in_blank","expected_edit_revision":item["edit_revision"]})
        assert response.status_code==409
        assert (await _ask(link,"write",changed))["error"]=="stale"
        assert (await _ask(link,"detail",{"id":qid}))["answer_markdown"]=="$4^2=16$"
        duplicate=await _ask(link,"write",data)
        assert duplicate.get("error")=="duplicate",duplicate
        assert db_session.query(Question).count()==1
        stolen=dict(data,content="![x](/static/uploads/secret.jpg)")
        assert (await _ask(link,"write",stolen))["error"]=="asset"
        draft={"title":"移动小练习","questions":[{"id":qid,"score":7}],"revision":0}
        assert (await _ask(link,"draftSave",draft))["revision"]==1
        assert (await _ask(link,"draftSave",draft))["error"]=="draftConflict"
        assert (await _ask(link,"draft"))["questions"]==draft["questions"]
        db_session.expire_all()
        assert not db_session.get(Question,qid).usage_count
        paper_request=secrets.token_hex(16)
        saved=await _ask(link,"paperSave",draft,paper_request)
        assert saved==await _ask(link,"paperSave",draft,paper_request)
        db_session.expire_all()
        assert db_session.get(Question,qid).usage_count==1
        assert (await _ask(link,"papers"))["items"][0]["id"]==saved["id"]
        assert (await _ask(link,"paper",saved))["questions"]==draft["questions"]
    asyncio.run(run())


def test_missing_options_do_not_break_mobile_editor(client,tmp_path,monkeypatch):
    import main
    empty={"question_types": [], "difficulties": [], "curriculum_version":"A", "curriculum":{}}
    monkeypatch.setattr(main,"METADATA_CACHE",empty)
    config=make_link(tmp_path).desktop.config()
    assert config["types"][0]["value"] and config["difficulty"][0]["value"]
    assert not empty["question_types"] and not empty["difficulties"]


@pytest.mark.skipif(os.name == "nt", reason="legacy Mac adapter only")
def test_private_socket(client):
    async def run():
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            root=Path(d)
            link=make_link(root)
            async with link.listening():
                path=root/"link.sock"
                assert path.stat().st_mode & 0o777 == 0o600
                for password, ok in (("bad",False),((root/"session").read_text(),True)):
                    reader,writer=await asyncio.open_unix_connection(str(path))
                    raw=json.dumps({**_request("config"),"auth":password}).encode()
                    writer.write(len(raw).to_bytes(4,"big")+raw)
                    await writer.drain()
                    response=json.loads(await reader.readexactly(int.from_bytes(await reader.readexactly(4),"big")))
                    assert ("curriculum" in response) == ok
                    writer.close()
                    await writer.wait_closed()
            assert not path.exists() and not (root/"session").exists()
    asyncio.run(run())


def test_mobile_export_job_and_unknown(client, tmp_path, monkeypatch):
    async def run():
        link=make_link(tmp_path)
        async def fixed(*args):
            return b"%PDF"+b"A"*400000
        monkeypatch.setattr(link.desktop, "paper",fixed)
        req=secrets.token_hex(16)
        result=await _ask(link,"export",{"format":"pdf"},req)
        assert result["size"]==400004
        assert base64.b64decode((await _ask(link,"file",{"offset":0},req))["chunk"]).startswith(b"%PDF")
        with pytest.raises(Refused,match="exportExpired"):
            await _ask(make_link(tmp_path),"receipt",request_id=req)
        original=link._file(Owner(tmp_path,PAIR),req)
        raw=json.loads(original.read_text())
        del raw["result"]
        original.write_text(json.dumps(raw))
        assert (await _ask(make_link(tmp_path),"export",{"format":"pdf"},req))["error"]=="unknown"
    asyncio.run(run())


def test_ocr_requires_grant_and_does_not_replay(client, tmp_path, monkeypatch):
    async def run():
        link = make_link(tmp_path)
        calls = []

        async def mock_ocr(path, **options):
            calls.append(path)
            assert path == "/api/ocr" and options["data"]["skip_tikz"] == "true"
            assert options["files"]["file"][1]
            return {"latex": "计算 $2+2$。\n![图](/static/test_uploads/sample.png)",
                    "image_path": "/static/test_uploads/original.png"}

        monkeypatch.setattr(link.desktop, "call", mock_ocr)
        request = secrets.token_hex(16)
        data = {"image": _image()}
        with pytest.raises(Refused, match="forbidden"):
            await _ask(link, "ocr", data, request, scope="edit")
        assert not calls
        response = await _ask(link, "ocr", data, request, scope="ocr")
        assert response["content"].startswith("计算 $2+2$")
        assert response["images"][0] in response["content"]
        assert "/static/" not in json.dumps(response)
        assert await _ask(link, "ocr", data, request, scope="ocr") == response
        assert await _ask(link, "receipt", request_id=request, scope="ocr") == response
        assert calls == ["/api/ocr"]

    asyncio.run(run())


def test_mac_phone_draft_route_is_local_and_read_only(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(draft_router(tmp_path))
    owner = Owner(tmp_path, PAIR)
    draft = owner.save_draft({"title":"异地备课", "revision":0, "questions":[{"id":7,"score":3}]})
    with TestClient(app, client=("127.0.0.1",51337)) as local:
        response = local.post("/api/mobile-link/drafts")
        assert response.status_code == 200
        assert response.json()["items"][0]["questions"] == draft["questions"]
        assert local.post("/api/mobile-link/drafts", headers={"Origin":"https://example.invalid"}).status_code == 403
    with TestClient(app, client=("192.168.1.20",41410)) as remote:
        assert remote.post("/api/mobile-link/drafts").status_code == 403
    assert owner.draft() == draft
