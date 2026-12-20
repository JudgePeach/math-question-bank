// Staged P11 codec. This module is not loaded by the product. It previews
// and returns an inert write plan; it never writes storage or launches jobs.
export const KEYS = Object.freeze({
    drafts: "mathbank_local_drafts", cart: "mathbank_paper_cart", paper: "mathbank_paper_meta",
});
const FORMAT = "mathbank-workspace-handoff";
const MAX_PACKET = 2 << 20;
const MAX_SOURCE = 16 << 20;
const LIMITS = {drafts: 40, cart: 500, queue: 20};
const DRAFT_TEXT = ["content", "answer_markdown", "review", "tags", "source", "question_type",
    "category_compulsory", "category_chapter", "category_knowledge", "difficulty", "version_code",
    "figure_align", "figure_size", "updated_at"];
const DRAFT_COMPLEX = ["image_paths", "image_layouts", "tikz_code", "tikz_reference_image_path",
    "content_tikz_assets", "answer_tikz_assets", "knowledge_points", "sub_knowledge", "sub_knowledge_by_version",
    "saved_sub_knowledge_by_version", "classification_by_version"];
const PAPER_FIELDS = ["title", "subtitle", "paper_type", "section_order", "solution_space_default",
    "show_notice", "show_secret"];
const CART_FIELDS = ["id", "score", "solution_space", "solution_space_lines"];
const SAFE_DIGEST = /^[0-9a-f]{64}$/;
const DRAFT_ID = /^[A-Za-z0-9_-]{1,120}$/;
const encoder = new TextEncoder();
const array = (v, max) => Array.isArray(v) && v.length <= max;
const obj = v => v !== null && typeof v === "object" && Object.getPrototypeOf(v) === Object.prototype;
const only = (v, allowed) => obj(v) && Object.keys(v).every(k => allowed.includes(k));
const bounded = (v, max) => typeof v === "string" && v.length <= max && !/[\u0000-\u0008\u000b-\u001f\u007f]/.test(v);
const id = n => Number.isSafeInteger(n) && n > 0;
const num = (n, max) => typeof n === "number" && Number.isFinite(n) && n >= 0 && n <= max;
const space = x => num(x, 30) || (bounded(x, 12) && /^\d{1,2}(?:\.\d{1,3})?$/.test(x) && num(Number(x), 30));
const copyFields = (v, keys) => Object.fromEntries(keys.filter(k => Object.hasOwn(v, k)).map(k => [k, v[k]]));
const digest = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)))
    .map(x => x.toString(16).padStart(2, "0")).join("");
const digestText = string => digest(encoder.encode(string));
const hasData = v => v != null && (typeof v === "string" || Array.isArray(v) ? v.length > 0 :
    obj(v) ? Object.values(v).some(hasData) : true);
const identity = (identities, qid) => {
    const value = identities instanceof Map ? identities.get(qid) : undefined;
    return typeof value === "string" && SAFE_DIGEST.test(value) ? value : null;
};

