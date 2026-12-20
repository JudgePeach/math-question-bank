import assert from "node:assert/strict";
import {closeSync, mkdtempSync, openSync, readFileSync, renameSync, rmdirSync, unlinkSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {crc32} from "node:zlib";
import {test} from "node:test";
import {KEYS, exportWorkspace, parseWorkspace, previewWorkspace, planImport} from "./p11_workspace_handoff.mjs";

const ORIGINAL_ID = "12345678-1234-4234-8234-123456789abc";
const PROOF_A = "a".repeat(64), PROOF_B = "b".repeat(64), PROOF_C = "c".repeat(64);
const oldProofs = new Map([[1, PROOF_A], [2, PROOF_B], [3, PROOF_C]]);
const newProofs = new Map([[1, PROOF_A], [2, PROOF_C]]);
const CANARY = "fixture-secret-do-not-copy";

function docx(question) {
    // Stored ZIP with a minimal real OOXML package (not merely a PK prefix).
    const entries = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
            + question + '</w:t></w:r></w:p></w:body></w:document>',
    };
    let offset = 0;
    const rows = [], central = [];
    for (const [entry, xml] of Object.entries(entries)) {
        const name = Buffer.from(entry), body = Buffer.from(xml);
        const header = Buffer.alloc(30), index = Buffer.alloc(46);
        header.writeUInt32LE(0x04034b50);
        header.writeUInt16LE(20, 4);
        index.writeUInt32LE(0x02014b50);
        index.writeUInt16LE(20, 4); index.writeUInt16LE(20, 6);
        for (const [buf, at] of [[header, 14], [index, 16]]) {
            buf.writeUInt32LE(crc32(body), at);
            buf.writeUInt32LE(body.length, at + 4);
            buf.writeUInt32LE(body.length, at + 8);
            buf.writeUInt16LE(name.length, at + 12);
        }
        index.writeUInt32LE(offset, 42);
        rows.push(header, name, body); central.push(index, name);
        offset += header.length + name.length + body.length;
    }
    const directory = Buffer.concat(central), end = Buffer.alloc(22);
    end.writeUInt32LE(0x06054b50);
    end.writeUInt16LE(rows.length / 3, 8); end.writeUInt16LE(rows.length / 3, 10);
    end.writeUInt32LE(directory.length, 12); end.writeUInt32LE(offset, 16);
    return new File([Buffer.concat([...rows, directory, end])], "合成卷.docx");
}

const guardReads = values => ({getItem(key) {
    assert.ok(Object.values(KEYS).includes(key), "must not access auth or enumerate profiles");
    return values[key] ?? null;
}});
const original = docx("1. Algebra fixture.");
const secondOriginal = docx("1. Different original.");
const fixtureQueue = [
    {id: ORIGINAL_ID, status: "pending", kind: "docx", title: "待处理卷", name: original.name,
        file: original, options: {docx_verify_suspicions: "true", api_key: CANARY}},
    {id: "existing-task", status: "running", taskId: "remote-state", kind: "docx",
        name: original.name, title: "不得续跑", file: original},
    {id: "ephemeral", status: "pending", kind: "pdf", name: "paper.pdf", file: original},
];
const old = {
    [KEYS.drafts]: JSON.stringify([
        {id: "draft-1", content: "合成草稿 $x+1$", answer_markdown: "$2$", saved_question_id: null, api_key: CANARY},
        {id: "only-old", content: "不能默默绑定别题", saved_question_id: 2},
        {id: "unsafe", content: "![图](/static/uploads/fixture.png)", image_paths: ["/static/uploads/fixture.png"]},
        {id: "colliding", content: "旧草稿不要覆盖新草稿", saved_question_id: 1},
    ]),
    [KEYS.cart]: JSON.stringify([
        {id: 1, score: 0, solution_space_lines: 4}, {id: 2, score: 9}, {id: 3, score: 4},
    ]),
    [KEYS.paper]: JSON.stringify({title: "从冻结版带出的卷面", subtitle: "核对用", paper_type: "exam_19",
        section_order: ["single_choice"], solution_space_default: "7.0", show_notice: false, ai_analysis: CANARY}),
    local_token: CANARY,
    mathbank_document_import_session_v1: JSON.stringify({taskId: CANARY, source: "未授权配置"}),
};
const target = {
    [KEYS.drafts]: JSON.stringify([{id: "colliding", content: "保留的目标草稿"}]),
    [KEYS.cart]: JSON.stringify([{id: 9, score: 7}]),
    [KEYS.paper]: JSON.stringify({title: "保留的目标卷面"}),
    local_token: "fixture-target-secret",
};
async function fixture(profile = old) {
    return exportWorkspace({storage: guardReads(profile), include:{drafts: true, cart: true, paper: true, queue: true},
        questionIdentities: oldProofs, selectedQueue: fixtureQueue});
}
const options = (values = target, file = original, targetQueue = []) => ({
    storage: guardReads(values), targetQueue, questionIdentities: newProofs, selectedFiles: new Map(file ? [[0, file]] : []),
});
const states = rows => rows.map(x => x.status);

