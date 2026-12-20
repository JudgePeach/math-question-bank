// Source-only CI: inspect this checkout, never Git history or ignored local data.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { closeSync, lstatSync, openSync, readSync } from 'node:fs';
import { join } from 'node:path';

function pathPolicy(name) {
    const parts = name.toLowerCase().split('/');
    const leaf = parts.at(-1);
    if (/\.(?:py|pyw|pyi|pyx|pxd|pxi|pyc|pyo|pyd|pyz|whl|egg|ipynb)$/.test(leaf) ||
        /^(?:requirements(?:[-_.].*)?\.txt|pyproject\.toml|pipfile(?:\.lock)?|poetry\.lock|uv\.lock)$/.test(leaf) ||
        parts.includes('python_bridge')) return 'python-source-or-runtime';
    if (parts.some(p => ['.git', '.system_generated', '__pycache__', 'venv', '.venv'].includes(p)) ||
        (parts.some(p => p === 'uploads' || p === 'data_backup') && leaf !== '.gitkeep') ||
        (parts.some(p => p === '.env' || p.startsWith('.env.')) && name !== '.env.example') ||
        /\.(?:db|sqlite|sqlite3)(?:-(?:wal|shm|journal))?$/.test(leaf)) return 'private-runtime-data';
    return null;
}

function pythonShebang(header) {
    return /^#![^\r\n]*(?:\/|[\t ])(?:python(?:[23](?:\.\d+)*)?|pypy[23]?)(?:[\t ]|\r?$)/m
        .test(header.split('\n',1)[0]);
}

// Exercise the policy without creating a fixture or executing any file.
assert.equal(pathPolicy('tests/Legacy.PY'),'python-source-or-runtime');
assert.equal(pathPolicy('native/crates/python_bridge/src/lib.rs'),'python-source-or-runtime');
assert.equal(pathPolicy('.system_generated/webview/key'),'private-runtime-data');
assert.equal(pathPolicy('private/.env.backup'),'private-runtime-data');
assert.equal(pathPolicy('mock.sqlite3-wal'),'private-runtime-data');
assert.equal(pathPolicy('static/uploads/secret.jpg'),'private-runtime-data');
assert.equal(pathPolicy('.env.example'),null);
assert.equal(pathPolicy('data_backup/archive/.gitkeep'),null);
assert.equal(pathPolicy('native/crates/search/test.rs'),null);
assert.ok(pythonShebang('#!/usr/bin/env -S python3.15 -I\nscript'));
assert.ok(!pythonShebang('#!/usr/bin/env node\n// python'));

const root = execFileSync('git',['rev-parse','--show-toplevel'],{encoding:'utf8'}).trim();
const names = new Set(execFileSync('git',['ls-files','--cached','--others','--exclude-standard','-z'],{
    cwd:root,encoding:'utf8',maxBuffer:16 << 20,
}).split('\0').filter(Boolean));
let count = 0;
const violations = new Map();
const record = reason => violations.set(reason,(violations.get(reason) || 0) + 1);
const header = Buffer.alloc(256);
for (const name of names) {
    const path = join(root,name);
    let meta;
    try { meta = lstatSync(path); }
    catch (err) {
        if (err.code === 'ENOENT') continue; // Usable before staging local deletions as well.
        throw err;
    }
    ++count;
    const policy = pathPolicy(name);
    if (policy) { record(policy); continue; }
    if (!meta.isFile() || meta.isSymbolicLink()) {
        record('non-regular-checkout-entry');
        continue;
    }
    const fd = openSync(path,'r');
    try {
        const size = readSync(fd,header,0,header.length,0);
        if (pythonShebang(header.toString('utf8',0,size))) record('python-shebang');
    } finally { closeSync(fd); }
}
if (violations.size) {
    // Do not echo names or contents of accidentally tracked private data.
    console.error('Source guard rejected checkout:',Object.fromEntries(violations));
    process.exitCode = 1;
} else {
    console.log('Source guard passed:',count,'regular files; no Python source/runtime or private state.');
}