function read(storage, key, fallback) {
    // Never enumerate or inspect a profile, and never read server/session keys.
    const raw = storage.getItem(KEYS[key]);
    if (raw === null) return {raw, value: fallback};
    if (!bounded(raw, MAX_PACKET) || encoder.encode(raw).length > MAX_PACKET) {
        throw new Error("storage-too-large:" + key);
    }
    try { return {raw, value: JSON.parse(raw)}; }
    catch { throw new Error("storage-invalid:" + key); }
}
const simpleDraftText = s => bounded(s, 120_000)
    // Rich Markdown/HTML may reference an asset or render a remote resource.
    && !/(?:!\[|\]\s*[([]|^\s*\[[^\]]+\]:|<\/?[A-Za-z]|(?:https?|file|data|blob):|\/static\/uploads\/|[A-Za-z]:\\|\\{2})/im.test(s);
function validDraft(v) {
    if (!only(v, [...DRAFT_TEXT, "id", "saved_question_id", "figure_align_custom", "isDraft"])
            || typeof v.id !== "string" || !DRAFT_ID.test(v.id) || v.isDraft !== true) return false;
    if (!(v.saved_question_id === null || id(v.saved_question_id))) return false;
    if (Object.hasOwn(v, "figure_align_custom") && typeof v.figure_align_custom !== "boolean") return false;
    return typeof v.content === "string" && DRAFT_TEXT.every(k => !Object.hasOwn(v, k) ||
        (["content", "answer_markdown", "review"].includes(k) ? simpleDraftText(v[k]) : bounded(v[k], 1024)));
}
function validCart(v) {
    return only(v, CART_FIELDS) && id(v.id) && num(v.score, 1000)
        && (!Object.hasOwn(v, "solution_space") || space(v.solution_space))
        && (!Object.hasOwn(v, "solution_space_lines") || (Number.isInteger(v.solution_space_lines) && num(v.solution_space_lines, 100)));
}
function validPaper(v) {
    return only(v, PAPER_FIELDS) && PAPER_FIELDS.every(k => !Object.hasOwn(v, k) ||
        (k === "section_order" ? array(v[k], 40) && v[k].every(s => bounded(s, 100)) :
         k === "paper_type" ? ["exam", "exam_19", "quiz"].includes(v[k]) :
         k === "solution_space_default" ? space(v[k]) :
         ["show_notice", "show_secret"].includes(k) ? typeof v[k] === "boolean" : bounded(v[k], 2000)));
}
function validName(x) {
    return bounded(x, 180) && /\.docx$/i.test(x) && !/[\\/:*?"<>|]/.test(x)
        && !x.startsWith(".") && !/^(?:con|nul|prn|aux|com[1-9]|lpt[1-9])\./i.test(x);
}
function validQueue(v) {
    return only(v, ["name", "title", "size", "sha256"]) && validName(v.name) &&
        bounded(v.title, 512) && Number.isInteger(v.size) && v.size > 4 && v.size <= MAX_SOURCE &&
        typeof v.sha256 === "string" && SAFE_DIGEST.test(v.sha256);
}
async function sourceBytes(file) {
    if (!(file instanceof File) || file.size <= 4 || file.size > MAX_SOURCE) return null;
    const bytes = new Uint8Array(await file.arrayBuffer());
    // A lightweight original-file check, not an OOXML validator. No extraction.
    return bytes.length === file.size && bytes[0] === 0x50 && bytes[1] === 0x4b &&
        bytes[2] === 3 && bytes[3] === 4 ? bytes : null;
}
function list(v, max, label) {
    if (!array(v, max)) throw new Error("limit-or-shape:" + label);
    return v;
}
function reject(condition, error) { if (condition) throw new Error(error); }
async function fingerprint(file) {
    const bytes = await sourceBytes(file);
    return bytes ? digest(bytes) : null;
}

export async function exportWorkspace({storage, include, questionIdentities, selectedQueue = []}) {
    reject(!only(include, ["drafts", "cart", "paper", "queue"]) ||
        Object.values(include).some(v => typeof v !== "boolean"), "explicit-export-selection-required");
    const handoff = {format: FORMAT, version: 1, drafts: [], cart: [], paper: null, queue: []};
    const issues = [];
    if (include.drafts) list(read(storage, "drafts", []).value, LIMITS.drafts, "drafts").forEach((v, index) => {
        if (!obj(v) || DRAFT_COMPLEX.some(k => hasData(v[k]))) {
            issues.push({kind: "drafts", index, reason: "linked-or-complex-draft"}); return;
        }
        const row = {...copyFields(v, [...DRAFT_TEXT, "id", "figure_align_custom"]),
            isDraft: true, saved_question_id: v.saved_question_id ?? null};
        const proof = row.saved_question_id === null ? null : identity(questionIdentities, row.saved_question_id);
        if (!validDraft(row) || (row.saved_question_id !== null && proof === null)) {
            issues.push({kind: "drafts", index, reason: "unsafe-or-unverified-draft"}); return;
        }
        handoff.drafts.push({draft: row, identity: proof});
    });
    if (include.cart) list(read(storage, "cart", []).value, LIMITS.cart, "cart").forEach((v, index) => {
        const row = obj(v) && copyFields(v, CART_FIELDS);
        const proof = row && identity(questionIdentities, row.id);
        if (!validCart(row) || !proof) {
            issues.push({kind: "cart", index, reason: "unverified-question"}); return;
        }
        handoff.cart.push({item: row, identity: proof});
    });
    if (include.paper) {
        const value = read(storage, "paper", null).value;
        const row = obj(value) && copyFields(value, PAPER_FIELDS);
        if (validPaper(row) && Object.keys(row).length) handoff.paper = row;
        else if (value !== null) issues.push({kind: "paper", index: 0, reason: "invalid-paper"});
    }
    if (include.queue) {
        let total = 0;
        for (const [index, original] of list(selectedQueue, LIMITS.queue, "queue").entries()) {
            if (!obj(original) || (original.kind ?? "docx") !== "docx" ||
                original.status !== "pending" || original.taskId != null) {
                issues.push({kind: "queue", index, reason: "not-unstarted-word"}); continue;
            }
            const {file, name, title} = original;
            if (!validName(name) || !bounded(title, 512) || !(file instanceof File) ||
                    file.name !== name || total + file.size > 64 << 20) {
                issues.push({kind: "queue", index, reason: "original-not-portable"}); continue;
            }
            total += file.size;
            const sha256 = await fingerprint(file);
            if (sha256 === null) {
                issues.push({kind: "queue", index, reason: "invalid-original"}); continue;
            }
            handoff.queue.push({name, title, size: file.size, sha256});
        }
    }
    const packet = JSON.stringify(handoff);
    parseWorkspace(packet);
    return {packet, issues};
}

export function parseWorkspace(raw) {
    reject(typeof raw !== "string" || raw.length > MAX_PACKET || encoder.encode(raw).length > MAX_PACKET,
        "packet-too-large-or-not-text");
    let v;
    try { v = JSON.parse(raw); } catch { throw new Error("packet-invalid-json"); }
    reject(!only(v, ["format", "version", "drafts", "cart", "paper", "queue"]) ||
        v.format !== FORMAT || v.version !== 1, "unsupported-workspace-format");
    const proof = s => typeof s === "string" && SAFE_DIGEST.test(s);
    reject(!array(v.drafts, LIMITS.drafts) || !v.drafts.every(entry =>
        only(entry, ["draft", "identity"]) && validDraft(entry.draft) &&
        (entry.draft.saved_question_id === null ? entry.identity === null : proof(entry.identity))), "invalid-drafts");
    reject(!array(v.cart, LIMITS.cart) || !v.cart.every(entry =>
        only(entry, ["item", "identity"]) && validCart(entry.item) && proof(entry.identity)), "invalid-cart");
    reject(v.paper !== null && !validPaper(v.paper), "invalid-paper");
    reject(!array(v.queue, LIMITS.queue) || !v.queue.every(validQueue), "invalid-queue");
    return v;
}

export async function previewWorkspace(raw, {storage, questionIdentities, targetQueue, selectedFiles}) {
    const v = parseWorkspace(raw);
    const present = {
        drafts: read(storage, "drafts", []), cart: read(storage, "cart", []), paper: read(storage, "paper", null),
    };
    for (const kind of ["drafts", "cart"]) list(present[kind].value, 2000, kind);
    if (present.paper.value !== null && !obj(present.paper.value)) throw new Error("invalid-current-paper");
    const draftIds = new Set(present.drafts.value.map(row => row?.id));
    const cartIds = new Set(present.cart.value.map(row => row?.id));
    const currentQueue = list(targetQueue, 100, "current-queue");
    const oldStamps = new Set(currentQueue.map(row => row?.p11_source_sha256));
    const rows = {drafts: [], cart: [], paper: [], queue: []};
    const record = (kind, index, status, details) => rows[kind].push({index, status, ...details});
    for (const [index, row] of v.drafts.entries()) {
        const qid = row.draft.saved_question_id;
        const status = qid !== null && identity(questionIdentities, qid) !== row.identity ? "unmatched-question" :
            draftIds.has(row.draft.id) ? "keep-existing" : "ready";
        record("drafts", index, status, {draftId: row.draft.id, questionId: qid,
            excerpt: row.draft.content.slice(0, 100)}); draftIds.add(row.draft.id);
    }
    for (const [index, row] of v.cart.entries()) {
        const status = identity(questionIdentities, row.item.id) !== row.identity ? "unmatched-question" :
            cartIds.has(row.item.id) ? "keep-existing" : "ready";
        record("cart", index, status, {questionId: row.item.id, score: row.item.score}); cartIds.add(row.item.id);
    }
    if (v.paper) record("paper", 0, present.paper.raw === null ? "ready" : "existing-confirm-replace",
        {title: v.paper.title ?? "", paperType: v.paper.paper_type ?? ""});
    let total = 0;
    for (const [index, item] of v.queue.entries()) {
        const file = selectedFiles instanceof Map ? selectedFiles.get(index) : undefined;
        let status = "reselect-original";
        if (oldStamps.has(item.sha256)) status = "keep-existing";
        else if (file instanceof File) {
            total += file.size;
            status = currentQueue.length >= 100 || total > 64 << 20 ||
                file.size !== item.size || await fingerprint(file) !== item.sha256 ? "unmatched-original" : "ready";
        }
        record("queue", index, status, {name: item.name, size: item.size}); oldStamps.add(item.sha256);
    }
    const guard = await digestText(JSON.stringify([
        raw, ...Object.values(present).map(item => item.raw),
        currentQueue.map(row => [row?.id, row?.status, row?.p11_source_sha256]), rows,
    ]));
    return {rows, guard};
}

// Call under the same target write lock used to execute the returned plan.
// Nothing here mutates a profile. User selections are preview row indices.
export async function planImport(raw, options, previewGuard, selected) {
    const preview = await previewWorkspace(raw, options);
    reject(preview.guard !== previewGuard, "preview-stale");
    reject(!only(selected, ["drafts", "cart", "paper", "queue", "replacePaper"]) ||
        (Object.hasOwn(selected, "replacePaper") && typeof selected.replacePaper !== "boolean"), "explicit-selection-required");
    const v = parseWorkspace(raw);
    const localStorage = {};
    const queue = [];
    for (const kind of ["drafts", "cart", "paper", "queue"]) {
        const ids = selected[kind] ?? [];
        reject(!array(ids, 500) || ids.some(x => !Number.isInteger(x) || x < 0) ||
            new Set(ids).size !== ids.length, "invalid-selection");
        for (const i of ids) {
            const status = preview.rows[kind][i]?.status;
            reject(status !== "ready" && !(kind === "paper" && status === "existing-confirm-replace"
                && selected.replacePaper === true), "selection-not-ready:" + kind);
        }
        if (!ids.length) continue;
        if (kind === "paper") localStorage[KEYS.paper] = JSON.stringify(v.paper);
        if (kind === "drafts" || kind === "cart") {
            const newRows = ids.map(i => kind === "drafts" ? v.drafts[i].draft : v.cart[i].item);
            localStorage[KEYS[kind]] = JSON.stringify([...read(options.storage, kind, []).value, ...newRows]);
        }
        if (kind === "queue") {
            reject(options.targetQueue.length + ids.length > 100, "target-queue-full");
            for (const i of ids) {
                const row = v.queue[i];
                const original = options.selectedFiles.get(i);
                queue.push({id: crypto.randomUUID(), kind: "docx", name: row.name, title: row.title,
                    file: new File([original], row.name), status: "pending", created: Date.now(),
                    options: {}, p11_source_sha256: row.sha256});
            }
        }
    }
    return {localStorage, queue};
}