test("locked synthetic old/new roundtrip keeps target conflicts and separates queue bytes", async () => {
    const folder = mkdtempSync(join(tmpdir(), "mathbank-p11-workspace-"));
    const oldPath = join(folder, "old.json"), newPath = join(folder, "new.json");
    const tempPath = join(folder, "new.tmp"), lockPath = join(folder, "new.lock");
    let lock;
    try {
        writeFileSync(oldPath, JSON.stringify(old), {flag:"wx"});
        writeFileSync(newPath, JSON.stringify(target), {flag:"wx"});
        const before = readFileSync(oldPath);
        const {packet, issues} = await fixture(JSON.parse(before));
        assert.equal(packet.includes(CANARY), false);
        assert.match(packet, /合成草稿/);
        assert.deepEqual(issues.map(x => x.reason), ["linked-or-complex-draft", "not-unstarted-word", "not-unstarted-word"]);
        assert.deepEqual(parseWorkspace(packet).queue.map(row => Object.keys(row)),
            [["name", "title", "size", "sha256"]]);
        const profile = JSON.parse(readFileSync(newPath, "utf8"));
        const preview = await previewWorkspace(packet, options(profile));
        assert.deepEqual(states(preview.rows.drafts), ["ready", "unmatched-question", "keep-existing"]);
        assert.deepEqual(states(preview.rows.cart), ["ready", "unmatched-question", "unmatched-question"]);
        assert.deepEqual(states(preview.rows.paper), ["existing-confirm-replace"]);
        assert.deepEqual(states(preview.rows.queue), ["ready"]);
        assert.equal(preview.rows.cart[0].score, 0);
        assert.equal(preview.rows.drafts[0].excerpt, "合成草稿 $x+1$");
        assert.equal(preview.rows.queue[0].name, original.name);
        assert.deepEqual(await planImport(packet, options(profile), preview.guard, {}), {localStorage: {}, queue: []});
        // Acquire a real OS-exclusive creation lock; the active writer only
        // applies its confirmed plan after rechecking the reviewed snapshot.
        lock = openSync(lockPath, "wx");
        assert.throws(() => openSync(lockPath, "wx"), {code:"EEXIST"});
        const plan = await planImport(packet, options(profile), preview.guard, {drafts: [0], cart: [0], queue: [0]});
        writeFileSync(tempPath, JSON.stringify({...profile, ...plan.localStorage}), {flag:"wx"});
        renameSync(tempPath, newPath);
        const newValues = JSON.parse(readFileSync(newPath, "utf8"));
        assert.deepEqual(readFileSync(oldPath), before);
        assert.equal(newValues.local_token, target.local_token);
        assert.equal(newValues[KEYS.paper], target[KEYS.paper]);
        assert.equal(JSON.parse(newValues[KEYS.drafts])[0].content, "保留的目标草稿");
        assert.equal(JSON.parse(newValues[KEYS.drafts])[1].saved_question_id, null);
        assert.deepEqual(JSON.parse(newValues[KEYS.cart]), [{id: 9, score: 7}, {id: 1, score: 0, solution_space_lines: 4}]);
        const [job] = plan.queue;
        assert.equal(job.status, "pending");
        assert.notEqual(job.id, ORIGINAL_ID);
        assert.equal(job.taskId, undefined);
        assert.deepEqual(job.options, {});
        assert.deepEqual(await job.file.arrayBuffer(), await original.arrayBuffer());
        const after = await previewWorkspace(packet, options(newValues, original, plan.queue));
        assert.deepEqual(states(after.rows.queue), ["keep-existing"]);
        assert.equal(after.rows.cart[0].status, "keep-existing");
        await assert.rejects(planImport(packet, options(newValues), preview.guard, {drafts: [0]}), /preview-stale/);
        const acquired = await planImport(packet, options(newValues, original, plan.queue), after.guard,
            {paper:[0], replacePaper: true});
        assert.equal(JSON.parse(acquired.localStorage[KEYS.paper]).title, "从冻结版带出的卷面");
    } finally {
        if (lock !== undefined) closeSync(lock);
        for (const path of [oldPath, newPath, tempPath, lockPath]) {
            try { unlinkSync(path); } catch (error) { if (error.code !== "ENOENT") throw error; }
        }
        rmdirSync(folder);
    }
});

test("unknown links, unsupported versions, missing and changed originals fail closed", async () => {
    const {packet} = await fixture();
    assert.equal((await previewWorkspace(packet, options(target, null))).rows.queue[0].status, "reselect-original");
    const altered = await previewWorkspace(packet, options(target, secondOriginal));
    assert.equal(altered.rows.queue[0].status, "unmatched-original");
    await assert.rejects(planImport(packet, options(target, secondOriginal), altered.guard, {queue:[0]}), /selection-not-ready/);
    await assert.rejects(planImport(packet, options(target, secondOriginal), altered.guard, {cart:[1]}), /selection-not-ready/);
    await assert.rejects(planImport(packet, options(target, secondOriginal), altered.guard, {paper:[0]}), /selection-not-ready/);
    const malicious = parseWorkspace(packet);
    malicious.drafts[0].draft.content = '<img src="/private/file">';
    assert.throws(() => parseWorkspace(JSON.stringify(malicious)), /invalid-drafts/);
    malicious.drafts[0].draft.content = "clean";
    malicious.queue[0].path = "do-not-copy";
    assert.throws(() => parseWorkspace(JSON.stringify(malicious)), /invalid-queue/);
    assert.throws(() => parseWorkspace(packet.replace('"version":1', '"version":2')), /unsupported-workspace-format/);
    assert.throws(() => parseWorkspace(" ".repeat((2 << 20) + 1)), /packet-too-large/);
});
